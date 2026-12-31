#!/usr/bin/env python3
"""Offline tests for the alert contract. No network."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from finance.compute import alerts
from finance.sources import filings
from finance.tests.harness import check, summary

# Offline: NSE lists no corporate action for the names used here. test_levels.py owns the bonus and
# split cases.
filings.price_actions = lambda: ({}, None)
filings.other_actions = lambda: ({}, None)


def _isolated():
    tmp = tempfile.mkdtemp()
    os.environ["EVERYTHING_FINANCE_ARTIFACTS"] = os.path.join(tmp, "artifacts")
    return tmp


_isolated()
a = alerts.create(
    created_by="trade-tracker",
    subject={"type": "stock", "id": "RELIANCE"},
    kind="price_cross",
    trigger={"metric": "close", "op": "<", "level": 1450},
    action={"text": "stop hit", "suggest": "/trade-tracker RELIANCE"},
    severity="act", dedup_key="reliance-stop")
check("create writes a file", os.path.isfile(alerts._path(a["id"])))
check("id follows <kind>-<subject>-<hash>", a["id"].startswith("price_cross-reliance-"), a["id"])
check("create stamps status open", a["status"] == "open")

a2 = alerts.create(
    created_by="trade-tracker",
    subject={"type": "stock", "id": "RELIANCE"},
    kind="price_cross",
    trigger={"metric": "close", "op": "<", "level": 1500},
    action={"text": "stop raised", "suggest": "/trade-tracker RELIANCE"},
    severity="act", dedup_key="reliance-stop")
check("dedup keeps same id", a2["id"] == a["id"], a2["id"])
check("dedup updates trigger level", a2["trigger"]["level"] == 1500)
check("dedup did not create a second file", len(alerts.load_all()) == 1, len(alerts.load_all()))

_isolated()
sr = alerts.create(
    created_by="deep-analysis",
    subject={"type": "sector", "id": "banking"},
    kind="sector_refresh_due",
    trigger={"due": "2026-07-23"},
    action={"text": "sector read 1 month old", "suggest": "/sector-analysis banking"},
    severity="watch", dedup_key="sector-refresh-banking")
check("sector_refresh_due id", sr["id"].startswith("sector_refresh_due-banking-"), sr["id"])
check("sector subject persisted", sr["subject"]["type"] == "sector")
sr2 = alerts.create(
    created_by="deep-analysis",
    subject={"type": "sector", "id": "banking"},
    kind="sector_refresh_due",
    trigger={"due": "2026-08-23"},
    action={"text": "sector read refreshed", "suggest": "/sector-analysis banking"},
    severity="watch", dedup_key="sector-refresh-banking")
check("sector refresh dedups in place", sr2["id"] == sr["id"] and len(alerts.load_all()) == 1)
check("sector refresh due bumped", sr2["trigger"]["due"] == "2026-08-23")

_isolated()
alerts.create(created_by="x", subject={"type": "stock", "id": "INFY"}, kind="custom",
              trigger={"due": "2026-01-01"}, action={"text": "a"}, dedup_key="infy")
alerts.create(created_by="x", subject={"type": "stock", "id": "TCS"}, kind="custom",
              trigger={"due": "2026-01-01"}, action={"text": "b"}, dedup_key="tcs")
done = alerts.create(created_by="x", subject={"type": "stock", "id": "WIPRO"}, kind="custom",
                     trigger={"due": "2026-01-01"}, action={"text": "c"}, dedup_key="wipro")
alerts.set_status(done["id"], "done")
check("load_open excludes done", len(alerts.load_open()) == 2, len(alerts.load_open()))
check("load_open filters by subject", len(alerts.load_open("INFY")) == 1)
check("load_open subject accepts dict",
      len(alerts.load_open({"id": "TCS"})) == 1)

from unittest import mock


def _history(series):
    """A prices.history stand-in serving fixed raw closes per symbol; unknown symbols fail."""
    def fake(symbol, period="1y", adjusted=False):
        rows = series.get(symbol)
        if rows is None:
            return {"ok": False, "data": {"candles": []}, "gaps": [f"no data for {symbol}"]}
        return {"ok": True, "data": {"candles": [{"date": d, "close": c} for d, c in rows]}, "gaps": []}
    return fake


def _evaluate(series, today):
    with mock.patch.object(alerts.prices, "history", _history(series)), \
         mock.patch.object(alerts, "_india_today", return_value=today):
        return alerts.evaluate(alerts.load_open())


def _set_updated(alert_id, day):
    a = [x for x in alerts.load_all() if x["id"] == alert_id][0]
    a["updated_at"] = day
    alerts._save(a)


_isolated()
m = alerts.create(created_by="x", subject={"type": "stock", "id": "RELIANCE"}, kind="price_cross",
                  trigger={"metric": "close", "op": "<", "level": 1450},
                  action={"text": "stop"}, dedup_key="r")
nofire = alerts.create(created_by="x", subject={"type": "stock", "id": "TCS"}, kind="price_cross",
                       trigger={"metric": "close", "op": "<", "level": 1000},
                       action={"text": "stop"}, dedup_key="t")
before = alerts.create(created_by="x", subject={"type": "stock", "id": "SBIN"}, kind="price_cross",
                       trigger={"metric": "close", "op": "<", "level": 700},
                       action={"text": "stop"}, dedup_key="s")
up = alerts.create(created_by="x", subject={"type": "stock", "id": "HDFCBANK"}, kind="price_cross",
                   trigger={"metric": "close", "op": ">", "level": 750},
                   action={"text": "re-entry"}, dedup_key="hb")
intraday = alerts.create(created_by="x", subject={"type": "stock", "id": "INFY"}, kind="price_cross",
                         trigger={"metric": "close", "op": "<", "level": 1400},
                         action={"text": "stop"}, dedup_key="inf")
due = alerts.create(created_by="x", subject={"type": "stock", "id": "ITC"}, kind="reanalyze_due",
                    trigger={"due": "2026-06-01"}, action={"text": "recheck"}, dedup_key="i")
chk = alerts.create(created_by="x", subject={"type": "stock", "id": "HDFC"}, kind="time_stop",
                    trigger={"check": "trade-tracker", "args": {"symbol": "HDFC"}},
                    action={"text": "run tracker"}, dedup_key="h")
lost = alerts.create(created_by="x", subject={"type": "stock", "id": "GONE"}, kind="price_cross",
                     trigger={"metric": "close", "op": "<", "level": 10},
                     action={"text": "stop"}, dedup_key="g")
for alert in (m, nofire, before, up, intraday, lost):
    _set_updated(alert["id"], "2026-06-10")
series = {
    # crossed on 06-12 and recovered by the next check: the path still catches it
    "RELIANCE": [("2026-06-09", 1500), ("2026-06-11", 1480), ("2026-06-12", 1440), ("2026-06-16", 1490)],
    "TCS": [("2026-06-10", 3500), ("2026-06-16", 3400)],
    # crossed only before the alert was set: no fire
    "SBIN": [("2026-06-05", 650), ("2026-06-10", 720), ("2026-06-16", 710)],
    "HDFCBANK": [("2026-06-10", 727), ("2026-06-15", 760)],
    # only today's unfinished bar crosses: not a close yet
    "INFY": [("2026-06-15", 1450), ("2026-06-17", 1390)],
}
fired, gaps = _evaluate(series, "2026-06-17")
by_id = {a["id"]: a for a in fired}
check("evaluate fires a crossing between checks", m["id"] in by_id, fired)
check("evaluate dates the crossing from the close that made it",
      by_id.get(m["id"], {}).get("fired_on") == "2026-06-12" and by_id[m["id"]]["fired_close"] == 1440,
      by_id.get(m["id"]))
check("evaluate fires an upward cross", up["id"] in by_id)
check("evaluate skips an un-breached level", nofire["id"] not in by_id)
check("evaluate ignores a cross from before the alert was set", before["id"] not in by_id)
check("evaluate leaves today's unfinished bar for the next check", intraday["id"] not in by_id)
check("evaluate fires a past-due date, dated by its due day",
      by_id.get(due["id"], {}).get("fired_on") == "2026-06-01", by_id.get(due["id"]))
check("evaluate ignores {check:} triggers", chk["id"] not in by_id)
check("a symbol without closes is a labelled gap, not a fire",
      lost["id"] not in by_id and any("GONE" in g for g in gaps), gaps)
stored = {a["id"]: a for a in alerts.load_all()}
check("evaluate persists triggered status with the crossing in the log",
      stored[m["id"]]["status"] == "triggered"
      and "close 1440 on 2026-06-12 (< 1450)" in stored[m["id"]]["log"][-1]["note"], stored[m["id"]]["log"])
again, _ = _evaluate(series, "2026-06-18")
check("a triggered alert does not fire twice", m["id"] not in {a["id"] for a in again}, again)
check("the next check picks up yesterday's close", intraday["id"] in {a["id"] for a in again}, again)

rearmed = alerts.create(created_by="x", subject={"type": "stock", "id": "RELIANCE"}, kind="price_cross",
                        trigger={"metric": "close", "op": "<", "level": 1300},
                        action={"text": "stop"}, dedup_key="r")
check("a refresh with a new level re-arms a triggered alert",
      rearmed["status"] == "open" and "re-armed" in rearmed["log"][-1]["note"], rearmed)
same = alerts.create(created_by="x", subject={"type": "stock", "id": "HDFCBANK"}, kind="price_cross",
                     trigger={"metric": "close", "op": ">", "level": 750},
                     action={"text": "re-entry"}, dedup_key="hb")
check("a refresh with the same trigger keeps it triggered", same["status"] == "triggered", same)

_isolated()
exp = alerts.create(created_by="x", subject={"type": "stock", "id": "OLD"}, kind="custom",
                    trigger={"due": "2025-01-01"}, action={"text": "old"},
                    expires_at="2025-01-01", dedup_key="old")
future = alerts.create(created_by="x", subject={"type": "stock", "id": "ZZZ"}, kind="custom",
                       trigger={"due": "2030-01-01"}, action={"text": "later"},
                       snooze_until="2030-01-01", dedup_key="zzz")
check("future-snoozed alert hidden from load_open",
      future["id"] not in {a["id"] for a in alerts.load_open()})
snz = alerts.create(created_by="x", subject={"type": "stock", "id": "NAP"}, kind="custom",
                    trigger={"due": "2030-01-01"}, action={"text": "nap"},
                    snooze_until="2025-01-01", dedup_key="nap")
res = alerts.sweep()
check("sweep expires past-expiry", exp["id"] in res["expired"], res)
check("sweep un-snoozes elapsed", snz["id"] in res["unsnoozed"], res)
check("un-snoozed now visible", snz["id"] in {a["id"] for a in alerts.load_open()})
check("future snooze untouched by sweep", future["id"] not in res["unsnoozed"])

_isolated()
s = alerts.create(created_by="x", subject={"type": "stock", "id": "ABC"}, kind="custom",
                  trigger={"due": "2030-01-01"}, action={"text": "z"}, dedup_key="abc")
check("alert visible before snooze", s["id"] in {a["id"] for a in alerts.load_open()})
alerts.snooze(s["id"], "2099-01-01", note="not now")
check("snooze hides from load_open", s["id"] not in {a["id"] for a in alerts.load_open()})
check("snooze persisted snooze_until",
      [a for a in alerts.load_all() if a["id"] == s["id"]][0]["snooze_until"] == "2099-01-01")

_isolated()
env = alerts.manage("add", subject_id="RELIANCE", kind="price_cross", metric="close",
                    op="<", level=1450, text="stop watch",
                    suggest="/trade-tracker RELIANCE", severity="act",
                    dedup_key="reliance-stop")
check("manage: envelope carries the contract keys",
      {"ok", "source", "fetched_at", "data", "gaps"} <= set(env), sorted(env))
check("manage: source names the computation", env["source"] == "finance.compute.alerts",
      env["source"])
check("manage add: writes the alert", env["ok"] and env["data"]["alert"]["severity"] == "act", env)
infy = alerts.manage("add", subject_id="INFY", due="2030-09-01", text="recheck")

listed = alerts.manage("list")
check("manage list: counts every open alert", listed["data"]["count"] == 2, listed["data"])
check("manage list: act sorts before watch",
      [a["severity"] for a in listed["data"]["alerts"]] == ["act", "watch"], listed["data"])
check("manage list: subject filters to one name",
      alerts.manage("list", subject="INFY")["data"]["count"] == 1)

check("manage snooze: hides it from the inbox",
      alerts.manage("snooze", alert_id=env["data"]["alert"]["id"], until="2099-01-01")["ok"]
      and alerts.manage("list")["data"]["count"] == 1)
check("manage dismiss: removes it from the inbox",
      alerts.manage("dismiss", alert_id=infy["data"]["alert"]["id"])["ok"]
      and alerts.manage("list")["data"]["count"] == 0)
check("manage sweep: reports both housekeeping lists",
      set(alerts.manage("sweep")["data"]) == {"action", "expired", "unsnoozed"},
      alerts.manage("sweep")["data"])

unknown = alerts.manage("purge")
check("manage: an unknown action is a labelled gap",
      unknown["ok"] is False and any("unknown action" in g for g in unknown["gaps"]),
      unknown["gaps"])
check("manage add: no trigger is a gap",
      alerts.manage("add", subject_id="X", text="no trigger")["ok"] is False)
check("manage add: no subject is a gap",
      alerts.manage("add", due="2030-01-01", text="orphan")["ok"] is False)
check("manage snooze: no until date is a gap",
      alerts.manage("snooze", alert_id="whatever")["ok"] is False)
check("manage dismiss: a missing alert is a gap, not a raise",
      alerts.manage("dismiss", alert_id="nope")["ok"] is False)

_isolated()
args=dict(created_by='fixture',subject={'type':'stock','id':'ABC'},kind='custom',trigger={'due':'2030-01-01'},action={'text':'fixture'})
first=alerts.create(**args)
second=alerts.create(**args)
check('distinct alerts without a dedup key cannot overwrite',first['id']!=second['id'] and len(alerts.load_all())==2)
sleeping=alerts.create(**args,dedup_key='sleeping',snooze_until='2099-01-01')
refreshed=alerts.create(**args,dedup_key='sleeping')
check('refresh preserves a snoozed alert and its identity',refreshed['id']==sleeping['id'] and refreshed['status']=='snoozed')
try:
    alerts._path('../outside')
    check('alert ids cannot escape their directory',False)
except ValueError:
    check('alert ids cannot escape their directory',True)
before=open(alerts._path(first['id']),'rb').read()
with mock.patch.object(alerts.os,'replace',side_effect=OSError('fixture disk failure')):
    try:
        alerts.set_status(first['id'],'done')
    except OSError:
        pass
check('failed status publication preserves previous alert',open(alerts._path(first['id']),'rb').read()==before)

_isolated()
prior=alerts.create(**args,dedup_key='dismissed')
alerts.set_status(prior['id'],'done')
with mock.patch.object(alerts, "_india_today", return_value="2099-01-01"):
    check('stale snapshot cannot resurrect a dismissed alert',alerts.evaluate([prior])==([],[]))
reopened=alerts.create(**args,dedup_key='dismissed')
check('new alert preserves completed history',reopened['id']!=prior['id'] and len(alerts.load_all())==2)

_isolated()
import subprocess
script="""from finance.compute import alerts
for i in range(3):
 alerts.create(created_by='fixture',subject={'type':'stock','id':'ABC'},kind='custom',trigger={'due':'2030-01-01'},action={'text':'fixture'},dedup_key='concurrent')
"""
children=[subprocess.Popen([sys.executable,'-c',script],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for _ in range(3)]
try:
    outputs=[child.communicate(timeout=10) for child in children]
    stored=alerts.load_all()
    check('concurrent dedup creates one alert without losing refreshes',all(child.returncode==0 for child in children) and len(stored)==1 and len(stored[0]['log'])==9,outputs)
finally:
    for child in children:
        if child.poll() is None:child.kill()
        child.wait()

for bad_date in ('2026-02-30','tomorrow','2026-13-01'):
    invalid=alerts.manage('add',subject_id='ABC',due=bad_date,text='fixture')
    check('invalid alert date is a labelled refusal',not invalid['ok'] and bool(invalid['gaps']),invalid)

_isolated()
valid=alerts.create(**args)
store=os.path.dirname(alerts._path(valid['id']))
for name, content in (('broken','invalid: ['),('scalar','42'),('wrong-id','id: another\nstatus: open\n')):
    with open(os.path.join(store,name+'.yml'),'w') as fh:fh.write(content)
inbox=alerts.manage('list')
check('one unreadable record cannot hide valid alerts',inbox['ok'] and inbox['data']['count']==1 and inbox['data']['alerts'][0]['id']==valid['id'],inbox)
check('each skipped record is named in gaps',len(inbox['gaps'])==3 and all('preserved' in g for g in inbox['gaps']),inbox['gaps'])
check('corrupt originals are never deleted',all(os.path.isfile(os.path.join(store,n+'.yml')) for n in ('broken','scalar','wrong-id')))
ambiguous=alerts.manage('add',subject_id='ABC',text='fixture',due='2030-01-01',metric='close',op='<',level=100)
check('ambiguous trigger does not silently choose a branch',not ambiguous['ok'])

_isolated()
expired=alerts.create(**args,dedup_key='expiry',expires_at='2020-01-01')
fresh=alerts.create(**args,dedup_key='expiry')
check('expired unswept alert cannot absorb a new reminder',fresh['id']!=expired['id'] and len(alerts.load_all())==2)
for trigger in ({}, {'due':None}, {'due':'2030-01-01','check':'review'}, {'metric':'close','op':'bad','level':1}):
    try:
        alerts.create(**dict(args,trigger=trigger))
        check('malformed direct trigger is rejected before saving',False,trigger)
    except ValueError:
        check('malformed direct trigger is rejected before saving',True)

first = alerts.manage("add", subject_id="DEDUPA", due="2030-09-01", text="one", dedup_key="explain-me")
clash = alerts.manage("add", subject_id="DEDUPB", due="2030-09-01", text="two", dedup_key="explain-me")
check("a rejected alert operation explains why, not just the exception type",
      first["ok"] and not clash["ok"] and any("dedup key" in g for g in clash["gaps"]), clash)

alerts.manage("add", subject_id="NOCLOSE", metric="close", op="<", level=100, text="watch")
with mock.patch.object(alerts.prices, "history", _history({})):
    env = alerts.manage("evaluate")
# The stand-in has no series for the symbol, so only a fetch can name it.
check("evaluate runs through the inbox tool and fetches its own closes",
      env["ok"] and any(g.startswith("NOCLOSE: no daily closes") for g in env["gaps"]), env)
from finance.report import hook
work = tempfile.mkdtemp()
os.environ["EVERYTHING_FINANCE_ARTIFACTS"] = os.path.join(work, "artifacts")
check("a session without an alert inbox gets no alert lines and no inbox created",
      hook._alert_lines(work) == [] and not os.path.isdir(os.path.join(work, "artifacts", "state", "alerts")))
stop = alerts.create(created_by="deep-analysis", subject={"type": "stock", "id": "KPITTECH"}, kind="price_cross",
                     trigger={"metric": "close", "op": "<", "level": 593},
                     action={"text": "entry review: below the DCF cheap level", "suggest": "/deep-analysis KPITTECH"},
                     severity="watch", dedup_key="valuation-KPITTECH")
_set_updated(stop["id"], "2026-08-13")
with mock.patch.object(alerts.prices, "history",
                       _history({"KPITTECH": [("2026-08-13", 620.5), ("2026-08-19", 589.1)]})), \
     mock.patch.object(alerts, "_india_today", return_value="2026-12-08"):
    lines = hook._alert_lines(work)
check("session start reports a fired alert with its crossing and command",
      any("KPITTECH close 589.1 on 2026-08-19" in l and "/deep-analysis KPITTECH" in l for l in lines), lines)
with mock.patch.object(alerts.prices, "history", _history({})), \
     mock.patch.object(alerts, "_india_today", return_value="2026-12-09"):
    lines = hook._alert_lines(work)
check("an already-triggered alert is listed as awaiting dismissal, not refired",
      any("await" in l and "KPITTECH" in l for l in lines) and not any("fired since" in l for l in lines), lines)
with mock.patch.object(alerts, "evaluate", side_effect=RuntimeError("boom")):
    check("a failing check is one line, never a broken session start",
          hook._alert_lines(work) == ["everything-finance alerts: check unavailable (RuntimeError)."])
summary()
