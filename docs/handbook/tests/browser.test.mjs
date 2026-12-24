// The check in the browser finds what it promises to find, on small pages that this file writes itself.
// Run: node --test "docs/handbook/tests/*.test.mjs"
import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, test } from "node:test";
import { pathToFileURL } from "node:url";
import { problems } from "./browser.mjs";

const TALL = '<div style="height: 1500px">Text</div>';
const PAGES = {
  "throws-on-click": '<button onclick="throw new Error(\'boom\')">Go</button>',
  "wider-than-the-window": '<div style="width: 2000px">Wide</div>',
  "missing-script": '<script src="gone.js"></script>',
  "nameless-button": "<button><svg width='20' height='20'></svg></button>",
  "error-in-the-console": '<script>console.error("it went wrong")</script>',
  "figure-that-holds-the-swipe": `${TALL}<figure style="touch-action: none; height: 200px; background: silver">Figure</figure>${TALL}`,
  "wide-inside-its-column": '<div class="content" style="overflow-x: auto"><p style="width: 1500px">Wide</p></div>',
  "error-only-by-keyboard": '<button onkeydown="throw new Error(\'by key\')">Go</button>',
  "error-behind-a-summary": '<details><summary>More</summary><button onclick="throw new Error(\'inside\')">Go</button></details>',
  "button-that-leaves": '<button onclick="location.href=\'correct.html\'">Go</button>',
  // The key moves the button away and leaves a link in its old place.
  "button-that-moves": '<div id="top"></div><button onkeydown="document.querySelector(\'#top\').innerHTML = \'<a href=correct.html style=display:block;height:100px>Next</a>\'">Go</button>',
  correct: `<h1>Page</h1><label>Filter <input type="search"></label><select aria-label="District"><option>One<option>Two</select>
    <button onclick="document.querySelector('dialog').showModal()" aria-label="Open"></button><dialog><button>Inside</button></dialog>
    <button onclick="console.log('fine')"><svg width="20" height="20"><title>Play</title></svg></button>
    ${TALL}<figure style="height: 200px"><button>Hour</button></figure>${TALL}<p style="overflow-x: auto"><span style="display: block; width: 3000px">Table</span></p>
    <a href="other.html">Next</a>`,
};
let folder, server, address;

before(async () => {
  folder = mkdtempSync(join(tmpdir(), "handbook-pages-"));
  for (const [name, body] of Object.entries(PAGES)) {
    writeFileSync(join(folder, `${name}.html`), `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>${name}</title></head><body>${body}</body></html>`);
  }
  server = createServer((request, response) => {
    const file = join(folder, request.url);
    if (!existsSync(file)) { response.writeHead(404).end(); return; }
    response.writeHead(200, { "content-type": "text/html" }).end(readFileSync(file));
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  address = `http://127.0.0.1:${server.address().port}`;
});
after(() => { server.closeAllConnections(); server.close(); rmSync(folder, { recursive: true, force: true }); });

for (const [page, words] of [["throws-on-click", "boom"], ["wider-than-the-window", "wider than the window"], ["missing-script", "gone.js"],
  ["nameless-button", "no name"], ["error-in-the-console", "went wrong"], ["figure-that-holds-the-swipe", "does not scroll"],
  ["wide-inside-its-column", "wider than the window"], ["error-only-by-keyboard", "by key"], ["error-behind-a-summary", "inside"],
  ["button-that-leaves", "leads to another page"], ["not-there", "status 404"]])
  test(`the check finds ${page}`, async () => assert.match((await problems(address, [page], {})).join(), new RegExp(words)));

test("a correct page has no problem", async () => assert.deepEqual(await problems(address, ["correct"], {}), []));

test("a control that its key moved is pressed in its new place", async () => assert.deepEqual(await problems(address, ["button-that-moves"], {}), []));

test("a page opened from the disk is checked in the same way", async () => {
  const disk = pathToFileURL(folder).href;
  assert.deepEqual(await problems(disk, ["correct"], {}), []);
  assert.match((await problems(disk, ["missing-script"], {})).join(), /gone\.js/);
});

test("the own steps of a page run and report", async () => {
  const steps = join(folder, "steps");
  mkdirSync(steps);
  writeFileSync(join(steps, "correct.mjs"), 'export default async (reader, problem) => { if (await reader.text("h1") === "Page") problem("own step"); };');
  const found = await problems(address, ["correct", { path: "correct", kind: "features" }], { steps, widths: [{ width: 800, height: 600, touch: false }] });
  assert.deepEqual(found, ["correct at 800 px: own step"]); // once: a record has no own steps, whatever its name is
});

test("a browser that is not there is named with the variable to set", async () => {
  const old = process.env.HANDBOOK_BROWSER;
  process.env.HANDBOOK_BROWSER = "no-such-browser";
  try { await assert.rejects(problems(address, ["correct"], {}), /HANDBOOK_BROWSER.*no-such-browser/); }
  finally { if (old === undefined) delete process.env.HANDBOOK_BROWSER; else process.env.HANDBOOK_BROWSER = old; }
});
