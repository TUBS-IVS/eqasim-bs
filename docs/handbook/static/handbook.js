/* Motion, tooltips, highlighting, model map and table filter. No external code. Every figure is complete without this file. */
(function () {
  "use strict";
  const $ = (s, r) => (r || document).querySelector(s), $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches || !("IntersectionObserver" in window);

  /* data of the build (write_data in build.py): loaded when they are needed, once per page, also from the disk */
  const loading = new Map(), arrived = new Map();
  window.hbRoot = new URL(document.documentElement.dataset.content_root || "./", location.href).href;
  window.hbData = (name, content) => arrived.set(name, content);
  window.hbLoad = (name) => {
    if (!loading.has(name)) {
      loading.set(name, new Promise((resolve, reject) => {
        const names = $('meta[name="hb-data"]'), file = names && JSON.parse(names.content)[name];
        const fail = (why) => { loading.delete(name); reject(new Error(`The data "${name}" ${why}`)); }; // a later call tries again
        if (!file) { fail("are not part of this site"); return; }
        const script = el("script");
        script.src = window.hbRoot + file;
        script.onload = () => (arrived.has(name) ? resolve(arrived.get(name)) : fail("could not be read"));
        script.onerror = () => fail("could not be loaded");
        document.head.append(script);
      }));
    }
    return loading.get(name);
  };

  /* motion: a figure is drawn once when it comes into view, soft loops run only while it is visible */
  const starts = new Map();
  if (!still) {
    const panels = $$(".hb-panel[data-fig]");
    panels.forEach((p) => p.classList.add("wait"));
    const seen = new IntersectionObserver((entries) => entries.forEach((e) => {
      e.target.classList.toggle("live", e.isIntersecting);
      if (e.isIntersecting && e.target.classList.contains("wait")) {
        e.target.classList.replace("wait", "play");
        if (starts.has(e.target)) starts.get(e.target)();
      }
    }), { threshold: 0.2 });
    panels.forEach((p) => seen.observe(p));
    addEventListener("beforeprint", () => panels.forEach((p) => p.classList.remove("wait", "play")));
  }

  /* tooltips */
  const tip = el("div", "hb-viz"); tip.id = "hb-tip"; tip.hidden = true; tip.setAttribute("role", "status"); document.body.append(tip);
  let over = null;
  const hide = () => { tip.hidden = true; over = null; };
  function fill(target) {
    const d = JSON.parse(target.dataset.tip);
    tip.replaceChildren(el("strong", "", d.t), ...d.r.map(([name, value, mark]) => {
      const row = el("div");
      if (mark) row.append(el("i", "k-" + mark));
      if (value) row.append(el("b", "", value));
      row.append(el("span", "", name));
      return row;
    }));
  }
  function place(x, y) {
    const w = tip.offsetWidth, h = tip.offsetHeight;
    tip.style.left = Math.max(6, Math.min(x + 14, innerWidth - w - 6)) + "px";
    tip.style.top = (y + 18 + h > innerHeight ? Math.max(6, y - h - 12) : y + 18) + "px";
  }
  document.addEventListener("pointerover", (e) => {
    let t = e.target.closest && e.target.closest("[data-tip]");
    if (t && e.pointerType === "touch" && t.closest("button")) t = null; // on a touch screen, the tooltip would cover the next button
    if (t !== over) { over = t; tip.hidden = !t; if (t) fill(t); }
    if (t) place(e.clientX, e.clientY);
  });
  document.addEventListener("pointermove", (e) => { if (over) place(e.clientX, e.clientY); });
  document.addEventListener("scroll", hide, { passive: true, capture: true });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") hide(); });

  /* finished fleet: a district lights up on the map and in the list */
  $$(".hb-fleet").forEach((box) => {
    const parts = $$("[data-k]", box);
    const set = (k) => { box.classList.toggle("on", !!k); parts.forEach((p) => p.classList.toggle("me", p.dataset.k === k)); };
    box.addEventListener("pointerover", (e) => { const p = e.target.closest("[data-k]"); set(p ? p.dataset.k : null); });
    box.addEventListener("pointerleave", () => set(null));
  });

  /* steps: show where a source is used */
  $$(".hb-wires").forEach((chart) => {
    const nodes = $$(".node", chart), parts = $$("[data-g]", chart);
    let fixed = null;
    const set = (g) => {
      chart.classList.toggle("on", !!g);
      parts.forEach((p) => p.classList.toggle("hit-by", !!g && p.dataset.g.split(" ").includes(g)));
    };
    nodes.forEach((node) => {
      const g = node.dataset.g;
      const press = () => {
        fixed = fixed === g ? null : g;
        nodes.forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.g === fixed)));
        set(fixed);
      };
      node.addEventListener("pointerenter", (e) => { if (e.pointerType === "mouse") set(g); });
      node.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") set(fixed); });
      node.addEventListener("click", press);
      node.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); press(); } });
    });
  });

  /* implausible combinations: the passes run once, afterwards each of them can be selected */
  $$(".hb-conf").forEach((box) => {
    const buttons = $$(".hb-steps button", box);
    let timer = 0;
    const set = (i) => { box.dataset.step = i; buttons.forEach((b, j) => b.setAttribute("aria-pressed", String(j === i))); };
    buttons.forEach((b, i) => b.addEventListener("click", () => { clearInterval(timer); set(i); }));
    const panel = box.closest(".hb-panel");
    if (!still && panel) {
      set(0);
      starts.set(panel, () => { let i = 0; timer = setInterval(() => { set(++i); if (i === 4) clearInterval(timer); }, 1300); });
      addEventListener("beforeprint", () => { clearInterval(timer); set(4); });
    }
  });

  /* model map: neighbours of a chapter */
  $$(".hb-model").forEach((m) => {
    const cards = $$("a[data-area]", m);
    const set = (c) => {
      m.classList.toggle("on", !!c);
      const from = c ? c.dataset.from.split(" ") : [], into = c ? c.dataset.into.split(" ") : [];
      cards.forEach((x) => {
        x.classList.toggle("me", x === c);
        x.classList.toggle("from", from.includes(x.dataset.area));
        x.classList.toggle("into", into.includes(x.dataset.area));
      });
    };
    cards.forEach((c) => {
      c.addEventListener("pointerenter", (e) => { if (e.pointerType === "mouse") set(c); });
      c.addEventListener("focus", () => { if (c.matches(":focus-visible")) set(c); });
      c.addEventListener("blur", () => set(null));
    });
    m.addEventListener("pointerleave", () => set(null));
  });

  /* filter above long tables */
  $$(".hb-filter").forEach((box) => {
    const rows = $$("tbody tr", box), bar = el("div", "hb-search"), input = el("input"), count = el("span");
    input.type = "search"; input.placeholder = "Filter this list"; input.setAttribute("aria-label", "Filter this list");
    const text = rows.map((r) => r.textContent.toLowerCase());
    const run = () => {
      const words = input.value.toLowerCase().split(/\s+/).filter(Boolean);
      let n = 0;
      rows.forEach((r, i) => { const ok = words.every((w) => text[i].includes(w)); r.hidden = !ok; n += ok; });
      count.textContent = words.length ? `${n} of ${rows.length}` : `${rows.length} entries`;
    };
    input.addEventListener("input", run);
    bar.append(input, count);
    box.prepend(bar);
    run();
  });
})();
