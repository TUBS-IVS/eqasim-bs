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
  var OUTWARD = ['region', 'travel', 'car', 'day', 'network', 'form'];
  var PRO = ['run', 'counts'];
  var PAGES = {};
  A.pages.forEach(function (p) { PAGES[p.id] = p; });
  var GEM = {};
  A.geo.gemeinden.forEach(function (g) { GEM[g.id] = g; });

  var state = { lang: 'de', page: 'region', seen: {}, timers: [] };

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
  function pct(v, d) { return num(v, d === undefined ? 0 : d) + '\u00a0%'; }
  function big(v) {
    if (Math.abs(v) >= 1e6) { return num(v / 1e6, 1) + '\u00a0' + t('common.million'); }
    return num(v, 0);
  }
  function signed(v, d) { return (v > 0 ? '+' : v < 0 ? '\u2212' : '\u00b1') + num(Math.abs(v), d); }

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
    // The data lie underneath; the thin basemap (forest, water, motorways) is drawn over them for orientation
    // and appears first on first view, then the data, then the labels.
    var data = sv('g', { class: first ? 'reveal-2' : '' });
    svg.appendChild(data);
    var base = sv('g', { class: 'base' + (first ? ' reveal-1' : '') });
    if (opts.basemap !== false) {
      base.appendChild(sv('path', { class: 'base-forest', d: A.geo.basemap.forest, 'fill-rule': 'evenodd' }));
      base.appendChild(sv('path', { class: 'base-water', d: A.geo.basemap.water, 'fill-rule': 'evenodd' }));
      base.appendChild(sv('path', { class: 'base-motorway', d: A.geo.basemap.motorway }));
    }
    svg.appendChild(base);
    var districts = sv('g', { class: first ? 'reveal-2' : '' });
    A.geo.kreise.forEach(function (k) { districts.appendChild(sv('path', { class: 'kreis', d: k.d })); });
    svg.appendChild(districts);
    var marks = sv('g', { class: first ? 'reveal-3' : '' });
    svg.appendChild(marks);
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
    // scale bar (10 km) and north arrow
    var unit = 10000 / view.metres_per_unit;
    labels.appendChild(sv('g', { transform: 'translate(' + (view.w * 0.05) + ' ' + (view.h * 0.93) + ')' }, [
      sv('rect', { x: 0, y: 0, width: unit, height: 2.5, fill: TOK.palette.onField }),
      sv('text', { class: 'scale-text', x: 0, y: -8, text: '10 KM' })]));
    labels.appendChild(sv('g', { transform: 'translate(' + (view.w * 0.95) + ' ' + (view.h * 0.9) + ')' }, [
      sv('path', { d: 'M0 -32 L8 0 L0 -7 L-8 0 Z', fill: TOK.palette.onField }),
      sv('text', { class: 'scale-text', x: 0, y: 18, 'text-anchor': 'middle', text: 'N' })]));
    svg.appendChild(labels);
    wrap.appendChild(svg);
    svg.addEventListener('click', function (e) { if (e.target === svg && opts.onEmpty) { opts.onEmpty(); } });
    return { svg: svg, data: data, marks: marks };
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
    var first = choro.histogram[0], last = choro.histogram[choro.histogram.length - 1];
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
      paper.appendChild(blockHead(t('region.video_label'), 'model'));
      var video = el('video', { src: page.video.src, poster: page.video.poster || null, controls: true,
        preload: 'metadata', playsinline: true });
      video.muted = true;
      paper.appendChild(video);
      paper.appendChild(el('div', { class: 'caption', text: t('region.video_caption') }));
    }
    paper.appendChild(el('div', { class: 'about' }, [
      el('div', { class: 'label', text: t('region.about_title') }),
      el('p', { text: t('region.about_1') }), el('p', { text: t('region.about_2') }), el('p', { text: t('region.about_3') })]));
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
    paper.appendChild(el('div', { class: 'caption', text: t('travel.caption') }));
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
      ['MB02', 'MB05', 'MB06', 'MB08'].forEach(function (k) {
        var block = page.stats[k];
        var v = zone === 'study_area' ? block.study_area : block[zone][zid];
        stats.appendChild(el('div', { class: 'stat' }, [el('div', { class: 'v', text: k === 'MB02' ? pct(v) : num(v, 0) }),
          el('div', { class: 'k', text: indLabel(k) })]));
      });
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
      { id: 'MB17', label: t('car.ind_MB17') }, { id: 'MB10', label: t('car.ind_MB10') }], st.ind,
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
      var k = key(), choro = page.maps[k], n = choro.labels.length;
      var isShare = st.ind === 'MB03' || st.ind === 'MB04';
      var unit = t('unit.' + k);
      leadBox.textContent = isShare ? tf('car.lead_' + st.ind, { mode: t('mode_long.' + st.mode) }) : t('car.lead_' + st.ind);
      clear(head);
      append(head, [el('span', { class: 'num', text: isShare || st.ind === 'MB10' ? pct(page.study[k]) : num(page.study[k], 0) }),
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
        ro.set(gemName(hot, choro.no_value), v === undefined || v === null ? '\u2013' : (isShare || st.ind === 'MB10' ? pct(v, choro.decimals) : num(v, choro.decimals)));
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
        r.mean.title = tf('car.mean_title', { value: isShare || st.ind === 'MB10' ? pct(study) : num(study, 0) });
        r.val.textContent = isShare || st.ind === 'MB10' ? pct(value) : num(value, 0);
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
    function togglePlay() {
      st.playing = !st.playing;
      if (st.playing) {
        var id = setInterval(function () {
          if (!st.playing || state.page !== 'day') { clearInterval(id); return; }
          var i = page.hours.indexOf(st.hour);
          st.hour = page.hours[(i + 1) % page.hours.length];
          update();
        }, REDUCED ? TOK.motion.playStepMs * 2 : TOK.motion.playStepMs);
        state.timers.push(id);
      }
      update();
    }
    update();
  }

  function pageNetwork(paper) {
    var page = PAGES.network;
    var st = state.network || (state.network = { vehicle: 'car', group: null });
    paperHead(paper, page);
    lead(paper, 'network.lead');
    headline(paper, big(page.ts01[st.vehicle].total), 'network.headline_unit_' + st.vehicle);
    paper.appendChild(segmented([{ id: 'car', label: t('network.car') }, { id: 'truck', label: t('network.truck') }],
      st.vehicle, function (v) { st.vehicle = v; st.group = null; render(); }));
    var layers = page.layers[st.vehicle];
    paper.appendChild(blockHead(t('network.volume_label'), 'model'));
    var legend = el('div', { class: 'bars' });
    layers.forEach(function (c) {
      var s = sv('svg', { width: 60, height: 12, 'aria-hidden': 'true' },
        sv('line', { x1: 0, x2: 60, y1: 6, y2: 6, stroke: TOK.palette.field, 'stroke-width': Math.max(1, c.width * 1.4), 'stroke-linecap': 'round' }));
      legend.appendChild(el('div', { class: 'bar-row', style: { cursor: 'default' } }, [
        el('span', { class: 'bar-name', text: c.hi === null ? tf('network.class_open', { lo: num(c.lo, 0) }) :
          tf('network.class', { lo: num(c.lo, 0), hi: num(c.hi, 0) }) }), s,
        el('span', { class: 'bar-val', text: num(c.n, 0) })]));
    });
    paper.appendChild(legend);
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
    paper.appendChild(el('div', { class: 'box' }, [el('div', { class: 'label', text: t('network.missing_title') }),
      el('ul', {}, [el('li', { text: t('network.missing_lgv') }), el('li', { text: t('network.missing_bus') }),
        el('li', { text: t('network.missing_hgv') }), el('li', { text: t('network.defect_a2') })])]));
    paper.appendChild(el('div', { class: 'caption', text: tf('network.caption', { sample: num(page.sample_size, 2), end: page.day_end,
      other: page.other_classes.join(', ') || '\u2013' }) }));
    var map = newMap({ aria: t('network.map_label'), onEmpty: function () { st.group = null; update(); } });
    drawGemeinden(map.data, function () { return TOK.palette.field; }, { hover: function () {}, click: function () {} });
    var linkPaths = [];
    layers.forEach(function (c) {
      Object.keys(c.paths).forEach(function (g) {
        var p = sv('path', { class: 'link', d: c.paths[g], 'stroke-width': c.width, 'data-group': g });
        linkPaths.push(p); map.marks.appendChild(p);
      });
    });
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
    var st = state.form || (state.form = { rel: page.relations[0].id, hover: null, sel: null });
    var rel = page.relations.filter(function (r) { return r.id === st.rel; })[0];
    paperHead(paper, page);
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
    var page = PAGES.run, cmp = page.comparisons, conv = page.convergence;
    paperHead(paper, page);
    lead(paper, 'pro.run.lead');
    var grid = el('div', { class: 'pro-grid' });
    paper.appendChild(grid);
    // run card
    var card = el('div');
    card.appendChild(blockHead(t('pro.run.card_label')));
    card.appendChild(table([t('pro.common.item'), t('pro.common.value')], page.card.map(function (r) {
      return { cells: [t(r.label_key), tf(r.key, r.params)] }; })));
    grid.appendChild(card);
    var agents = el('div');
    agents.appendChild(blockHead(t('pro.run.agents_label')));
    agents.appendChild(table([t('pro.common.subpop'), t('pro.common.persons')], Object.keys(page.agents).map(function (k) {
      return { cells: [t('pro.subpop.' + k), num(page.agents[k], 0)] }; }), { numeric: [false, true] }));
    agents.appendChild(el('div', { class: 'caption', text: tf('pro.run.residents_definitions', {
      sim: page.agents.residents, indicators: page.residents_indicators }) }));
    agents.appendChild(blockHead(t('pro.run.strategies_label')));
    agents.appendChild(table([t('pro.common.subpop'), t('pro.common.strategy'), t('pro.common.weight')], page.strategies.map(function (s) {
      return { cells: [t('pro.subpop.' + s.subpopulation), t('pro.strategy.' + s.strategy), num(s.weight, 2)] }; }),
      { numeric: [false, false, true] }));
    grid.appendChild(agents);
    // ledger
    var ledger = el('div', { class: 'wide' });
    ledger.appendChild(blockHead(t('pro.run.ledger_label'), 'model'));
    ledger.appendChild(table([t('pro.common.definition'), t('pro.common.car_share')], page.ledger.map(function (r) {
      return { cells: [t(r.key), pct(r.value, 1)] }; }), { numeric: [false, true] }));
    grid.appendChild(ledger);
    // comparisons
    var plan = el('div');
    plan.appendChild(blockHead(t('pro.cmp.plan'), cmp.plan.role));
    plan.appendChild(el('div', { class: 'caption', text: t('pro.run.plan_caption') }));
    plan.appendChild(table([t('pro.common.metric'), t('pro.common.model'), t('pro.common.reference_srv'), t('pro.common.delta')],
      cmp.plan.rows.map(function (r) {
        return { cells: [t('plan.' + r.metric), r.share ? pct(r.model, 1) : num(r.model, 2),
          r.share ? pct(r.reference, 1) : num(r.reference, 2), devCell(r.delta, r.share ? 1 : 2, r.share ? ' pp' : '')] };
      }), { numeric: [false, true, true, true] }));
    grid.appendChild(plan);
    var dep = el('div');
    dep.appendChild(blockHead(t('pro.cmp.departures'), cmp.departures.role));
    dep.appendChild(el('div', { class: 'caption', text: tf('pro.run.departures_caption', { emd: num(cmp.departures.emd, 4) }) }));
    dep.appendChild(lineChart(cmp.departures.bins.map(function (b) { return b / 4; }), [
      { values: cmp.departures.reference, cls: 'ref' }, { values: cmp.departures.model, cls: 'model' }], { unit: '%', xlabel: t('pro.common.hour') }));
    dep.appendChild(el('div', { class: 'small', text: t('pro.run.departures_legend') }));
    grid.appendChild(dep);
    [['commute_km', 1, 'km'], ['licence_pct', 1, '%'], ['employment_pct', 1, '%']].forEach(function (spec) {
      var c = cmp[spec[0]], box = el('div');
      box.appendChild(blockHead(t('pro.cmp.' + spec[0]), c.role));
      box.appendChild(el('div', { class: 'caption', text: t('pro.caption.' + spec[0]) }));
      box.appendChild(obsModelLegend());
      box.appendChild(kreisDots(c.rows, spec[1], spec[2]));
      grid.appendChild(box);
    });
    var gaps = el('div', { class: 'box' }, [el('div', { class: 'label', text: t('pro.run.gaps_title') }), el('ul', {}, [
      el('li', { text: t('pro.run.gap_modal_split') }),
      cmp.commute_mode_empty ? el('li', { text: t('pro.run.gap_commute_mode') }) : null,
      el('li', { text: t('pro.run.gap_executed') }), el('li', { text: t('pro.run.gap_seeds') })])]);
    grid.appendChild(gaps);
    // field: convergence in white
    var map = document.getElementById('map-wrap');
    clear(map);
    var W = 600, H = 900;
    var svg = sv('svg', { class: 'field-chart', viewBox: '0 0 ' + W + ' ' + H, preserveAspectRatio: 'xMidYMid meet', role: 'img',
      'aria-label': t('pro.run.convergence_label') });
    map.appendChild(svg);
    svg.appendChild(sv('text', { x: 40, y: 34, style: { 'font-size': '15px', 'letter-spacing': '.12em' }, text: t('pro.run.convergence_label').toUpperCase() }));
    svg.appendChild(sv('text', { x: 40, y: 56, text: t('pro.run.convergence_note') }));
    var its = conv.iterations;
    var panels = [{ label: t('pro.run.conv_score'), series: [conv.score], top: 90 },
      { label: t('pro.run.conv_modes'), series: Object.keys(conv.modes).map(function (m) { return conv.modes[m]; }), names: Object.keys(conv.modes), top: 350 },
      { label: t('pro.run.conv_stuck'), series: [conv.stuck], top: 640, log: true }];
    panels.forEach(function (p) { fieldPanel(svg, p, its, W); });
  }

  function fieldPanel(svg, p, its, W) {
    var h = 200, left = 60, right = W - 90, top = p.top + 30;
    var all = [];
    p.series.forEach(function (s) { all = all.concat(s); });
    var f = function (v) { return p.log ? Math.log10(Math.max(v, 1)) : v; };
    var lo = Math.min.apply(null, all.map(f)), hi = Math.max.apply(null, all.map(f));
    var X = function (i) { return left + i / (its.length - 1) * (right - left); };
    var Y = function (v) { return top + h - (f(v) - lo) / (hi - lo || 1) * h; };
    svg.appendChild(sv('text', { x: left, y: p.top + 16, text: p.label }));
    svg.appendChild(sv('line', { x1: left, x2: right, y1: top + h, y2: top + h, 'stroke-opacity': 0.5 }));
    svg.appendChild(sv('text', { x: left, y: top + h + 18, text: '0' }));
    svg.appendChild(sv('text', { x: right, y: top + h + 18, 'text-anchor': 'end', text: String(its[its.length - 1]) }));
    svg.appendChild(sv('text', { x: left - 6, y: top + 8, 'text-anchor': 'end', text: num(p.log ? Math.pow(10, hi) : hi, p.log ? 0 : 1) }));
    svg.appendChild(sv('text', { x: left - 6, y: top + h, 'text-anchor': 'end', text: num(p.log ? Math.pow(10, lo) : lo, p.log ? 0 : 1) }));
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
      ends.push({ y: Y(last) + 4, text: p.names ? t('mode.' + p.names[k]) + ' ' + num(last, 1) : num(last, p.log ? 0 : 2) });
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
    var hi = Math.max.apply(null, all) * 1.05, x0 = xs[0], x1 = xs[xs.length - 1];
    var X = function (v) { return padL + (v - x0) / (x1 - x0) * (W - padL - 6); };
    var Y = function (v) { return H - padB - v / hi * (H - padB - padT); };
    var svg = sv('svg', { class: 'chart', viewBox: '0 0 ' + W + ' ' + H, width: '100%' });
    svg.appendChild(sv('line', { class: 'axis', x1: padL, x2: W - 6, y1: H - padB, y2: H - padB }));
    [0, 6, 12, 18, 24].forEach(function (h) {
      if (h < x0 || h > x1 + 0.25) { return; }
      svg.appendChild(sv('text', { x: X(h), y: H - 4, 'text-anchor': 'middle', text: String(h) }));
    });
    svg.appendChild(sv('text', { x: padL - 4, y: padT + 8, 'text-anchor': 'end', text: num(hi, 1) }));
    svg.appendChild(sv('text', { x: padL - 4, y: H - padB, 'text-anchor': 'end', text: '0' }));
    series.forEach(function (s) {
      svg.appendChild(sv('path', { class: s.cls, d: 'M' + s.values.map(function (v, i) { return X(xs[i]).toFixed(1) + ' ' + Y(v).toFixed(1); }).join('L') }));
    });
    return svg;
  }

  function pageCounts(paper) {
    var page = PAGES.counts, health = page.health;
    var st = state.counts || (state.counts = { sel: null });
    paperHead(paper, page);
    lead(paper, 'pro.counts.lead', { manifest: page.manifest });
    headline(paper, tf('pro.counts.headline', { pass: page.passes, n: page.n }), 'pro.counts.headline_unit');
    paper.appendChild(el('div', { class: 'caption', text: t('pro.counts.map_legend') }));
    var grid = el('div', { class: 'pro-grid' });
    paper.appendChild(grid);
    var list = el('div', { class: 'wide' });
    list.appendChild(blockHead(t('pro.counts.stations_label'), 'independent', obsModelLegend()));
    var rows = page.stations.map(function (s) {
      return { cls: s.id === st.sel ? 'hot' : null, cells: [s.road, s.name, num(s.count, 0), num(s.model, 0),
        devCell(s.relative_pct, 1, ' %'), num(s.sqv, 3), s.passes ? t('pro.counts.rule_met') : '',
        pct(s.count_sv_share, 1) + ' / ' + pct(s.model_sv_share, 1)] };
    });
    var tbl = table([t('pro.counts.road'), t('pro.counts.station'), t('pro.counts.count'), t('pro.common.model'),
      t('pro.common.delta'), 'SQV', t('pro.counts.rule'), t('pro.counts.hgv_share')], rows,
      { numeric: [false, false, true, true, true, true, false, true] });
    list.appendChild(tbl);
    list.appendChild(el('div', { class: 'caption', text: t('pro.counts.caption') + ' ' +
      tf('pro.counts.without_count', { n: page.without_count.length, names: page.without_count.join(', ') }) }));
    grid.appendChild(list);
    var gaps = el('div', { class: 'box wide' }, [el('div', { class: 'label', text: t('pro.counts.missing_title') }), el('ul', {}, [
      el('li', { text: t('pro.counts.missing_lgv') }), el('li', { text: t('pro.counts.missing_bus') }),
      el('li', { text: t('pro.counts.missing_hgv') }), el('li', { text: t('pro.counts.defect_a2') })])]);
    grid.appendChild(gaps);
    // health board
    var hb = el('div');
    hb.appendChild(blockHead(t('pro.counts.health_label')));
    hb.appendChild(table([t('pro.common.item'), t('pro.common.count'), t('pro.common.share')], health.stage_counts.map(function (r) {
      return { cells: [t(r.key), num(r.value, 0), pct(r.share_pct, 2)] }; }), { numeric: [false, true, true] }));
    hb.appendChild(el('div', { class: 'caption', text: tf('pro.counts.coverage', { n: health.coverage }) }));
    grid.appendChild(hb);
    var stuck = el('div');
    stuck.appendChild(blockHead(t('pro.counts.stuck_label')));
    stuck.appendChild(table([t('pro.common.subpop'), t('pro.common.persons'), t('pro.counts.stuck'), t('pro.common.share')],
      health.stuck.map(function (s) {
        return { cells: [t('pro.subpop.' + s.subpopulation), num(s.persons, 0), num(s.stuck, 0), pct(s.share_pct, 3)] }; }),
      { numeric: [false, true, true, true] }));
    var empties = health.empty;
    stuck.appendChild(blockHead(tf('pro.counts.empty_label', { n: empties.length, checked: health.checked_tables })));
    if (health.missing_folders.length) {
      stuck.appendChild(el('div', { class: 'caption', text: tf('pro.counts.missing_folders', { names: health.missing_folders.join(', ') }) }));
    }
    stuck.appendChild(el('ul', { class: 'small' }, empties.slice(0, 14).map(function (e) {
      return el('li', { text: e.path }); })));
    if (empties.length > 14) { stuck.appendChild(el('div', { class: 'caption', text: tf('pro.counts.more', { n: empties.length - 14 }) })); }
    var skipped = health.suite.skipped.map(function (s) { return s.analysis + ': ' + s.reason; });
    stuck.appendChild(el('div', { class: 'caption', text: tf('pro.counts.suite', { ran: health.suite.ran.length,
      failed: health.suite.failed.length, skipped: skipped.join('; ') || '\u2013' }) }));
    grid.appendChild(stuck);
    var pop = el('div', { class: 'wide' });
    pop.appendChild(blockHead(t('pro.counts.population_label')));
    pop.appendChild(table([t('pro.counts.source'), t('pro.counts.control'), t('pro.counts.role'), t('pro.counts.cells'), 'SRMSE',
      t('pro.counts.mean_abs')], page.population.map(function (r) {
        return { cells: [r.source, r.control, t('pro.independence.' + r.independence), num(r.cells, 0), num(r.srmse, 4),
          num(r.mean_abs_delta_pp, 2) + ' pp'] };
      }), { numeric: [false, false, false, true, true, true] }));
    pop.appendChild(el('div', { class: 'caption', text: t('pro.counts.population_caption') }));
    grid.appendChild(pop);
    // field: stations
    var map = newMap({ aria: t('pro.counts.map_label'), cities: true, onEmpty: function () { st.sel = null; render(); } });
    drawGemeinden(map.data, function () { return TOK.palette.field; }, { hover: function () {}, click: function () {} });
    var maxRel = Math.max.apply(null, page.stations.map(function (s) { return Math.abs(s.relative_pct); }));
    page.stations.forEach(function (s) {
      var r = 3 + 13 * Math.sqrt(Math.abs(s.relative_pct) / maxRel);
      var c = sv('circle', { class: 'station ' + (s.relative_pct >= 0 ? 'above' : 'below') + (s.id === st.sel ? ' hot' : ''),
        cx: s.x, cy: s.y, r: r.toFixed(1) });
      c.appendChild(sv('title', { text: s.name + ' (' + s.road + '): ' + signed(s.relative_pct, 1) + ' %' }));
      c.addEventListener('click', function (e) { e.stopPropagation(); st.sel = st.sel === s.id ? null : s.id; render(); });
      operable(c, s.name + ' (' + s.road + ')');
      map.marks.appendChild(c);
    });
  }

  // ---------- routing ----------
  var RENDER = { region: pageRegion, travel: pageTravel, car: pageCar, day: pageDay, network: pageNetwork, form: pageForm,
    run: pageRun, counts: pageCounts };

  function render(keepScroll) {
    clearTimers();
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

  /* The page and the chosen language live in the address, so a reload or a shared link keeps both. */
  function remember() {
    history.replaceState(null, '', '#' + state.page + (state.lang === 'en' ? '?en' : ''));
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
    if (parts[1] === 'en' || /[?&]lang=en/.test(location.search)) { state.lang = 'en'; }
    state.page = PAGES[parts[0]] ? parts[0] : 'region';
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { ['region', 'travel', 'car', 'day', 'network', 'form', 'counts'].forEach(function (k) {
        if (state[k]) { state[k].sel = null; state[k].gem = null; state[k].type = null; state[k].group = null; } }); render(true); }
    });
    render();
  }
  init();
})();
