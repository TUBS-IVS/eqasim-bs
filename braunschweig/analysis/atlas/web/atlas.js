/* Results page script. Draws the data package window.ATLAS (data/package.js); computes no indicator:
   every number arrives made in Python, the script selects, draws and formats it. Plain classic script
   (no modules, no fetch, no network), so the page opens from a folder by double-click.
   Text only through t()/tf() with keys of text/strings.yml (the builder checks every key). */
(function () {
  'use strict';
  var A = window.ATLAS;
  var TOK = A.tokens;
  var SVGNS = 'http://www.w3.org/2000/svg';
  var REDUCED = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var OUTWARD = ['region', 'travel', 'groups', 'car', 'day', 'network', 'form', 'climate', 'about'];
  var PRO = ['run', 'compare', 'counts'];
  var PAGES = Object.create(null);  // no inherited names: #constructor is no page
  A.pages.forEach(function (p) { PAGES[p.id] = p; });
  var GEM = {};
  A.geo.gemeinden.forEach(function (g) { GEM[g.id] = g; });

  var state = { lang: 'de', page: 'region', seen: {}, timers: [], zoom: {} };

  // ---------- text and numbers ----------
  /* The language of the page on screen: modeller pages are German only, whatever was chosen. */
  function lang() { return PAGES[state.page] && PAGES[state.page].register === 'pro' ? 'de' : state.lang; }
  function t(key) {
    var table = A.text[lang()] || {};
    if (table[key] !== undefined) { return table[key]; }
    var de = A.text.de[key];
    if (de !== undefined && /^pro\./.test(key)) { return de; }  // modeller texts are German only
    return '\u26a0 ' + key;  // the builder refuses missing keys; this marks a defect visibly, never silently
  }
  function tf(key, params) {
    return t(key).replace(/\{(\w+)\}/g, function (_, name) {
      var v = params[name];
      return (v === undefined || v === null) ? '' : (typeof v === 'number' ? num(v, 0) : String(v));
    });
  }
  function locale() { return lang() === 'de' ? 'de-DE' : 'en-GB'; }
  /* Indicator labels may name a stage setting (e.g. the proximity radius), filled from the package. */
  function indLabel(key) {
    var shown = {};
    Object.keys(A.settings).forEach(function (name) {
      var v = A.settings[name];
      shown[name] = typeof v === 'number'
        ? new Intl.NumberFormat(locale(), { maximumFractionDigits: 3 }).format(v) : v;
    });
    return tf('ind.' + key, shown);
  }
  /* Make a non-button element operable by keyboard: focusable, announced as a button, Enter/Space click. */
  function operable(node, label) {
    node.setAttribute('tabindex', '0');
    node.setAttribute('role', 'button');
    if (label) { node.setAttribute('aria-label', label); }
    node.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        node.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      }
    });
    return node;
  }
  function num(v, d) {
    if (v === null || v === undefined || isNaN(v)) { return '\u2013'; }
    return new Intl.NumberFormat(locale(), { minimumFractionDigits: d, maximumFractionDigits: d }).format(v);
  }
  function pct(v, d) {
    var text = num(v, d === undefined ? 0 : d);
    return text === '\u2013' ? text : text + '\u00a0%';  // no value: a dash without a percent sign
  }
  function big(v) {
    if (Math.abs(v) >= 1e6) { return num(v / 1e6, 1) + '\u00a0' + t('common.million'); }
    return num(v, 0);
  }
  function signed(v, d) { return (v > 0 ? '+' : v < 0 ? '\u2212' : '\u00b1') + num(Math.abs(v), d); }
  /* A series value as Python decided it: percent or plain number, in the decimals of its format. */
  function fmtSeries(f, v) { return f.kind === 'percent' ? pct(v, f.decimals) : num(v, f.decimals); }

  // ---------- DOM helpers ----------
  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    setAttrs(node, attrs);
    append(node, children);
    return node;
  }
  function sv(tag, attrs, children) {
    var node = document.createElementNS(SVGNS, tag);
    setAttrs(node, attrs);
    append(node, children);
    return node;
  }
  function setAttrs(node, attrs) {
    if (!attrs) { return; }
    Object.keys(attrs).forEach(function (k) {
      var v = attrs[k];
      if (v === null || v === undefined || v === false) { return; }
      if (k === 'text') { node.textContent = v; }
      else if (k === 'html') { node.innerHTML = v; }
      else if (k.indexOf('on') === 0) { node.addEventListener(k.slice(2), v); }
      else if (k === 'style' && typeof v === 'object') { Object.keys(v).forEach(function (s) { node.style.setProperty(s, v[s]); }); }
      else { node.setAttribute(k, v === true ? '' : v); }
    });
  }
  function append(node, children) {
    if (children === undefined || children === null) { return; }
    (Array.isArray(children) ? children : [children]).forEach(function (c) {
      if (c === null || c === undefined || c === false) { return; }
      node.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
    });
  }
  function clear(node) { while (node.firstChild) { node.removeChild(node.firstChild); } }
  function later(fn, ms) { var id = setTimeout(fn, REDUCED ? 0 : ms); state.timers.push(id); return id; }
  function clearTimers() {
    state.timers.forEach(function (id) { clearTimeout(id); clearInterval(id); });
    state.timers = [];
  }
  /* Tween an array of numbers from -> to over the change duration, calling draw(values) each frame. */
  function tween(from, to, draw) {
    if (REDUCED || !from || from.length !== to.length) { draw(to); return; }
    var start = null, ms = TOK.motion.changeMs;
    function ease(x) { return 1 - Math.pow(1 - x, 3); }
    function frame(now) {
      if (start === null) { start = now; }
      var k = Math.min(1, (now - start) / ms), e = ease(k);
      draw(to.map(function (v, i) { return from[i] + (v - from[i]) * e; }));
      if (k < 1) { requestAnimationFrame(frame); }
    }
    requestAnimationFrame(frame);
  }

  // ---------- colours from the tokens ----------
  function modeColour(m) { return TOK.modes.colors[m] || TOK.modes.context[m] || TOK.modes.context.other; }
  function rampColour(cls) { return TOK.fieldRamp[Math.max(0, Math.min(TOK.fieldRamp.length - 1, cls))]; }
  function classColour(cls, nClasses) {
    // n classes use the top n steps of the ramp so the lightest class is always the largest value
    return rampColour(TOK.fieldRamp.length - nClasses + cls);
  }

  // ---------- frame: tabs, paper head, field stamp ----------
  function buildTabs() {
    var nav = document.getElementById('tabs');
    clear(nav);
    OUTWARD.concat(['|'], PRO).forEach(function (id) {
      if (id === '|') { nav.appendChild(el('span', { class: 'sep', 'aria-hidden': 'true' })); return; }
      if (!PAGES[id]) { return; }
      nav.appendChild(el('button', {
        class: 'tab' + (PRO.indexOf(id) >= 0 ? ' pro' : ''), type: 'button',
        'aria-current': id === state.page ? 'page' : null,
        onclick: function () { go(id); }, text: t('page.' + id)
      }));
    });
  }

  function paperHead(paper, page) {
    var isPro = page.register === 'pro';
    var lang = el('div', { class: 'lang' });
    if (!isPro) {
      ['de', 'en'].forEach(function (l) {
        lang.appendChild(el('button', { type: 'button', 'aria-pressed': String(state.lang === l), text: l.toUpperCase(),
          onclick: function () { state.lang = l; remember(); render(true); } }));
      });
    } else {
      lang.appendChild(el('span', { class: 'kicker', text: t('pro.common.german_only') }));
    }
    paper.appendChild(el('div', { class: 'topline' }, [
      el('div', { class: 'kicker', text: isPro ? t('pro.common.kicker') : t('common.kicker') }), lang]));
    var stamp = tf('common.stamp', { run: A.provenance.run_id });
    if (A.provenance.catalogue.mismatch) { stamp += ' \u00b7 ' + t('common.catalogue_changed'); }
    paper.appendChild(el('div', { class: 'stamp', text: stamp }));
    paper.appendChild(el('h1', { text: t('title.' + page.id) }));
  }

  function lead(paper, key, params) {
    paper.appendChild(el('p', { class: 'lead reveal-p', text: params ? tf(key, params) : t(key) }));
  }

  function headline(paper, value, unitKey, params) {
    paper.appendChild(el('div', { class: 'headline reveal-p' }, [
      el('span', { class: 'num', text: value }), el('span', { class: 'unit', text: params ? tf(unitKey, params) : t(unitKey) })]));
  }

  function chartKind(kind) { return el('span', { class: 'chart-kind', text: t('kind.' + kind) }); }

  function blockHead(labelText, kind, right) {
    return el('div', { class: 'block-head' }, [
      el('span', { class: 'label' }, [labelText, kind ? chartKind(kind) : null]), right || null]);
  }

  // ---------- the map ----------
  /* A map has layers: base (forest, water, motorways), data, districts, marks, labels. It returns
     the svg and the data group; pages fill the data group. */
  function newMap(opts) {
    opts = opts || {};
    var wrap = document.getElementById('map-wrap');
    clear(wrap);
    var view = A.geo.view;
    var svg = sv('svg', { viewBox: '0 0 ' + view.w + ' ' + view.h, preserveAspectRatio: 'xMidYMid meet', role: 'img',
      'aria-label': opts.aria || '' });
    var defs = sv('defs');
    defs.appendChild(sv('pattern', { id: 'forest-rings', width: 9, height: 9, patternUnits: 'userSpaceOnUse' },
      sv('circle', { cx: 4.5, cy: 4.5, r: 1.7, fill: 'none', stroke: TOK.palette.onField, 'stroke-width': 0.7 })));
    var h = TOK.fieldMarks.hatchSpacingPx;
    defs.appendChild(sv('pattern', { id: 'nodata-hatch', width: h, height: h, patternUnits: 'userSpaceOnUse',
      patternTransform: 'rotate(-35)' }, [
      sv('rect', { width: h, height: h, fill: TOK.palette.field }),
      sv('line', { x1: 0, y1: 0, x2: 0, y2: h, stroke: TOK.palette.onField, 'stroke-width': 1.3,
        'stroke-opacity': TOK.fieldMarks.hatchOpacity })]));
    svg.appendChild(defs);
    var first = !state.seen[state.page];
    // Everything geographic lies in one group that zoom and pan transform; scale bar and north arrow stay outside.
    var zoomed = sv('g', { class: 'zoomed' });
    svg.appendChild(zoomed);
    // The data lie underneath; the thin basemap (forest, water, motorways) is drawn over them for orientation
    // and appears first on first view, then the data, then the labels.
    var data = sv('g', { class: first ? 'reveal-2' : '' });
    zoomed.appendChild(data);
    var base = sv('g', { class: 'base' + (first ? ' reveal-1' : '') });
    if (opts.basemap !== false) {
      base.appendChild(sv('path', { class: 'base-forest', d: A.geo.basemap.forest, 'fill-rule': 'evenodd' }));
      base.appendChild(sv('path', { class: 'base-water', d: A.geo.basemap.water, 'fill-rule': 'evenodd' }));
      base.appendChild(sv('path', { class: 'base-motorway', d: A.geo.basemap.motorway }));
    }
    zoomed.appendChild(base);
    var districts = sv('g', { class: first ? 'reveal-2' : '' });
    A.geo.kreise.forEach(function (k) { districts.appendChild(sv('path', { class: 'kreis', d: k.d })); });
    zoomed.appendChild(districts);
    var marks = sv('g', { class: first ? 'reveal-3' : '' });
    zoomed.appendChild(marks);
    var labels = sv('g', { class: first ? 'reveal-3' : '' });
    if (opts.cities !== false) {
      A.geo.cities.forEach(function (id) {
        var g = GEM[id];
        labels.appendChild(sv('text', { class: 'map-label', x: g.cx, y: g.cy + 4, 'text-anchor': 'middle',
          text: g.name.toUpperCase() }));
      });
    }
    A.geo.basemap.labels.forEach(function (l) {
      labels.appendChild(sv('text', { class: 'map-label soft', x: l.x, y: l.y, 'text-anchor': 'middle', text: t(l.key) }));
    });
    zoomed.appendChild(labels);
    // scale bar and north arrow: outside the zoomed group; the bar shows the longest SCALE_KM step that fits
    var furniture = sv('g', { class: first ? 'reveal-3' : '' });
    var bar = sv('rect', { x: 0, y: 0, height: 2.5, fill: TOK.palette.onField });
    var barText = sv('text', { class: 'scale-text', x: 0, y: -8 });
    furniture.appendChild(sv('g', { transform: 'translate(' + (view.w * 0.05) + ' ' + (view.h * 0.93) + ')' }, [bar, barText]));
    furniture.appendChild(sv('g', { transform: 'translate(' + (view.w * 0.95) + ' ' + (view.h * 0.9) + ')' }, [
      sv('path', { d: 'M0 -32 L8 0 L0 -7 L-8 0 Z', fill: TOK.palette.onField }),
      sv('text', { class: 'scale-text', x: 0, y: 18, 'text-anchor': 'middle', text: 'N' })]));
    svg.appendChild(furniture);
    function scaleBar(k) {
      var longest = SCALE_KM[0] * 1000 / view.metres_per_unit;
      var km = SCALE_KM.filter(function (d) { return d * 1000 / view.metres_per_unit * k <= longest * 1.0001; })[0];
      if (km === undefined) { km = SCALE_KM[SCALE_KM.length - 1]; }
      bar.setAttribute('width', km * 1000 / view.metres_per_unit * k);
      barText.textContent = km >= 1 ? km + ' KM' : Math.round(km * 1000) + ' M';
    }
    wrap.appendChild(svg);
    attachZoom(wrap, svg, zoomed, view, scaleBar);
    svg.addEventListener('click', function (e) { if (e.target === svg && opts.onEmpty) { opts.onEmpty(); } });
    return { svg: svg, data: data, marks: marks };
  }

  // ---------- map zoom ----------
  /* Zoom and pan are presentation only: a transform on the geographic group, kept per page so a re-render
     (a new selection) keeps the view. Line widths and label sizes are divided by the zoom factor (CSS
     custom property --k on the svg), so they keep their drawn size on screen while areas grow. No pan
     beyond the full view, no zoom out below it. Mouse wheel zooms at the pointer, a drag pans, the
     buttons zoom at the centre and reset. */
  var ZOOM_MAX = 12, ZOOM_STEP = 1.5, SCALE_KM = [10, 5, 2, 1, 0.5, 0.2];
  var NARROW = window.matchMedia('(max-width: 1100px)');  // the one-column layout of atlas.css
  function attachZoom(wrap, svg, group, view, scaleBar) {
    var z = state.zoom[state.page] || (state.zoom[state.page] = { k: 1, x: 0, y: 0 });
    var drag = null, moved = false;
    // aria-disabled instead of disabled, so a keyboard user keeps the focus on a button that reaches its limit
    function button(text, key, onclick) {
      var b = el('button', { type: 'button', class: 'zoom-btn', text: text, title: t(key), 'aria-label': t(key),
        onclick: function () { if (b.getAttribute('aria-disabled') !== 'true') { onclick(); } } });
      return b;
    }
    var zin = button('+', 'common.zoom_in', function () { zoomAt(view.w / 2, view.h / 2, ZOOM_STEP); });
    var zout = button('\u2212', 'common.zoom_out', function () { zoomAt(view.w / 2, view.h / 2, 1 / ZOOM_STEP); });
    var zreset = button('\u21ba', 'common.zoom_reset', function () { z.k = 1; z.x = 0; z.y = 0; apply(); });
    wrap.appendChild(el('div', { class: 'zoom-ctl', role: 'group', 'aria-label': t('common.zoom_label') }, [zin, zout, zreset]));
    function apply() {
      z.k = Math.max(1, Math.min(ZOOM_MAX, z.k));
      if (z.k < 1.001) { z.k = 1; }
      z.x = Math.min(0, Math.max(view.w * (1 - z.k), z.x));
      z.y = Math.min(0, Math.max(view.h * (1 - z.k), z.y));
      group.setAttribute('transform', 'translate(' + z.x + ' ' + z.y + ') scale(' + z.k + ')');
      svg.style.setProperty('--k', z.k);
      svg.classList.toggle('zoomable', z.k > 1);
      zin.setAttribute('aria-disabled', String(z.k >= ZOOM_MAX));
      zout.setAttribute('aria-disabled', String(z.k <= 1));
      zreset.setAttribute('aria-disabled', String(z.k <= 1));
      scaleBar(z.k);
    }
    // keeps the map point under (px, py), in svg units, in place
    function zoomAt(px, py, factor) {
      var k = Math.max(1, Math.min(ZOOM_MAX, z.k * factor));
      z.x = px - (px - z.x) * k / z.k;
      z.y = py - (py - z.y) * k / z.k;
      z.k = k;
      apply();
    }
    function toSvg(e) {
      var p = svg.createSVGPoint();
      p.x = e.clientX; p.y = e.clientY;
      return p.matrixTransform(svg.getScreenCTM().inverse());
    }
    svg.addEventListener('wheel', function (e) {
      // wheel steps come in pixels, lines or pages depending on the browser
      var d = e.deltaY * (e.deltaMode === 1 ? 33 : e.deltaMode === 2 ? 400 : 1);
      // the narrow layout scrolls the whole sheet: there the wheel scrolls and the buttons zoom; nor is a
      // zoom-out at the full view taken from the page
      if (NARROW.matches || (z.k <= 1 && d >= 0)) { return; }
      e.preventDefault();
      var p = toSvg(e);
      zoomAt(p.x, p.y, Math.pow(2, -Math.max(-300, Math.min(300, d)) / 300));
    }, { passive: false });
    svg.addEventListener('pointerdown', function (e) {
      if (drag && drag.id !== e.pointerId) { return; }  // a second finger neither restarts nor ends the pan
      moved = false;
      if (e.button !== 0 || z.k <= 1) { return; }
      drag = { id: e.pointerId, start: toSvg(e), x: z.x, y: z.y, cx: e.clientX, cy: e.clientY };
    });
    svg.addEventListener('pointermove', function (e) {
      if (!drag || e.pointerId !== drag.id) { return; }
      // released outside the map before the pan began: the drag is over
      if ((e.buttons & 1) === 0) { drag = null; svg.classList.remove('panning'); return; }
      // a short wobble stays a click on a municipality or a mark
      if (!moved && Math.abs(e.clientX - drag.cx) + Math.abs(e.clientY - drag.cy) < 5) { return; }
      if (!moved) { moved = true; svg.setPointerCapture(e.pointerId); svg.classList.add('panning'); }
      var p = toSvg(e);
      z.x = drag.x + p.x - drag.start.x;
      z.y = drag.y + p.y - drag.start.y;
      apply();
    });
    function end(e) {
      if (!drag || e.pointerId !== drag.id) { return; }
      drag = null;
      svg.classList.remove('panning');
      // the click that follows a pan is swallowed below; if none follows, the next click counts again
      if (moved) { setTimeout(function () { moved = false; }, 0); }
    }
    svg.addEventListener('pointerup', end);
    svg.addEventListener('pointercancel', end);
    // the click that ends a pan selects nothing
    svg.addEventListener('click', function (e) {
      if (moved) { moved = false; e.stopImmediatePropagation(); e.preventDefault(); }
    }, true);
    apply();
  }

  /* Municipality polygons; fill(g) gives the fill. noValue ({id: reason}) lists the municipalities
     without a value of the indicator on show: only those get the no-value hatch. */
  function drawGemeinden(group, fill, handlers, noValue) {
    var paths = {};
    noValue = noValue || {};
    A.geo.gemeinden.forEach(function (g) {
      var p = sv('path', { class: 'gem', d: g.d, 'fill-rule': 'evenodd', 'data-id': g.id });
      paintGemeinde(p, g, fill, noValue);
      p.addEventListener('mouseenter', function () { handlers.hover(g.id); });
      p.addEventListener('mouseleave', function () { handlers.hover(null); });
      p.addEventListener('focus', function () { handlers.hover(g.id); });
      p.addEventListener('blur', function () { handlers.hover(null); });
      p.addEventListener('click', function (e) { e.stopPropagation(); handlers.click(g.id); });
      operable(p, g.name);
      group.appendChild(p);
      paths[g.id] = p;
    });
    return paths;
  }
  function paintGemeinde(p, g, fill, noValue) {
    var none = noValue && noValue[g.id];
    p.classList.toggle('flag', !!none);
    p.setAttribute('fill', none ? 'url(#nodata-hatch)' : fill(g));
  }

  function fieldStamp() {
    document.getElementById('field-stamp').textContent = t('common.stamp_field');
  }

  // ---------- legend: histogram of all municipalities ----------
  function histogramLegend(choro, unitText, hotValue) {
    var n = choro.labels.length;
    var maxN = Math.max.apply(null, choro.histogram.map(function (b) { return b.n; }).concat([1]));
    var bars = el('div', { class: 'histo', role: 'img', 'aria-label': t('common.histogram_aria') });
    choro.histogram.forEach(function (b) {
      var hot = hotValue !== null && hotValue !== undefined && (b.lo === null || hotValue >= b.lo) &&
        (b.hi === null || hotValue < b.hi);
      bars.appendChild(el('div', { class: 'bin' + (hot ? ' hot' : ''),
        title: (b.lo === null ? '< ' + num(b.hi, choro.decimals) : b.hi === null ? '\u2265 ' + num(b.lo, choro.decimals) :
          num(b.lo, choro.decimals) + '\u2013' + num(b.hi, choro.decimals)) + ': ' + b.n,
        style: { height: (b.n === 0 ? 1 : Math.max(3, 60 * b.n / maxN)) + 'px', background: classColour(b.cls, n) } }));
    });
    // no municipality with a value of this indicator: no bins and no axis ends, the classes and the counts stay
    var first = choro.histogram[0] || { lo: null }, last = choro.histogram[choro.histogram.length - 1] || { hi: null };
    var axis = el('div', { class: 'histo-axis' }, [
      el('span', { text: first.lo === null ? '' : num(first.lo, choro.decimals) }),
      el('span', { text: unitText }),
      el('span', { text: last.hi === null ? '' : num(last.hi, choro.decimals) })]);
    var classes = el('div', { class: 'classes', style: { 'grid-template-columns': 'repeat(' + n + ', minmax(0,1fr))' } });
    choro.labels.forEach(function (lab, i) {
      var text = lab[0] === null ? '< ' + num(lab[1], choro.decimals) : lab[1] === null ? '\u2265 ' + num(lab[0], choro.decimals) :
        num(lab[0], choro.decimals) + '\u2013' + num(lab[1], choro.decimals);
      classes.appendChild(el('div', {}, [el('div', { class: 'swatch', style: { background: classColour(i, n) } }),
        el('span', { text: text + ' (' + choro.counts[i] + ')' })]));
    });
    return el('div', {}, [bars, axis, classes]);
  }

  function noDataLegend(counts) {
    var s = sv('svg', { width: 34, height: 12, 'aria-hidden': 'true' }, [
      sv('defs', {}, sv('pattern', { id: 'nd-leg', width: 6, height: 6, patternUnits: 'userSpaceOnUse', patternTransform: 'rotate(-35)' }, [
        sv('rect', { width: 6, height: 6, fill: TOK.palette.field }),
        sv('line', { x1: 0, y1: 0, x2: 0, y2: 6, stroke: TOK.palette.onField, 'stroke-width': 1.2 })])),
      sv('rect', { width: 34, height: 12, fill: 'url(#nd-leg)' })]);
    var parts = ['none', 'low', 'missing'].filter(function (r) { return counts[r]; }).map(function (r) {
      return tf('common.no_value_' + r, { n: counts[r] }); });
    // every municipality has a value of this indicator: nothing is hatched, so no legend line
    if (!parts.length) { return el('div', { class: 'nodata' }); }
    return el('div', { class: 'nodata' }, [s, el('span', { text: t('common.no_value') + ' ' + parts.join(' \u00b7 ') })]);
  }

  function readout() {
    var name = el('span', { class: 'name' }), val = el('span', { class: 'val' });
    var box = el('div', { class: 'readout', 'aria-live': 'polite' }, [name, val]);
    return { node: box, set: function (n, v) { name.textContent = n; val.textContent = v; } };
  }

  function gemName(id, noValue) {
    var g = GEM[id];
    if (!g) { return ''; }
    var reason = noValue && noValue[id];
    return reason ? g.name + ' \u00b7 ' + t('common.flag_' + reason) : g.name;
  }

  function segmented(items, current, onPick) {
    var box = el('div', { class: 'seg', role: 'group' });
    items.forEach(function (item) {
      box.appendChild(el('button', { type: 'button', 'aria-pressed': String(item.id === current),
        onclick: function () { onPick(item.id); } },
        [item.colour ? el('span', { class: 'chip', style: { background: item.colour } }) : null, item.label]));
    });
    return box;
  }

  // ======================================================================================
  // Outward pages
  // ======================================================================================

  function pageRegion(paper) {
    var page = PAGES.region, choro = page.map;
    var st = state.region || (state.region = { sel: null });
    paperHead(paper, page);
    lead(paper, 'region.lead');
    headline(paper, num(page.headline, 0), page.headline_key);
    if (page.residents_excluded) {
      // a known defect of the evaluation: residents with a trip across the border are missing from the count
      paper.appendChild(el('div', { class: 'caption note', text: tf('region.residents_excluded',
        { n: page.residents_excluded, all: page.residents_all }) }));
    }
    var facts = el('div', { class: 'facts reveal-p' });
    page.facts.forEach(function (f) {
      facts.appendChild(el('div', { class: 'fact' }, [
        el('div', { class: 'v', text: f.kind === 'percent' ? pct(f.value) : big(f.value) }),
        el('div', { class: 'k', text: t(f.key) })]));
    });
    paper.appendChild(facts);
    paper.appendChild(el('hr', { class: 'rule' }));
    var legendBox = el('div');
    var ro = readout();
    paper.appendChild(blockHead(t('region.map_label'), 'model'));
    paper.appendChild(legendBox);
    paper.appendChild(noDataLegend(choro.no_value_counts));
    paper.appendChild(ro.node);
    if (page.video && page.video.src) {
      paper.appendChild(blockHead(t(page.video.label_key), 'model'));
      var video = el('video', { src: page.video.src, poster: page.video.poster || null, controls: true,
        preload: 'metadata', playsinline: true });
      video.muted = true;
      paper.appendChild(video);
      paper.appendChild(el('div', { class: 'caption', text: t(page.video.caption_key) }));
    }
    paper.appendChild(el('div', { class: 'about' }, [
      el('div', { class: 'label', text: t('region.about_title') }), el('p', { text: t('region.about_2') }),
      el('button', { type: 'button', class: 'more', onclick: function () { go('about'); }, text: t('region.about_link') })]));
    var map = newMap({ aria: t('region.map_label'), onEmpty: function () { st.sel = null; update(); } });
    var n = choro.labels.length;
    var paths = drawGemeinden(map.data, function (g) {
      var c = choro.classes[g.id];
      return c === undefined ? TOK.palette.field : classColour(c, n);
    }, { hover: function (id) { st.hover = id; update(); }, click: function (id) { st.sel = st.sel === id ? null : id; update(); } },
    choro.no_value);
    function update() {
      var id = st.hover || st.sel;
      Object.keys(paths).forEach(function (k) { paths[k].classList.toggle('hot', k === id); });
      var v = id ? choro.values[id] : null;
      clear(legendBox);
      legendBox.appendChild(histogramLegend(choro, t('unit.US01'), v));
      if (id) {
        ro.set(gemName(id, choro.no_value), v === undefined || v === null ? '\u2013' : num(v, choro.decimals) + ' ' + t('unit.US01_short'));
      } else { ro.set(t('common.hover_hint'), ''); }
    }
    update();
  }

  function pageTravel(paper) {
    var page = PAGES.travel;
    var st = state.travel || (state.travel = { ind: 'MB03', type: null, gem: null });
    // a municipality chosen under the other indicator may have no value of this one: it could not be drawn nor unselected
    if (st.gem && !page.shares[st.ind].gemeinde[st.gem]) { st.gem = null; }
    paperHead(paper, page);
    lead(paper, 'travel.lead');
    headline(paper, num(page.headline, 1), 'travel.headline_unit');
    paper.appendChild(segmented([{ id: 'MB03', label: t('travel.by_trips') }, { id: 'MB04', label: t('travel.by_pkm') }],
      st.ind, function (id) { st.ind = id; render(); }));
    var modes = page.modes.concat(['other']);
    var legend = el('div', { class: 'legend-modes' });
    page.modes.forEach(function (m) {
      legend.appendChild(el('span', {}, [el('span', { class: 'chip', style: { background: modeColour(m) } }), t('mode.' + m)]));
    });
    paper.appendChild(blockHead(t('travel.bars_label'), 'model', legend));
    var bars = el('div', { class: 'bars reveal-p' });
    paper.appendChild(bars);
    var stats = el('div', { class: 'stats' });
    paper.appendChild(el('hr', { class: 'rule' }));
    var statsHead = el('div', { class: 'label' });
    paper.appendChild(statsHead);
    paper.appendChild(stats);
    var pm = page.per_mode;
    var modeHead = el('div', { class: 'label' });
    paper.appendChild(modeHead);
    var modeBox = el('div');
    paper.appendChild(modeBox);
    var fixed = Object.keys(pm.fixed_speed).map(function (m) {
      return t('mode.' + m) + ' ' + num(pm.fixed_speed[m], pm.MB14.decimals) + '\u00a0km/h'; });
    paper.appendChild(el('div', { class: 'caption', text: tf('travel.per_mode_caption', { other: pm.other_trips,
      low: pm.left_out.low, none: pm.left_out.none, missing: pm.left_out.missing }) +
      (fixed.length ? ' ' + tf('travel.fixed_speed', { list: fixed.join(', ') }) : '') }));
    paper.appendChild(el('div', { class: 'caption', text: t('travel.caption') }));
    append(paper, residentsNote());
    paper.appendChild(blockHead(t('travel.eu_label'), 'model'));
    var eu = el('div', { class: 'facts three' });
    page.eu_su1.forEach(function (r) {
      eu.appendChild(el('div', { class: 'fact' }, [el('div', { class: 'v', text: r.trips === null ? '\u2013' : big(r.trips) }),
        el('div', { class: 'k', text: t('eu.' + r['class']) })]));
    });
    paper.appendChild(eu);
    paper.appendChild(el('div', { class: 'caption', text: t('travel.eu_caption') }));
    var map = newMap({ aria: t('travel.map_label'), onEmpty: function () { st.type = null; st.gem = null; update(); } });
    var paths = drawGemeinden(map.data, function () { return rampColour(2); }, {
      hover: function () {}, click: function (id) {
        if (!page.shares[st.ind].gemeinde[id]) { return; }
        st.gem = st.gem === id ? null : id; st.type = st.gem ? GEM[id].rs7 : st.type; update();
      } }, page.no_value[st.ind]);
    paper.insertBefore(noDataLegend(page.no_value_counts[st.ind]), statsHead);
    var rows = {};
    function stackRow(key, name, shares) {
      var stack = el('div', { class: 'stack' });
      var segs = {};
      modes.forEach(function (m) {
        var s = el('div', { class: 's', style: { 'flex-basis': '0%', background: modeColour(m) },
          title: t('mode.' + m) + ' ' + pct(shares[m]) });
        segs[m] = s; stack.appendChild(s);
      });
      var row = operable(el('div', { class: 'stack-row', onclick: function () {
        if (key === 'gem') { st.gem = null; } else if (key === 'study_area') { st.type = null; st.gem = null; }
        else { st.type = st.type === key ? null : key; st.gem = null; }
        update();
      } }, [el('span', { class: 'bar-name', text: name }), stack]), name);
      rows[key] = { row: row, segs: segs };
      bars.appendChild(row);
      return row;
    }
    function fillRow(key, shares) {
      var r = rows[key];
      later(function () {
        modes.forEach(function (m) {
          var v = shares[m] || 0;
          r.segs[m].style.flexBasis = v + '%';
          r.segs[m].textContent = v >= 7 ? num(v, 0) : '';
          r.segs[m].title = t('mode.' + m) + ' ' + pct(v);
        });
      }, 30);
    }
    var data = page.shares[st.ind];
    stackRow('study_area', t('common.whole_area'), data.study_area);
    fillRow('study_area', data.study_area);
    page.rs7.forEach(function (code) { stackRow(code, t('rs7.' + code), data.rs7[code]); fillRow(code, data.rs7[code]); });
    var gemRow = null;
    function update() {
      var sel = st.type;
      Object.keys(paths).forEach(function (id) {
        var g = GEM[id];
        if (page.no_value[st.ind][id]) { return; }
        var lit = st.gem ? id === st.gem : (sel ? g.rs7 === sel : true);
        paths[id].setAttribute('fill', lit ? rampColour(st.gem || sel ? 4 : 2) : rampColour(0));
        paths[id].classList.toggle('hot', id === st.gem);
      });
      Object.keys(rows).forEach(function (k) {
        if (k === 'gem') { return; }
        rows[k].row.classList.toggle('hot', k === sel);
        rows[k].row.classList.toggle('dim', !!sel && k !== sel && k !== 'study_area');
      });
      if (gemRow) { bars.removeChild(gemRow); gemRow = null; delete rows.gem; }
      if (st.gem && data.gemeinde[st.gem]) {
        gemRow = stackRow('gem', GEM[st.gem].name, data.gemeinde[st.gem]);
        rows.gem.row.classList.add('hot');
        fillRow('gem', data.gemeinde[st.gem]);
      }
      var zone = st.gem ? 'gemeinde' : sel ? 'rs7' : 'study_area';
      var zid = st.gem || sel;
      statsHead.textContent = tf('travel.stats_for', { name: st.gem ? GEM[st.gem].name : sel ? t('rs7.' + sel) : t('common.whole_area') });
      clear(stats);
      ['MB02', 'MB05', 'MB06', 'MB07', 'MB08', 'MB09'].forEach(function (k) {
        var block = page.stats[k];
        var v = zone === 'study_area' ? block.study_area : block[zone][zid];
        stats.appendChild(el('div', { class: 'stat' }, [el('div', { class: 'v',
          text: k === 'MB02' || k === 'MB09' ? pct(v, block.decimals) : num(v, block.decimals) }),
          el('div', { class: 'k', text: indLabel(k) })]));
      });
      var zoneName = st.gem ? GEM[st.gem].name : sel ? t('rs7.' + sel) : t('common.whole_area');
      modeHead.textContent = tf('travel.per_mode_for', { name: zoneName });
      function perMode(ind) { var b = pm[ind]; return zone === 'study_area' ? b.study_area : b[zone === 'rs7' ? 'rs7' : 'gemeinde'][zid]; }
      var d13 = perMode('MB13'), d14 = perMode('MB14');
      clear(modeBox);
      if (!d13 || !d14) {
        modeBox.appendChild(el('div', { class: 'caption', text: t('travel.per_mode_none') }));
      } else {
        modeBox.appendChild(table([t('travel.col_mode'), t('travel.col_distance'), t('travel.col_speed')], pm.modes.map(function (m) {
          return { cells: [el('span', {}, [el('span', { class: 'chip', style: { background: modeColour(m) } }), t('mode.' + m)]),
            num(d13[m], pm.MB13.decimals) + '\u00a0km',
            num(d14[m], pm.MB14.decimals) + '\u00a0km/h' + (pm.fixed_speed[m] !== undefined ? ' *' : '')] };
        }), { numeric: [false, true, true] }));
      }
    }
    update();
  }

  function pageCar(paper) {
    var page = PAGES.car;
    var st = state.car || (state.car = { ind: 'MB03', mode: 'car', hover: null, sel: null, type: null });
    paperHead(paper, page);
    function key() { return (st.ind === 'MB03' || st.ind === 'MB04') ? st.ind + ':' + st.mode : st.ind; }
    var leadBox = el('p', { class: 'lead reveal-p' });
    paper.appendChild(leadBox);
    var head = el('div', { class: 'headline reveal-p' });
    paper.appendChild(head);
    paper.appendChild(segmented([{ id: 'MB03', label: t('car.ind_MB03') }, { id: 'MB04', label: t('car.ind_MB04') },
      { id: 'MB17', label: t('car.ind_MB17') }, { id: 'MB10', label: t('car.ind_MB10') },
      { id: 'MB12', label: t('car.ind_MB12') }, { id: 'MB11', label: t('car.ind_MB11') }], st.ind,
      function (id) { st.ind = id; render(); }));
    if (st.ind === 'MB03' || st.ind === 'MB04') {
      paper.appendChild(segmented(['car', 'car_passenger', 'pt', 'bicycle', 'walk'].map(function (m) {
        return { id: m, label: t('mode.' + m), colour: modeColour(m) };
      }), st.mode, function (m) { st.mode = m; update(true); refreshSeg(); }));
    }
    var segBox = paper.lastChild;
    function refreshSeg() {
      Array.prototype.forEach.call(segBox.querySelectorAll('button'), function (b, i) {
        b.setAttribute('aria-pressed', String(['car', 'car_passenger', 'pt', 'bicycle', 'walk'][i] === st.mode));
      });
    }
    var legendLabel = el('div');
    paper.appendChild(legendLabel);
    var legendBox = el('div');
    paper.appendChild(legendBox);
    var noDataBox = el('div');
    paper.appendChild(noDataBox);
    var ro = readout();
    paper.appendChild(ro.node);
    var rsHead = el('div');
    paper.appendChild(rsHead);
    var rsBars = el('div', { class: 'bars' });
    paper.appendChild(rsBars);
    paper.appendChild(el('div', { class: 'caption', text: t('car.caption') }));
    append(paper, residentsNote());
    var map = newMap({ aria: t('car.map_label'), onEmpty: function () { st.sel = null; st.type = null; update(); } });
    var paths = drawGemeinden(map.data, function () { return TOK.palette.field; }, {
      hover: function (id) { st.hover = id; update(); },
      click: function (id) { st.sel = st.sel === id ? null : id; st.type = null; update(); } });
    var rsRows = {};
    var codes = Object.keys(page.rs7[key()]).sort();
    codes.forEach(function (code) {
      var fill = el('div', { class: 'bar-fill', style: { width: '0%' } });
      var mean = el('div', { class: 'bar-mean' });
      var val = el('span', { class: 'bar-val' });
      var row = operable(el('div', { class: 'bar-row', onclick: function () { st.type = st.type === code ? null : code; st.sel = null; update(); } },
        [el('span', { class: 'bar-name', text: t('rs7.' + code) }), el('div', { class: 'bar-track' }, [fill, mean]), val]), t('rs7.' + code));
      rsRows[code] = { row: row, fill: fill, mean: mean, val: val };
      rsBars.appendChild(row);
    });
    function update(animateLead) {
      var k = key(), choro = page.maps[k], n = choro.labels.length, f = page.formats[k];
      var isShare = st.ind === 'MB03' || st.ind === 'MB04';
      var unit = t('unit.' + k);
      leadBox.textContent = isShare ? tf('car.lead_' + st.ind, { mode: t('mode_long.' + st.mode) }) : t('car.lead_' + st.ind);
      clear(head);
      append(head, [el('span', { class: 'num', text: fmtSeries(f, page.study[k]) }),
        el('span', { class: 'unit', text: tf('car.headline_unit', { unit: unit }) })]);
      legendLabel.textContent = '';
      append(legendLabel, blockHead(tf('car.legend_label', { unit: unit }), 'model'));
      var hot = st.hover || st.sel;
      Object.keys(paths).forEach(function (id) {
        var g = GEM[id];
        paintGemeinde(paths[id], g, function () {
          var c = choro.classes[id]; return c === undefined ? TOK.palette.field : classColour(c, n); }, choro.no_value);
        paths[id].classList.toggle('hot', id === hot);
        paths[id].classList.toggle('dim', !!st.type && g.rs7 !== st.type);
      });
      var v = hot ? choro.values[hot] : null;
      clear(legendBox);
      legendBox.appendChild(histogramLegend(choro, unit, v));
      clear(noDataBox);
      noDataBox.appendChild(noDataLegend(choro.no_value_counts));
      if (hot) {
        ro.set(gemName(hot, choro.no_value), v === undefined || v === null ? '\u2013' : fmtSeries(f, v));
      } else { ro.set(t('common.hover_hint'), ''); }
      clear(rsHead);
      rsHead.appendChild(blockHead(t('car.rs7_label'), 'model'));
      var rs = page.rs7[k], study = page.study[k];
      var maxV = Math.max.apply(null, Object.keys(rs).map(function (c) { return rs[c]; }).concat([study])) * 1.12;
      var colour = isShare ? modeColour(st.mode) : TOK.palette.ink;
      Object.keys(rsRows).forEach(function (code) {
        var r = rsRows[code], value = rs[code];
        r.fill.style.background = colour;
        later(function () { r.fill.style.width = (100 * value / maxV) + '%'; }, 20);
        r.mean.style.left = (100 * study / maxV) + '%';
        r.mean.title = tf('car.mean_title', { value: fmtSeries(f, study) });
        r.val.textContent = fmtSeries(f, value);
        var g = hot ? GEM[hot] : null;
        r.row.classList.toggle('hot', (g && g.rs7 === code) || st.type === code);
        r.row.classList.toggle('dim', !!st.type && st.type !== code);
      });
    }
    update();
  }

  function pageDay(paper) {
    var page = PAGES.day;
    var st = state.day || (state.day = { hour: 7, mode: null, gem: null, playing: false });
    st.playing = false;
    paperHead(paper, page);
    lead(paper, 'day.lead');
    headline(paper, big(page.headline), 'day.headline_unit');
    var modes = page.modes;
    var legend = el('div', { class: 'legend-modes' });
    var chips = {};
    modes.forEach(function (m) {
      var chip = operable(el('span', { style: { cursor: 'pointer' }, onclick: function () { st.mode = st.mode === m ? null : m; update(); } },
        [el('span', { class: 'chip', style: { background: modeColour(m) } }), t('mode.' + m)]), t('mode.' + m));
      chips[m] = chip; legend.appendChild(chip);
    });
    var chartHead = el('div');
    paper.appendChild(chartHead);
    paper.appendChild(legend);
    var W = 560, H = 190, padL = 46, padB = 22, padT = 8;
    var chart = sv('svg', { class: 'chart', viewBox: '0 0 ' + W + ' ' + H, width: '100%', role: 'img',
      'aria-label': t('day.chart_aria') });
    paper.appendChild(chart);
    var hourBig = el('span', { class: 'hour-big' });
    var playBtn = el('button', { type: 'button', onclick: function () { togglePlay(); } });
    var slider = el('input', { type: 'range', min: page.hours[0], max: page.hours[page.hours.length - 1], step: 1,
      value: st.hour, 'aria-label': t('day.slider_aria'), oninput: function (e) { st.hour = +e.target.value; update(); } });
    paper.appendChild(el('div', { class: 'player' }, [playBtn, slider, hourBig]));
    var hourVals = el('div', { class: 'hourvals' });
    paper.appendChild(hourVals);
    paper.appendChild(el('div', { class: 'caption', text: tf('day.caption', { after: page.after_24h }) }));
    append(paper, residentsNote());
    var map = newMap({ aria: t('day.map_label'), onEmpty: function () { st.gem = null; update(); } });
    drawGemeinden(map.data, function () { return TOK.palette.field; }, { hover: function () {}, click: function (id) {
      st.gem = st.gem === id || !page.gemeinde[id] ? null : id; update(); } });
    var circles = {};
    Object.keys(page.gemeinde).forEach(function (id) {
      var g = GEM[id];
      if (!g) { return; }
      var c = sv('circle', { class: 'circle-mark', cx: g.cx, cy: g.cy, r: 0 });
      c.addEventListener('click', function (e) { e.stopPropagation(); st.gem = st.gem === id ? null : id; update(); });
      c.appendChild(sv('title', { text: g.name }));
      operable(c, g.name);
      map.marks.appendChild(c);
      circles[id] = c;
    });
    // chart scaffolding
    var x = function (h) { return padL + (h - page.hours[0]) / (page.hours[page.hours.length - 1] - page.hours[0]) * (W - padL - 8); };
    var late = sv('rect', { class: 'late', x: x(24), y: padT, width: W - 8 - x(24), height: H - padB - padT });
    chart.appendChild(late);
    var areasG = sv('g');
    chart.appendChild(areasG);
    var areaPaths = {};
    modes.slice().reverse().forEach(function (m) {
      var p = sv('path', { fill: modeColour(m), 'fill-opacity': 0.92 });
      areaPaths[m] = p; areasG.appendChild(p);
    });
    var cursor = sv('line', { class: 'cursor', x1: 0, x2: 0, y1: padT, y2: H - padB });
    chart.appendChild(cursor);
    chart.appendChild(sv('line', { class: 'axis', x1: padL, x2: W - 8, y1: H - padB, y2: H - padB }));
    [0, 6, 12, 18, 24, 29].forEach(function (h) {
      if (h < page.hours[0] || h > page.hours[page.hours.length - 1]) { return; }
      chart.appendChild(sv('text', { x: x(h), y: H - 6, 'text-anchor': 'middle', text: (h < 10 ? '0' : '') + h }));
    });
    var yLabel = sv('text', { x: 2, y: padT + 10 });
    chart.appendChild(yLabel);
    var clipId = 'dayclip';
    var clipRect = sv('rect', { x: 0, y: 0, width: state.seen.day ? W : 0, height: H });
    chart.appendChild(sv('clipPath', { id: clipId }, clipRect));
    areasG.setAttribute('clip-path', 'url(#' + clipId + ')');
    if (!state.seen.day && !REDUCED) {
      var t0 = null, dur = TOK.motion.playStepMs * 2;
      requestAnimationFrame(function grow(now) {
        if (t0 === null) { t0 = now; }
        var k = Math.min(1, (now - t0) / dur);
        clipRect.setAttribute('width', padL + k * (W - padL));
        if (k < 1) { requestAnimationFrame(grow); }
      });
    } else { clipRect.setAttribute('width', W); }
    var lastStack = null;
    function series() { return st.gem ? page.gemeinde[st.gem] : page.study; }
    function drawAreas(flat) {
      // flat: modes x hours, stacked in mode order
      var n = page.hours.length, ymax = 0, cum = new Array(n).fill(0), tops = [];
      modes.forEach(function (m, mi) {
        var top = [];
        for (var i = 0; i < n; i++) { cum[i] += flat[mi * n + i]; top.push(cum[i]); }
        tops.push(top);
      });
      ymax = Math.max.apply(null, cum.concat([1])) * 1.06;
      var y = function (v) { return H - padB - v / ymax * (H - padB - padT); };
      modes.forEach(function (m, mi) {
        var top = tops[mi], bottom = mi === 0 ? new Array(n).fill(0) : tops[mi - 1];
        var d = 'M' + page.hours.map(function (h, i) { return x(h).toFixed(1) + ' ' + y(top[i]).toFixed(1); }).join('L') +
          'L' + page.hours.slice().reverse().map(function (h, j) {
            var i = n - 1 - j; return x(h).toFixed(1) + ' ' + y(bottom[i]).toFixed(1); }).join('L') + 'Z';
        areaPaths[m].setAttribute('d', d);
      });
      yLabel.textContent = big(ymax / 1.06);
    }
    function update() {
      var s = series(), n = page.hours.length;
      var flat = [];
      modes.forEach(function (m) { flat = flat.concat(s[m]); });
      tween(lastStack, flat, drawAreas);
      lastStack = flat;
      modes.forEach(function (m) {
        areaPaths[m].setAttribute('fill-opacity', !st.mode || st.mode === m ? 0.92 : 0.18);
        chips[m].style.opacity = !st.mode || st.mode === m ? 1 : 0.45;
      });
      var hi = page.hours.indexOf(st.hour);
      cursor.setAttribute('transform', 'translate(' + x(st.hour) + ' 0)');
      slider.value = st.hour;
      var hh = st.hour % 24;
      hourBig.textContent = (hh < 10 ? '0' : '') + hh + ':00\u2013' + ((hh + 1) % 24 < 10 ? '0' : '') + ((hh + 1) % 24) + ':00' +
        (st.hour >= 24 ? ' ' + t('day.next_day') : '');
      playBtn.textContent = st.playing ? t('day.pause') : t('day.play');
      clear(chartHead);
      chartHead.appendChild(blockHead(st.gem ? tf('day.chart_label_gem', { name: GEM[st.gem].name }) : t('day.chart_label'), 'model'));
      clear(hourVals);
      modes.forEach(function (m) {
        var d = el('div', { style: { 'border-top-color': modeColour(m) } }, [t('mode.' + m), el('b', { text: num(s[m][hi], 0) })]);
        hourVals.appendChild(d);
      });
      Object.keys(circles).forEach(function (id) {
        var v = 0, series2 = page.gemeinde[id];
        (st.mode ? [st.mode] : modes).forEach(function (m) { v += series2[m][hi]; });
        circles[id].setAttribute('r', (page.radius_per_sqrt_trip * Math.sqrt(v)).toFixed(2));
        circles[id].classList.toggle('hot', id === st.gem);
      });
    }
    var ticker = null;  // the one running interval: pausing ends it at once, not at its next step
    function togglePlay() {
      st.playing = !st.playing;
      clearInterval(ticker);
      if (st.playing) {
        ticker = setInterval(function () {
          var i = page.hours.indexOf(st.hour);
          st.hour = page.hours[(i + 1) % page.hours.length];
          update();
        }, REDUCED ? TOK.motion.playStepMs * 2 : TOK.motion.playStepMs);
        state.timers.push(ticker);  // render() clears it when the page is left
      }
      update();
    }
    update();
  }

  function pageNetwork(paper) {
    var page = PAGES.network;
    // width: factor on the class widths (presentation only); colour: links coloured by volume class, off at first
    // because the two lowest ramp steps are faint as thin lines on the field
    var st = state.network || (state.network = { vehicle: 'car', group: null, width: 1, colour: false });
    paperHead(paper, page);
    lead(paper, 'network.lead');
    headline(paper, big(page.ts01[st.vehicle].total), 'network.headline_unit_' + st.vehicle);
    paper.appendChild(segmented([{ id: 'car', label: t('network.car') }, { id: 'truck', label: t('network.truck') }],
      st.vehicle, function (v) { st.vehicle = v; st.group = null; render(); }));
    var layers = page.layers[st.vehicle];
    paper.appendChild(blockHead(t('network.volume_label'), 'model'));
    function linkColour(i) { return st.colour ? classColour(i, layers.length) : TOK.palette.onField; }
    // the legend samples sit on a strip of the field colour, as the lines do on the map
    var legend = el('div', { class: 'bars' });
    var samples = layers.map(function (c) {
      var line = sv('line', { x1: 6, x2: 54, y1: 0, y2: 0, 'stroke-linecap': 'round' });
      var strip = sv('svg', { class: 'link-sample', width: 60, 'aria-hidden': 'true' }, [sv('rect', { x: 0, y: 0, width: 60, fill: TOK.palette.field }), line]);
      legend.appendChild(el('div', { class: 'bar-row', style: { cursor: 'default' } }, [
        el('span', { class: 'bar-name', text: c.hi === null ? tf('network.class_open', { lo: num(c.lo, 0) }) :
          tf('network.class', { lo: num(c.lo, 0), hi: num(c.hi, 0) }) }), strip,
        el('span', { class: 'bar-val', text: num(c.n, 0) })]));
      return { strip: strip, line: line };
    });
    paper.appendChild(legend);
    var widthValue = el('span', { class: 'ctl-val' });
    var slider = el('input', { type: 'range', min: 0.5, max: 4, step: 0.25, value: st.width, 'aria-label': t('network.width_label'),
      oninput: function () { st.width = Number(slider.value); styleLinks(); } });
    var tick = el('input', { type: 'checkbox', onchange: function () { st.colour = tick.checked; styleLinks(); } });
    tick.checked = st.colour;
    paper.appendChild(el('div', { class: 'map-ctl' }, [
      el('label', { class: 'ctl-width' }, [el('span', { text: t('network.width_label') }), slider, widthValue]),
      el('label', { class: 'ctl-colour' }, [tick, el('span', { text: t('network.colour_label') })])]));
    paper.appendChild(el('div', { class: 'caption', text: tf('network.below', { n: page.counts[st.vehicle].below,
      lo: num(layers[0].lo, 0), total: page.counts[st.vehicle].total }) }));
    paper.appendChild(blockHead(t('network.groups_label'), 'model'));
    var bars = el('div', { class: 'bars' });
    paper.appendChild(bars);
    var groups = page.ts01[st.vehicle].groups;
    var maxV = Math.max.apply(null, page.groups.map(function (g) { return groups[g]; })) * 1.05;
    var rows = {};
    page.groups.forEach(function (g) {
      var fill = el('div', { class: 'bar-fill', style: { width: '0%', background: TOK.palette.ink } });
      var row = operable(el('div', { class: 'bar-row', onclick: function () { st.group = st.group === g ? null : g; update(); } }, [
        el('span', { class: 'bar-name', text: t('group.' + g) }), el('div', { class: 'bar-track' }, fill),
        el('span', { class: 'bar-val', text: big(groups[g]) })]), t('group.' + g));
      rows[g] = row; bars.appendChild(row);
      later(function () { fill.style.width = (100 * groups[g] / maxV) + '%'; }, 30);
    });
    var ts03Key = page.ts03.road_types.length === 0 ? 'network.ts03_none' : page.ts03.road_types.length === 1 ? 'network.ts03' : 'network.ts03_many';
    paper.appendChild(el('div', { class: 'caption', text: tf(ts03Key,
      { index: num(page.ts03.congestion_index,
      page.ts03.decimals.index), speed: num(page.ts03.speed_kmh, page.ts03.decimals.speed), types: page.ts03.road_types.join(', ') }) }));
    paper.appendChild(el('div', { class: 'box' }, [el('div', { class: 'label', text: t('network.missing_title') }),
      el('ul', {}, [el('li', { text: t('network.missing_lgv') }), el('li', { text: t('network.missing_bus') }),
        el('li', { text: t('network.missing_hgv') })].concat(page.known_defects.map(function (d) { return el('li', { text: t(d.key) }); })))]));
    paper.appendChild(el('div', { class: 'caption', text: tf('network.caption', { sample: num(page.sample_size, 2), end: page.day_end,
      other: page.other_classes.join(', ') || '\u2013' }) }));
    var map = newMap({ aria: t('network.map_label'), onEmpty: function () { st.group = null; update(); } });
    drawGemeinden(map.data, function () { return TOK.palette.field; }, { hover: function () {}, click: function () {} });
    var linkPaths = [];
    layers.forEach(function (c, i) {
      Object.keys(c.paths).forEach(function (g) {
        var p = sv('path', { class: 'link', d: c.paths[g], 'data-group': g, 'data-class': i, style: { '--w': c.width } });
        linkPaths.push(p); map.marks.appendChild(p);
      });
    });
    /* Width slider and colour tick: only how the classes are drawn changes, never which link is in which class. */
    function styleLinks() {
      map.svg.style.setProperty('--lw', st.width);
      widthValue.textContent = '\u00d7\u00a0' + num(st.width, 2);
      linkPaths.forEach(function (p) { p.style.stroke = linkColour(Number(p.getAttribute('data-class'))); });
      layers.forEach(function (c, i) {
        var w = Math.max(1, c.width * 1.4) * st.width, h = Math.ceil(w) + 6;
        samples[i].strip.setAttribute('height', h);
        samples[i].strip.firstChild.setAttribute('height', h);
        samples[i].line.setAttribute('y1', h / 2); samples[i].line.setAttribute('y2', h / 2);
        samples[i].line.setAttribute('stroke-width', w);
        samples[i].line.setAttribute('stroke', linkColour(i));
      });
    }
    styleLinks();
    function update() {
      linkPaths.forEach(function (p) {
        p.style.opacity = !st.group || p.getAttribute('data-group') === st.group ? 1 : 0.12;
      });
      Object.keys(rows).forEach(function (g) {
        rows[g].classList.toggle('hot', g === st.group);
        rows[g].classList.toggle('dim', !!st.group && g !== st.group);
      });
    }
    update();
  }

  function pageForm(paper) {
    var page = PAGES.form;
    var st = state.form || (state.form = { view: 'rel', rel: page.relations[0].id, hover: null, sel: null,
      ind: { key: page.indicator_keys[0], hover: null, sel: null, type: null } });
    var rel = page.relations.filter(function (r) { return r.id === st.rel; })[0];
    paperHead(paper, page);
    paper.appendChild(segmented([{ id: 'rel', label: t('form.view_rel') }, { id: 'ind', label: t('form.view_ind') }], st.view,
      function (v) { st.view = v; render(); }));
    if (st.view === 'ind') {
      lead(paper, 'form.lead_ind');
      seriesView(paper, { keys: page.indicator_keys, series: page.indicators, formats: page.formats, st: st.ind,
        captionKey: 'form.caption_ind', aria: t('form.map_label_ind'), residentsNote: true });
      return;
    }
    lead(paper, 'form.lead');
    paper.appendChild(segmented(page.relations.map(function (r) { return { id: r.id, label: t('rel.' + r.id) }; }), st.rel,
      function (id) { st.rel = id; render(); }));
    var head = el('div', { class: 'headline reveal-p' }, [
      el('span', { class: 'num', text: '\u03c1 = ' + signed(rel.rho, 2) }),
      el('span', { class: 'unit', text: tf('form.rho_unit', { n: rel.n, expected: t('form.expected_' + (rel.expected_sign === '-' ? 'minus' : 'plus')) }) })]);
    paper.appendChild(head);
    paper.appendChild(blockHead(tf('form.scatter_label', { x: indLabel(rel.x), y: indLabel(rel.y) }), 'model'));
    var W = 560, H = 300, padL = 48, padB = 34, padT = 10, padR = 12;
    var chart = sv('svg', { class: 'chart', viewBox: '0 0 ' + W + ' ' + H, width: '100%', role: 'img',
      'aria-label': tf('form.scatter_label', { x: indLabel(rel.x), y: indLabel(rel.y) }) });
    paper.appendChild(chart);
    var ro = readout();
    paper.appendChild(ro.node);
    paper.appendChild(el('div', { class: 'caption', text: t('form.caption') }));
    append(paper, residentsNote());
    var xs = page.values[rel.x], ys = page.values[rel.y];
    var ids = Object.keys(xs).filter(function (id) { return ys[id] !== undefined; });
    var xv = ids.map(function (id) { return xs[id]; }), yv = ids.map(function (id) { return ys[id]; });
    var logX = rel.log_x;
    /* labels show the once-rounded values of the package; xs/ys (one decimal finer) only place the dots */
    var xl = page.labels[rel.x], yl = page.labels[rel.y];
    var ends = function (m, f) { return f.apply(null, ids.map(function (id) { return m[id]; })); };
    var fx = function (v) { return logX ? Math.log10(Math.max(v, 0.01)) : v; };
    var xmin = Math.min.apply(null, xv.map(fx)), xmax = Math.max.apply(null, xv.map(fx));
    var ymin = Math.min.apply(null, yv), ymax = Math.max.apply(null, yv);
    var X = function (v) { return padL + (fx(v) - xmin) / (xmax - xmin || 1) * (W - padL - padR); };
    var Y = function (v) { return H - padB - (v - ymin) / (ymax - ymin || 1) * (H - padB - padT); };
    chart.appendChild(sv('line', { class: 'axis', x1: padL, x2: W - padR, y1: H - padB, y2: H - padB }));
    chart.appendChild(sv('line', { class: 'axis', x1: padL, x2: padL, y1: padT, y2: H - padB }));
    chart.appendChild(sv('text', { x: padL, y: H - padB + 16, text: num(ends(xl, Math.min), page.decimals[rel.x]) }));
    chart.appendChild(sv('text', { x: W - padR, y: H - padB + 16, 'text-anchor': 'end', text: num(ends(xl, Math.max), page.decimals[rel.x]) }));
    chart.appendChild(sv('text', { x: (padL + W) / 2, y: H - 4, 'text-anchor': 'middle', text: t('unit.' + rel.x) + (logX ? ' (' + t('form.log') + ')' : '') }));
    chart.appendChild(sv('text', { x: padL - 6, y: padT + 10, 'text-anchor': 'end', text: num(ends(yl, Math.max), page.decimals[rel.y]) }));
    chart.appendChild(sv('text', { x: padL - 6, y: H - padB, 'text-anchor': 'end', text: num(ends(yl, Math.min), page.decimals[rel.y]) }));
    chart.appendChild(sv('text', { x: padL + 6, y: padT + 10, text: t('unit.' + rel.y) }));
    var dots = {};
    ids.forEach(function (id) {
      var c = sv('circle', { class: 'dot', cx: X(xs[id]).toFixed(1), cy: Y(ys[id]).toFixed(1), r: 4.5 });
      c.addEventListener('mouseenter', function () { st.hover = id; update(); });
      c.addEventListener('mouseleave', function () { st.hover = null; update(); });
      c.addEventListener('click', function () { st.sel = st.sel === id ? null : id; update(); });
      operable(c, GEM[id] ? GEM[id].name : id);
      chart.appendChild(c); dots[id] = c;
    });
    var choro = page.maps[rel.x], n = choro.labels.length;
    var map = newMap({ aria: t('form.map_label'), onEmpty: function () { st.sel = null; update(); } });
    var paths = drawGemeinden(map.data, function (g) {
      var c = choro.classes[g.id]; return c === undefined ? TOK.palette.field : classColour(c, n);
    }, { hover: function (id) { st.hover = id; update(); }, click: function (id) { st.sel = st.sel === id ? null : id; update(); } },
    choro.no_value);
    paper.insertBefore(noDataLegend(choro.no_value_counts), ro.node);
    function update() {
      var hot = st.hover || st.sel;
      ids.forEach(function (id) {
        dots[id].classList.toggle('hot', id === hot);
        dots[id].classList.toggle('dim', !!hot && id !== hot);
      });
      if (hot && dots[hot]) { chart.appendChild(dots[hot]); }
      Object.keys(paths).forEach(function (id) { paths[id].classList.toggle('hot', id === hot); });
      if (hot && xs[hot] !== undefined) {
        ro.set(gemName(hot, choro.no_value), num(xl[hot], page.decimals[rel.x]) + ' \u00b7 ' + num(yl[hot], page.decimals[rel.y]));
      } else if (hot) { ro.set(gemName(hot, choro.no_value), '\u2013'); } else { ro.set(t('common.hover_hint'), ''); }
    }
    update();
  }

  /* One series selector with its map: headline, histogram legend, no-value legend, readout and the bars by
     settlement type (the car page pattern for any set of series of the package). cfg: keys, series
     ({key: {map, rs7, study}}), formats, st (state: key, hover, sel, type), captionKey, aria, headline (default true). */
  function seriesView(paper, cfg) {
    var st = cfg.st;
    if (cfg.keys.indexOf(st.key) < 0) { st.key = cfg.keys[0]; }
    if (cfg.keys.length > 1) {
      paper.appendChild(segmented(cfg.keys.map(function (k) { return { id: k, label: indLabel(k) }; }), st.key,
        function (k) { st.key = k; render(true); }));
    }
    var s = cfg.series[st.key], f = cfg.formats[st.key], choro = s.map, n = choro.labels.length;
    var unit = t('unit.' + st.key);
    if (cfg.headline !== false) {
      paper.appendChild(el('div', { class: 'headline reveal-p' }, [el('span', { class: 'num', text: fmtSeries(f, s.study) }),
        el('span', { class: 'unit', text: tf('common.series_headline', { name: indLabel(st.key), unit: unit }) })]));
    }
    paper.appendChild(blockHead(tf('common.legend_label', { unit: unit }), 'model'));
    var legendBox = el('div');
    paper.appendChild(legendBox);
    paper.appendChild(noDataLegend(choro.no_value_counts));
    var ro = readout();
    paper.appendChild(ro.node);
    paper.appendChild(blockHead(t('car.rs7_label'), 'model'));
    var rsBars = el('div', { class: 'bars' });
    paper.appendChild(rsBars);
    if (cfg.captionKey) { paper.appendChild(el('div', { class: 'caption', text: t(cfg.captionKey) })); }
    if (cfg.residentsNote) { append(paper, residentsNote()); }
    var map = newMap({ aria: cfg.aria || '', onEmpty: function () { st.sel = null; st.type = null; update(); } });
    var paths = drawGemeinden(map.data, function (g) {
      var c = choro.classes[g.id]; return c === undefined ? TOK.palette.field : classColour(c, n);
    }, { hover: function (id) { st.hover = id; update(); },
      click: function (id) { st.sel = st.sel === id ? null : id; st.type = null; update(); } }, choro.no_value);
    var rows = {};
    var maxV = Math.max.apply(null, Object.keys(s.rs7).map(function (c) { return s.rs7[c]; }).concat([s.study])) * 1.12;
    Object.keys(s.rs7).sort().forEach(function (code) {
      var fill = el('div', { class: 'bar-fill', style: { width: '0%', background: TOK.palette.ink } });
      var mean = el('div', { class: 'bar-mean', style: { left: (100 * s.study / maxV) + '%' },
        title: tf('car.mean_title', { value: fmtSeries(f, s.study) }) });
      var row = operable(el('div', { class: 'bar-row', onclick: function () { st.type = st.type === code ? null : code; st.sel = null; update(); } },
        [el('span', { class: 'bar-name', text: t('rs7.' + code) }), el('div', { class: 'bar-track' }, [fill, mean]),
          el('span', { class: 'bar-val', text: fmtSeries(f, s.rs7[code]) })]), t('rs7.' + code));
      rows[code] = row;
      rsBars.appendChild(row);
      later(function () { fill.style.width = (100 * s.rs7[code] / maxV) + '%'; }, 20);
    });
    function update() {
      var hot = st.hover || st.sel;
      Object.keys(paths).forEach(function (id) {
        paths[id].classList.toggle('hot', id === hot);
        paths[id].classList.toggle('dim', !!st.type && GEM[id].rs7 !== st.type);
      });
      var v = hot ? choro.values[hot] : null;
      clear(legendBox);
      legendBox.appendChild(histogramLegend(choro, unit, v));
      if (hot) { ro.set(gemName(hot, choro.no_value), v === undefined || v === null ? '\u2013' : fmtSeries(f, v)); }
      else { ro.set(t('common.hover_hint'), ''); }
      Object.keys(rows).forEach(function (code) {
        var g = hot ? GEM[hot] : null;
        rows[code].classList.toggle('hot', (g && g.rs7 === code) || st.type === code);
        rows[code].classList.toggle('dim', !!st.type && st.type !== code);
      });
    }
    update();
  }

  /* A stacked bar of mode shares (percent values made in Python), each segment labelled when wide enough. */
  function shareStack(shares, modes) {
    var stack = el('div', { class: 'stack' });
    modes.forEach(function (m) {
      var v = shares[m] || 0;
      var seg = el('div', { class: 's', style: { 'flex-basis': '0%', background: modeColour(m) }, title: t('mode.' + m) + ' ' + pct(v) });
      stack.appendChild(seg);
      later(function () { seg.style.flexBasis = v + '%'; seg.textContent = v >= 7 ? num(v, 0) : ''; }, 30);
    });
    return stack;
  }

  function modeLegend(modes) {
    var legend = el('div', { class: 'legend-modes' });
    modes.forEach(function (m) {
      legend.appendChild(el('span', {}, [el('span', { class: 'chip', style: { background: modeColour(m) } }), t('mode.' + m)]));
    });
    return legend;
  }

  /* The known defect of the indicator stage's resident set, under every caption of an affected quantity. */
  function residentsNote() {
    return A.settings.residents_excluded ? el('div', { class: 'caption note', text: tf('common.residents_note',
      { n: A.settings.residents_excluded }) }) : null;
  }

  function pageGroups(paper) {
    var page = PAGES.groups;
    var st = state.groups || (state.groups = { dim: page.dimensions[0].id, fig: page.figures[0], sel: null });
    paperHead(paper, page);
    lead(paper, 'groups.lead');
    headline(paper, num(page.whole.figures[page.figures[0]], page.decimals[page.figures[0]]), 'groups.headline_unit');
    paper.appendChild(segmented(page.dimensions.map(function (d) { return { id: d.id, label: t('grp_dim.' + d.id) }; }), st.dim,
      function (id) { st.dim = id; st.sel = null; render(); }));
    var dim = page.dimensions.filter(function (d) { return d.id === st.dim; })[0];
    var modes = page.modes.concat(['other']);
    paper.appendChild(blockHead(t('groups.bars_label'), 'model', modeLegend(page.modes)));
    var bars = el('div', { class: 'bars reveal-p' });
    paper.appendChild(bars);
    var rowNodes = {};
    function addRow(id, name, shares, low) {
      var body = low ? el('div', { class: 'stack low', text: t('common.flag_low') }) : shareStack(shares, modes);
      var row = operable(el('div', { class: 'stack-row', onclick: function () {
        if (id === '__all') { return; }
        st.sel = st.sel === id ? null : id; update(); } }, [el('span', { class: 'bar-name', text: name }), body]), name);
      rowNodes[id] = row;
      bars.appendChild(row);
    }
    addRow('__all', t('common.whole_area'), page.whole.shares, false);
    dim.values.forEach(function (c) { addRow(c.value, t('grp.' + dim.id + '.' + c.value), c.shares, c.low); });
    paper.appendChild(el('hr', { class: 'rule' }));
    paper.appendChild(segmented(page.figures.map(function (k) { return { id: k, label: indLabel(k) }; }), st.fig,
      function (k) { st.fig = k; render(true); }));
    var head = [t('groups.col_group')].concat(page.figures.map(function (k) { return indLabel(k); })).concat([t('groups.col_persons')]);
    var tableRows = [{ cells: [t('common.whole_area')].concat(page.figures.map(function (k) {
      return num(page.whole.figures[k], page.decimals[k]); })).concat(['']) }];
    dim.values.forEach(function (c) {
      tableRows.push({ cells: [t('grp.' + dim.id + '.' + c.value)].concat(page.figures.map(function (k) {
        return c.low ? '\u2013' : num(c.figures[k], page.decimals[k]); })).concat([c.persons === null ? '\u2013' : num(c.persons, 0)]) });
    });
    var numeric = [false].concat(page.figures.map(function () { return true; })).concat([true]);
    var groupTable = table(head, tableRows, { numeric: numeric });
    paper.appendChild(groupTable);
    // table rows in the order of tableRows: the whole area first, then one per group value
    var tableNodes = {};
    var trs = groupTable.querySelectorAll('tbody tr');
    dim.values.forEach(function (c, i) { tableNodes[c.value] = trs[i + 1]; });
    paper.appendChild(el('div', { class: 'caption', text: t('groups.caption_' + dim.id) + ' ' + t('groups.caption') +
      (page.low_cells ? ' ' + tf('groups.low', { n: page.low_cells }) : '') }));
    append(paper, residentsNote());
    // field: the chosen figure per group value as white bars, the whole area as a dashed line
    var wrap = document.getElementById('map-wrap');
    clear(wrap);
    var W = 600, H = 900, left = 210, right = W - 70, top = 120;
    var svg = sv('svg', { class: 'field-chart', viewBox: '0 0 ' + W + ' ' + H, preserveAspectRatio: 'xMidYMid meet', role: 'img',
      'aria-label': indLabel(st.fig) });
    wrap.appendChild(svg);
    svg.appendChild(sv('text', { x: 40, y: 40, class: 'field-title', text: indLabel(st.fig).toUpperCase() }));
    svg.appendChild(sv('text', { x: 40, y: 64, text: t('grp_dim.' + dim.id) + ' \u00b7 ' + t('unit.' + st.fig) }));
    var values = dim.values.filter(function (c) { return !c.low; }).map(function (c) { return c.figures[st.fig]; });
    var whole = page.whole.figures[st.fig];
    var maxV = Math.max.apply(null, values.concat([whole])) * 1.08 || 1;
    var rowH = Math.min(70, (H - top - 60) / dim.values.length);
    var X = function (v) { return left + v / maxV * (right - left); };
    var marks = {};
    dim.values.forEach(function (c, i) {
      var y = top + i * rowH;
      var g = sv('g', { class: 'grp' + (c.value === st.sel ? ' hot' : '') });
      g.appendChild(sv('text', { x: left - 12, y: y + rowH * 0.45 + 5, 'text-anchor': 'end', text: t('grp.' + dim.id + '.' + c.value) }));
      if (c.low) {
        g.appendChild(sv('text', { x: left, y: y + rowH * 0.45 + 5, text: t('common.flag_low') }));
      } else {
        var bar = sv('rect', { class: 'bar', x: left, y: y + rowH * 0.15, height: rowH * 0.6, width: 0 });
        g.appendChild(bar);
        g.appendChild(sv('text', { x: X(c.figures[st.fig]) + 8, y: y + rowH * 0.45 + 5, text: num(c.figures[st.fig], page.decimals[st.fig]) }));
        later(function () { bar.setAttribute('width', Math.max(0, X(c.figures[st.fig]) - left)); }, 30);
      }
      g.addEventListener('click', function () { st.sel = st.sel === c.value ? null : c.value; update(); });
      operable(g, t('grp.' + dim.id + '.' + c.value));
      svg.appendChild(g);
      marks[c.value] = g;
    });
    var yEnd = top + dim.values.length * rowH;
    svg.appendChild(sv('line', { x1: X(whole), x2: X(whole), y1: top - 10, y2: yEnd, 'stroke-dasharray': '5 4' }));
    svg.appendChild(sv('text', { x: X(whole), y: yEnd + 22, 'text-anchor': 'middle',
      text: tf('groups.whole_mark', { value: num(whole, page.decimals[st.fig]) }) }));
    function update() {
      Object.keys(rowNodes).forEach(function (id) {
        rowNodes[id].classList.toggle('hot', id === st.sel);
        rowNodes[id].classList.toggle('dim', !!st.sel && id !== st.sel && id !== '__all');
      });
      Object.keys(marks).forEach(function (id) {
        marks[id].classList.toggle('hot', id === st.sel);
        marks[id].classList.toggle('dim', !!st.sel && id !== st.sel);
      });
      Object.keys(tableNodes).forEach(function (id) { tableNodes[id].classList.toggle('hot', id === st.sel); });
    }
    update();
  }

  function pageClimate(paper) {
    var page = PAGES.climate, fl = page.fleet, em = page.emissions;
    var computed = em.state === 'computed';
    var st = state.climate || (state.climate = { key: computed ? em.map_series : fl.keys[0], hover: null, sel: null, type: null });
    paperHead(paper, page);
    lead(paper, 'climate.lead');
    if (computed) {
      var co2 = em.totals.filter(function (r) { return r.id === 'CI01'; })[0];
      headline(paper, num(co2.value, co2.decimals), 'climate.headline_unit_co2');
    } else {
      headline(paper, num(fl.ci13.total, 0), 'climate.headline_unit_fleet');
    }
    var keys = (computed ? [em.map_series] : []).concat(fl.keys);
    var series = {}, formats = {};
    fl.keys.forEach(function (k) { series[k] = fl.series[k]; formats[k] = fl.formats[k]; });
    if (computed) { series[em.map_series] = em.map; formats[em.map_series] = em.format; }
    if (computed && em.method.cordon_corrected) {
      paper.appendChild(el('div', { class: 'box' }, [el('div', { class: 'label', text: t('climate.corrected_title') }),
        el('p', { text: t('climate.corrected_cordon') })]));
    } else if (computed) {
      paper.appendChild(el('div', { class: 'box warn' }, [el('div', { class: 'label', text: t('climate.warn_title') }),
        el('p', { text: t('climate.warn_cordon') })]));
    }
    seriesView(paper, { keys: keys, series: series, formats: formats, st: st,
      captionKey: computed ? 'climate.map_caption' : 'climate.map_caption_fleet',
      aria: t('climate.map_label'), headline: false, residentsNote: true });
    paper.appendChild(el('hr', { class: 'rule' }));
    paper.appendChild(blockHead(t('climate.emissions_label'), 'model'));
    if (!computed) {
      paper.appendChild(el('div', { class: 'box' }, [el('div', { class: 'label', text: t('climate.pending_title') }),
        el('p', { text: t(em.reason_key) })]));
    } else {
      var facts = el('div', { class: 'facts three' });
      em.totals.forEach(function (r) {
        facts.appendChild(el('div', { class: 'fact' }, [el('div', { class: 'v', text: num(r.value, r.decimals) }),
          el('div', { class: 'k', text: t('climate.fact_' + r.id) + ' \u00b7 ' + t(r.unit_key) }),
          el('div', { class: 'k soft', text: t('climate.coverage_' + r.coverage) })]));
      });
      paper.appendChild(facts);
      paper.appendChild(table([t('climate.col_pollutant'), t('climate.col_kg_day'), t('climate.col_g_resident'), t('climate.col_territory')],
        em.pollutants.map(function (p) {
          return { cells: [t('pollutant.' + p.pollutant), num(p.kg_day, p.decimals.kg), num(p.g_resident_day, p.decimals.g),
            num(p.territory_kg_day, p.decimals.kg)] };
        }), { numeric: [false, true, true, true] }));
      paper.appendChild(el('div', { class: 'caption', text: t('climate.pollutant_caption') + (em.not_reported.length ?
        ' ' + tf('climate.not_reported', { names: em.not_reported.map(function (p) { return t('pollutant.' + p); }).join(', ') }) : '') }));
      paper.appendChild(table([t('climate.col_technology'), t('climate.col_mwh_day')], em.by_technology.map(function (r) {
        return { cells: [t('tech.' + r.technology), num(r.mwh_day, r.decimals)] }; }), { numeric: [false, true] }));
      paper.appendChild(el('div', { class: 'caption', text: tf('climate.method', { method: em.method.computation_method,
        tables: em.method.hbefa_case.join('; '), territory: num(em.coverage.territory_share_pct, em.coverage.decimals),
        after: em.coverage.after_24h_share_pct === null ? '\u2013' : num(em.coverage.after_24h_share_pct, em.coverage.decimals) }) }));
      paper.appendChild(el('div', { class: 'box' }, [el('div', { class: 'label', text: t('climate.caveat_title') }), el('ul', {},
        ['climate.caveat_reference', 'climate.caveat_method', 'climate.caveat_fleet', 'climate.caveat_excluded',
          'climate.caveat_coldstart', 'climate.caveat_coverage'].map(function (k) { return el('li', { text: t(k) }); })
          .concat([el('li', { text: em.method.excluded_types === null ? t('climate.excluded_unknown') :
            tf('climate.excluded_types', { types: em.method.excluded_types.join(', ') || '\u2013' }) })]))]));
    }
    paper.appendChild(el('hr', { class: 'rule' }));
    paper.appendChild(blockHead(t('climate.fleet_label'), 'model'));
    paper.appendChild(el('div', { class: 'caption', text: tf('climate.ci11_split', { bev: pct(fl.ci11_split.bev, fl.formats.CI11.decimals),
      phev: pct(fl.ci11_split.phev, fl.formats.CI11.decimals) }) }));
    var m = fl.ci13, euros = m.euros;
    paper.appendChild(table([t('climate.col_energy')].concat(euros.map(function (e) { return t('euro.' + e); })).concat([t('climate.col_sum')]),
      m.energies.map(function (x) {
        return { cells: [t('energy.' + x)].concat(euros.map(function (e) { return m.matrix[x][e] ? num(m.matrix[x][e], 0) : '\u2013'; }))
          .concat([num(m.row_totals[x], 0)]) };
      }), { numeric: [false].concat(euros.map(function () { return true; })).concat([true]) }));
    paper.appendChild(el('div', { class: 'caption', text: tf('climate.fleet_caption', { total: m.total }) }));
  }

  function pageAbout(paper) {
    var page = PAGES.about, v = page.validation;
    paperHead(paper, page);
    lead(paper, 'about.lead');
    paper.appendChild(el('div', { class: 'about' }, [el('div', { class: 'label', text: t('about.method_label') })].concat(
      ['about.method_1', 'about.method_2', 'about.method_3', 'about.method_4', 'about.method_5'].map(function (k) {
        return el('p', { text: t(k) }); }))));
    var grid = el('div', { class: 'two' });
    grid.appendChild(el('div', { class: 'box' }, [el('div', { class: 'label', text: t('about.has_title') }), el('ul', {},
      ['about.has_1', 'about.has_2', 'about.has_3', 'about.has_4'].map(function (k) { return el('li', { text: t(k) }); }))]));
    grid.appendChild(el('div', { class: 'box' }, [el('div', { class: 'label', text: t('about.lacks_title') }), el('ul', {},
      ['about.lacks_lgv', 'about.lacks_bus', 'about.lacks_hgv', 'about.lacks_pt', 'about.lacks_seed', 'about.lacks_status']
        .map(function (k) { return el('li', { text: t(k) }); }))]));
    paper.appendChild(grid);
    if (page.residents_excluded) {
      paper.appendChild(el('div', { class: 'caption note', text: tf('about.known_defect', { n: page.residents_excluded }) }));
    }
    paper.appendChild(blockHead(t('about.validation_label')));
    paper.appendChild(el('p', { class: 'lead small-lead', text: tf('about.validation', { total: v.total }) }));
    paper.appendChild(el('ul', { class: 'roles' }, ['independent', 'partial', 'fit', 'model'].map(function (r) {
      return el('li', {}, [el('b', { text: num(v.by_role[r], 0) }), ' ' + t('kind.' + r) + ' \u00b7 ' + t('about.role_' + r)]); })));
    paper.appendChild(el('div', { class: 'caption', text: t('about.validation_note') }));
    paper.appendChild(blockHead(t('about.sources_label')));
    paper.appendChild(table([t('about.col_source'), t('about.col_provider'), t('about.col_vintage'), t('about.col_licence')],
      page.sources.map(function (r) { return { cells: [r.title || r.id, r.provider || '\u2013', r.vintage || '\u2013', r.licence || '\u2013'] }; })));
    paper.appendChild(el('div', { class: 'caption', text: t('about.sources_caption') }));
    var pv = page.provenance;
    paper.appendChild(blockHead(t('about.provenance_label')));
    paper.appendChild(el('div', { class: 'caption' }, [tf('about.provenance', { run: pv.run_id,
      bs: (pv.simulation_commits['eqasim-bs'] || '').slice(0, 8), java: (pv.simulation_commits['eqasim-java-bs'] || '').slice(0, 8),
      indicators: pv.indicator_manifest, builder: pv.builder_commit.slice(0, 12), built: pv.built })]));
    var map = newMap({ aria: t('about.map_label') });
    drawGemeinden(map.data, function (g) { return g.residents > 0 ? rampColour(1) : TOK.palette.field; },
      { hover: function () {}, click: function () {} });
  }

  // ======================================================================================
  // Modeller pages (German only)
  // ======================================================================================

  function table(head, rows, opts) {
    opts = opts || {};
    var tbl = el('table', { class: 't' });
    tbl.appendChild(el('thead', {}, el('tr', {}, head.map(function (h, i) {
      return el('th', { class: opts.numeric && opts.numeric[i] ? 'n' : null, text: h }); }))));
    var body = el('tbody');
    rows.forEach(function (r) {
      body.appendChild(el('tr', { class: r.cls || null }, r.cells.map(function (c, i) {
        return el('td', { class: opts.numeric && opts.numeric[i] ? 'n' : null }, typeof c === 'object' ? c : String(c)); })));
    });
    tbl.appendChild(body);
    return tbl;
  }

  function devCell(delta, d, suffix) {
    return el('span', { class: delta < 0 ? 'dev-below' : delta > 0 ? 'dev-above' : '', text: signed(delta, d) + (suffix || '') });
  }

  function kreisDots(rows, decimals, unit) {
    // observed (hollow) and model (filled) per district on one axis
    var W = 520, rowH = 18, padL = 140, H = rows.length * rowH + 22;
    var vals = [];
    rows.forEach(function (r) { vals.push(r.model, r.reference); });
    var lo = Math.min.apply(null, vals), hi = Math.max.apply(null, vals), pad = (hi - lo) * 0.08 || 1;
    lo -= pad; hi += pad;
    var X = function (v) { return padL + (v - lo) / (hi - lo) * (W - padL - 50); };
    var svg = sv('svg', { class: 'chart', viewBox: '0 0 ' + W + ' ' + H, width: '100%' });
    rows.forEach(function (r, i) {
      var y = 12 + i * rowH;
      svg.appendChild(sv('text', { x: 0, y: y + 4, class: 'ink', text: t('kreis.' + r.kreis) }));
      svg.appendChild(sv('line', { class: 'axis', x1: X(r.reference), x2: X(r.model), y1: y, y2: y }));
      svg.appendChild(sv('circle', { class: 'obs', cx: X(r.reference), cy: y, r: 4.5 }));
      svg.appendChild(sv('circle', { class: 'mod', cx: X(r.model), cy: y, r: 4.5 }));
      svg.appendChild(sv('text', { x: W - 46, y: y + 4, text: signed(r.delta, decimals) }));
    });
    svg.appendChild(sv('text', { x: padL, y: H - 2, text: num(lo, decimals) + ' ' + unit }));
    svg.appendChild(sv('text', { x: W - 50, y: H - 2, 'text-anchor': 'end', text: num(hi, decimals) + ' ' + unit }));
    return svg;
  }

  function obsModelLegend() {
    function dot(filled) {
      return sv('svg', { width: 12, height: 12, 'aria-hidden': 'true', style: { 'vertical-align': '-1px', 'margin-right': '5px' } },
        sv('circle', { cx: 6, cy: 6, r: 4.5, fill: filled ? TOK.palette.ink : TOK.palette.paper,
          stroke: filled ? 'none' : TOK.palette.inkSecondary, 'stroke-width': 1.5 }));
    }
    return el('div', { class: 'legend-modes small' }, [el('span', {}, [dot(false), t('pro.common.observed')]),
      el('span', {}, [dot(true), t('pro.common.model')])]);
  }

  function pageRun(paper) {
    var page = PAGES.run, conv = page.convergence, led = page.ledger, rt = page.runtime, term = page.termination;
    paperHead(paper, page);
    lead(paper, 'pro.run.lead');
    var grid = el('div', { class: 'pro-grid' });
    paper.appendChild(grid);
    // run card
    var card = el('div');
    card.appendChild(blockHead(t('pro.run.card_label')));
    card.appendChild(table([t('pro.common.item'), t('pro.common.value')], page.card.map(function (r) {
      return { cells: [t(r.label_key), tf(r.key, r.params)] }; })));
    card.appendChild(blockHead(t('pro.run.synthesis_label')));
    card.appendChild(table([t('pro.common.field'), t('pro.common.value')], page.synthesis.fields.map(function (f) {
      return { cells: [f.name, f.value] }; })));
    card.appendChild(el('div', { class: 'caption', text: tf('pro.run.synthesis_caption', { file: page.synthesis.file }) }));
    grid.appendChild(card);
    var agents = el('div');
    agents.appendChild(blockHead(t('pro.run.agents_label')));
    agents.appendChild(table([t('pro.common.subpop'), t('pro.common.persons')], Object.keys(page.agents).map(function (k) {
      return { cells: [t('pro.subpop.' + k), num(page.agents[k], 0)] }; }), { numeric: [false, true] }));
    agents.appendChild(blockHead(t('pro.run.strategies_label')));
    agents.appendChild(table([t('pro.common.subpop'), t('pro.common.strategy'), t('pro.common.weight')], page.strategies.map(function (s) {
      return { cells: [t('pro.subpop.' + s.subpopulation), t('pro.strategy.' + s.strategy), num(s.weight, 2)] }; }),
      { numeric: [false, false, true] }));
    agents.appendChild(blockHead(t('pro.run.runtime_label')));
    var its = rt.iterations;
    agents.appendChild(lineChart(its, [{ values: rt.mobsim_min, cls: 'ref' }, { values: rt.total_min, cls: 'model' }],
      { ticks: [its[0], Math.round(its[its.length - 1] / 2), its[its.length - 1]], decimals: 0 }));
    agents.appendChild(el('div', { class: 'caption', text: tf('pro.run.runtime_caption', { median: num(rt.median_min, 1),
      sum: num(rt.sum_hours, 1), missing: rt.missing }) }));
    grid.appendChild(agents);
    // termination indicator per mode against its threshold (stability, not validation)
    var termBox = el('div', { class: 'wide' });
    termBox.appendChild(blockHead(t('pro.run.termination_label'), 'model'));
    termBox.appendChild(table([t('pro.common.mode'), t('pro.run.term_indicator'), t('pro.run.term_criterion'), t('pro.run.term_stable')],
      term.modes.map(function (r) {
        return { cells: [t('mode.' + r.mode), pct(r.indicator_pct, 1), r.criterion === null ? '\u2013' : num(r.criterion, 6),
          r.below_threshold ? t('pro.run.term_yes') : t('pro.run.term_no')] };
      }), { numeric: [false, true, true, false] }));
    termBox.appendChild(el('div', { class: 'caption', text: tf(term.mismatched_labels ? 'pro.run.termination_caption' :
      'pro.run.termination_caption_ok', { threshold: num(term.threshold, 3),
      rows: term.rows, mismatched: term.mismatched_labels, label: term.last_label, iteration: term.last_iteration }) }));
    grid.appendChild(termBox);
    // definitions ledger: one word, several numbers; each with what it counts
    var ledger = el('div', { class: 'wide' });
    ledger.appendChild(blockHead(t('pro.run.ledger_label'), 'model'));
    var r = led.residents, s = led.stuck;
    ledger.appendChild(table([t('pro.common.definition'), t('pro.common.value')], [
      { cells: [t('pro.ledger.residents_sim'), num(r.simulation, 0)] },
      { cells: [t('pro.ledger.residents_ind'), num(r.indicators, 0)] },
      { cls: 'defect', cells: [t('pro.ledger.residents_diff'), num(r.excluded, 0)] }], { numeric: [false, true] }));
    var ev = page.evidence;
    function evidenceText(check) {
      return ev && ev.checks.indexOf(check) >= 0 ? ' ' + tf('pro.ledger.evidence_' + check, { manifest: ev.manifest }) : '';
    }
    ledger.appendChild(el('div', { class: 'caption defect-note', text: tf('pro.ledger.residents_defect', { n: r.excluded }) +
      evidenceText('cutter_bytecode') + ' ' + tf('pro.ledger.sample_note', { sample: num(led.sample_size, 2) }) }));
    ledger.appendChild(table([t('pro.common.definition'), t('pro.common.value')], [
      { cells: [t('pro.ledger.stuck_events'), num(s.events, 0)] },
      { cells: [t('pro.ledger.stuck_analysis'), num(s.stuck_analysis_last, 0)] },
      { cls: 'defect', cells: [tf('pro.ledger.stuck_matsim', { mobile: s.matsim_mobile_agents }), num(s.matsim_stuck_row, 0)] }],
      { numeric: [false, true] }));
    ledger.appendChild(el('div', { class: 'caption defect-note', text: tf('pro.ledger.stuck_defect', { links: s.links, persons: s.persons }) +
      evidenceText('stuck_bytecode') }));
    ledger.appendChild(table([t('pro.common.definition'), t('pro.common.car_share')], led.car.map(function (row) {
      return { cls: row.state === 'defect_scope' ? 'defect' : null,
        cells: [t(row.key) + (row.checked === null ? '' : ' \u00b7 ' + tf('pro.ledger.checked_' + row.checked, { manifest: ev ? ev.manifest : '' })),
          row.value === null ? t('pro.ledger.missing') : pct(row.value, 1)] }; }), { numeric: [false, true] }));
    ledger.appendChild(el('div', { class: 'caption', text: t('pro.ledger.car_caption') }));
    grid.appendChild(ledger);
    // field: convergence in white
    var map = document.getElementById('map-wrap');
    clear(map);
    var W = 600, H = 900;
    var svg = sv('svg', { class: 'field-chart', viewBox: '0 0 ' + W + ' ' + H, preserveAspectRatio: 'xMidYMid meet', role: 'img',
      'aria-label': t('pro.run.convergence_label') });
    map.appendChild(svg);
    svg.appendChild(sv('text', { x: 40, y: 34, class: 'field-title', text: t('pro.run.convergence_label').toUpperCase() }));
    svg.appendChild(sv('text', { x: 40, y: 56, text: t('pro.run.convergence_note') }));
    var iters = conv.iterations;
    var panels = [{ label: t('pro.run.conv_score'), series: [conv.score], top: 76, h: 130 },
      { label: t('pro.run.conv_modes'), series: Object.keys(conv.modes).map(function (m) { return conv.modes[m]; }),
        names: Object.keys(conv.modes), top: 276, h: 190 },
      { label: t('pro.run.conv_distance'), series: [conv.trip_km], top: 536, h: 110, decimals: 2 },
      { label: t('pro.run.conv_stuck'), series: [conv.stuck], top: 716, h: 120, log: true }];
    panels.forEach(function (p) { fieldPanel(svg, p, iters, W); });
  }

  function compareGap(item) {
    return el('div', { class: 'box' }, [el('div', { class: 'label', text: t('pro.compare.gap_title') }),
      el('p', { text: t('pro.compare.gap_commute_mode') })]);
  }

  function kreisBlock(item, id, decimals, unit) {
    var box = el('div');
    box.appendChild(blockHead(t('pro.cmp.' + id), item.role));
    box.appendChild(el('div', { class: 'caption', text: t('pro.caption.' + id) }));
    box.appendChild(obsModelLegend());
    box.appendChild(kreisDots(item.rows, decimals, unit));
    if (item.without_reference && item.without_reference.length) {
      box.appendChild(el('div', { class: 'caption', text: tf('pro.compare.without_reference', {
        names: item.without_reference.map(function (k) { return t('kreis.' + k); }).join(', ') }) }));
    }
    return box;
  }

  var COMPARE = {
    plan: function (item) {
      var box = el('div');
      box.appendChild(blockHead(t('pro.cmp.plan'), item.role));
      box.appendChild(el('div', { class: 'caption', text: t('pro.caption.plan') }));
      box.appendChild(table([t('pro.common.metric'), t('pro.common.model'), t('pro.common.reference_srv'), t('pro.common.delta')],
        item.rows.map(function (r) {
          return { cells: [t('plan.' + r.metric), r.share ? pct(r.model, 1) : num(r.model, 2),
            r.share ? pct(r.reference, 1) : num(r.reference, 2), devCell(r.delta, r.share ? 1 : 2, r.share ? ' pp' : '')] };
        }), { numeric: [false, true, true, true] }));
      return box;
    },
    departures: function (item) {
      var box = el('div');
      box.appendChild(blockHead(t('pro.cmp.departures'), item.role));
      box.appendChild(el('div', { class: 'caption', text: tf('pro.caption.departures', { emd: num(item.emd, 4) }) }));
      box.appendChild(lineChart(item.bins.map(function (b) { return b / 4; }), [
        { values: item.reference, cls: 'ref' }, { values: item.model, cls: 'model' }], { xlabel: t('pro.common.hour') }));
      box.appendChild(el('div', { class: 'small', text: t('pro.run.departures_legend') }));
      return box;
    },
    work_participation: function (item) {
      var box = kreisBlock(item, 'work_participation', 1, '%');
      if (item.region) {
        box.appendChild(el('div', { class: 'caption', text: tf('pro.compare.region_row', { model: pct(item.region.model, 1),
          reference: pct(item.region.reference, 1), delta: signed(item.region.delta, 1) + ' pp' }) }));
      }
      return box;
    },
    commute_km: function (item) { return kreisBlock(item, 'commute_km', 1, 'km'); },
    licence_pct: function (item) { return kreisBlock(item, 'licence_pct', 1, '%'); },
    employment_pct: function (item) { return kreisBlock(item, 'employment_pct', 1, '%'); },
    students: function (item) { return kreisBlock(item, 'students', 1, '%'); },
    commute_bands: function (item) {
      var st = state.compare;
      var box = el('div');
      box.appendChild(blockHead(t('pro.cmp.commute_bands'), item.role));
      box.appendChild(segmented(Object.keys(item.kreise).map(function (k) { return { id: k, label: t('kreis.' + k) }; }), st.kreis,
        function (k) { st.kreis = k; render(true); }));
      var d = item.kreise[st.kreis] || item.kreise[Object.keys(item.kreise)[0]];
      var W = 520, rowH = 22, padL = 90, H = item.bands.length * rowH + 10;
      var maxV = Math.max.apply(null, d.model.concat(d.reference).concat([1]));
      var svg = sv('svg', { class: 'chart', viewBox: '0 0 ' + W + ' ' + H, width: '100%' });
      item.bands.forEach(function (b, i) {
        var y = 4 + i * rowH, X = function (v) { return padL + v / maxV * (W - padL - 60); };
        svg.appendChild(sv('text', { x: 0, y: y + 13, class: 'ink', text: t('pro.band.' + b) }));
        svg.appendChild(sv('rect', { class: 'mod-bar', x: padL, y: y + 2, height: 8, width: X(d.model[i]) - padL }));
        svg.appendChild(sv('rect', { class: 'obs-bar', x: padL, y: y + 11, height: 8, width: Math.max(0, X(d.reference[i]) - padL) }));
        svg.appendChild(sv('text', { x: W - 56, y: y + 13, text: num(d.model[i], 1) + ' / ' + num(d.reference[i], 1) }));
      });
      box.appendChild(svg);
      box.appendChild(el('div', { class: 'caption', text: t('pro.caption.commute_bands') }));
      return box;
    },
    srv_commute: function (item) {
      var box = el('div');
      box.appendChild(blockHead(t('pro.cmp.srv_commute'), item.role));
      var rows = item.rows.map(function (r) {
        return { cells: [t('kreis.' + r.kreis), num(r.emd, 3), num(r.noise_floor, 3), t('pro.cls.' + r.classification),
          num(r.n_reference, 0), t('pro.source.' + r.source)] }; });
      if (item.region) {
        rows.push({ cells: [t('common.whole_area'), num(item.region.emd, 3), num(item.region.noise_floor, 3),
          t('pro.cls.' + item.region.classification), num(item.region.n_reference, 0), ''] });
      }
      box.appendChild(table([t('pro.counts.district'), 'EMD', t('pro.compare.noise_floor'), t('pro.compare.classification'),
        t('pro.compare.n_reference'), t('pro.compare.source')], rows, { numeric: [false, true, true, false, true, false] }));
      box.appendChild(el('div', { class: 'caption', text: tf('pro.caption.srv_commute', { threshold: num(item.emd_threshold, 2),
        min: item.min_persons, gaps: item.gap_codes.map(function (k) {
          return k === 'region' ? t('common.whole_area') : t('kreis.' + k); }).join(', ') || '\u2013' }) }));
      return box;
    },
    education_t43: function (item) {
      var box = el('div', { class: 'wide' });
      box.appendChild(blockHead(t('pro.cmp.education_t43'), item.role));
      box.appendChild(table([t('pro.compare.rs7'), t('pro.compare.level'), t('pro.compare.pupils'), t('pro.common.model'),
        t('pro.common.observed'), t('pro.common.delta')], item.rows.map(function (r) {
          return { cells: [t('rs7.' + r.rs7), t('pro.level.' + r.level), num(r.pupils, 0), num(r.model, 2),
            num(r.reference, 2), devCell(r.delta, 2, '')] };
        }), { numeric: [false, false, true, true, true, true] }));
      box.appendChild(el('div', { class: 'caption', text: t('pro.caption.education_t43') }));
      return box;
    },
    education_srv: function (item) {
      var box = el('div');
      box.appendChild(blockHead(t('pro.cmp.education_srv'), item.role));
      box.appendChild(table([t('pro.compare.level'), 'EMD', t('pro.compare.noise_floor'), t('pro.compare.classification'),
        t('pro.compare.n_reference'), t('pro.compare.district_gaps')], item.rows.map(function (r) {
          return { cells: [t('pro.level.' + r.level), num(r.emd, 3), num(r.noise_floor, 3), t('pro.cls.' + r.classification),
            num(r.n_reference, 0), r.district_gaps + ' / ' + r.districts] };
        }), { numeric: [false, true, true, false, true, true] }));
      box.appendChild(el('div', { class: 'caption', text: t('pro.caption.education_srv') }));
      return box;
    },
    verbindungen: function (item) {
      var box = el('div');
      box.appendChild(blockHead(t('pro.cmp.verbindungen'), item.role));
      box.appendChild(table([t('pro.common.metric'), t('pro.common.value')], item.metrics.map(function (m) {
        return { cells: [t('pro.vb.' + m.metric), num(m.value, m.decimals)] }; }), { numeric: [false, true] }));
      box.appendChild(el('div', { class: 'caption', text: t('pro.caption.verbindungen_' + item.role) }));
      return box;
    },
    mode_by_distance: function (item) {
      var box = el('div');
      var modes = item.modes.concat(['other']);
      box.appendChild(blockHead(t('pro.cmp.mode_by_distance'), item.role, modeLegend(item.modes)));
      var bars = el('div', { class: 'bars' });
      item.rows.forEach(function (r) {
        var name = r.high_m === null ? tf('pro.compare.band_open', { lo: num(r.low_m / 1000, 0) }) :
          tf('pro.compare.band', { lo: num(r.low_m / 1000, 0), hi: num(r.high_m / 1000, 0) });
        bars.appendChild(el('div', { class: 'stack-row' }, [el('span', { class: 'bar-name', text: name + ' (' + big(r.trips) + ')' }),
          shareStack(r.shares, modes)]));
      });
      box.appendChild(bars);
      box.appendChild(el('div', { class: 'caption', text: tf('pro.caption.mode_by_distance', { outside: item.outside_trips }) }));
      return box;
    },
    commute_mode: function (item) {
      if (!item.rows.length) { return compareGap(item); }
      var box = el('div');
      box.appendChild(blockHead(t('pro.cmp.commute_mode'), item.role));
      box.appendChild(table([t('pro.common.mode'), t('pro.common.model'), t('pro.common.observed'), t('pro.common.delta')],
        item.rows.map(function (r) {
          return { cells: [t('pro.p12.' + r.mode), pct(r.model, 1), pct(r.reference, 1), devCell(r.delta, 1, ' pp')] }; }),
        { numeric: [false, true, true, true] }));
      box.appendChild(el('div', { class: 'caption', text: tf('pro.caption.commute_mode', { manifest: item.manifest }) }));
      return box;
    },
    population: function (item) {
      var box = el('div', { class: 'wide' });
      box.appendChild(blockHead(t('pro.cmp.population'), item.role));
      box.appendChild(table([t('pro.counts.source'), t('pro.counts.control'), t('pro.counts.role'), t('pro.counts.cells'), 'SRMSE',
        t('pro.counts.mean_abs')], item.rows.map(function (r) {
          return { cells: [r.source, r.control, t('pro.independence.' + r.independence), num(r.cells, 0), num(r.srmse, 4),
            num(r.mean_abs_delta_pp, 2) + ' pp'] };
        }), { numeric: [false, false, false, true, true, true] }));
      box.appendChild(el('div', { class: 'caption', text: t('pro.counts.population_caption') }));
      return box;
    },
    integerizer: function (item) {
      var box = el('div');
      box.appendChild(blockHead(t('pro.cmp.integerizer'), item.role));
      box.appendChild(table([t('pro.counts.district'), t('pro.compare.mean_abs_error'), t('pro.counts.cells')], item.rows.map(function (r) {
        return { cells: [t('kreis.' + r.kreis), num(r.mean_abs_error, 1), num(r.cells, 0)] }; }), { numeric: [false, true, true] }));
      box.appendChild(el('div', { class: 'caption', text: t('pro.caption.integerizer') }));
      return box;
    }
  };

  function pageCompare(paper) {
    var page = PAGES.compare;
    var st = state.compare || (state.compare = { kreis: Object.keys(page.items.commute_bands.kreise)[0] });
    paperHead(paper, page);
    lead(paper, 'pro.compare.lead');
    paper.appendChild(el('div', { class: 'caption', text: tf('pro.compare.roles', { fit: page.roles.fit || 0,
      partial: page.roles.partial || 0, independent: page.roles.independent || 0, model: page.roles.model || 0 }) }));
    page.groups.forEach(function (g) {
      paper.appendChild(el('h2', { class: 'group-head', text: t('pro.group.' + g.id) }));
      var grid = el('div', { class: 'pro-grid' });
      g.items.forEach(function (id) { grid.appendChild(COMPARE[id](page.items[id])); });
      paper.appendChild(grid);
    });
    paper.appendChild(el('div', { class: 'box' }, [el('div', { class: 'label', text: t('pro.run.gaps_title') }), el('ul', {}, [
      el('li', { text: t('pro.run.gap_modal_split') }), el('li', { text: t('pro.run.gap_executed') }),
      el('li', { text: t('pro.run.gap_seeds') })])]));
    // field: the districts; a click picks the district of the commute-band chart
    var map = newMap({ aria: t('pro.compare.map_label') });
    A.geo.kreise.forEach(function (k) {
      var p = sv('path', { class: 'kreis-pick' + (k.id === st.kreis ? ' hot' : ''), d: k.d, 'fill-rule': 'evenodd' });
      p.appendChild(sv('title', { text: t('kreis.' + k.id) }));
      p.addEventListener('click', function (e) { e.stopPropagation(); if (page.items.commute_bands.kreise[k.id]) { st.kreis = k.id; render(true); } });
      operable(p, t('kreis.' + k.id));
      map.data.appendChild(p);
    });
  }

  function fieldPanel(svg, p, its, W) {
    var h = p.h || 200, left = 60, right = W - 140, top = p.top + 30;
    var all = [];
    p.series.forEach(function (s) { all = all.concat(s); });
    var f = function (v) { return p.log ? Math.log10(Math.max(v, 1)) : v; };
    var lo = Math.min.apply(null, all.map(f)), hi = Math.max.apply(null, all.map(f));
    var X = function (i) { return left + i / (its.length - 1 || 1) * (right - left); };  // one iteration: at the left end
    var Y = function (v) { return top + h - (f(v) - lo) / (hi - lo || 1) * h; };
    svg.appendChild(sv('text', { x: left, y: p.top + 16, text: p.label }));
    svg.appendChild(sv('line', { x1: left, x2: right, y1: top + h, y2: top + h, 'stroke-opacity': 0.5 }));
    svg.appendChild(sv('text', { x: left, y: top + h + 18, text: '0' }));
    svg.appendChild(sv('text', { x: right, y: top + h + 18, 'text-anchor': 'end', text: String(its[its.length - 1]) }));
    var axisDecimals = p.log ? 0 : (p.decimals === undefined ? 1 : p.decimals);
    svg.appendChild(sv('text', { x: left - 6, y: top + 8, 'text-anchor': 'end', text: num(p.log ? Math.pow(10, hi) : hi, axisDecimals) }));
    svg.appendChild(sv('text', { x: left - 6, y: top + h, 'text-anchor': 'end', text: num(p.log ? Math.pow(10, lo) : lo, axisDecimals) }));
    var ends = [];
    p.series.forEach(function (s, k) {
      var d = 'M' + s.map(function (v, i) { return X(i).toFixed(1) + ' ' + Y(v).toFixed(1); }).join('L');
      var path = sv('path', { d: d, 'stroke-width': 1.8, 'stroke-opacity': 0.95 });
      svg.appendChild(path);
      if (!state.seen.run && !REDUCED) {
        // the curve draws itself along the iterations once, on first view
        var len = 2000;
        path.style.strokeDasharray = len; path.style.strokeDashoffset = len;
        path.style.transition = 'stroke-dashoffset ' + (TOK.motion.playStepMs * 2) + 'ms ' + TOK.motion.easing;
        requestAnimationFrame(function () { requestAnimationFrame(function () { path.style.strokeDashoffset = 0; }); });
      }
      var last = s[s.length - 1];
      ends.push({ y: Y(last) + 4, text: p.names ? t('mode.' + p.names[k]) + ' ' + num(last, 1) :
        num(last, p.log ? 0 : (p.decimals === undefined ? 2 : p.decimals)) });
    });
    // end labels never overlap: sorted by height and pushed apart by one line
    ends.sort(function (a, b) { return a.y - b.y; });
    for (var i = 1; i < ends.length; i++) { ends[i].y = Math.max(ends[i].y, ends[i - 1].y + 15); }
    ends.forEach(function (e) { svg.appendChild(sv('text', { x: right + 6, y: e.y, text: e.text })); });
  }

  function lineChart(xs, series, opts) {
    var W = 520, H = 150, padL = 36, padB = 20, padT = 6;
    var all = [];
    series.forEach(function (s) { all = all.concat(s.values); });
    // an iteration without a value (null) breaks the line: drawn as a gap, never as zero
    var known = all.filter(function (v) { return v !== null; });
    var hi = known.length ? Math.max.apply(null, known) * 1.05 : null, x0 = xs[0], x1 = xs[xs.length - 1];
    var X = function (v) { return padL + (v - x0) / (x1 - x0 || 1) * (W - padL - 6); };
    var Y = function (v) { return H - padB - v / (hi || 1) * (H - padB - padT); };
    var svg = sv('svg', { class: 'chart', viewBox: '0 0 ' + W + ' ' + H, width: '100%' });
    svg.appendChild(sv('line', { class: 'axis', x1: padL, x2: W - 6, y1: H - padB, y2: H - padB }));
    (opts.ticks || [0, 6, 12, 18, 24]).forEach(function (h) {
      if (h < x0 || h > x1 + 0.25) { return; }
      svg.appendChild(sv('text', { x: X(h), y: H - 4, 'text-anchor': 'middle', text: String(h) }));
    });
    svg.appendChild(sv('text', { x: padL - 4, y: padT + 8, 'text-anchor': 'end', text: num(hi, opts.decimals === undefined ? 1 : opts.decimals) }));
    svg.appendChild(sv('text', { x: padL - 4, y: H - padB, 'text-anchor': 'end', text: '0' }));
    series.forEach(function (s) {
      var d = '', pen = 'M';
      s.values.forEach(function (v, i) {
        if (v === null) { pen = 'M'; return; }
        d += pen + X(xs[i]).toFixed(1) + ' ' + Y(v).toFixed(1); pen = 'L';
      });
      svg.appendChild(sv('path', { class: s.cls, d: d }));
    });
    return svg;
  }

  function pageCounts(paper) {
    var page = PAGES.counts, health = page.health, cordon = page.cordon;
    var st = state.counts || (state.counts = { sel: null, layer: 'stations' });
    paperHead(paper, page);
    lead(paper, 'pro.counts.lead', { manifest: page.manifest, year: String(page.year) });
    headline(paper, tf('pro.counts.headline', { pass: page.passes, n: page.n }), 'pro.counts.headline_unit', { sqv: num(page.sqv_min, 2) });
    paper.appendChild(segmented([{ id: 'stations', label: t('pro.counts.layer_stations') }, { id: 'gates', label: t('pro.counts.layer_gates') }],
      st.layer, function (id) { st.layer = id; st.sel = null; render(true); }));
    paper.appendChild(el('div', { class: 'caption', text: t(st.layer === 'stations' ? 'pro.counts.map_legend' : 'pro.counts.gates_legend') }));
    var grid = el('div', { class: 'pro-grid' });
    paper.appendChild(grid);
    var list = el('div', { class: 'wide' });
    // no hollow/filled legend here: on the map those marks mean below and above the count
    list.appendChild(blockHead(t('pro.counts.stations_label'), 'independent'));
    var rows = page.stations.map(function (s) {
      return { cls: s.id === st.sel ? 'hot' : null, cells: [s.road, s.name, num(s.count, 0), num(s.model, 0),
        devCell(s.relative_pct, 1, ' %'), num(s.sqv, 3), s.passes ? t('pro.counts.rule_met') : '',
        pct(s.count_sv_share, 1) + ' / ' + pct(s.model_sv_share, 1)] };
    });
    list.appendChild(table([t('pro.counts.road'), t('pro.counts.station'), t('pro.counts.count'), t('pro.common.model'),
      t('pro.common.delta'), 'SQV', t('pro.counts.rule'), t('pro.counts.hgv_share')], rows,
      { numeric: [false, false, true, true, true, true, false, true] }));
    list.appendChild(el('div', { class: 'caption', text: t(page.method_key) + (page.without_count.length ? ' ' +
      tf('pro.counts.without_count', { n: page.without_count.length, names: page.without_count.join(', '), year: String(page.year) }) : '') }));
    grid.appendChild(list);
    var gaps = el('div', { class: 'box wide' }, [el('div', { class: 'label', text: t('pro.counts.missing_title') }), el('ul', {}, [
      el('li', { text: t('pro.counts.missing_lgv') }), el('li', { text: t('pro.counts.missing_bus') }),
      el('li', { text: t('pro.counts.missing_hgv') })].concat(page.known_defects.map(function (d) { return el('li', { text: t(d.key) }); })))]);
    grid.appendChild(gaps);
    // cordon: in-commuters per gate, generated to the BA commuter counts (input-derived, a fit)
    var cb = el('div', { class: 'wide' });
    cb.appendChild(blockHead(t('pro.counts.cordon_label'), 'fit'));
    cb.appendChild(el('div', { class: 'caption', text: tf(cordon.stock ? 'pro.counts.cordon_summary_stock' : 'pro.counts.cordon_summary',
      { agents: cordon.entries_total, gates: cordon.n_gates, road: cordon.road_gate_entries,
      origins: cordon.origins, model: cordon.agents_scaled, target: cordon.target, dev: cordon.max_abs_dev,
      visitors: cordon.visitors_scaled, sample: num(cordon.sample_size, 2),
      modes: Object.keys(cordon.mode_pct).map(function (m) { return t('mode.' + m) + ' ' + pct(cordon.mode_pct[m], 1); }).join(', '),
      kinds: Object.keys(cordon.entry_kinds).map(function (k) { return t('pro.entry.' + k) + ' ' + num(cordon.entry_kinds[k], 0); }).join(', ') }) }));
    cb.appendChild(table([t('pro.counts.gate'), t('pro.counts.entries')], cordon.gates.slice(0, cordon.top).map(function (g) {
      return { cls: g.gate === st.sel ? 'hot' : null, cells: [g.gate, num(g.entries, 0)] }; }), { numeric: [false, true] }));
    cb.appendChild(el('div', { class: 'caption', text: tf('pro.counts.not_on_gate', {
      kinds: Object.keys(cordon.not_on_gate).map(function (k) { return t('pro.entry.' + k) + ' ' + num(cordon.not_on_gate[k], 0); }).join(', ') || '\u2013',
      without: cordon.without_gate_id }) }));
    if (cordon.n_gates > cordon.top) { cb.appendChild(el('div', { class: 'caption', text: tf('pro.counts.more_gates', { n: cordon.n_gates - cordon.top }) })); }
    cb.appendChild(el('div', { class: 'caption', text: t('pro.counts.cordon_caption') }));
    grid.appendChild(cb);
    // health board
    var hb = el('div');
    hb.appendChild(blockHead(t('pro.counts.health_label')));
    hb.appendChild(table([t('pro.common.item'), t('pro.common.count'), t('pro.common.share')], health.stage_counts.map(function (r) {
      return { cells: [t(r.key), num(r.value, 0), pct(r.share_pct, 2)] }; }), { numeric: [false, true, true] }));
    hb.appendChild(el('div', { class: 'caption', text: tf('pro.counts.coverage', { n: health.coverage }) }));
    var statuses = Object.keys(health.coverage_by_status).filter(function (k) { return health.coverage_by_status[k].length; });
    hb.appendChild(table([t('pro.counts.status'), t('pro.counts.indicators')], statuses.map(function (k) {
      return { cells: [t('pro.status.' + k), health.coverage_by_status[k].join(', ')] }; })));
    if (health.blank_kpis !== null) {
      hb.appendChild(el('div', { class: 'caption', text: tf('pro.counts.blank_kpis', { n: health.blank_kpis.length,
        names: health.blank_kpis.join(', ') || '\u2013' }) }));
    }
    var skipped = health.suite.skipped.map(function (s) { return s.analysis + ': ' + s.reason; });
    hb.appendChild(el('div', { class: 'caption', text: tf('pro.counts.suite', { ran: health.suite.ran.length,
      failed: health.suite.failed.length, skipped: skipped.join('; ') || '\u2013' }) }));
    grid.appendChild(hb);
    var stuck = el('div');
    stuck.appendChild(blockHead(t('pro.counts.stuck_label')));
    stuck.appendChild(table([t('pro.common.subpop'), t('pro.common.persons'), t('pro.counts.stuck'), t('pro.common.share')],
      health.stuck.map(function (s) {
        return { cells: [t('pro.subpop.' + s.subpopulation), num(s.persons, 0), num(s.stuck, 0), pct(s.share_pct, 3)] }; }),
      { numeric: [false, true, true, true] }));
    stuck.appendChild(el('div', { class: 'caption', text: tf('pro.counts.stuck_by_mode', { modes: Object.keys(health.stuck_by_mode).map(function (m) {
      return (m === 'none' ? t('pro.counts.no_mode') : t('mode.' + m)) + ' ' + health.stuck_by_mode[m]; }).join(', ') }) }));
    stuck.appendChild(el('div', { class: 'caption', text: tf('pro.counts.stuck_by_hour', { hours: Object.keys(health.stuck_by_hour).map(function (h) {
      return h + ' h: ' + health.stuck_by_hour[h]; }).join(', ') }) }));
    stuck.appendChild(table([t('pro.counts.link'), t('pro.counts.stuck')], health.stuck_by_link.map(function (l) {
      return { cells: [l.link === 'unknown' ? t('pro.counts.unknown_link') : l.link, num(l.stuck, 0)] }; }), { numeric: [false, true] }));
    stuck.appendChild(el('div', { class: 'caption', text: tf('pro.counts.stuck_links', { shown: health.stuck_by_link.length,
      total: health.stuck_links_total }) }));
    var empties = health.empty;
    stuck.appendChild(blockHead(tf('pro.counts.empty_label', { n: empties.length, checked: health.checked_tables })));
    if (health.missing_folders.length) {
      stuck.appendChild(el('div', { class: 'caption', text: tf('pro.counts.missing_folders', { names: health.missing_folders.join(', ') }) }));
    }
    stuck.appendChild(el('ul', { class: 'small' }, empties.slice(0, 14).map(function (e) {
      return el('li', { text: e.path }); })));
    if (empties.length > 14) { stuck.appendChild(el('div', { class: 'caption', text: tf('pro.counts.more', { n: empties.length - 14 }) })); }
    grid.appendChild(stuck);
    // field: count stations or cordon gates
    var map = newMap({ aria: t('pro.counts.map_label'), cities: true, onEmpty: function () { st.sel = null; render(true); } });
    drawGemeinden(map.data, function () { return TOK.palette.field; }, { hover: function () {}, click: function () {} });
    if (st.layer === 'stations') {
      var maxRel = Math.max.apply(null, page.stations.map(function (s) { return Math.abs(s.relative_pct); }).concat([1]));
      page.stations.forEach(function (s) {
        var r = 3 + 13 * Math.sqrt(Math.abs(s.relative_pct) / maxRel);
        var c = sv('circle', { class: 'station ' + (s.relative_pct >= 0 ? 'above' : 'below') + (s.id === st.sel ? ' hot' : ''),
          cx: s.x, cy: s.y, r: r.toFixed(1) });
        c.appendChild(sv('title', { text: s.name + ' (' + s.road + '): ' + signed(s.relative_pct, 1) + ' %' }));
        c.addEventListener('click', function (e) { e.stopPropagation(); st.sel = st.sel === s.id ? null : s.id; render(true); });
        operable(c, s.name + ' (' + s.road + ')');
        map.marks.appendChild(c);
      });
    } else {
      var maxIn = Math.max.apply(null, cordon.gates.map(function (g) { return g.entries; }).concat([1]));
      cordon.gates.forEach(function (g) {
        var side = 4 + 22 * Math.sqrt(g.entries / maxIn);
        var q = sv('rect', { class: 'gate' + (g.gate === st.sel ? ' hot' : ''), x: (g.x - side / 2).toFixed(1), y: (g.y - side / 2).toFixed(1),
          width: side.toFixed(1), height: side.toFixed(1) });
        q.appendChild(sv('title', { text: g.gate + ': ' + num(g.entries, 0) }));
        q.addEventListener('click', function (e) { e.stopPropagation(); st.sel = st.sel === g.gate ? null : g.gate; render(true); });
        operable(q, g.gate);
        map.marks.appendChild(q);
      });
    }
  }

  // ---------- routing ----------
  var RENDER = { region: pageRegion, travel: pageTravel, groups: pageGroups, car: pageCar, day: pageDay, network: pageNetwork,
    form: pageForm, climate: pageClimate, about: pageAbout, run: pageRun, compare: pageCompare, counts: pageCounts };

  /* The selection of every page (Escape), or only what the pointer or focus is on. Travel and car keep the chosen
     indicator in `ind` as a string, form keeps the state of its second view there as an object. */
  function clearMarks(names) {
    Object.keys(state).forEach(function (key) {
      if (!PAGES[key] || !state[key]) { return; }
      [state[key], state[key].ind].forEach(function (st) {
        if (st && typeof st === 'object') { names.forEach(function (name) { if (name in st) { st[name] = null; } }); }
      });
    });
  }

  function render(keepScroll) {
    clearTimers();
    // the elements are rebuilt, so no mouseleave or blur will end a highlight that was on when this began
    clearMarks(['hover']);
    var page = PAGES[state.page];
    var sheet = document.getElementById('sheet');
    sheet.classList.toggle('pro', page.register === 'pro');
    document.documentElement.lang = lang();
    var paper = document.getElementById('paper');
    var scroll = keepScroll ? paper.scrollTop : 0;
    clear(paper);
    buildTabs();
    fieldStamp();
    // the map starts below the tab rows, however many rows the field width needs
    var tabs = document.getElementById('tabs');
    document.getElementById('map-wrap').style.top = (tabs.offsetTop + tabs.offsetHeight + 12) + 'px';
    RENDER[state.page](paper);
    paper.scrollTop = scroll;
    document.title = t('title.' + page.id) + ' \u00b7 ' + t('common.site');
    later(function () { state.seen[state.page] = true; }, TOK.motion.revealStepMs * 4);
  }

  /* The page and the chosen language live in the address, so a reload or a shared link keeps both. German is written
     out only where the query (?lang=en) would else bring English back. */
  var QUERY_ENGLISH = /[?&]lang=en(&|$)/.test(location.search);
  function remember() {
    history.replaceState(null, '', '#' + state.page + (state.lang === 'en' ? '?en' : QUERY_ENGLISH ? '?de' : ''));
  }

  function go(id) {
    if (!PAGES[id]) { return; }
    state.page = id;
    remember();
    render();
  }

  function init() {
    var hash = location.hash.replace('#', '');
    var parts = hash.split('?');
    // the language in the fragment is the reader's last choice and wins over the query of the first link
    if (parts[1] === 'en' || (parts[1] !== 'de' && QUERY_ENGLISH)) { state.lang = 'en'; }
    state.page = PAGES[parts[0]] ? parts[0] : 'region';
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { clearMarks(['sel', 'gem', 'type', 'group']); render(true); }
    });
    render();
  }
  init();
})();
