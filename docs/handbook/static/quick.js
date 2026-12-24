/* Quick search (button, Ctrl+K, Cmd+K) and previews of links to records. No external code. Both read the data file "index"
   (search_index.py), which is loaded when the search is opened or the first link to a record is reached. Without this file
   the search field of Sphinx stays and links work as usual. Every text of an entry is written with textContent. */
(function () {
  "use strict";

  /* ------------------------------------------------------------ what a search finds; pure, also used by quick.test.mjs */
  const ORDER = ["chapter", "part", "page", "feature", "step", "data", "setting", "decision", "run"];
  const fold = (text) => String(text || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  const nameOf = (entry) => entry.title || entry.technical || entry.ident;

  /** How well one word fits: 4 at the start of a word of the name, 3 inside it, 2 in the id or the technical title, 1 in the sentence. */
  function fit(word, [name, other, text]) {
    const at = name.indexOf(word);
    if (at >= 0) return at === 0 || ` ${name}`.includes(` ${word}`) ? 4 : 3;
    return other.includes(word) ? 2 : text.includes(word) ? 1 : 0;
  }

  /** The entries that hold every word of the query, the best first: an exact id, an exact name, then the place of the words.
      A chapter goes before a record that fits as well. "294" and "adr 294" also mean the decision ADR-0294. */
  globalThis.hbSearch = function (entries, query, limit = 12) {
    const whole = fold(query).trim(), words = whole.split(/\s+/).filter(Boolean);
    if (!words.length) return [];
    const number = /^(?:adr[\s-]*)?(\d{1,4})$/.exec(whole), decision = number && `adr-${number[1].padStart(4, "0")}`;
    const found = [];
    entries.forEach((entry, place) => {
      const name = fold(nameOf(entry)), ident = fold(entry.ident);
      const fields = [name, `${ident} ${fold(entry.technical)}`, fold(entry.text)];
      const fits = words.map((word) => fit(word, fields)), order = ORDER.indexOf(entry.kind);
      let score = fits.includes(0) ? 0 : fits.reduce((sum, value) => sum + value, 0) / words.length;
      if (score && entry.kind === "chapter") score += 1;
      if (name === whole) score += 10;
      if (ident === whole || ident === decision) score += 20;
      if (score) found.push({ entry, score, order, length: name.length, place });
    });
    return found.sort((a, b) => b.score - a.score || a.order - b.order || a.length - b.length || a.place - b.place)
      .slice(0, limit).map((hit) => hit.entry);
  };
  if (typeof document === "undefined") return;

  const $ = (selector, root) => (root || document).querySelector(selector);
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text) e.textContent = text; return e; };
  const LABEL = { chapter: "Chapter", part: "Part of a chapter", page: "Page", feature: "Feature", step: "Calculation step", data: "Data set",
    setting: "Setting", decision: "Decision", run: "Run" };
  const badge = (text, more) => el("span", "hb-badge" + (more || ""), text);

  /* ------------------------------------------------------------ quick search */
  const field = $(".sidebar-search-container"), header = $(".mobile-header .header-right");
  const dialog = el("dialog", "hb-quick"), input = el("input"), list = el("div", "hb-hits"), note = el("p", "hb-quick-note");
  let index = null, rows = [], active = 0;
  dialog.setAttribute("aria-label", "Search the handbook");
  input.type = "search"; input.placeholder = "Search the handbook"; input.autocomplete = "off"; input.spellcheck = false;
  for (const [name, value] of Object.entries({ role: "combobox", "aria-label": "Search the handbook", "aria-controls": "hb-hits",
    "aria-expanded": "false", "aria-autocomplete": "list" })) input.setAttribute(name, value);
  list.id = "hb-hits"; list.setAttribute("role", "listbox"); list.setAttribute("aria-label", "Results");
  note.setAttribute("role", "status");
  dialog.append(input, list, note);
  document.body.append(dialog);

  function choose(place) {
    active = Math.max(0, Math.min(place, rows.length - 1));
    rows.forEach((row, i) => row.setAttribute("aria-selected", String(i === active)));
    if (rows.length) { input.setAttribute("aria-activedescendant", rows[active].id); rows[active].scrollIntoView({ block: "nearest" }); }
    else input.removeAttribute("aria-activedescendant");
  }
  function row(address, ...parts) {
    const link = el("a", "hb-hit");
    link.href = window.hbRoot + address; link.tabIndex = -1; link.setAttribute("role", "option");
    link.append(...parts);
    return link;
  }
  function show() {
    const words = input.value.trim(), hits = index ? globalThis.hbSearch(index, words) : [];
    rows = hits.map((entry) => {
      const head = el("span", "hb-hit-head"), name = nameOf(entry);
      head.append(el("b", "", name), badge(LABEL[entry.kind] || entry.kind, " kind"));
      const more = [entry.ident !== name && !["chapter", "part", "page"].includes(entry.kind) && el("span", "hb-id", entry.ident),
        entry.text && el("span", "hb-hit-text", entry.text)].filter(Boolean);
      return row(entry.path, head, ...more);
    });
    if (words) rows.push(row("search.html?q=" + encodeURIComponent(words), el("span", "", `Search all pages for "${words}"`)));
    rows.forEach((link, i) => { link.id = "hb-hit-" + i; });
    list.replaceChildren(...rows);
    list.hidden = !rows.length;
    input.setAttribute("aria-expanded", String(rows.length > 0));
    note.textContent = !words ? "Chapters, records and settings by title, identifier or description"
      : index && !hits.length ? "No title or description contains all of these words." : "";
    choose(0);
  }
  /** The index, or null if it cannot be loaded; the search in all pages is then the only row. */
  const load = () => window.hbLoad("index").then((entries) => { index = entries; }, () => { index = null; });
  function open() {
    if (dialog.open) return;
    dialog.showModal();
    input.select();
    show();
    load().then(() => { if (dialog.open) show(); });
  }
  input.addEventListener("input", show);
  input.addEventListener("keydown", (e) => {
    if (e.isComposing) return;
    if (e.key === "Escape") { e.preventDefault(); dialog.close(); } // the browser would only empty the field
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (step) { e.preventDefault(); if (rows.length) choose((active + step + rows.length) % rows.length); }
    else if (e.key === "Enter") {
      e.preventDefault();
      if (index) { if (rows.length) rows[active].click(); }
      else load().then(() => { show(); if (dialog.open && rows.length) rows[active].click(); }); // typed faster than the index arrives
    }
  });
  list.addEventListener("pointermove", (e) => { const at = rows.indexOf(e.target.closest(".hb-hit")); if (at >= 0 && at !== active) choose(at); });
  list.addEventListener("click", (e) => { if (e.target.closest(".hb-hit")) dialog.close(); }); // a hit on the same page only scrolls
  dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); }); // beside the search
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "k") { e.preventDefault(); open(); }
  });
  function button(cls, ...parts) {
    const b = el("button", cls);
    b.type = "button"; b.setAttribute("aria-label", "Search the handbook"); b.setAttribute("aria-haspopup", "dialog");
    b.append(...parts);
    b.addEventListener("click", open);
    return b;
  }
  if (field && !$("#search-results")) { // the page with the results keeps the field, which shows the words of the search
    const keys = el("kbd", "", /Mac|iP(hone|ad)/.test(navigator.platform) ? "\u2318 K" : "Ctrl K");
    field.hidden = true;
    field.after(button("sidebar-search-container hb-find", el("span", "", "Search"), keys));
  }
  if (header) header.prepend(button("hb-find-icon", el("span")));

  /* ------------------------------------------------------------ previews of links to records */
  const card = el("div", "hb-preview"), article = $("article");
  card.id = "hb-preview"; card.setAttribute("role", "tooltip"); card.hidden = true;
  document.body.append(card);
  let link = null, timer = 0, places = null; // the link whose preview is shown or about to be; address -> entry
  function hide() {
    clearTimeout(timer);
    if (link) link.removeAttribute("aria-describedby");
    link = null; card.hidden = true;
  }
  /** The address of a link inside the site, with the anchor of a setting; "" if the link leads to no record. */
  function address(a) {
    if (!a.href.startsWith(window.hbRoot + "reference/")) return "";
    const [path, anchor] = a.href.slice(window.hbRoot.length).split("#");
    if (path.startsWith("reference/settings/")) return anchor ? `${path}#${anchor}` : "";
    return path.endsWith("/index.html") || a.pathname === location.pathname ? "" : path;
  }
  function place(target, x) {
    // A link may run over two lines: the preview belongs to the line where the pointer is, otherwise to the first one.
    const lines = Array.from(target.getClientRects());
    const line = (x && lines.find((r) => x[0] >= r.left - 1 && x[0] <= r.right + 1 && x[1] >= r.top - 1 && x[1] <= r.bottom + 1)) || lines[0];
    if (!line) return;
    const below = line.bottom + 6, top = below + card.offsetHeight > innerHeight - 6 ? line.top - card.offsetHeight - 6 : below;
    card.style.left = Math.max(6, Math.min(line.left, innerWidth - card.offsetWidth - 6)) + "px";
    card.style.top = Math.max(6, top) + "px";
  }
  function preview(target, wait, x) {
    const key = address(target);
    if (!key) return;
    if (target === link) { if (!card.hidden) clearTimeout(timer); return; }
    hide();
    link = target;
    timer = setTimeout(async () => {
      try { places = places || new Map((await window.hbLoad("index")).map((entry) => [entry.path, entry])); } catch { return; } // the link still works
      const entry = places.get(decodeURI(key));
      if (link !== target || !entry) return;
      const head = el("p", "hb-preview-head");
      head.append(badge(LABEL[entry.kind], " kind"), ...(entry.state ? [badge(entry.state, entry.tone ? " " + entry.tone : "")] : []));
      card.replaceChildren(head, el("strong", "", nameOf(entry)), ...(entry.text ? [el("p", "", entry.text)] : []));
      card.hidden = false;
      place(target, x);
      target.setAttribute("aria-describedby", card.id);
    }, wait);
  }
  const leave = () => { clearTimeout(timer); timer = setTimeout(hide, card.hidden ? 0 : 200); }; // time to reach the preview
  if (article) {
    article.addEventListener("pointerover", (e) => { const a = e.target.closest("a[href]"); if (a && e.pointerType !== "touch") preview(a, 300, [e.clientX, e.clientY]); });
    article.addEventListener("pointerout", (e) => { if (link && !link.contains(e.relatedTarget) && link.contains(e.target)) leave(); });
    article.addEventListener("focusin", (e) => { const a = e.target.closest("a[href]"); if (a && a.matches(":focus-visible")) preview(a, 0); });
    article.addEventListener("focusout", () => { if (link) leave(); });
    card.addEventListener("pointerenter", () => clearTimeout(timer));
    card.addEventListener("pointerleave", leave);
    document.addEventListener("scroll", (e) => {
      if (!link || e.target === card) return;
      if (link.matches(":focus-visible")) { if (!card.hidden) place(link); } // the browser scrolls to a link that the keyboard reaches
      else hide();
    }, { passive: true, capture: true });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") hide(); });
    addEventListener("pagehide", hide);
  }
})();
