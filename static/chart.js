/* Interactive price chart on set pages (loaded with defer; data in <script id="chart-json">, see brickradar/build.py chart_json).
   - The lowest price per day and the recommended price as a dashed line with its label "Adviesprijs € …"; no line per shop.
   - Period buttons 1M, 3M and Alles.
   - Hover, touch-drag or arrow keys: a crosshair with the lowest price (and its shop) on that day.
   - Without JavaScript the server-rendered SVG stays. */
(function () {
  'use strict';
  const box = document.getElementById('pchart'), dataEl = document.getElementById('chart-json');
  if (!box || !dataEl || !window.ResizeObserver) return;
  const D = JSON.parse(dataEl.textContent);
  const DAY = 86400000, T0 = Date.parse(D.start + 'T00:00:00Z'), N = D.n;
  const MON = ['jan', 'feb', 'mrt', 'apr', 'mei', 'jun', 'jul', 'aug', 'sep', 'okt', 'nov', 'dec'];
  const SVGNS = 'http://www.w3.org/2000/svg';
  const MONEY = ((typeof document !== 'undefined' && document.documentElement && document.documentElement.lang) || '').slice(0, 2) === 'fr' ? s => s.replace(/\./g, '\u00a0') + '\u00a0€' : s => '€ ' + s;  // "€ 1.234" in Dutch, "1 234 €" in French
  const eur = v => MONEY(v.toFixed(2).replace('.', ',').replace(/\B(?=(\d{3})+(?!\d))/g, '.'));
  const eur0 = v => MONEY(String(Math.round(v)).replace(/\B(?=(\d{3})+(?!\d))/g, '.'));
  const dayDate = i => new Date(T0 + i * DAY);
  const fmt = i => { const d = dayDate(i); return d.getUTCDate() + ' ' + MON[d.getUTCMonth()] + ' ' + d.getUTCFullYear(); };
  const esc = s => String(s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));

  // change points -> one value per day, with the cheapest shop of that day (for the tooltip)
  const series = D.series.filter(s => s.id === 'low').map(s => {
    const v = new Array(N).fill(null), shop = new Array(N).fill(null);
    s.pts.forEach((p, j) => {
      const to = j + 1 < s.pts.length ? s.pts[j + 1][0] : N;
      for (let i = p[0]; i < to; i++) { v[i] = p[1]; if (p.length > 2) shop[i] = p[2]; }
    });
    return {id: s.id, name: s.name, v, shop, cls: 'low', on: true};
  });
  const lines = [{id: 'rrp', name: 'Adviesprijs', value: D.rrp, cls: 'rrp', on: true}].filter(l => l.value);
  const RANGES = [['1M', 31], ['3M', 90], ['Alles', 1e9]];
  let range = N > 90 ? 90 : 1e9, hover = null;

  // UI: period buttons, plot, tooltip (the figures sit above the chart, not repeated here)
  box.innerHTML = '';
  box.classList.add('pc');
  const bar = el('div', 'pc-bar');
  const rangesEl = el('div', 'pc-ranges', {role: 'group', 'aria-label': 'Periode'});
  RANGES.forEach(([lab, days]) => {
    if (days < 1e9 && days > N + 31) return;
    const b = el('button', 'pc-r', {type: 'button'}); b.textContent = lab; b.dataset.days = days;
    b.addEventListener('click', () => { range = days; draw(); });
    rangesEl.appendChild(b);
  });
  bar.appendChild(rangesEl);
  const plot = el('div', 'pc-plot');
  const tip = el('div', 'pc-tip', {'aria-hidden': 'true'}); tip.hidden = true;
  const live = el('p', 'sr', {'aria-live': 'polite'});
  const slot = document.querySelector('.pc-slot');  // controls next to the section title when the page has room for them
  if (slot) { slot.appendChild(bar); box.append(plot, live); } else box.append(bar, plot, live);
  plot.appendChild(tip);

  let svg, geo;
  function el(tag, cls, attrs) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    for (const k in attrs || {}) e.setAttribute(k, attrs[k]);
    return e;
  }
  function s(tag, attrs, parent) {
    const e = document.createElementNS(SVGNS, tag);
    for (const k in attrs) e.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(e);
    return e;
  }
  function ticks(lo, hi, count) {
    const raw = (hi - lo) / count, mag = Math.pow(10, Math.floor(Math.log10(raw || 1))), f = raw / mag;
    const step = (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * mag;
    const out = [];
    for (let v = Math.floor(lo / step) * step; v <= hi + step * 1e-3; v += step) out.push(Math.round(v * 100) / 100);
    if (out[out.length - 1] < hi) out.push(out[out.length - 1] + step);
    return out;
  }

  function draw() {
    const from = Math.max(0, N - Math.min(range, N)), to = N - 1;
    const W = Math.max(280, plot.clientWidth), H = W < 520 ? 200 : 280;
    const m = {l: W < 520 ? 46 : 56, r: 12, t: 14, b: 26};
    const iw = W - m.l - m.r, ih = H - m.t - m.b, span = Math.max(1, to - from);
    // y range over what is visible
    let lo = Infinity, hi = -Infinity;
    series.forEach(x => { if (x.on) for (let i = from; i <= to; i++) if (x.v[i] != null) { lo = Math.min(lo, x.v[i]); hi = Math.max(hi, x.v[i]); } });
    if (lo === Infinity) { lo = 0; hi = 1; }
    lines.forEach(l => { if (l.on && l.value <= hi * 1.3 && l.value >= lo * 0.7) { lo = Math.min(lo, l.value); hi = Math.max(hi, l.value); } });
    const pad = Math.max((hi - lo) * 0.12, hi * 0.02);
    const tk = ticks(lo - pad, hi + pad, W < 520 ? 4 : 5), y0 = tk[0], y1 = tk[tk.length - 1];
    const X = i => m.l + (i - from) * iw / span, Y = v => m.t + (1 - (v - y0) / (y1 - y0)) * ih;
    geo = {from, to, X, Y, m, iw, ih, span, W, H};

    if (svg) svg.remove();
    svg = s('svg', {class: 'pc-svg', viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: 'img', 'aria-label': 'Prijsverloop, ' + fmt(from) + ' tot ' + fmt(to)});
    plot.insertBefore(svg, tip);
    tk.forEach(t => {
      s('line', {class: 'pc-grid', x1: m.l, x2: m.l + iw, y1: Y(t), y2: Y(t)}, svg);
      const tx = s('text', {class: 'pc-ax', x: m.l - 8, y: Y(t), dy: '0.32em', 'text-anchor': 'end'}, svg); tx.textContent = eur0(t);
    });
    // x labels: weeks for a month, months otherwise
    let lastX = -1e9;
    for (let i = from; i <= to; i++) {
      const d = dayDate(i), short = span <= 40;
      if (short ? d.getUTCDay() !== 1 : d.getUTCDate() !== 1) continue;
      const x = X(i);
      if (x < m.l + 14 || x > m.l + iw - 14 || x - lastX < (short ? 46 : 50)) continue;
      const tx = s('text', {class: 'pc-ax', x, y: m.t + ih + 18, 'text-anchor': 'middle'}, svg);
      tx.textContent = short ? d.getUTCDate() + ' ' + MON[d.getUTCMonth()] : MON[d.getUTCMonth()] + (d.getUTCMonth() === 0 ? ' ’' + String(d.getUTCFullYear()).slice(2) : '');
      lastX = x;
    }
    s('line', {class: 'pc-axis', x1: m.l, x2: m.l + iw, y1: m.t + ih, y2: m.t + ih}, svg);
    const shown = lines.filter(l => l.on && l.value >= y0 && l.value <= y1);
    shown.forEach(l => s('line', {class: 'pc-' + l.cls, x1: m.l, x2: m.l + iw, y1: Y(l.value), y2: Y(l.value)}, svg));
    // the step line of the lowest price
    series.forEach(x => {
      if (!x.on) return;
      let d = '', open = false;
      for (let i = from; i <= to; i++) {
        const v = x.v[i];
        if (v == null) { open = false; continue; }
        if (!open) { d += `M${X(i).toFixed(1)},${Y(v).toFixed(1)}`; open = true; }
        else if (v !== x.v[i - 1]) d += `H${X(i).toFixed(1)}V${Y(v).toFixed(1)}`;
        if (i === to || x.v[i + 1] == null) d += `H${(i === to ? X(i) : X(i + 1)).toFixed(1)}`;
      }
      if (d) s('path', {class: 'pc-ln pc-' + x.cls, d}, svg);
    });
    // the dashed line's label on top, so the price line never hides it: "Adviesprijs € 499,99", as in the server SVG
    shown.forEach(l => { s('text', {class: 'pc-' + l.cls + '-l', x: m.l + 6, y: Y(l.value) - 6}, svg).textContent = l.name + ' ' + eur(l.value); });
    // markers on the lowest price: cheapest day in this period and today
    const low = series[0];
    let minI = null;
    for (let i = from; i <= to; i++) if (low.v[i] != null && (minI === null || low.v[i] < low.v[minI])) minI = i;
    if (low.on && minI !== null) {
      s('circle', {class: 'pc-dot pc-dot-min', cx: X(minI), cy: Y(low.v[minI]), r: 4.5}, svg);
      const lab = s('text', {class: 'pc-lab', x: Math.min(Math.max(X(minI), m.l + 70), m.l + iw - 70), y: Math.min(Y(low.v[minI]) + 20, m.t + ih - 6), 'text-anchor': 'middle'}, svg);
      lab.textContent = 'Laagste ' + eur0(low.v[minI]);
      if (low.v[to] != null && minI !== to) {
        s('circle', {class: 'pc-dot', cx: X(to), cy: Y(low.v[to]), r: 4.5}, svg);
      }
    }
    // crosshair
    geo.xh = s('line', {class: 'pc-xh', x1: 0, x2: 0, y1: m.t, y2: m.t + ih, visibility: 'hidden'}, svg);
    geo.dots = s('g', {class: 'pc-hdots'}, svg);
    const hit = s('rect', {class: 'pc-hit', x: m.l, y: m.t, width: iw, height: ih, tabindex: 0, 'aria-label': 'Prijzen per dag: gebruik de pijltjestoetsen'}, svg);
    hit.addEventListener('pointermove', onPointer);
    hit.addEventListener('pointerdown', onPointer);
    hit.addEventListener('pointerleave', e => { if (e.pointerType === 'mouse') hide(); });
    hit.addEventListener('keydown', onKey);
    hit.addEventListener('blur', hide);

    // buttons and stats
    rangesEl.querySelectorAll('.pc-r').forEach(b => b.setAttribute('aria-pressed', String(+b.dataset.days === range || (range >= N && +b.dataset.days >= 1e9))));
    let cnt = 0;
    for (let i = from; i <= to; i++) if (low.v[i] != null) cnt++;
    live.textContent = cnt ? `Laagste prijs in deze periode ${eur(low.v[minI])} op ${fmt(minI)}.` : '';
    if (hover !== null) show(Math.min(Math.max(hover, from), to));
  }

  function onPointer(e) {
    const r = svg.getBoundingClientRect(), x = (e.clientX - r.left) * geo.W / r.width;
    const i = Math.round(geo.from + (x - geo.m.l) / geo.iw * geo.span);
    show(Math.min(Math.max(i, geo.from), geo.to));
  }
  function onKey(e) {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight' && e.key !== 'Escape') return;
    e.preventDefault();
    if (e.key === 'Escape') return hide();
    const step = e.shiftKey ? 7 : 1;
    show(Math.min(Math.max((hover === null ? geo.to : hover) + (e.key === 'ArrowLeft' ? -step : step), geo.from), geo.to));
  }
  function hide() { hover = null; tip.hidden = true; if (geo) { geo.xh.setAttribute('visibility', 'hidden'); geo.dots.innerHTML = ''; } }
  function show(i) {
    hover = i;
    const x = geo.X(i);
    geo.xh.setAttribute('x1', x); geo.xh.setAttribute('x2', x); geo.xh.setAttribute('visibility', 'visible');
    geo.dots.innerHTML = '';
    const rows = [];
    series.forEach(sr => {
      if (!sr.on || sr.v[i] == null) return;
      s('circle', {class: 'pc-hdot pc-' + sr.cls, cx: x, cy: geo.Y(sr.v[i]), r: sr.id === 'low' ? 5 : 4}, geo.dots);
      rows.push({cls: sr.cls, name: sr.id === 'low' && sr.shop[i] != null ? 'Laagste · ' + D.shops[sr.shop[i]] : sr.name, v: sr.v[i], low: sr.id === 'low'});
    });
    lines.forEach(l => { if (l.on) rows.push({cls: l.cls, name: l.name, v: l.value}); });
    rows.sort((a, b) => (b.low ? 1 : 0) - (a.low ? 1 : 0) || a.v - b.v);
    tip.innerHTML = `<div class="pc-tip-d">${fmt(i)}</div>` + (rows.length ? rows.map(r => `<div class="pc-tip-r${r.low ? ' strong' : ''}"><i class="pc-${r.cls}"></i><span>${esc(r.name)}</span><b>${eur(r.v)}</b></div>`).join('') : '<div class="pc-tip-r">Niet op voorraad</div>');
    tip.hidden = false;
    const pw = plot.clientWidth, tw = tip.offsetWidth, px = x * pw / geo.W;
    let left = px + 14;
    if (left + tw > pw - 4) left = px - tw - 14;
    tip.style.left = Math.max(4, left) + 'px';
  }

  document.addEventListener('pointerdown', e => { if (!plot.contains(e.target)) hide(); });
  let raf = 0;
  new ResizeObserver(() => { cancelAnimationFrame(raf); raf = requestAnimationFrame(draw); }).observe(plot);
  draw();
})();
