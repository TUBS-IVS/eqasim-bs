// Quick search and previews (docs/handbook/static/quick.js): the order of the results, and both used in a browser.
// Run: node --test "docs/handbook/tests/*.test.mjs"
import assert from "node:assert/strict";
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import "../static/quick.js"; // without a page it only defines hbSearch
import { startBrowser } from "./browser.mjs";

const { hbSearch } = globalThis;
const entry = (kind, title, technical, text, ident, state, path, tone = "") => ({ kind, title, technical, text, ident, state, path, tone });
const ENTRIES = [
  entry("setting", "", "", "Method for the vehicle fleet of the households.", "vehicles_method", "in production: household", "reference/settings/index.html#setting-vehicles_method"),
  entry("feature", "Vehicle fleet of the households", "Household fleet", "The cars of each household are assigned together.", "household_fleet", "not validated", "reference/features/household_fleet.html", "warn"),
  entry("step", "", "Vehicle fleet <b>draw</b>", "Draws the cars from the household_fleet.", "synthesis.fleet", "in production", "reference/steps/synthesis-fleet.html"),
  entry("data", "Cars by fuel", "KBA FZ 27", "Registered cars per district.", "kba_kreis_fuel", "in the repository", "reference/data/kba_kreis_fuel.html"),
  entry("data", "Cars by brand", "KBA FZ 2", "Registered cars per brand.", "kba_brand", "kept locally", "reference/data/kba_brand.html"),
  entry("chapter", "Vehicle fleet", "", "Household cars with drive, age, engine and Euro class", "fleet", "", "model/fleet.html"),
];

test("an exact id comes first", () => assert.equal(hbSearch(ENTRIES, "household_fleet")[0].ident, "household_fleet"));
test("a chapter comes before a record with the same words", () => assert.equal(hbSearch(ENTRIES, "vehicle fleet")[0].kind, "chapter"));
test("every word has to occur, in any order", () => assert.deepEqual(hbSearch(ENTRIES, "kba fuel").map((e) => e.ident), ["kba_kreis_fuel"]));
test("signs of a pattern are read as typed", () => assert.deepEqual(hbSearch(ENTRIES, "(.*"), []));
test("nothing typed finds nothing, and the number of results is limited", () => {
  assert.deepEqual(hbSearch(ENTRIES, "  "), []);
  assert.equal(hbSearch(ENTRIES, "e", 2).length, 2);
});
test("a decision is found by its number alone", () => {
  const decisions = ["ADR-0029", "ADR-0294", "ADR-1294"].map((ident) => entry("decision", "", "Title 294", "", ident, "active", `reference/decisions/${ident}.html`));
  for (const query of ["294", "adr 294", "ADR-0294", "0294"]) assert.equal(hbSearch(decisions, query)[0].ident, "ADR-0294");
});

// -- in the browser: a small site that is opened from the disk ---------------------------------------------------------

let folder, browser, start;
before(async () => {
  folder = mkdtempSync(join(tmpdir(), "handbook-quick-"));
  start = pathToFileURL(join(folder, "model/start.html")).href;
  cpSync(fileURLToPath(new URL("../static", import.meta.url)), join(folder, "_static"), { recursive: true });
  mkdirSync(join(folder, "_static/data"));
  writeFileSync(join(folder, "_static/data/index.0.js"), `hbData("index",${JSON.stringify(ENTRIES)});`);
  const fade = readFileSync(join(folder, "_static/handbook.css"), "utf8").split("\n").find((line) => line.includes("@view-transition")); // as in sphinx_ext.py
  const page = (title, body) => `<!doctype html><html lang="en" data-content_root="../"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>${title}</title>
    <style>${fade}</style><meta name="hb-data" content="{&quot;index&quot;: &quot;_static/data/index.0.js&quot;}"><link rel="stylesheet" href="../_static/handbook.css"></head>
    <body><header class="mobile-header"><div class="header-right"></div></header><form class="sidebar-search-container"><input name="q" aria-label="Search"></form>
    <article><h1>${title}</h1>${body}</article><script defer src="../_static/handbook.js"></script><script defer src="../_static/quick.js"></script></body></html>`;
  for (const name of ["model", "reference/features", "reference/steps"]) mkdirSync(join(folder, name), { recursive: true });
  writeFileSync(join(folder, "model/start.html"), page("Start", `<p><a id="feature" href="../reference/features/household_fleet.html">The fleet</a></p><p id="below">Text</p>
    <p style="margin-top: 1500px"><a id="step" href="../reference/steps/synthesis-fleet.html">The draw</a></p><p style="margin-top: 900px"><a href="gone.html">Other</a></p>`));
  for (const [name, title] of [["model/fleet", "Vehicle fleet"], ["reference/features/household_fleet", "Household fleet"]]) writeFileSync(join(folder, `${name}.html`), page(title, ""));
  browser = await startBrowser();
});
after(async () => { await browser?.close(); rmSync(folder, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 }); });

const shown = "!document.querySelector('#hb-preview').hidden", hidden = "document.querySelector('#hb-preview').hidden";
const isOpen = "document.querySelector('.hb-quick').open", focused = "document.activeElement.id";
async function open(size) {
  const reader = await browser.reader(size);
  await reader.open(start);
  return reader;
}

test("Ctrl+K opens the search, Enter follows the first entry, Escape gives the focus back", async () => {
  const reader = await open();
  assert.equal(await reader.js("document.querySelectorAll('script[src*=\"data/\"]').length"), 0); // the index is not loaded with the page
  await reader.js("document.querySelector('#feature').focus()");
  await reader.key("Control+k");
  await reader.type("fleet");
  assert.ok(await reader.until("document.querySelectorAll('.hb-hit').length > 3"));
  await reader.key("Escape"); // although the field holds words
  assert.deepEqual([await reader.js(isOpen), await reader.js(focused)], [false, "feature"]);
  await reader.key("Control+k");
  await reader.type("vehicle fleet"); // replaces the old words
  assert.equal(await reader.js("document.querySelector('.hb-hit[aria-selected=true] b').textContent"), "Vehicle fleet");
  await reader.key("Enter");
  assert.ok(await reader.until("location.pathname.endsWith('/model/fleet.html') && document.readyState === 'complete'"));
  assert.deepEqual(reader.messages, []);
  await reader.close();
});

test("the arrow keys choose, and the last row searches all pages for the same words", async () => {
  const reader = await open();
  await reader.click(".hb-find");
  await reader.type("cars & fuel");
  assert.ok(await reader.until("document.querySelector('.hb-quick-note').textContent.startsWith('No title')"));
  await reader.js("document.querySelector('.hb-quick input').select()");
  await reader.type("cars");
  assert.ok(await reader.until("document.querySelectorAll('.hb-hit').length > 3"));
  const chosen = "document.querySelector('.hb-hit[aria-selected=true]')";
  const first = await reader.js(`${chosen}.id`);
  await reader.key("ArrowDown");
  assert.notEqual(await reader.js(`${chosen}.id`), first);
  assert.equal(await reader.js(`document.querySelector('.hb-quick input').getAttribute('aria-activedescendant') === ${chosen}.id`), true);
  await reader.key("ArrowUp");
  await reader.key("ArrowUp"); // from the first row to the last one
  assert.match(await reader.js(`${chosen}.href`), /\/search\.html\?q=cars$/);
  await reader.close();
});

test("a title with markup appears as typed", async () => {
  const reader = await open();
  await reader.key("Control+k");
  await reader.type("draw");
  assert.ok(await reader.until("document.querySelectorAll('.hb-hit').length > 1"));
  assert.equal(await reader.js("document.querySelector('.hb-hit b').textContent"), "Vehicle fleet <b>draw</b>");
  await reader.close();
});

test("without the index the search in all pages is left and nothing breaks", async () => {
  const reader = await open();
  await reader.block("*/data/*");
  await reader.key("Control+k");
  await reader.type("fleet");
  await reader.frames(5);
  assert.deepEqual(await reader.js("[...document.querySelectorAll('.hb-hit')].map((row) => row.textContent)"), ['Search all pages for "fleet"']);
  assert.deepEqual(reader.messages, []);
  await reader.close();
});

test("a preview appears by mouse and by keyboard, closes with Escape, and a tap follows the link", async () => {
  const reader = await open();
  const top = await reader.js("document.querySelector('#below').getBoundingClientRect().top + scrollY");
  await reader.hover("#feature");
  assert.equal(await reader.js(hidden), true); // not before 300 ms
  assert.ok(await reader.until(shown));
  const text = await reader.text("#hb-preview");
  assert.ok(await reader.js("!!document.querySelector('#hb-preview .hb-badge.warn')"), "the state has the color of the tables");
  for (const words of ["Feature", "Vehicle fleet of the households", "The cars of each household are assigned together.", "not validated"]) assert.ok(text.includes(words), words);
  assert.equal(await reader.js("document.querySelector('#below').getBoundingClientRect().top + scrollY"), top); // nothing moves
  await reader.hover("#hb-preview"); // the pointer can move onto it
  await new Promise((resolve) => setTimeout(resolve, 400));
  assert.equal(await reader.js(shown), true);
  await reader.key("Escape");
  assert.equal(await reader.js(hidden), true);
  await reader.mouse("mouseMoved", [5, 700]);
  await reader.js("document.querySelector('.hb-find').focus()");
  await reader.key("Tab");
  assert.deepEqual([await reader.js(focused), await reader.until(shown)], ["feature", true]);
  await reader.key("Tab"); // the next link is far below: the browser scrolls to it and its preview stays with it
  assert.ok(await reader.until(`${shown} && document.querySelector('#hb-preview strong').textContent.startsWith('Vehicle fleet <b>')`));
  await reader.frames(5);
  assert.equal(await reader.js(shown), true);
  await reader.close();
  const phone = await open({ width: 375, height: 812, touch: true });
  await phone.tap("#feature");
  assert.ok(await phone.until("location.pathname.endsWith('/household_fleet.html')"));
  await phone.close();
});

test("a record without a plain title is previewed with its technical one", async () => {
  const reader = await open();
  await reader.hover("#step");
  assert.ok(await reader.until(shown));
  assert.equal(await reader.js("document.querySelector('#hb-preview strong').textContent"), "Vehicle fleet <b>draw</b>");
  await reader.close();
});
