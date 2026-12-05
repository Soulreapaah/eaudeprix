(function(){
'use strict';
// Eau de Prix: search suggestions, the search page with filters, sorting of the lists, the photo viewer, the rows of cards,
// the country choice and the anonymous count of click-outs. Every page works without this script; it only adds comfort.
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const norm = s => String(s).toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/[^a-z0-9]+/g, ' ').trim();
const euro = v => v == null ? '' : '€ ' + Number(v).toFixed(2).replace('.', ',').replace(/\B(?=(\d{3})+(?!\d))/g, '.');
const ARROW = '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M5 12h14M13 6l6 6-6 6"/></svg>';
const EXT = '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M14 4h6v6M20 4l-9 9"/><path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/></svg>';
const INDEX = {};
// search-index.json rows (eaudeprix/build.py index_row): [ean, name, brand, price, our page, photo, kind, ml, gender,
//   shops in stock, label, cheapest shop, its link, sponsored (1/0), price difference between shops, deal score, rank,
//   [rating out of 5, number of ratings] or null]
function loadIndex(url){
  if (!INDEX[url]) INDEX[url] = fetch(url).then(r => r.json()).then(rows => rows.map(r => ({n:r[0], name:r[1], brand:r[2], price:r[3], url:r[4], img:r[5],
    kind:r[6], ml:r[7], gender:r[8], shops:r[9] || 0, label:r[10] || '', shop:r[11] || '', go:r[12] || '', sponsored:!!r[13], spread:r[14] || 0,
    deal:r[15] || 0, rank:r[16], rating:r[17] || null, key:' ' + norm(r[1] + ' ' + r[2] + ' ' + r[6] + ' ' + r[0])})));
  return INDEX[url];
}
// one sort for the lists and the search page (SORTS in eaudeprix/build.py); without the number a product goes last
const SORT_KEY = {
  '': r => -(r.rank == null ? 99999 : r.rank), rel: r => -(r.rank == null ? 99999 : r.rank),
  deal: r => r.price == null ? null : r.deal, price: r => r.price == null ? null : -r.price,
  spread: r => r.spread > 0 ? r.spread : null, name: r => null,
};
const sortRows = (list, k, get = x => x) => {
  if (k === 'name') return list.slice().sort((a, b) => String(get(a).name).localeCompare(String(get(b).name), 'nl'));
  const key = SORT_KEY[k] || SORT_KEY[''];
  return list.map(x => { const r = get(x); return [key(r), r, x]; })
    .sort((a, b) => ((a[0] == null) - (b[0] == null)) || (a[0] == null ? 0 : b[0] - a[0]) || String(a[1].name).localeCompare(String(b[1].name), 'nl'))
    .map(t => t[2]);
};
function search(rows, q){
  const t = norm(q).split(' ').filter(Boolean); if (!t.length) return [];
  return rows.map(r => {
    let score = 0;
    for (const x of t){
      if (r.n === x) score += 100; else if (r.key.includes(' ' + x + ' ') || r.key.endsWith(' ' + x)) score += 12;
      else if (r.key.includes(' ' + x)) score += 8; else if (x.length > 2 && r.key.includes(x)) score += 3; else return null;
    }
    return {r, score: score + (r.price != null ? 2 : 0) - Math.min(r.rank || 0, 2000) / 1000};
  }).filter(Boolean).sort((a, b) => b.score - a.score).slice(0, 80).map(x => x.r);
}
// the same card as the card macro (templates/macros.html)
const card = r => {
  const cc = (location.pathname.match(/^\/nl-(be|nl)\//) || [])[1] || '';
  const dec1 = v => Number(v).toFixed(1).replace('.', ',');
  const meta = `<span class="pcard-theme">${esc(r.brand)}</span>${r.kind ? `<span class="pcard-no">&nbsp;· ${esc(r.kind)}</span>` : ''}`
    + (r.rating ? `<span class="pcard-rate"><span class="stars stars-sm" style="--pct:${(r.rating[0] / 5 * 100).toFixed(1)}%" aria-hidden="true"></span>${dec1(r.rating[0])} <small>(${Number(r.rating[1]).toLocaleString('nl-BE')})</small></span>` : '');
  const price = r.price != null && r.go
    ? `<li class="pq-row"><span class="pq-pp"><b class="pq-p">${euro(r.price)}</b></span><span class="pq-at">${r.shops > 1 ? `laagste van ${r.shops} winkels` : `bij ${esc(r.shop)}`}</span><a class="btn btn-primary pq-btn" data-go="${esc(r.shop)}|${cc.toUpperCase()}" href="${esc(r.go)}" rel="${r.sponsored ? 'sponsored ' : ''}nofollow noopener" target="_blank" aria-label="Naar ${esc(r.shop)}, ${euro(r.price)}"><span class="pq-btn-l">Naar ${esc(r.shop)}</span>${EXT}</a></li>`
    : `<li class="pq-row is-none"><span class="pq-na">Nu niet op voorraad</span><a class="btn btn-secondary pq-btn" href="${esc(r.url)}"><span class="pq-btn-l">Bekijk prijzen</span>${ARROW}</a></li>`;
  return `<article class="pcard pcard-v5" data-n="${esc(r.n)}"><div class="pcard-media"><a class="pcard-img" href="${esc(r.url)}" tabindex="-1" aria-hidden="true">${r.img ? `<img src="${esc(r.img)}" alt="${esc(r.name)}" loading="lazy" width="240" height="180" referrerpolicy="no-referrer">` : `<span>${esc(r.brand)}</span>`}</a>`
    + (r.label ? `<span class="tag tag-${/verschil/.test(r.label) ? 'blue' : 'green'} pcard-label">${esc(r.label)}</span>` : '') + `</div>`
    + `<h3 class="pcard-t"><a href="${esc(r.url)}">${esc(r.name)}</a></h3><p class="pcard-meta">${meta}</p><div class="pq"><ul class="pq-rows">${price}</ul></div></article>`;
};

// search suggestions in the header
document.querySelectorAll('form.sbox').forEach(form => {
  const input = form.querySelector('input[type=search]'), list = form.querySelector('.sugg'), idx = form.dataset.index;
  let timer = null, active = -1;
  const opts = () => [...list.querySelectorAll('[role=option]:not([aria-disabled])')];
  const setActive = i => {
    const o = opts(); active = o.length ? i : -1;
    o.forEach((x, j) => x.classList.toggle('is-active', j === active));
    if (active < 0) input.removeAttribute('aria-activedescendant');
    else { input.setAttribute('aria-activedescendant', o[active].id); o[active].scrollIntoView({block: 'nearest'}); }
  };
  const close = () => { list.hidden = true; input.setAttribute('aria-expanded', 'false'); setActive(-1); };
  input.addEventListener('focus', () => { loadIndex(idx); });
  input.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const q = input.value.trim(); if (!q){ close(); return; }
      const res = search(await loadIndex(idx), q).slice(0, 6);
      list.innerHTML = res.length ? res.map((r, i) => `<a class="sugg-item" role="option" id="${list.id}-${i}" href="${esc(r.url)}">${r.img ? `<img class="sugg-img" src="${esc(r.img)}" alt="" width="40" height="40" referrerpolicy="no-referrer">` : ''}<div class="sugg-txt"><span class="sugg-n">${esc(r.brand)}</span><span class="sugg-name">${esc(r.name)}</span></div>${r.price != null ? `<div class="sugg-price"><small>vanaf</small>${euro(r.price)}</div>` : ''}</a>`).join('') + `<a class="sugg-all" role="option" id="${list.id}-all" href="${form.action}?q=${encodeURIComponent(q)}">Alle resultaten voor “${esc(q)}”</a>` : `<div class="sugg-empty" role="option" aria-disabled="true">Geen parfums gevonden voor “${esc(q)}”.</div>`;
      list.hidden = false; input.setAttribute('aria-expanded', 'true'); setActive(-1);
    }, 60);
  });
  input.addEventListener('keydown', e => {
    if (e.key === 'Escape') { close(); return; }
    const o = opts(), down = e.key === 'ArrowDown';
    if (list.hidden || !o.length) return;
    if (down || e.key === 'ArrowUp') { e.preventDefault(); setActive(active < 0 ? (down ? 0 : o.length - 1) : (active + (down ? 1 : -1) + o.length) % o.length); }
    else if (e.key === 'Enter' && active >= 0) { e.preventDefault(); o[active].click(); }
  });
  form.addEventListener('submit', async e => {  // an EAN goes straight to its page
    const q = input.value.trim().replace(/\s+/g, '');
    if (/^\d{8,14}$/.test(q)){ e.preventDefault(); const hit = (await loadIndex(idx)).find(r => r.n === q.padStart(13, '0')); location.href = hit ? hit.url : form.action + '?q=' + encodeURIComponent(q); }
  });
  document.addEventListener('click', e => { if (!form.contains(e.target)) close(); });
});

// the search page: free text plus filters and sort; the state lives in the URL, so a view can be linked
const results = document.getElementById('search-results');
if (results){
  const form = document.getElementById('search-filters'), count = document.getElementById('res-count'), more = document.getElementById('search-more');
  const title = document.getElementById('search-title'), STEP = 60;
  const params = new URLSearchParams(location.search);
  let shown = STEP;
  for (const el of form.elements){
    if (!el.name || !params.has(el.name)) continue;
    if (el.type === 'checkbox') el.checked = params.get(el.name) === '1'; else el.value = params.get(el.name);
  }
  document.querySelectorAll('input[form="search-filters"]').forEach(el => { if (params.has(el.name)) el.checked = el.value === params.get(el.name); });
  const q = params.get('q') || '';
  const panel = document.getElementById('filter-panel'), openBtn = document.querySelector('.js-filter-open'), nBadge = document.querySelector('.js-filter-n');
  const showPanel = on => { if (!panel || !openBtn) return; panel.classList.toggle('open', on); openBtn.setAttribute('aria-expanded', on ? 'true' : 'false'); };
  loadIndex(results.dataset.index).then(rows => {
    const inp = document.getElementById('q'); if (inp) inp.value = q;
    const base = q ? search(rows, q) : rows.slice();
    const render = () => {
      const f = Object.fromEntries(new FormData(form));
      const sortEl = document.querySelector('input[form="search-filters"]:checked');
      const sort = sortEl ? sortEl.value : 'rel';
      const max = parseFloat(f.max) || 0, min = parseFloat(f.min) || 0;
      let hits = base.filter(r => (!f.merk || r.brand === f.merk) && (!f.voor || r.gender === f.voor) && (!f.soort || r.kind === f.soort)
        && (!max || (r.price != null && r.price <= max)) && (!min || (r.price != null && r.price >= min))
        && (!f.stock || r.price != null) && (!f.multi || r.shops >= 2) && (!f.rated || r.rating));
      if (!(sort === 'rel' && q)) hits = sortRows(hits, sort);
      title.textContent = q ? `Resultaten voor “${q}”` : (f.merk ? `${f.merk} parfum` : 'Alle parfums');
      count.textContent = `${hits.length.toLocaleString('nl-BE')} ${hits.length === 1 ? 'parfum' : 'parfums'}`;
      results.innerHTML = hits.slice(0, shown).map(card).join('') || `<div class="empty">Geen parfums gevonden${q ? ` voor “${esc(q)}”` : ''}. Probeer minder filters of een merk, bijvoorbeeld Dior.</div>`;
      more.hidden = hits.length <= shown;
      const p = new URLSearchParams();
      if (q) p.set('q', q);
      for (const [k, v] of Object.entries(f)) if (v) p.set(k, v);
      if (sort !== 'rel') p.set('sort', sort);
      history.replaceState(null, '', location.pathname + (p.toString() ? '?' + p : ''));
      const n = ['merk', 'voor', 'soort', 'min', 'max', 'stock', 'multi', 'rated'].filter(k => f[k]).length;
      if (nBadge) { nBadge.textContent = String(n); nBadge.hidden = !n; }
    };
    if (openBtn) openBtn.addEventListener('click', () => showPanel(!panel.classList.contains('open')));
    form.querySelector('.js-filter-done')?.addEventListener('click', () => { showPanel(false); openBtn && openBtn.focus(); });
    form.querySelector('.js-filter-reset')?.addEventListener('click', () => { form.reset(); shown = STEP; render(); });
    form.addEventListener('input', () => { shown = STEP; render(); });
    form.addEventListener('change', () => { shown = STEP; render(); });
    document.querySelectorAll('input[form="search-filters"]').forEach(el => el.addEventListener('change', () => { shown = STEP; render(); }));
    more.addEventListener('click', () => { shown += STEP; render(); });
    render();
  });
}

// list pages: sort the cards in place with the buttons above them; the choice lives in the URL (?sort=price)
document.querySelectorAll('.sortbar').forEach(bar => {
  let grid = bar.nextElementSibling;
  while (grid && !grid.classList.contains('rlist')) grid = grid.nextElementSibling;
  if (!grid || !bar.querySelector('button[data-sort]')) return;
  const cards = [...grid.querySelectorAll(':scope > .pcard')];
  const num = (c, k) => c.dataset[k] === '' || c.dataset[k] == null ? null : parseFloat(c.dataset[k]);
  const rec = c => ({name: c.dataset.name || '', price: num(c, 'price'), spread: num(c, 'spread'), deal: num(c, 'deal'), rank: num(c, 'rank')});
  const apply = (b, push) => {
    const k = b.dataset.sort;
    sortRows(cards, k, rec).forEach(c => grid.appendChild(c));
    bar.querySelectorAll('[data-sort]').forEach(x => { x.classList.toggle('on', x === b); x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); });
    if (push) { const u = new URL(location.href); k ? u.searchParams.set('sort', k) : u.searchParams.delete('sort'); history.replaceState(null, '', u.pathname + u.search); }
  };
  bar.addEventListener('click', e => { const b = e.target.closest('button[data-sort]'); if (b) apply(b, true); });
  const want = new URLSearchParams(location.search).get('sort');
  const start = want != null && [...bar.querySelectorAll('button[data-sort]')].find(b => b.dataset.sort === want);
  if (start) apply(start, false);
});

// the product page: a buy bar appears once the price box is out of view
const buybar = document.querySelector('.buybar'), buyAnchor = document.querySelector('.sp-cta');
if (buybar && buyAnchor && window.IntersectionObserver){
  new IntersectionObserver(([e]) => {
    buybar.hidden = e.isIntersecting || e.boundingClientRect.top > 0;
    document.documentElement.style.scrollPaddingBottom = buybar.hidden ? '' : buybar.offsetHeight + 'px';
  }).observe(buyAnchor);
}

// the country choice in the header: kept in this browser and applied by the script at the top of every page
document.querySelectorAll('.js-land').forEach(seg => {
  seg.addEventListener('click', e => {
    const b = e.target.closest('.land-b');
    if (!b) return;
    try { localStorage.setItem('edp.land', b.dataset.land); } catch (err) {}
  });
});

// the product page: the photos, large on a click; with more than one, arrows move through them
document.querySelectorAll('.js-zoom').forEach(box => {
  const dlg = document.getElementById('zoom'), fig = box.closest('figure');
  const slides = () => [...box.querySelectorAll('.sp-img')];
  const at = () => Math.round(box.scrollLeft / Math.max(box.clientWidth, 1));
  if (dlg && dlg.showModal) {
    const open = img => { if (!img) return; dlg.querySelector('img').src = img.currentSrc || img.src; dlg.showModal(); };
    box.addEventListener('click', e => open(e.target.closest('img')));
    box.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open((slides()[at()] || box).querySelector('img')); } });
    dlg.addEventListener('click', () => dlg.close());
  }
  const count = fig && fig.querySelector('.sp-count');
  const go = d => { const n = slides().length; if (n > 1) box.scrollTo({left: ((at() + d + n) % n) * box.clientWidth, behavior: 'smooth'}); };
  fig && fig.querySelector('.sp-prev')?.addEventListener('click', () => go(-1));
  fig && fig.querySelector('.sp-next')?.addEventListener('click', () => go(1));
  if (count) box.addEventListener('scroll', () => { count.textContent = `${at() + 1} / ${slides().length}`; }, {passive: true});
});

// rows of cards: arrows in their head on a wide screen; past the last card back to the first
document.querySelectorAll('[data-row]').forEach(sec => {
  const row = sec.querySelector('.rlist-row');
  if (!row) return;
  const step = () => {
    const c = row.querySelector('.pcard'), gap = parseFloat(getComputedStyle(row).columnGap) || 0;
    const w = c ? c.getBoundingClientRect().width + gap : row.clientWidth;
    return Math.max(1, Math.floor((row.clientWidth + gap) / w)) * w;
  };
  const smooth = matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth';
  const go = d => {
    const max = row.scrollWidth - row.clientWidth;
    let left = row.scrollLeft + d * step();
    if (d > 0 && row.scrollLeft >= max - 2) left = 0; else if (d < 0 && row.scrollLeft <= 2) left = max;
    row.scrollTo({left, behavior: smooth});
  };
  sec.querySelector('.row-prev')?.addEventListener('click', () => go(-1));
  sec.querySelector('.row-next')?.addEventListener('click', () => go(1));
  const sync = () => sec.classList.toggle('row-on', row.scrollWidth - row.clientWidth > 2);
  addEventListener('resize', sync, {passive: true});
  sync();
});

// ---------- scanning a barcode with the camera: read on the device, only the number is used ----------
(() => {
  const dlg = document.getElementById('scan'), btns = document.querySelectorAll('.js-scan');
  const md = navigator.mediaDevices;
  if (!dlg || !btns.length || !window.isSecureContext || !md || !md.getUserMedia || !dlg.showModal) return;
  btns.forEach(b => { b.hidden = false; });
  const video = dlg.querySelector('video'), msg = dlg.querySelector('.scan-msg'), form = document.querySelector('form.sbox');
  const KEEP = 'Het beeld blijft op je toestel: we sturen niets door.';
  let stream = null, timer = null, reader = null, done = false;
  const stop = () => {
    clearInterval(timer); timer = null;
    if (reader) { try { reader.reset(); } catch (e) {} reader = null; }
    if (stream) { stream.getTracks().forEach(t => t.stop()); stream = null; }
    video.srcObject = null;
  };
  const found = async code => {
    if (done) return;
    done = true;
    stop();
    const digits = String(code).replace(/\D/g, ''), n = digits.padStart(13, '0');
    msg.textContent = `Gevonden: ${digits}. Even zoeken…`;
    let hit = null;
    try { hit = form && form.dataset.index ? (await loadIndex(form.dataset.index)).find(r => r.n === n) : null; } catch (e) {}
    location.href = hit ? hit.url : (form ? form.action : location.pathname.replace(/^(\/[a-z]{2}-[a-z]{2}\/).*$/, '$1zoeken/')) + '?q=' + encodeURIComponent(digits);
  };
  const lib = () => new Promise((ok, no) => {
    if (window.ZXing) return ok(window.ZXing);
    const s = document.createElement('script');
    s.src = dlg.dataset.lib; s.onload = () => ok(window.ZXing); s.onerror = no;
    document.head.appendChild(s);
  });
  const start = async () => {
    done = false;
    msg.textContent = 'Camera starten…';
    dlg.showModal();
    try { stream = await md.getUserMedia({video: {facingMode: {ideal: 'environment'}}, audio: false}); }
    catch (e) { msg.textContent = 'Geen toegang tot de camera. Typ het nummer onder de streepjescode in het zoekveld.'; return; }
    video.srcObject = stream;
    try { await video.play(); } catch (e) {}
    msg.textContent = KEEP;
    let native = null;
    try {
      if ('BarcodeDetector' in window) {
        const f = await window.BarcodeDetector.getSupportedFormats();
        if (f.includes('ean_13')) native = new window.BarcodeDetector({formats: ['ean_13', 'ean_8', 'upc_a', 'upc_e'].filter(x => f.includes(x))});
      }
    } catch (e) { native = null; }
    if (native) {
      timer = setInterval(async () => {
        if (!stream || video.readyState < 2) return;
        try { const c = await native.detect(video); if (c && c[0]) found(c[0].rawValue); } catch (e) {}
      }, 250);
      return;
    }
    try {
      const Z = await lib();
      const hints = new Map();
      hints.set(Z.DecodeHintType.POSSIBLE_FORMATS, [Z.BarcodeFormat.EAN_13, Z.BarcodeFormat.EAN_8, Z.BarcodeFormat.UPC_A, Z.BarcodeFormat.UPC_E]);
      reader = new Z.BrowserMultiFormatReader(hints, 250);
      reader.decodeFromStream(stream, video, res => { if (res) found(res.getText()); });
    } catch (e) { msg.textContent = 'Scannen lukt niet in deze browser. Typ het nummer onder de streepjescode in het zoekveld.'; }
  };
  btns.forEach(b => b.addEventListener('click', start));
  dlg.querySelector('.js-scan-x').addEventListener('click', () => dlg.close());
  dlg.addEventListener('close', stop);
})();

// ---------- price alerts (functions/api/alerts): the form only shows when sending works ----------
(() => {
  const API = (document.documentElement.dataset.root || '').replace(/\/+$/, '') + '/api/alerts';
  const ERR = {
    email: 'Vul een geldig e-mailadres in.',
    target: 'Vul een prijs in tussen € 1 en € 10.000.',
    limit: 'Je hebt al 25 alarmen op dit adres. Stop er eerst een paar via de link in je mails.',
    busy: 'Het is even te druk. Probeer het over een uur opnieuw.',
    unavailable: 'Prijsalarmen werken even niet. Probeer het later opnieuw.',
    mail_failed: 'We konden de bevestigingsmail niet versturen. Probeer het later opnieuw.',
    network: 'Geen verbinding. Controleer je internet en probeer het opnieuw.',
    other: 'Er ging iets mis. Probeer het later opnieuw.'
  };
  const wraps = document.querySelectorAll('.js-alerts-wrap');
  if (wraps.length) {
    fetch(API + '/ping', {headers: {accept: 'application/json'}, cache: 'no-store', credentials: 'same-origin'})
      .then(r => (r.ok ? r.json() : null)).then(j => { if (j && j.ok === true) wraps.forEach(w => { w.hidden = false; }); }).catch(() => {});
  }
  if (new URLSearchParams(location.search).get('fout') === '1') {
    document.querySelectorAll('[data-alert-fout]').forEach(el => { el.hidden = false; });
    document.querySelectorAll('[data-alert-ok]').forEach(el => { el.hidden = true; });
  }
  // '19,99', '19.99', '1.234,56', '€ 20' -> number or null
  const parseEuro = v => {
    let s = String(v || '').replace(/[^\d,.]/g, '');
    if (!s) return null;
    if (s.includes(',') && s.includes('.')) s = s.lastIndexOf(',') > s.lastIndexOf('.') ? s.replace(/\./g, '').replace(',', '.') : s.replace(/,/g, '');
    else if (s.includes(',')) { const i = s.lastIndexOf(','), tail = s.slice(i + 1); s = tail.length <= 2 ? s.slice(0, i).replace(/,/g, '') + '.' + tail : s.replace(/,/g, ''); }
    else if (/^\d{1,3}(\.\d{3})+$/.test(s)) s = s.replace(/\./g, '');
    const n = Number(s);
    return Number.isFinite(n) ? Math.round(n * 100) / 100 : null;
  };
  document.querySelectorAll('form.js-alert-form').forEach(form => {
    const el = form.elements, msg = form.querySelector('.js-alert-msg'), btn = form.querySelector('button[type="submit"]');
    const label = btn ? btn.innerHTML : '', box = form.querySelector('.js-alert-target');
    let done = false;
    const mode = () => (el.mode && el.mode.value) || 'any';
    const sync = () => { if (box) box.hidden = mode() !== 'target'; };
    const say = (text, ok) => { if (!msg) return; msg.textContent = text; msg.classList.toggle('err', ok === false); msg.classList.toggle('hint', ok === true); };
    const reopen = () => { if (done && btn) { done = false; btn.disabled = false; btn.innerHTML = label; } };
    form.addEventListener('change', e => { if (e.target && e.target.name === 'mode') { sync(); if (mode() === 'target' && el.target) el.target.focus(); } reopen(); });
    form.addEventListener('input', reopen);
    sync();
    form.addEventListener('submit', async e => {
      e.preventDefault();
      const d = form.dataset;
      const body = {email: el.email ? el.email.value.trim() : '', lc: d.lc, n: d.n, name: d.name, mode: mode(), target: null,
                    stock: Boolean(el.stock && el.stock.checked), website: el.website ? el.website.value : ''};
      const base = parseFloat(d.base);
      if (Number.isFinite(base) && base > 0) body.base = base;
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(body.email)) { say(ERR.email, false); if (el.email) el.email.focus(); return; }
      if (body.mode === 'target') {
        const t = parseEuro(el.target ? el.target.value : '');
        if (t === null || t < 1 || t > 10000) { say(ERR.target, false); if (el.target) el.target.focus(); return; }
        body.target = t;
      }
      if (btn) btn.disabled = true;
      form.setAttribute('aria-busy', 'true');
      say('Even geduld…');
      try {
        const r = await fetch(API, {method: 'POST', headers: {'content-type': 'application/json', accept: 'application/json'}, body: JSON.stringify(body), credentials: 'same-origin'});
        const j = await r.json().catch(() => ({}));
        if (r.ok && j.ok) {
          say('Bijna klaar: bevestig je alarm via de link in de mail die we je net stuurden.', true);
          form.reset(); sync(); done = true;
          if (btn) { btn.disabled = true; btn.textContent = 'Verstuurd: check je mailbox'; }
        } else {
          const key = j.error === 'invalid' ? j.field : j.error;
          say(Object.hasOwn(ERR, key) ? ERR[key] : ERR.other, false);
        }
      } catch (_) {
        say(ERR.network, false);
      } finally {
        if (btn && !done) btn.disabled = false;
        form.removeAttribute('aria-busy');
      }
    });
  });
})();

// click-outs: counted anonymously (shop, country, kind of page, EAN); no cookie, no identifier. See /api/clicks.
(() => {
  if (!navigator.sendBeacon) return;
  const KINDS = {'': 'home', deals: 'deals', merken: 'brand', merk: 'brand', damesparfum: 'category', herenparfum: 'category', 'unisex-parfum': 'category', cadeau: 'category', zoeken: 'search', parfum: 'product'};
  const kind = () => KINDS[location.pathname.replace(/^\/[a-z]{2}-[a-z]{2}(?=\/|$)/, '').split('/').filter(Boolean)[0] || ''] || 'other';
  const send = e => {
    if (e.type === 'auxclick' && e.button !== 1) return;
    const a = e.target.closest && e.target.closest('a[href]');
    if (!a) return;
    let u;
    try { u = new URL(a.href, location.href); } catch (_) { return; }
    if (u.host === location.host || !/^https?:$/.test(u.protocol)) return;
    const [s, c] = (a.dataset.go || '').split('|');
    const m = location.pathname.match(/-(\d{13})\/$/), card = a.closest('article[data-n]');
    const body = {s: s || u.hostname.replace(/^www\./, ''), c: c || '', p: kind(), k: a.dataset.go ? 'shop' : 'other', n: (m && m[1]) || (card && card.dataset.n) || ''};
    try { navigator.sendBeacon('/api/clicks', new Blob([JSON.stringify(body)], {type: 'text/plain'})); } catch (_) { /* never in the way */ }
  };
  document.addEventListener('click', send, true);
  document.addEventListener('auxclick', send, true);
})();
})();
