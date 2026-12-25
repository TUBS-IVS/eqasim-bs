"""The results page in a real browser: what its script does with clicks, keys and unusual data.

Not a test module (no ``test_`` prefix): it needs Chrome or Edge, which the test environment does not promise. Run it by
hand after a change to ``braunschweig/analysis/atlas/web/atlas.js`` or ``atlas.css``::

    python -m tests.atlas_browser_check [--browser <chrome or edge program>] [--keep <folder>]

It builds the page of the synthetic run of ``tests/atlas_fixture.py`` with a climate stage and an MiD rerun, opens a copy
per scenario from the folder (``file://``) without a window, lets the scenario act as a reader would and exits with 1
when a scenario does not hold. Each scenario names the defect it was written for.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from braunschweig.analysis.atlas import build as build_module
from tests import atlas_fixture as fx

BROWSER_VARIABLE = "ATLAS_BROWSER"
CANDIDATES = ("google-chrome", "chromium", "chromium-browser", "chrome", "msedge",
              r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
#: Time the page gets for timers and animations, in ms of the browser's virtual clock.
VIRTUAL_TIME_MS = 12000

#: Loaded before the page script: collects script errors.
BEFORE = "window.ERRORS = []; window.addEventListener('error', function (e) { window.ERRORS.push(e.message); });"
#: Helpers of the scenarios; ``check(name, holds, detail)`` records one result.
HELPERS = """
var RESULT = [];
function check(name, holds, detail) { RESULT.push({ name: name, ok: !!holds, detail: String(detail === undefined ? '' : detail) }); }
function all(sel) { return Array.prototype.slice.call(document.querySelectorAll(sel)); }
function tab(id) { all('#tabs button')[ATLAS.pages.map(function (p) { return p.id; }).indexOf(id)].click(); }
function press(key) { document.dispatchEvent(new KeyboardEvent('keydown', { key: key, bubbles: true })); }
function gem(id) { return document.querySelector('.gem[data-id="' + id + '"]'); }
function over(node) { node.dispatchEvent(new MouseEvent('mouseenter')); }
function click(node) { node.dispatchEvent(new MouseEvent('click', { bubbles: true })); }
function page(id) { return ATLAS.pages.filter(function (p) { return p.id === id; })[0]; }
function finish() {
  check('no script error', window.ERRORS.length === 0, window.ERRORS.join(' | '));
  var pre = document.createElement('pre'); pre.id = 'result'; pre.textContent = JSON.stringify(RESULT); document.body.appendChild(pre);
}
"""

#: name -> (address after index.html, change of the package before the page script, actions after it). The actions call
#: ``finish()`` when done.
SCENARIOS = {
    "every page in both languages": ("", "", """
      ATLAS.pages.forEach(function (p) {
        tab(p.id);
        var texts = [document.body.textContent];
        if (p.register !== 'pro') { all('.lang button')[1].click(); texts.push(document.body.textContent); all('.lang button')[0].click(); }
        check(p.id + ' has every text', texts.every(function (x) { return x.indexOf('\\u26a0') < 0; }));
        check(p.id + ' draws no NaN', document.getElementById('sheet').innerHTML.indexOf('NaN') < 0);
      });
      finish();"""),
    # state.travel.ind is a string: the handler wrote a property to it, threw in strict mode and never cleared anything
    "Escape clears the selection after Travel and Cars were opened": ("#travel", "", """
      click(all('.stack-row')[1]);
      check('a settlement type is selected', all('.stack-row.hot').length === 1);
      press('Escape');
      check('Escape clears it', all('.stack-row.hot').length === 0);
      tab('car'); click(all('.bar-row')[0]); press('Escape');
      check('Escape clears the car page', all('.bar-row.hot').length === 0);
      tab('form'); all('.seg')[0].querySelectorAll('button')[1].click(); click(all('.bar-row')[0]);
      check('a settlement type of the second view is selected', all('.bar-row.hot').length === 1);
      press('Escape');
      check('Escape clears the second view', all('.bar-row.hot').length === 0);
      finish();"""),
    # the rebuilt map never gets the mouseleave of the element that was under the pointer
    "a highlight ends with the element it was on": ("#region", "", """
      over(gem('%(A)s')); check('the pointer highlights', all('.gem.hot').length === 1);
      press('Escape'); check('Escape ends it', all('.gem.hot').length === 0);
      tab('form'); over(gem('%(A)s')); all('.seg')[1].querySelectorAll('button')[1].click();
      check('another relation ends it', all('.gem.hot').length === 0);
      over(gem('%(A)s')); tab('region'); tab('form'); check('coming back to the page shows none', all('.gem.hot').length === 0);
      finish();"""),
    "play, pause, play within one step runs one clock": ("#day", "", """
      var button = document.querySelector('.player button'), slider = document.querySelector('.player input');
      var start = +slider.value;
      var step = ATLAS.tokens.motion.playStepMs * (matchMedia('(prefers-reduced-motion: reduce)').matches ? 2 : 1);
      button.click(); button.click(); button.click();
      setTimeout(function () {
        check('two steps after two steps of time', +slider.value === start + 2, 'from ' + start + ' to ' + slider.value);
        button.click();
        setTimeout(function () { check('paused', +slider.value === start + 2, slider.value); finish(); }, step * 2);
      }, step * 2.5);"""),
    # B has a value of MB04 only: selected there, it stayed selected under MB03 and could not be cleared
    "a municipality without a value of the other indicator is unselected": ("#travel", """
      var t = ATLAS.pages[1]; t.shares.MB04.gemeinde['%(B)s'] = t.shares.MB04.gemeinde['%(A)s']; delete t.no_value.MB04['%(B)s'];
      delete t.stats.MB02.gemeinde['%(B)s'];""", """
      function views() { return all('.seg')[0].querySelectorAll('button'); }
      views()[1].click(); click(gem('%(B)s'));
      check('selected under person-km', gem('%(B)s').classList.contains('hot'));
      check('no value is a dash without a percent sign', all('.stat .v')[0].textContent === '\\u2013', all('.stat .v')[0].textContent);
      views()[0].click();
      check('the figures are not those of the municipality', document.getElementById('paper').textContent.indexOf('Bdorf') < 0);
      // its settlement type stays selected, as after a click that unselects a municipality; a click on the row clears it
      click(document.querySelector('.stack-row.hot'));
      check('nothing stays dimmed on the map', gem('%(A)s').getAttribute('fill') !== ATLAS.tokens.fieldRamp[0]);
      finish();"""),
    "an indicator without any reliable municipality keeps its page": ("#car", """
      var m = ATLAS.pages[3].maps['MB03:car']; m.values = {}; m.classes = {}; m.histogram = []; m.counts = [0, 0, 0, 0, 0];""", """
      check('classes are listed', all('.classes > div').length === 5);
      check('the map is drawn', all('.gem').length === 3);
      finish();"""),
    "a run of one iteration without a duration": ("#run", """
      var r = ATLAS.pages[9], c = r.convergence;
      c.iterations = [0]; c.score = [c.score[0]]; c.stuck = [c.stuck[0]]; c.trip_km = [c.trip_km[0]];
      Object.keys(c.modes).forEach(function (k) { c.modes[k] = [c.modes[k][0]]; });
      r.runtime = { iterations: [0], total_min: [null], mobsim_min: [null], missing: 1, median_min: null, sum_hours: null };""", """
      var sheet = document.getElementById('sheet').innerHTML;
      check('no NaN coordinate', sheet.indexOf('NaN') < 0);
      check('no infinite axis', sheet.indexOf('\\u221e') < 0 && sheet.indexOf('Infinity') < 0);
      finish();"""),
    "German chosen after a link with ?lang=en": ("?lang=en#network", "", """
      check('the link opens in English', document.documentElement.lang === 'en');
      all('.lang button')[0].click();
      check('German is in the address', location.hash === '#network?de', location.hash);
      finish();"""),
    "German stays on reload of that address": ("?lang=en#network?de", "", """
      check('German', document.documentElement.lang === 'de'); finish();"""),
    "a name every object has is no page": ("#constructor", "", """
      check('the region page opens', all('.gem').length === 3 && document.querySelector('#tabs [aria-current]').textContent === 'Region');
      finish();"""),
    "a share of 0 has no width, a known defect stands where the package names it": ("#travel", """
      ATLAS.pages[5].known_defects = [{ key: 'network.defect_a2' }];""", """
      setTimeout(function () {
        var other = all('.stack')[0].lastChild;
        check('no sliver', other.getBoundingClientRect().width === 0, other.getBoundingClientRect().width);
        tab('network');
        check('the defect is listed', all('.box li').length === 4, all('.box li').length);
        tab('counts');
        check('no defect on the count page', all('.box li').length === 3, all('.box li').length);
        check('no hollow or filled legend over the station table', document.querySelector('.pro-grid .legend-modes') === null);
        finish();
      }, 2000);"""),
}


def find_browser(given: str | None) -> str:
    for candidate in [given or os.environ.get(BROWSER_VARIABLE), *CANDIDATES]:
        found = candidate and (shutil.which(candidate) or (candidate if Path(candidate).is_file() else None))
        if found:
            return found
    raise SystemExit(f"no Chrome or Edge found: name the program with --browser or {BROWSER_VARIABLE}")


def run_scenario(browser: str, page: Path, profile: Path, index: int, name: str) -> list:
    address, change, actions = SCENARIOS[name]
    ids = {"A": fx.A, "B": fx.B}
    source = (page / "index.html").read_text(encoding="utf-8")
    scripts = f"<script>{BEFORE}</script>\n<script src=\"data/package.js\"></script>\n<script>{change % ids}</script>"
    source = source.replace('<script src="data/package.js"></script>', scripts)
    source = source.replace("</body>", f"<script>{HELPERS}\n{actions % ids}</script>\n</body>")
    file = page / f"scenario_{index}.html"
    file.write_text(source, encoding="utf-8")
    done = subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
                           "--window-size=1600,1000", f"--virtual-time-budget={VIRTUAL_TIME_MS}", "--dump-dom",
                           file.resolve().as_uri() + address], capture_output=True, encoding="utf-8", errors="replace", timeout=120)
    found = re.search(r'<pre id="result">(.*?)</pre>', done.stdout, re.DOTALL)
    if not found:
        return [{"name": "the scenario finished", "ok": False, "detail": done.stderr.strip()[-300:]}]
    return json.loads(html.unescape(found.group(1)))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Use the results page of the synthetic run in a browser.")
    parser.add_argument("--browser", default=None, help=f"the browser program (else {BROWSER_VARIABLE}, else a known place)")
    parser.add_argument("--keep", type=Path, default=None, help="build into this new folder and keep it")
    arguments = parser.parse_args(argv)
    browser = find_browser(arguments.browser)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        root = arguments.keep or Path(temporary) / "run"
        root.mkdir(parents=True)
        settings = fx.write_run(root)
        settings.update(fx.write_climate(root, settings["runs_dir"]))
        settings.update(fx.write_mid_rerun(root, settings["runs_dir"], settings["archive_dir"]))
        build_module.build(**settings)
        failed = 0
        for index, name in enumerate(SCENARIOS):
            results = run_scenario(browser, settings["out"], Path(temporary) / "profile", index, name)
            wrong = [r for r in results if not r["ok"]]
            failed += bool(wrong)
            print(f"{'FAIL' if wrong else 'ok  '} {name}")
            for r in wrong:
                print(f"       {r['name']}{': ' + r['detail'] if r['detail'] else ''}")
    print(f"{len(SCENARIOS) - failed} of {len(SCENARIOS)} scenarios hold")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
