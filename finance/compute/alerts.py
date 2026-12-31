"""Alert schema, producers, consumers and invariants: `finance/contracts.md`
("Artifact: alert"). This module owns the storage, dedup and evaluation.

Reached through: manage_alerts.
"""
import fcntl
from functools import wraps
import threading
import uuid
import warnings
import os
import re

import yaml

from finance import paths, spine
from finance.compute import levels
from finance.compute.levels import india_today as _india_today
from finance.sources import prices
from finance.spine import today as _today

_SOURCE = "finance.compute.alerts"

OPEN_STATUSES = ("open", "triggered", "snoozed")
# The inbox order every consumer sees: what to act on before what to merely watch.
SEVERITY_ORDER = {"act": 0, "watch": 1, "info": 2}
_OPS = {"<": lambda a, b: a < b, ">": lambda a, b: a > b,
        "<=": lambda a, b: a <= b, ">=": lambda a, b: a >= b}

_THREAD_LOCK = threading.RLock()
_LOCAL = threading.local()


def _transaction(fn):
    """Serialize complete read/modify/write operations across threads and processes."""
    @wraps(fn)
    def wrapped(*args, **kwargs):
        with _THREAD_LOCK:
            if getattr(_LOCAL, 'active', False):
                return fn(*args, **kwargs)
            with open(os.path.join(paths.alerts_dir(), '.store.lock'), 'a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                _LOCAL.active = True
                try:
                    return fn(*args, **kwargs)
                finally:
                    _LOCAL.active = False
    return wrapped


def _slug(s):
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", str(s).strip().lower())).strip("-")


def _path(alert_id):
    if not isinstance(alert_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", alert_id):
        raise ValueError("invalid alert id")
    return paths._contained(os.path.join(paths.alerts_dir(), f"{alert_id}.yml"))


def _date(value):
    if value is None:
        raise ValueError("alert dates cannot be null")
    return paths._day(value)


def _validate(alert, expected_id=None):
    if not isinstance(alert, dict):
        raise ValueError("alert must be a mapping")
    if expected_id is not None and alert.get('id') != expected_id:
        raise ValueError("alert id differs from its filename")
    _path(alert.get('id'))
    if alert.get('status') not in (*OPEN_STATUSES, 'done', 'expired') or alert.get('severity') not in SEVERITY_ORDER:
        raise ValueError("invalid alert status or severity")
    subject, action, trigger = alert.get('subject'), alert.get('action'), alert.get('trigger')
    if not isinstance(subject, dict) or not all(isinstance(subject.get(k), str) and subject[k].strip() for k in ('id','type')):
        raise ValueError("invalid alert subject")
    if not isinstance(action, dict) or not isinstance(action.get('text'), str) or not action['text'].strip():
        raise ValueError("alert action text is required")
    if not isinstance(trigger, dict) or sum(key in trigger for key in ('due','metric','check')) != 1:
        raise ValueError("alert requires exactly one trigger type")
    if 'due' in trigger:
        trigger['due'] = _date(trigger['due'])
    elif 'metric' in trigger:
        if not isinstance(trigger['metric'], str) or not trigger['metric'].strip() or trigger.get('op') not in _OPS or spine.f(trigger.get('level')) is None:
            raise ValueError("invalid metric trigger")
    elif not isinstance(trigger['check'], str) or not trigger['check'].strip() or ('args' in trigger and not isinstance(trigger['args'], dict)):
        raise ValueError("invalid check trigger")
    for field in ('created_at','updated_at','level_date','expires_at','snooze_until'):
        if field in alert:
            alert[field] = _date(alert[field])
    if alert['status'] == 'snoozed' and not alert.get('snooze_until'):
        raise ValueError("snoozed alert requires a date")
    if not isinstance(alert.get('log', []), list):
        raise ValueError("alert log must be a list")
    return alert


def _save(alert):
    _validate(alert)
    spine.atomic_write(_path(alert["id"]), lambda stream: yaml.safe_dump(
        alert, stream, sort_keys=False, default_flow_style=False))
    return alert


@_transaction
def load_all(gaps=None):
    """Every alert on disk, as a list of dicts."""
    d = paths.alerts_dir()
    out = []
    for fn in sorted(os.listdir(d)):
        if fn.endswith(".yml"):
            try:
                with open(_path(fn[:-4])) as f:
                    a = _validate(yaml.safe_load(f), fn[:-4])
                out.append(a)
            except (OSError, ValueError, TypeError, KeyError, yaml.YAMLError) as exc:
                gap = f"alert {fn}: unreadable or invalid ({type(exc).__name__}); preserved, skipped"
                if gaps is not None:
                    gaps.append(gap)
                else:
                    warnings.warn(gap, RuntimeWarning)
    return out


def _is_open(a, today=None):
    today = today or _today()
    if a.get("status") not in OPEN_STATUSES:
        return False
    if a.get("expires_at") and _date(a["expires_at"]) < today:
        return False
    su = a.get("snooze_until")
    if a.get("status") == "snoozed" and su and str(su) > today:
        return False
    return True


def load_open(subject=None, gaps=None):
    """Open (non-done, non-expired, not currently snoozed) alerts, optionally filtered
    to a subject id (accepts the id string or a subject dict)."""
    today = _today()
    if isinstance(subject, dict):
        subject = subject.get("id")
    out = [a for a in load_all(gaps) if _is_open(a, today)]
    if subject is not None:
        out = [a for a in out if a.get("subject", {}).get("id") == subject]
    return out


def _gen_id(kind, subject, dedup_key):
    short = uuid.uuid4().hex
    return f"{kind}-{_slug(subject.get('id') or subject.get('type'))}-{short}"


@_transaction
def create(created_by, subject, kind, trigger, action, severity="watch",
           expires_at=None, snooze_until=None, dedup_key=None, gaps=None):
    """Write a new alert. If an open alert with the same `dedup_key` already exists,
    update it in place (trigger/action/severity/expiry refreshed, log note appended)
    instead of piling up a duplicate. Returns the alert dict."""
    today = _today()
    if not isinstance(subject, dict) or not subject.get('id') or not isinstance(trigger, dict) or not isinstance(action, dict):
        raise ValueError("subject, trigger and action must be valid mappings")
    if severity not in SEVERITY_ORDER:
        raise ValueError("unknown alert severity")
    if expires_at is not None:
        expires_at = _date(expires_at)
    if snooze_until is not None:
        snooze_until = _date(snooze_until)
    if 'due' in trigger:
        trigger = dict(trigger, due=_date(trigger['due']))
    if 'metric' in trigger and (trigger.get('op') not in _OPS or spine.f(trigger.get('level')) is None):
        raise ValueError("metric triggers require a supported operator and finite level")
    if dedup_key:
        for a in load_all(gaps):
            if (a.get("status") in OPEN_STATUSES and a.get("dedup_key") == dedup_key
                    and (not a.get("expires_at") or a["expires_at"] >= today)):
                if a.get("subject") != subject or a.get("kind") != kind:
                    raise ValueError("dedup key belongs to another alert subject or kind")
                note = "refreshed"
                changed = a.get("trigger") != trigger
                # A new trigger is a new watch: re-arm it so it can fire on its own crossing.
                if a.get("status") == "triggered" and changed:
                    a["status"] = "open"
                    note = "refreshed; re-armed on the new trigger"
                # The same level re-raised is still the one written on its first date.
                if changed and 'metric' in trigger:
                    a["level_date"] = today
                a.update(trigger=trigger, action=action, severity=severity,
                         updated_at=today)
                if expires_at:
                    a["expires_at"] = expires_at
                a.setdefault("log", []).append({"date": today, "note": note})
                return _save(a)

    alert = {
        "id": _gen_id(kind, subject, dedup_key),
        "created_by": created_by,
        "created_at": today,
        "updated_at": today,
        "subject": subject,
        "kind": kind,
        "trigger": trigger,
        "action": action,
        "severity": severity,
        "status": "open",
        "dedup_key": dedup_key,
        "log": [{"date": today, "note": f"created by {created_by}"}],
    }
    if 'metric' in trigger:
        alert["level_date"] = today
    if expires_at:
        alert["expires_at"] = expires_at
    if snooze_until:
        alert["snooze_until"] = snooze_until
        alert["status"] = "snoozed"
    return _save(alert)


@_transaction
def set_status(alert_id, status, note=None):
    """Transition an alert's status and append a log line. Returns the alert, or None
    if it doesn't exist."""
    if status not in (*OPEN_STATUSES, "done", "expired"):
        raise ValueError("unknown alert status")
    p = _path(alert_id)
    if not os.path.isfile(p):
        return None
    with open(p) as f:
        a = yaml.safe_load(f)
    a["status"] = status
    a["updated_at"] = _today()
    a.setdefault("log", []).append({"date": _today(), "note": note or f"-> {status}"})
    return _save(a)


@_transaction
def snooze(alert_id, until, note=None):
    """Hide an alert from `load_open` until the given date. Returns the alert, or None."""
    p = _path(alert_id)
    if not os.path.isfile(p):
        return None
    with open(p) as f:
        a = yaml.safe_load(f)
    a["snooze_until"] = _date(until)
    a["status"] = "snoozed"
    a["updated_at"] = _today()
    a.setdefault("log", []).append({"date": _today(), "note": note or f"snoozed until {until}"})
    return _save(a)


def _level_reading(alert, today, dates=None, found=()):
    """How the alert's level is read across bonuses and splits (`levels.Reading`)."""
    written = alert.get("level_date")
    if not written:
        # An alert without one: the level dates from creation, or from a later refresh that
        # changed it, which the log does not tell apart.
        refreshed = [str(entry["date"]) for entry in alert.get("log", [])
                     if str(entry.get("note", "")).startswith("refreshed")]
        created = str(alert.get("created_at") or alert["updated_at"])
    readings = [levels.read(alert["subject"]["id"], day, today, dates, found)
                for day in ([written] if written else [created, *refreshed[-1:]])]
    first, last = readings[0], readings[-1]
    if first.held or last.held:
        return first if first.held else last
    if first.changes != last.changes:
        return levels.Reading(held=f"its level may have been written before or after "
                                   f"{first.note or last.note}; dismiss it and add it again")
    return first


def _completed_closes(symbol, today, gaps):
    """([(date, close)] of the completed sessions before `today`, every session date, price
    breaks), or None. Today's bar is left for the next evaluation: an intraday print is not a
    close."""
    env = prices.history(symbol, period="1y", adjusted=False)
    candles = (env.get("data") or {}).get("candles") or []
    if env.get("ok") is not True or not candles:
        gaps.append(f"{symbol}: no daily closes ({'; '.join(env.get('gaps') or ['source failed'])}); "
                    "its alerts were not evaluated")
        return None
    return ([(c["date"], c["close"]) for c in candles if c["date"] < today],
            [c["date"] for c in candles], env["data"].get("breaks", []))


def evaluate(alerts, restated=None):
    """Fire every open `metric: close` alert whose level any completed close crossed since
    the alert was last set (`updated_at`), and every `due` alert on or past its date.

    Reads closes through the price source itself, so a crossing between two checks is never
    missed. A level written before an NSE bonus or split is compared in the terms of each close,
    and one that cannot be read, or whose crossing cannot be confirmed, stays open with a gap.
    `{check}` alerts need a skill run and are left alone. Newly fired alerts are marked
    `triggered` with the crossing in their log; returns (fired, gaps), each fired alert
    carrying `fired_on` and, for a price, `fired_close`, plus `fired_level` and
    `restated_for` when the level is not the one written. `restated`, a list, collects every
    level now read differently from how it was written.
    """
    today = _india_today()
    gaps, fired, closes, unread = [], [], {}, {}
    # Unreadable records are the caller's load to report; re-reading only refreshes status.
    current = {a["id"]: a for a in load_all([])}
    for supplied in alerts:
        a = current.get(supplied.get("id"))
        if a is None or not _is_open(a, today) or a.get("status") == "triggered":
            continue
        trig = a.get("trigger", {}) or {}
        if "due" in trig:
            if today >= str(trig["due"]):
                fired.append((a, {"fired_on": str(trig["due"])}, f"due {trig['due']} reached"))
            continue
        if "metric" not in trig:
            continue
        subject = a.get("subject", {})
        if trig.get("metric") != "close" or subject.get("type") != "stock":
            gaps.append(f"alert {a['id']}: only stock close triggers are evaluable; not evaluated")
            continue
        symbol = subject["id"]
        if symbol not in closes:
            closes[symbol] = _completed_closes(symbol, today, gaps)
        if closes[symbol] is None:
            continue
        series, dates, found = closes[symbol]
        op, level = _OPS[trig["op"]], spine.f(trig["level"])
        watch = f"alert {a['id']}: {symbol} close {trig['op']} {level:g}"
        reading = _level_reading(a, today, dates, found)
        if reading.held:
            gaps.append(f"{watch} not evaluated: {reading.held}")
            continue
        if restated is not None and reading.factor() != 1:
            restated.append({"id": a["id"], "symbol": symbol, "level": level,
                             "restated_level": reading.at(level), "actions": reading.actions})
        since = str(a["updated_at"])
        if not series or series[0][0] > since:
            gaps.append(f"alert {a['id']}: closes do not reach back to {since}; checked from "
                        f"{series[0][0] if series else 'nothing'}")
        hit, doubt = reading.first_crossing(level, ((d, c) for d, c in series if d >= since), op)
        if reading.unverified:
            if hit:
                gaps.append(f"{watch} is crossed by {hit[1]:g} on {hit[0]}, but {reading.unverified}: "
                            "held, not fired; check for a bonus or split before acting")
            else:
                unread[reading.unverified] = None
            continue
        if hit:
            stamp = {"fired_on": hit[0], "fired_close": hit[1]}
            at, written = reading.at(level, hit[0]), ""
            if at != level:
                stamp.update(fired_level=at, restated_for=reading.note)
                written = f"; written {level:g}, restated for {reading.note}"
            fired.append((a, stamp, f"fired: close {hit[1]:g} on {hit[0]} ({trig['op']} {at:g}{written})"))
        elif doubt:
            day, close = doubt
            gaps.append(f"{watch} not fired: the close {close:g} on {day} crosses only one of "
                        f"{reading.at(level, day):g} and {reading.at(level, day, True):g}; {reading.unsure}")
    gaps.extend(f"{reason}: alert levels are compared as written" for reason in unread)
    out = []
    fired.sort(key=lambda f: (SEVERITY_ORDER[f[0]["severity"]], f[1]["fired_on"]))
    for a, stamp, note in fired:
        saved = set_status(a["id"], "triggered", note=note)
        if saved is not None:
            out.append(dict(saved, **stamp))
    return out, gaps


@_transaction
def sweep(gaps=None):
    """Housekeeping: expire alerts past `expires_at`, and un-snooze those whose
    `snooze_until` has elapsed. Returns {"expired": [...], "unsnoozed": [...]} of ids."""
    today = _today()
    expired, unsnoozed = [], []
    for a in load_all(gaps):
        if a.get("status") in ("done", "expired"):
            continue
        exp = a.get("expires_at")
        if exp and str(exp) < today:
            set_status(a["id"], "expired", note="past expires_at")
            expired.append(a["id"])
            continue
        su = a.get("snooze_until")
        if su and str(su) <= today:
            a.pop("snooze_until", None)
            a["status"] = "open"
            a["updated_at"] = today
            a.setdefault("log", []).append({"date": today, "note": "snooze elapsed"})
            _save(a)
            unsnoozed.append(a["id"])
    return {"expired": expired, "unsnoozed": unsnoozed}


_ACTIONS = ("list", "add", "dismiss", "snooze", "sweep", "evaluate")


def _manage(action, alert_id=None, subject=None, until=None, created_by="alert-manager",
           subject_type="stock", subject_id=None, kind="custom", metric=None, op=None,
           level=None, due=None, check=None, text=None, suggest=None, severity="watch",
           expires_at=None, dedup_key=None):
    """Every inbox operation in the shared envelope: list | add | dismiss | snooze | sweep |
    evaluate.

    `list` comes back severity-first (act before watch before info) then by subject, so
    every consumer reads the same order. An unknown action, a missing alert or an
    incomplete `add` is a labelled gap.
    """
    gaps = []
    if action == "list":
        items = load_open(subject, gaps)
        today = _india_today()
        for alert in items:
            trig = alert["trigger"]
            if trig.get("metric") != "close" or alert["subject"]["type"] != "stock":
                continue
            reading = _level_reading(alert, today)
            if reading.held:
                alert["held"] = reading.held
            elif reading.factor() != 1:
                alert["restated"] = {"level": reading.at(spine.f(trig["level"])), "actions": reading.actions}
            if reading.unverified:
                gap = f"{reading.unverified}: alert levels are shown as written"
                if gap not in gaps:
                    gaps.append(gap)
        items.sort(key=lambda a: (SEVERITY_ORDER.get(a.get("severity"), 9),
                                  a.get("subject", {}).get("id") or ""))
        return spine.envelope(True, _SOURCE,
                              {"action": action, "count": len(items), "alerts": items}, gaps)

    if action == "evaluate":
        restated = []
        fired, eval_gaps = evaluate(load_open(subject, gaps), restated)
        return spine.envelope(True, _SOURCE,
                              {"action": action, "count": len(fired), "fired": fired, "restated": restated},
                              gaps + eval_gaps)

    if action == "sweep":
        return spine.envelope(True, _SOURCE, dict(sweep(gaps), action=action), gaps)

    if action == "add":
        trigger_types = sum((any(value is not None for value in (metric, op, level)), due is not None, check is not None))
        if trigger_types != 1:
            return spine.envelope(False, _SOURCE, {"action": action}, ["add requires exactly one trigger type"])
        if metric is not None and op and level is not None:
            trigger = {"metric": metric, "op": op, "level": level}
        elif due:
            trigger = {"due": due}
        elif check:
            trigger = {"check": check}
        else:
            return spine.envelope(False, _SOURCE, {"action": action},
                                  ["add needs a trigger: metric+op+level, due, or check"])
        if not subject_id or not text:
            return spine.envelope(False, _SOURCE, {"action": action},
                                  ["add needs subject_id and the action text"])
        act = {"text": text}
        if suggest:
            act["suggest"] = suggest
        alert = create(created_by=created_by,
                       subject={"type": subject_type, "id": subject_id},
                       kind=kind, trigger=trigger, action=act, severity=severity,
                       expires_at=expires_at, dedup_key=dedup_key, gaps=gaps)
        return spine.envelope(True, _SOURCE, {"action": action, "alert": alert}, gaps)

    if action in ("dismiss", "snooze"):
        if not alert_id:
            return spine.envelope(False, _SOURCE, {"action": action},
                                  [f"{action} needs an alert id"])
        if action == "snooze":
            if not until:
                return spine.envelope(False, _SOURCE, {"action": action, "id": alert_id},
                                      ["snooze needs `until` as YYYY-MM-DD"])
            alert = snooze(alert_id, until, note=f"snoozed via {created_by}")
        else:
            alert = set_status(alert_id, "done", note=f"dismissed via {created_by}")
        if alert is None:
            return spine.envelope(False, _SOURCE, {"action": action, "id": alert_id},
                                  [f"no alert {alert_id}"])
        return spine.envelope(True, _SOURCE, {"action": action, "alert": alert}, gaps)

    return spine.envelope(
        False, _SOURCE, {"action": action},
        [f"unknown action {action!r}; expected one of {', '.join(_ACTIONS)}"])


@wraps(_manage)
def manage(*args, **kwargs):
    try:
        return _manage(*args, **kwargs)
    except ValueError as exc:  # the validators' own messages say what to correct
        return spine.envelope(False, _SOURCE, {}, [f"alert operation rejected: {exc}"])
    except (OSError, TypeError, KeyError, yaml.YAMLError) as exc:
        return spine.envelope(False, _SOURCE, {}, [f"alert operation failed: {type(exc).__name__}"])
