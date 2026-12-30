/* Offline browser integration for the actual report runtime. Called by
 * test_render.py when EF_REPORT_BROWSER_CHECK=1; requires Playwright. */
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const {pathToFileURL} = require('node:url');

(async () => {
  const browser = await chromium.launch({executablePath: process.argv[3], headless: true});
  try {
    for (const name of ['deep-analysis', 'wealth-report', 'mf-analysis', 'sector-analysis', 'daily-brief']) {
      const page = await browser.newPage({viewport: {width: 1440, height: 1000}});
      const errors = [];
      page.on('pageerror', error => errors.push(String(error)));
      await page.route(/^https?:/, route => route.abort());
      await page.goto(pathToFileURL(path.join(process.argv[2], name + '.html')).href);
      await page.evaluate(() => document.fonts.ready);
      if (name !== 'daily-brief') {
        await page.evaluate(() => customElements.whenDefined('deck-stage'));
        // Every request is aborted above, so a loaded face can only be a bundled one.
        const faces = await page.evaluate(() => [...document.fonts]
          .filter(f => f.status === 'loaded').map(f => f.family.replace(/['"]/g, '')));
        assert.ok(['IBM Plex Mono', 'Newsreader'].every(family => faces.includes(family)),
          JSON.stringify({name, faces}));
        // A label never runs into the column beside it: one 24px mono character (14.4px at the
        // deck's design size) is the least space that still reads as two words.
        const labelled = await page.evaluate(() => [...document.querySelectorAll('[data-label-column] > div')].map(row => {
          const ink = el => { const r = document.createRange(); r.selectNodeContents(el); return r.getBoundingClientRect(); };
          const [label, next] = row.children;
          const scale = row.getBoundingClientRect().width / row.offsetWidth;
          return {label: label.textContent, space: (ink(next).left - ink(label).right) / scale};
        }));
        const longest = {'deep-analysis': 'MONITOR', 'sector-analysis': 'get_company_fundamentals'}[name];
        assert.ok(labelled.length && (!longest || labelled.some(r => r.label === longest)) && labelled.every(r => r.space >= 14.4),
          JSON.stringify({name, labelled}));
        // Intent: no percentage reads cut short, so a bar label shows whole or is left to the legend.
        // The label named per sample has room in any font, so hiding every label fails too.
        const roomy = {'wealth-report': 'INDIAN EQUITY 40.0%', 'mf-analysis': 'SMALL-CAP 84.8%'}[name];
        const checkBar = async media => {
          const labels = await page.evaluate(() => [...document.querySelectorAll('[data-stacked-bar] span')].map(label => {
            const segment = label.parentElement.getBoundingClientRect();
            const range = document.createRange();
            range.selectNodeContents(label);
            const ink = range.getBoundingClientRect();
            const whole = ink.left >= segment.left && ink.right <= segment.right && ink.top >= segment.top && ink.bottom <= segment.bottom;
            return {label: label.textContent, whole, hidden: ink.top >= segment.bottom};
          }));
          assert.ok(labels.every(l => l.whole || l.hidden) && (!roomy || labels.some(l => l.label === roomy && l.whole)),
            JSON.stringify({name, media, labels}));
        };
        await checkBar('screen');
        // On every slide: small text that wraps keeps its lines apart, an opened swap panel
        // overlays its block, stays on the slide, insets its text and covers none, and the slide
        // carrying the Telegram brief holds all of it.
        const faults = await page.evaluate(() => {
          const stage = document.querySelector('deck-stage');
          const found = [];
          const rectsOf = node => {
            const range = document.createRange();
            range.selectNodeContents(node);
            return [...range.getClientRects()].filter(r => r.width > 0.5);
          };
          const textsOf = root => {
            const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
            const texts = [];
            for (let n = walk.nextNode(); n; n = walk.nextNode()) {
              if (n.textContent.trim() && n.parentElement.checkVisibility({visibilityProperty: true})) texts.push(n);
            }
            return texts;
          };
          const meets = (a, b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 &&
            Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1;
          [...stage.children].forEach((slide, i) => {
            stage.goTo(i);
            const box = slide.getBoundingClientRect();
            const scale = box.width / slide.offsetWidth;
            const fault = (kind, text) => found.push({slide: i + 1, kind, text: text.trim().slice(0, 40)});
            for (const node of textsOf(slide)) {
              const size = parseFloat(getComputedStyle(node.parentElement).fontSize);
              const tops = rectsOf(node).map(r => r.top).sort((a, b) => a - b);
              const second = tops.find(t => t - tops[0] > 2);
              if (size <= 30 && second && (second - tops[0]) / scale < 1.15 * size) fault('lines touch', node.textContent);
            }
            if (slide.dataset.label === 'How to read' && slide.scrollHeight > slide.clientHeight + 1) {
              fault('brief does not fit', slide.dataset.label);
            }
            for (const details of slide.querySelectorAll('details')) {
              details.open = true;
              const panel = details.querySelector('summary + div');
              // Picked by markup, so a swap rule that stops applying fails instead of skipping.
              if (details.matches('[data-swap] > details')) {
                if (getComputedStyle(panel).position !== 'absolute') fault('panel does not overlay', panel.textContent);
                const p = panel.getBoundingClientRect();
                if (p.top < box.top) fault('panel leaves its slide', panel.textContent);
                // 14px is about one mono character at the deck's design size.
                if (textsOf(panel).flatMap(rectsOf).some(r => (r.left - p.left) / scale < 14)) {
                  fault('panel text touches its border', panel.textContent);
                }
                for (const node of textsOf(slide)) {
                  if (!panel.contains(node) && rectsOf(node).some(r => meets(r, p))) fault('panel covers text', node.textContent);
                }
              }
              details.open = false;
            }
          });
          if (!stage.querySelector(':scope > [data-label="How to read"]')) found.push({kind: 'no brief slide'});
          stage.goTo(0);
          return found;
        });
        assert.deepEqual(faults, [], name);
        // Force a long section so this remains a regression even when samples shorten.
        await page.evaluate(() => {
          const stage = document.querySelector('deck-stage');
          stage.goTo(0);
          const block = document.createElement('p');
          block.style.cssText = 'flex:none;height:2000px';
          block.textContent = 'Long report evidence';
          stage.children[0].appendChild(block);
        });
        assert.equal(await page.evaluate(() => getComputedStyle(document.querySelector('[data-deck-active]')).overflowY), 'auto');
        await page.keyboard.press('End');
        assert.ok(await page.evaluate(() => document.querySelector('[data-deck-active]').scrollTop > 0));
        assert.equal(await page.evaluate(() => document.querySelector('deck-stage').index), 0);
        await page.keyboard.press('ArrowRight');
        assert.equal(await page.evaluate(() => document.querySelector('deck-stage').index), 1);
        const disclosure = await page.evaluate(() => {
          const stage = document.querySelector('deck-stage');
          const index = [...stage.children].findIndex(s => s.querySelector('summary'));
          if (index < 0) return null;
          stage.goTo(index);
          const summary = stage.children[index].querySelector('summary');
          summary.parentElement.open = false;
          summary.focus();
          return index;
        });
        if (disclosure !== null) {
          await page.keyboard.press('Space');
          assert.equal(await page.evaluate(() => document.querySelector('deck-stage').index), disclosure);
          assert.ok(await page.evaluate(() => document.activeElement.parentElement.open), 'Space opens disclosure');
          await page.evaluate(() => { document.activeElement.parentElement.open = false; });
        }
        await page.emulateMedia({media: 'print'});
        await checkBar('print');
        const sizes = await page.evaluate(() => [...document.querySelectorAll('deck-stage > section')].map(s => ({
          height: s.clientHeight, scroll: s.scrollHeight, overflow: getComputedStyle(s).overflowY,
        })));
        assert.ok(sizes.every(s => s.scroll <= s.height + 1 && s.overflow === 'visible'), JSON.stringify({name, sizes}));
      } else {
        await page.setViewportSize({width: 390, height: 844});
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), 'brief overflows phone viewport');
      }
      assert.deepEqual(errors, [], name);
      await page.close();
    }
    console.log('Five report templates: browser checks passed');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
