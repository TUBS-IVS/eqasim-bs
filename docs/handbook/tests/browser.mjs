// Uses the pages of the built site like a reader, in a headless Chrome or Edge. Node only, no packages.
//
// `python -m braunschweig.documentation handbook check --browser` starts this file (browser_check.py) with one JSON
// object on stdin and reads the list of problems from stdout. The tests use `startBrowser`, `Reader` and `problems`.
// The browser is a process of its own with an empty profile in the folder for temporary files. It is controlled through a
// pipe (Chrome DevTools Protocol) and ends when this program ends.
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { availableParallelism, tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

/** The two windows of every check; the phone is used by touch. */
export const WIDTHS = [{ width: 1280, height: 900, touch: false }, { width: 375, height: 812, touch: true }];
/** The own steps of a page: `<name>.mjs` with `export default async function (reader, problem)`. */
const OWN_STEPS = fileURLToPath(new URL("./pages/", import.meta.url));
const LOAD_TIMEOUT = 30_000; // milliseconds

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** The program of the browser: HANDBOOK_BROWSER, otherwise Chrome or Edge in their usual places. */
export function browserPath() {
  const named = process.env.HANDBOOK_BROWSER;
  if (named) {
    if (existsSync(named)) return named;
    throw new Error(`HANDBOOK_BROWSER names "${named}", which does not exist: give the full path of the program of Chrome or Edge`);
  }
  const windows = [process.env.ProgramFiles, process.env["ProgramFiles(x86)"], process.env.LOCALAPPDATA].filter(Boolean);
  const usual = [...windows.map((folder) => join(folder, "Google/Chrome/Application/chrome.exe")),
    ...windows.map((folder) => join(folder, "Microsoft/Edge/Application/msedge.exe")),
    "/usr/bin/google-chrome", "/usr/bin/google-chrome-stable", "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/microsoft-edge",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"];
  const found = usual.find((path) => existsSync(path));
  if (!found) throw new Error("no Chrome or Edge in their usual places: install one of them or set HANDBOOK_BROWSER to the path of its program");
  return found;
}

/** Start a browser. `reader(size)` opens a page of its own without anything stored from other pages, `close()` ends the browser. */
export async function startBrowser() {
  const program = browserPath(), profile = mkdtempSync(join(tmpdir(), "handbook-browser-"));
  const child = spawn(program, ["--headless=new", "--remote-debugging-pipe", `--user-data-dir=${profile}`, "--no-first-run",
    "--no-default-browser-check", "--disable-extensions", "--disable-background-networking", "--disable-component-update", "--disable-sync",
    "--disable-background-timer-throttling", "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
    "--hide-scrollbars", "--mute-audio", "--ignore-gpu-blocklist", "--enable-unsafe-swiftshader", "about:blank"],
  { stdio: ["ignore", "ignore", "ignore", "pipe", "pipe"] });
  const waiting = new Map(), listeners = new Map();
  let last = 0, ended = null;
  const over = new Promise((resolve) => {
    const end = (why) => {
      ended = ended || new Error(why);
      waiting.forEach(([, reject]) => reject(ended));
      waiting.clear();
      resolve();
    };
    child.on("error", (error) => end(`the browser ${program} did not start: ${error.message}`));
    child.on("exit", (code) => end(`the browser ${program} ended with ${code}`));
  });
  const send = (method, params = {}, sessionId = undefined) => new Promise((resolve, reject) => {
    if (ended) { reject(ended); return; }
    waiting.set(++last, [resolve, reject]);
    child.stdio[3].write(JSON.stringify({ id: last, method, params, sessionId }) + "\0");
  });
  child.stdio[3].on("error", () => {}); // reported by "exit"
  child.stdio[4].on("error", () => {});
  let pieces = [];
  child.stdio[4].on("data", (chunk) => { // messages end with a zero byte
    for (let end = chunk.indexOf(0); end >= 0; end = chunk.indexOf(0)) {
      const message = JSON.parse(Buffer.concat([...pieces, chunk.subarray(0, end)]).toString("utf8"));
      pieces = []; chunk = chunk.subarray(end + 1);
      if (message.id) {
        const [resolve, reject] = waiting.get(message.id) || [() => {}, () => {}];
        waiting.delete(message.id);
        if (message.error) reject(new Error(message.error.message)); else resolve(message.result);
      } else listeners.get(message.sessionId)?.(message.method, message.params);
    }
    if (chunk.length) pieces.push(chunk);
  });
  await send("Browser.getVersion");
  return {
    async reader(size = WIDTHS[0]) {
      const { browserContextId } = await send("Target.createBrowserContext");
      const { targetId } = await send("Target.createTarget", { url: "about:blank", browserContextId, width: size.width, height: size.height });
      const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
      const reader = new Reader((method, params) => send(method, params, sessionId), async () => {
        listeners.delete(sessionId);
        await send("Target.disposeBrowserContext", { browserContextId });
      });
      listeners.set(sessionId, (method, params) => reader.hear(method, params));
      await reader.begin(size);
      return reader;
    },
    async close() {
      send("Browser.close").catch(() => {});
      await Promise.race([over, sleep(5000)]);
      if (!ended) { child.kill(); await over; }
      // On Windows the files of the profile stay locked for a moment after the browser has ended.
      try { rmSync(profile, { recursive: true, force: true, maxRetries: 20, retryDelay: 100 }); } catch (error) { console.error(`the folder ${profile} stays: ${error.message}`); }
    },
  };
}

const KEYS = { Enter: ["Enter", 13, "\r"], Escape: ["Escape", 27], Tab: ["Tab", 9], " ": ["Space", 32, " "], Backspace: ["Backspace", 8],
  ArrowLeft: ["ArrowLeft", 37], ArrowUp: ["ArrowUp", 38], ArrowRight: ["ArrowRight", 39], ArrowDown: ["ArrowDown", 40], Home: ["Home", 36], End: ["End", 35] };
const MODIFIERS = { Alt: 1, Control: 2, Meta: 4, Shift: 8 };

/** One page in the browser, used like a person does. A place is a selector (its middle, scrolled into view) or [x, y].
 *
 *  open, click, hover, drag, swipe, tap, key, type: what a reader does.     text, js: read something from the page.
 *  size, motion, theme, graphics, block: the window, reduced motion, light or dark, 3D graphics, files that do not arrive.
 *  `messages` collects exceptions, errors in the console and requests that failed since the page was opened. */
export class Reader {
  constructor(send, close) { this.send = send; this.close = close; this.messages = []; this.requests = new Map(); this.media = {}; this.width = 0; this.loaded = () => {}; }

  async begin(size) {
    for (const domain of ["Page", "Runtime", "Log", "Network"]) await this.send(domain + ".enable");
    await this.send("Emulation.setFocusEmulationEnabled", { enabled: true }); // several pages are open, each believes to be in front
    await this.size(size.width, size.height, size.touch);
  }

  hear(method, params) {
    if (method === "Page.loadEventFired") this.loaded();
    else if (method === "Runtime.exceptionThrown") this.messages.push("exception: " + (params.exceptionDetails.exception?.description || params.exceptionDetails.text));
    else if (method === "Runtime.consoleAPICalled" && ["error", "assert"].includes(params.type)) this.messages.push("error in the console: " + params.args.map((a) => a.value ?? a.description ?? a.type).join(" "));
    else if (method === "Log.entryAdded" && params.entry.level === "error" && params.entry.source !== "network") this.messages.push(`error in the console: ${params.entry.text} ${params.entry.url || ""}`.trim());
    else if (method === "Network.requestWillBeSent") this.requests.set(params.requestId, params.request.url);
    else if (method === "Network.responseReceived" && params.response.status >= 400) this.failed(params.requestId, `status ${params.response.status}`);
    // A request is canceled when the page is left, and blocked when a test asked for it.
    else if (method === "Network.loadingFailed" && !params.canceled && params.blockedReason !== "inspector") this.failed(params.requestId, params.errorText);
  }
  failed(id, why) {
    const url = this.requests.get(id) || "unknown address";
    if (!url.endsWith("/favicon.ico")) this.messages.push(`request failed: ${url} (${why})`); // asked for by the browser, not by the page
  }

  async open(url) {
    this.messages = [];
    let timer;
    const loaded = new Promise((resolve, reject) => { this.loaded = resolve; timer = setTimeout(() => reject(new Error(`${url} did not finish loading`)), LOAD_TIMEOUT); });
    loaded.catch(() => {});
    try {
      const { errorText } = await this.send("Page.navigate", { url });
      if (errorText) throw new Error(`${url} cannot be opened: ${errorText}`);
      await loaded;
    } finally { clearTimeout(timer); }
    await this.js("document.fonts.ready.then(() => 0)");
    await this.frames();
  }

  /** The value of an expression or of a function with arguments, run in the page. */
  async js(code, ...values) {
    const expression = typeof code === "function" ? `(${code})(${values.map((value) => JSON.stringify(value)).join(",")})` : code;
    const { result, exceptionDetails } = await this.send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (exceptionDetails) throw new Error(exceptionDetails.exception?.description || exceptionDetails.text);
    return result.value;
  }
  text(selector) { return this.js((s) => document.querySelector(s)?.innerText ?? null, selector); }
  /** Wait until the browser has drawn what the last action changed. */
  frames(count = 2) { return this.js((n) => new Promise((done) => { const next = () => (n-- ? requestAnimationFrame(next) : done(0)); next(); }), count); }
  /** Wait until an expression is true; false after the given time in milliseconds. */
  async until(expression, time = 3000) {
    for (const end = Date.now() + time; Date.now() < end; await sleep(25)) if (await this.js(expression)) return true;
    return false;
  }

  async at(place) {
    if (Array.isArray(place)) return place;
    const found = await this.js((s) => {
      const e = document.querySelector(s);
      if (!e) return null;
      e.scrollIntoView({ block: "center", behavior: "instant" });
      const box = e.getClientRects()[0] || e.getBoundingClientRect();
      return [box.x + box.width / 2, box.y + box.height / 2];
    }, place);
    if (!found) throw new Error(`there is no ${place} on the page`);
    await this.frames(1);
    return found;
  }
  mouse(type, [x, y], more = {}) { return this.send("Input.dispatchMouseEvent", { type, x, y, ...more }); }
  touch(type, points) { return this.send("Input.dispatchTouchEvent", { type, touchPoints: points.map(([x, y]) => ({ x, y })) }); }

  async hover(place) { await this.mouse("mouseMoved", await this.at(place)); await this.frames(); }
  async click(place) {
    const point = await this.at(place);
    await this.mouse("mouseMoved", point);
    await this.mouse("mousePressed", point, { button: "left", clickCount: 1 });
    await this.mouse("mouseReleased", point, { button: "left", clickCount: 1 });
    await this.frames();
  }
  async drag(from, to, steps = 15) {
    const [x, y] = await this.at(from), [u, v] = to; // `to` is a point
    await this.mouse("mouseMoved", [x, y]);
    await this.mouse("mousePressed", [x, y], { button: "left", clickCount: 1 });
    for (let i = 1; i <= steps; i++) await this.mouse("mouseMoved", [x + (u - x) * i / steps, y + (v - y) * i / steps], { button: "left", buttons: 1 });
    await this.mouse("mouseReleased", [u, v], { button: "left", clickCount: 1 });
    await this.frames();
  }
  async tap(place) {
    const point = await this.at(place);
    await this.touch("touchStart", [point]);
    await this.touch("touchEnd", []);
    await this.frames();
  }
  /** Move a finger by (dx, dy) pixels; returns by how many pixels the page has scrolled down. */
  async swipe(place, dx, dy, steps = 8) {
    const [x, y] = await this.at(place), before = await this.js("scrollY");
    await this.touch("touchStart", [[x, y]]);
    for (let i = 1; i <= steps; i++) { await this.touch("touchMove", [[x + dx * i / steps, y + dy * i / steps]]); await this.frames(1); }
    await this.touch("touchEnd", []);
    await this.frames(3);
    return await this.js("scrollY") - before;
  }
  /** Press a key such as "Enter", " ", "a" or "Control+k". */
  async key(name) {
    const parts = name === "+" ? [name] : name.split("+"), sign = parts.pop();
    const modifiers = parts.reduce((sum, part) => sum + MODIFIERS[part], 0);
    const [code, number, text] = KEYS[sign] || [/^[a-z]$/i.test(sign) ? "Key" + sign.toUpperCase() : "", sign.toUpperCase().charCodeAt(0), sign];
    const event = { key: sign, code, windowsVirtualKeyCode: number, modifiers };
    await this.send("Input.dispatchKeyEvent", { type: text && !(modifiers & 6) ? "keyDown" : "rawKeyDown", ...(text && !(modifiers & 6) ? { text } : {}), ...event });
    await this.send("Input.dispatchKeyEvent", { type: "keyUp", ...event });
    await this.frames();
  }
  async type(words) { for (const sign of words) await this.key(sign); }

  async size(width, height, touch = false) {
    this.width = width; this.touches = touch;
    await this.send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: touch });
    await this.send("Emulation.setTouchEmulationEnabled", { enabled: touch, maxTouchPoints: touch ? 5 : 1 });
  }
  async features(change) {
    Object.assign(this.media, change);
    await this.send("Emulation.setEmulatedMedia", { features: Object.entries(this.media).map(([name, value]) => ({ name, value })) });
  }
  /** `motion(false)`: the reader asks for reduced motion. */
  motion(on) { return this.features({ "prefers-reduced-motion": on ? "no-preference" : "reduce" }); }
  theme(name) { return this.features({ "prefers-color-scheme": name }); }
  /** `graphics(false)`: a browser without 3D graphics, from the next `open` on. */
  async graphics(on) {
    if (this.noGraphics) await this.send("Page.removeScriptToEvaluateOnNewDocument", { identifier: this.noGraphics });
    this.noGraphics = on ? null : (await this.send("Page.addScriptToEvaluateOnNewDocument", { source:
      "for (const c of [HTMLCanvasElement, self.OffscreenCanvas].filter(Boolean)) { const get = c.prototype.getContext; c.prototype.getContext = function (kind, ...more) { return /webgl|webgpu/.test(kind) ? null : get.call(this, kind, ...more); }; }" })).identifier;
  }
  /** Addresses that do not arrive, such as "*\/data/*"; without an argument everything arrives again. */
  block(...addresses) { return this.send("Network.setBlockedURLs", { urls: addresses }); }

  /** A picture of the window, or of the whole page up to 8000 pixels. */
  async shot(file, whole = false) {
    const clip = whole ? { captureBeyondViewport: true, clip: { x: 0, y: 0, width: this.width, height: await this.js("Math.min(8000, document.documentElement.scrollHeight)"), scale: 1 } } : {};
    writeFileSync(file, Buffer.from((await this.send("Page.captureScreenshot", { format: "png", ...clip })).data, "base64"));
  }
}

// -- what is checked on every page -------------------------------------------------------------------------------------

/** Runs in the page: the next visible control that was not pressed yet, scrolled into view, with its name; null at the end. */
function nextControl() {
  const CONTROLS = 'button, input:not([type="hidden"]), select, textarea, summary, label[for], [role="button"], [role="tab"], [role="switch"], [role="slider"], [tabindex]:not([tabindex="-1"])';
  const seen = (window.hbSeen = window.hbSeen || new WeakSet());
  for (const e of document.querySelectorAll(CONTROLS)) {
    if (seen.has(e) || e.disabled || !e.checkVisibility({ visibilityProperty: true })) continue;
    const label = e.matches("label"), control = label ? e.control : e;
    if (label && (!control || control.type !== "checkbox" || control.checkVisibility({ visibilityProperty: true }))) continue; // only a label that stands for a hidden box
    e.scrollIntoView({ block: "center", behavior: "instant" });
    const box = e.getBoundingClientRect(), x = box.x + box.width / 2, y = box.y + box.height / 2;
    if (box.width < 2 || box.height < 2 || x < 0 || y < 0 || x > innerWidth || y > innerHeight) continue; // in a menu that is closed
    seen.add(e);
    window.hbNow = e;
    const hit = document.elementFromPoint(x, y);
    const type = e.localName === "input" ? e.type : e.localName;
    return { x, y, type, shown: hbNames.show(e), covered: !(hit && (e.contains(hit) || hit.contains(e))), focus: !label };
  }
  return null;
}
/** Runs in the page: where the control is now, once it stands still, and what a pointer hits there; null if the keyboard made it disappear.
 *  The place of `nextControl` is not enough: the key pressed since then, or a file that arrived late, may have moved the page. */
async function placeNow() {
  const e = window.hbNow, frame = () => new Promise(requestAnimationFrame);
  let box = null;
  for (let still = 0, n = 0; still < 3 && n < 120; n++) {
    if (!e.isConnected || !e.checkVisibility({ visibilityProperty: true })) return null;
    e.scrollIntoView({ block: "center", behavior: "instant" });
    const now = e.getBoundingClientRect();
    still = box && now.x === box.x && now.y === box.y && now.width === box.width && now.height === box.height ? still + 1 : 0;
    box = now;
    await frame();
  }
  const x = box.x + box.width / 2, y = box.y + box.height / 2, hit = document.elementFromPoint(x, y);
  return { x, y, covered: !(hit && (e.contains(hit) || hit.contains(e))), hit: hit ? hbNames.show(hit) : "nothing" };
}
/** Runs in the page: the name of a control as a screen reader finds it, and how a problem calls it. */
function defineNames() {
  const words = (e) => {
    if (!e) return "";
    const inside = [...e.querySelectorAll("img[alt], [aria-label], svg title")].map((x) => x.getAttribute("alt") || x.getAttribute("aria-label") || x.textContent);
    return [e.textContent, ...inside].join(" ").trim();
  };
  const name = (e) => (e.getAttribute("aria-label") || (e.getAttribute("aria-labelledby") || "").split(/\s+/).filter(Boolean).map((id) => words(document.getElementById(id))).join(" ")
    || [...(e.labels || [])].map(words).join(" ") || (e.matches("input, select, textarea") ? (/^(submit|reset|button)$/.test(e.type) ? e.value : e.alt) : words(e)) || e.title || e.placeholder || "").trim();
  const show = (e) => (e.localName + (e.id ? "#" + e.id : "") + (typeof e.className === "string" && e.className ? "." + e.className.trim().split(/\s+/).join(".") : "")
    + (name(e) ? ` "${name(e).replace(/\s+/g, " ").slice(0, 40)}"` : ""));
  window.hbNames = { show, nameless: () => [...document.querySelectorAll('a[href], button, input:not([type="hidden"]), select, textarea, summary, [role="button"], [role="tab"], [role="switch"], [role="slider"]')]
    .filter((e) => !name(e)).map(show) };
}

const BY_KEY = { summary: ["Enter"], select: ["ArrowDown", "ArrowUp"], range: ["ArrowRight", "ArrowLeft"], checkbox: [" ", " "], radio: [" "], text: ["a", "Backspace"],
  search: ["a", "Backspace"], number: ["1", "Backspace"], textarea: ["a", "Backspace"], button: [" "] };

/** Press every visible control with the keyboard and with the pointer, also those that appear on the way. */
async function pressControls(reader, problem) {
  const address = await reader.js("location.pathname");
  for (;;) {
    const control = await reader.js(nextControl);
    if (!control) return;
    if (control.covered) { problem(`the control ${control.shown} is covered by something else, so a pointer does not reach it`); continue; }
    for (const way of ["keyboard", "pointer"]) {
      if (way === "pointer") {
        const now = await reader.js(placeNow);
        if (!now) continue;
        if (now.covered) { problem(`after the keyboard, the control ${control.shown} is covered by ${now.hit}, so a pointer does not reach it`); continue; }
        await (reader.touches ? reader.tap([now.x, now.y]) : reader.click([now.x, now.y]));
      }
      else if (control.focus) {
        if (!(await reader.js("window.hbNow.focus({ preventScroll: true }), document.activeElement === window.hbNow"))) { problem(`the control ${control.shown} cannot be reached with the keyboard`); continue; }
        for (const key of BY_KEY[control.type] || ["Enter"]) await reader.key(key);
      }
      if (control.type === "select") await reader.key("Escape"); // closes its list
      if (await reader.js("location.pathname") !== address) { problem(`the control ${control.shown} leads to another page by ${way}: make it a link`); return; }
      if (await reader.js("!!document.querySelector('dialog[open]')")) {
        await reader.key("Escape");
        if (await reader.js("!!document.querySelector('dialog[open]')")) { problem(`what the control ${control.shown} opens does not close with Escape`); return; }
      }
      // The menus of the theme cover the page until they are closed.
      await reader.js("document.querySelectorAll('.sidebar-toggle:checked').forEach((box) => { box.checked = false; })");
    }
    if (control.type === "summary") await reader.js("window.hbNow.parentElement.open = true"); // what is inside has controls as well
  }
}

/** Each figure, and each drawing surface in it, has to let a vertical swipe through to the page. */
async function swipeFigures(reader, problem) {
  const count = await reader.js(() => {
    const all = [...document.querySelectorAll("figure, .hb-fig, .hb-panel, canvas")].filter((e) => e.checkVisibility() && e.getBoundingClientRect().height > 0);
    window.hbFigures = all.filter((e) => e.localName === "canvas" || !all.some((other) => other !== e && other.contains(e)));
    return document.documentElement.scrollHeight > innerHeight + 100 ? window.hbFigures.length : 0; // a page that fits does not scroll
  });
  for (let i = 0; i < count; i++) {
    const { point, room, shown } = await reader.js((n) => {
      const e = window.hbFigures[n];
      e.scrollIntoView({ block: "center", behavior: "instant" });
      const box = e.getBoundingClientRect(), top = Math.max(box.top, 60), bottom = Math.min(box.bottom, innerHeight);
      return { point: [box.x + box.width / 2, (top + bottom) / 2], room: document.documentElement.scrollHeight - innerHeight - scrollY, shown: window.hbNames.show(e).slice(0, 80) };
    }, i);
    await reader.frames();
    const way = room > 60 ? -1 : 1; // a finger that moves up scrolls down
    if (Math.abs(await reader.swipe(point, 0, way * 120)) < 20) problem(`a vertical swipe on the figure ${shown} does not scroll the page`);
  }
}

async function checkPage(reader, url, own, problem) {
  await reader.open(url);
  await reader.js(defineNames);
  await reader.js(async () => { // to the end, one window after the other, so that everything comes into view once
    for (let y = 0; y < document.documentElement.scrollHeight; y += innerHeight) { scrollTo(0, y); await new Promise(requestAnimationFrame); }
  });
  for (const shown of await reader.js("window.hbNames.nameless()")) problem(`the control ${shown} has no name`);
  await pressControls(reader, problem);
  if (reader.touches) await swipeFigures(reader, problem);
  // Below 48em the theme lets its column scroll sideways, which hides content that is too wide from the page itself.
  const wide = await reader.js((width) => {
    const column = document.querySelector(".content"), more = column ? column.scrollWidth - column.clientWidth : 0;
    return Math.max(document.documentElement.scrollWidth - width, more);
  }, reader.width);
  if (wide > 1) problem(`the content is ${Math.round(wide)} px wider than the window`);
  if (own) {
    await reader.open(url);
    await (await import(pathToFileURL(own).href)).default(reader, problem);
  }
  await sleep(50); // messages that are still on their way
}

/** The file with the own steps of a page; records have none, because their names are not chosen for this. */
function ownSteps(page, folder) {
  const name = { chapter: page.path.split("/").pop(), index: "lists", page: page.path }[page.kind];
  const file = name && join(folder, `${name}.mjs`);
  return file && existsSync(file) ? file : null;
}

async function pictures(reader, url, folder, name) {
  mkdirSync(folder, { recursive: true });
  for (const theme of ["light", "dark"]) {
    await reader.theme(theme);
    await reader.open(url);
    await sleep(400); // the first figures are drawn
    await reader.shot(join(folder, `${name}-${theme}.png`));
  }
  await reader.features({ "prefers-color-scheme": "" });
}

/** What is wrong on the pages below `address` (http or file). A page is its address without ".html", or `{ path, kind }` as in
 *  pages.json. `shots` is a folder for a picture of each page in both themes, `steps` the folder of the own steps. */
export async function problems(address, pages, { widths = WIDTHS, shots = null, steps = OWN_STEPS } = {}) {
  const queue = pages.flatMap((page) => widths.map((size) => ({ page: typeof page === "string" ? { path: page, kind: "page" } : page, size })));
  const found = queue.map(() => new Set()), browser = await startBrowser();
  let next = 0;
  const work = async () => {
    while (next < queue.length) {
      const place = next++, { page, size } = queue[place], url = `${address.replace(/\/$/, "")}/${page.path}.html`;
      const problem = (what) => found[place].add(`${page.path} at ${size.width} px: ${what}`);
      const reader = await browser.reader(size);
      const report = () => reader.messages.splice(0).forEach(problem);
      try {
        if (shots) await pictures(reader, url, shots, `${page.path.replaceAll("/", "-")}-${size.width}`);
        const open = reader.open.bind(reader);
        reader.open = (...more) => { report(); return open(...more); }; // keep what was heard before the page is opened again
        await checkPage(reader, url, ownSteps(page, steps), problem);
      } catch (error) { problem(error.message); }
      report();
      await reader.close();
    }
  };
  try { await Promise.all(Array.from({ length: Math.min(queue.length, Math.max(2, Math.min(6, availableParallelism()))) }, work)); } finally { await browser.close(); }
  return found.flatMap((set) => [...set]);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    const chunks = [];
    for await (const chunk of process.stdin) chunks.push(chunk);
    const { checks, shots } = JSON.parse(Buffer.concat(chunks).toString("utf8")); // checks: [{ address, pages }]
    const all = [];
    for (const { address, pages, pictures: wanted } of checks) all.push(...await problems(address, pages, { shots: wanted ? shots : null }));
    process.stdout.write(JSON.stringify(all));
  } catch (error) { console.error(error.message); process.exitCode = 2; }
}
