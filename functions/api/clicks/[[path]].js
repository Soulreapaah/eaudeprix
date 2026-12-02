/**
 * Eau de Prix click-outs: Cloudflare Pages Function for /api/clicks and /api/clicks/export.
 * Counts anonymous clicks to shops: which shop, which country, which kind of page (and the EAN on a product page),
 * so we learn which pages and shops lead to a purchase. No cookies, no IP address, nothing that leads back to a visitor.
 *
 *   POST /api/clicks         {s: shop, c: BE|NL|'', p: page kind, k: shop|other, n: EAN?} -> 204, always
 *                            (also when it is not counted: a page never waits for this or shows an error)
 *   GET  /api/clicks/export  Bearer ALERTS_ADMIN_SECRET, ?days=1..120 (default 30): the counts per day, read by
 *                            python -m eaudeprix.clicks
 *
 * One KV key per click, clk:{YYYY-MM-DD}:{random}, with the facts as metadata and a lifetime of 120 days: no key is ever
 * written twice (KV allows one write per key per second) and the export only lists keys, it never reads values.
 * Floods are braked in the edge cache: per visitor at most IP_CAP clicks an hour, kept under a hash of the IP address
 * salted with the hour, which the cache forgets after that hour. KV itself never sees the address.
 * Settings: KV (the binding the alerts use), ALERTS_ADMIN_SECRET, CLICK_SAMPLE (0.01..1, default 1: every click is
 * written; lower it when KV writes get scarce, a written click then counts for 1/CLICK_SAMPLE).
 */

const MAX_BODY = 512;
const TTL = 120 * 24 * 3600;
const IP_CAP = 60;
const LIST_BUDGET = 50; // list calls per export (1,000 keys each)
const PAGES = ['home', 'product', 'deals', 'brand', 'category', 'search', 'other'];
const SHOP_RE = /^[\p{L}\p{N} .&'+-]{1,40}$/u;
const SET_RE = /^\d{8,14}$/;
const DAY_RE = /^\d{4}-\d{2}-\d{2}$/;
const HEADERS = { 'cache-control': 'no-store', 'x-content-type-options': 'nosniff', 'referrer-policy': 'no-referrer' };

export async function onRequest(context) {
  const { request, env = {} } = context;
  try {
    const path = new URL(request.url).pathname.replace(/^\/api\/clicks/, '').replace(/\/+$/, '');
    if (path === '' && request.method === 'POST') return await count(request, env);
    if (path === '/export' && request.method === 'GET') return await exportCounts(request, env);
    return json({ error: path === '' || path === '/export' ? 'method' : 'not_found' }, path === '' || path === '/export' ? 405 : 404);
  } catch (e) {
    console.error('clicks:', (e && e.stack) || e);
    return path204();
  }
}

// ---------- counting ----------
async function count(request, env) {
  if (!env.KV) return path204();
  const origin = request.headers.get('origin');
  if (origin && new URL(origin).host !== new URL(request.url).host) return path204(); // only our own pages count
  const text = await request.text();
  if (!text || text.length > MAX_BODY) return path204();
  let b;
  try { b = JSON.parse(text); } catch (_) { return path204(); }
  const click = clean(b);
  if (!click) return path204();
  if (await flooded(request)) return path204();
  const rate = Math.min(1, Math.max(0.01, Number(env.CLICK_SAMPLE) || 1));
  if (rate < 1 && Math.random() >= rate) return path204();
  if (rate < 1) click.w = Math.round(1 / rate);
  const day = new Date().toISOString().slice(0, 10);
  await env.KV.put(`clk:${day}:${randomId()}`, '', { expirationTtl: TTL, metadata: click });
  return path204();
}

function clean(b) {
  if (!b || typeof b !== 'object') return null;
  const s = typeof b.s === 'string' ? b.s.trim() : '';
  const c = b.c === 'BE' || b.c === 'NL' ? b.c : '';
  const p = PAGES.includes(b.p) ? b.p : 'other';
  const k = b.k === 'shop' ? 'shop' : 'other';
  const n = typeof b.n === 'string' && SET_RE.test(b.n) ? b.n : '';
  if (!SHOP_RE.test(s)) return null;
  const out = { s, p, k };
  if (c) out.c = c;
  if (n) out.n = n;
  return out;
}

async function flooded(request) {
  if (typeof caches === 'undefined' || !caches.default) return false;
  const ip = request.headers.get('cf-connecting-ip');
  if (!ip) return false;
  const hour = new Date().toISOString().slice(0, 13);
  const key = new Request('https://clicks.invalid/' + (await sha256Hex(`${hour}|${ip}`)));
  const hit = await caches.default.match(key);
  const n = hit ? Number(await hit.text()) || 0 : 0;
  if (n >= IP_CAP) return true;
  await caches.default.put(key, new Response(String(n + 1), { headers: { 'cache-control': 'max-age=3600' } }));
  return false;
}

// ---------- export ----------
async function exportCounts(request, env) {
  if (!authorized(request, env)) return json({ error: 'unauthorized' }, 401);
  if (!env.KV) return json({ error: 'unavailable' }, 503);
  const want = Number(new URL(request.url).searchParams.get('days')) || 30;
  const daysBack = Math.min(120, Math.max(1, Math.floor(want)));
  const from = new Date(Date.now() - (daysBack - 1) * 86400000).toISOString().slice(0, 10);
  const days = {};
  let cursor, calls = 0, truncated = false;
  do {
    if (calls++ >= LIST_BUDGET) { truncated = true; break; }
    const page = await env.KV.list({ prefix: 'clk:', cursor, limit: 1000 });
    for (const k of page.keys) {
      const day = k.name.slice(4, 14);
      const m = k.metadata;
      if (!DAY_RE.test(day) || day < from || !m || typeof m.s !== 'string') continue;
      const w = Number(m.w) > 1 ? Number(m.w) : 1;
      const d = (days[day] ||= { total: 0, shops: {}, pages: {}, kinds: {}, sets: {} });
      d.total += w;
      const shop = m.c ? `${m.s}|${m.c}` : m.s;
      d.shops[shop] = (d.shops[shop] || 0) + w;
      d.pages[m.p] = (d.pages[m.p] || 0) + w;
      d.kinds[m.k] = (d.kinds[m.k] || 0) + w;
      if (m.n) d.sets[m.n] = (d.sets[m.n] || 0) + w;
    }
    cursor = page.list_complete ? undefined : page.cursor;
  } while (cursor);
  return json({ from, days, truncated });
}

// ---------- helpers ----------
function authorized(request, env) {
  const secret = env.ALERTS_ADMIN_SECRET;
  return Boolean(secret) && safeEqual(request.headers.get('authorization') || '', `Bearer ${secret}`);
}

function safeEqual(a, b) {
  let diff = a.length ^ b.length;
  for (let i = 0; i < Math.max(a.length, b.length); i++) diff |= (a.charCodeAt(i) || 0) ^ (b.charCodeAt(i) || 0);
  return diff === 0;
}

function randomId() {
  const b = new Uint8Array(9);
  crypto.getRandomValues(b);
  return Array.from(b, x => x.toString(16).padStart(2, '0')).join('');
}

async function sha256Hex(s) {
  const d = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(s));
  return Array.from(new Uint8Array(d), x => x.toString(16).padStart(2, '0')).join('');
}

function path204() {
  return new Response(null, { status: 204, headers: HEADERS });
}

function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), { status, headers: { 'content-type': 'application/json; charset=utf-8', ...HEADERS } });
}
