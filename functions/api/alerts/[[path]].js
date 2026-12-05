/**
 * Price alerts per product: Cloudflare Pages Function for /api/alerts and /api/alerts/*. JSON in, JSON out.
 * Taken from Clikkaboo (functions/api/alerts there), for one product (EAN) per alert.
 * Subscriptions live in KV (binding KV) under sub:{id}; em:{sha256(lowercased e-mail)}
 * lists the ids per address.
 *
 *   POST /api/alerts           subscribe: stays pending (7-day TTL) until the link in the confirmation mail is clicked
 *   GET  /api/alerts/confirm   ?id&t: activate, 302 to /{lc}/alarm-bevestigd/
 *   GET  /api/alerts/stop      ?id&t: delete, 302 to /{lc}/alarm-gestopt/ (t = confirmation token or stop_token)
 *   POST /api/alerts/stop      same, for List-Unsubscribe one-click; answers 200 because RFC 8058 forbids a redirect
 *   GET  /api/alerts/export    Bearer ALERTS_ADMIN_SECRET: active subscriptions, read by the alerts step of a round
 *   POST /api/alerts/mark      Bearer: {updates:[{id,last}]}, merged into each subscription after sending
 *   GET  /api/alerts/ping      {ok}: the site only shows the forms when sending works
 *
 * Settings (the Cloudflare step of the run sets them from the GitHub secrets): KV, BREVO_API_KEY, ALERT_FROM,
 * ALERT_FROM_NAME, SITE_URL, ALERTS_ADMIN_SECRET, REPLY_TO. Without KV, BREVO_API_KEY and ALERT_FROM the forms stay hidden.
 */

// The site: its name in mails, and per locale the delivery country, its name and where its pages start.
const SITE = {
  name: 'Eau de Prix',
  locales: {
    'nl-be': { country: 'BE', name: 'België', prefix: '/nl-be' },
    'nl-nl': { country: 'NL', name: 'Nederland', prefix: '/nl-nl' },
  },
};
const MAX_BODY = 4096;
const MAX_SUBS = 25;
const DAY_CAP = 100; // confirmation mails per day in total: a brake on misuse, well under Brevo's free 300 a day
const IP_CAP = 5; // subscriptions per visitor IP per hour
const PENDING_TTL = 7 * 24 * 3600;
const KV_BUDGET = 900; // KV allows 1,000 operations per invocation; past this, export answers with a cursor
const PAGE = 300;
const EMAIL_RE = /^[^\s@<>()[\]\\,;:"]{1,64}@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,24}|xn--[a-z0-9-]{1,59})$/i;
const ID_RE = /^[0-9a-f]{24}$/;
const EAN_RE = /^\d{13}$/;
const BREVO_URL = 'https://api.brevo.com/v3/smtp/email';
const MAIL = {
  subject: name => `Bevestig je prijsalarm voor ${name}`,
  sentence: (name, where, when, stock) => `Je krijgt een mail zodra ${name} in ${where} ${when}${stock ? ', en als het weer op voorraad is' : ''}.`,
  atMost: p => `${p} of minder kost`,
  below: p => `goedkoper wordt dan ${p}`,
  cheaper: 'goedkoper wordt',
  link: 'Bevestig je alarm via deze link:',
  button: 'Bevestig mijn prijsalarm',
  fallback: 'Werkt de knop niet? Open dan deze link:',
  ignore: 'Heb je dit niet aangevraagd? Negeer deze mail; zonder bevestiging versturen we niets.',
  stopLine: 'Toch geen alarm? Stop het hier:',
  noAlarm: 'Toch geen alarm?',
  stop: 'Stop dit alarm',
};
const BASE_HEADERS = { 'cache-control': 'no-store', 'x-content-type-options': 'nosniff', 'referrer-policy': 'no-referrer' };

class HttpError extends Error {
  constructor(status, body) {
    super(body.error);
    this.status = status;
    this.body = body;
  }
}

export async function onRequest(context) {
  const { request, env = {} } = context;
  try {
    return await route(request, env);
  } catch (e) {
    if (e instanceof HttpError) return json(e.body, e.status);
    console.error('alerts:', (e && e.stack) || e);
    return json({ error: 'server' }, 500);
  }
}

async function route(request, env) {
  const url = new URL(request.url);
  const path = url.pathname.replace(/^\/api\/alerts/, '').replace(/\/+$/, '');
  const allow = (methods, fn) => (methods.includes(request.method) ? fn() : json({ error: 'method' }, 405, { allow: methods.join(', ') }));
  switch (path) {
    case '': return allow(['POST'], () => subscribe(request, env));
    case '/confirm': return allow(['GET'], () => confirm(request, url, env));
    case '/stop': return allow(['GET', 'POST'], () => stop(request, url, env));
    case '/export': return allow(['GET'], () => exportSubs(request, url, env));
    case '/mark': return allow(['POST'], () => mark(request, env));
    case '/ping': return allow(['GET'], () => json({ ok: ready(env) }));
    default: return json({ error: 'not_found' }, 404);
  }
}

// Without a sender address Brevo cannot send either, so the forms stay hidden until ALERT_FROM is set too.
const ready = env => Boolean(env.KV && env.BREVO_API_KEY && env.ALERT_FROM);

// ---------- subscribe ----------
async function subscribe(request, env) {
  if (!ready(env)) return json({ error: 'unavailable' }, 503);
  const body = await readJson(request);
  if (body.website != null && String(body.website).trim() !== '') return json({ ok: true }); // honeypot: only bots fill it
  const v = validate(body);
  if (v.error) return json({ error: 'invalid', field: v.error }, 400);
  const idxKey = await indexKey(v.email);
  const ids = await liveIds(env, idxKey);
  if (ids.length >= MAX_SUBS) return json({ error: 'limit' }, 429);
  if (await overLimit(env, request)) return json({ error: 'busy' }, 429);
  const token = randomHex(24);
  const rec = { id: randomHex(12), ...v, status: 'pending', token_hash: await sha256Hex(token), stop_token: randomHex(24),
                created: new Date().toISOString(), last: {} };
  await env.KV.put('sub:' + rec.id, JSON.stringify(rec), { expirationTtl: PENDING_TTL });
  await env.KV.put(idxKey, JSON.stringify([...ids, rec.id]));
  if (await sendConfirmation(env, request, rec, token)) return json({ ok: true });
  await env.KV.delete('sub:' + rec.id); // nothing was sent: undo, so the visitor can simply try again
  await (ids.length ? env.KV.put(idxKey, JSON.stringify(ids)) : env.KV.delete(idxKey));
  return json({ error: 'mail_failed' }, 502);
}

// A brake on misuse (confirmation mails to strangers): counters in KV per day and per visitor IP per hour.
async function overLimit(env, request) {
  const now = new Date().toISOString();
  const ip = request.headers.get('cf-connecting-ip');
  const keys = ['rate:day:' + now.slice(0, 10)];
  if (ip) keys.push('rate:ip:' + (await sha256Hex(ip)).slice(0, 32) + ':' + now.slice(0, 13));
  const caps = [DAY_CAP, IP_CAP];
  const counts = await Promise.all(keys.map(k => env.KV.get(k)));
  if (counts.some((c, i) => Number(c) >= caps[i])) return true;
  await Promise.all(keys.map((k, i) => env.KV.put(k, String(Number(counts[i]) + 1), { expirationTtl: i ? 7200 : 2 * 86400 })));
  return false;
}

function validate(b) {
  const email = typeof b.email === 'string' ? b.email.trim() : '';
  if (email.length > 254 || !EMAIL_RE.test(email)) return { error: 'email' };
  if (typeof b.lc !== 'string' || !Object.hasOwn(SITE.locales, b.lc)) return { error: 'lc' };
  const n = typeof b.n === 'number' ? String(b.n) : b.n;
  if (typeof n !== 'string' || !EAN_RE.test(n)) return { error: 'n' };
  const name = cleanText(b.name, 160);
  if (!name) return { error: 'name' };
  let target = null;
  if (b.mode === 'target') {
    target = toNumber(b.target);
    if (!Number.isFinite(target) || target < 1 || target > 10000) return { error: 'target' };
    target = Math.round(target * 100) / 100;
  }
  const out = { email, lc: b.lc, country: SITE.locales[b.lc].country, kind: 'product', n, name, target, stock: b.stock === true };
  if (b.base != null && b.base !== '') {
    const base = toNumber(b.base);
    if (!Number.isFinite(base) || base <= 0 || base > 100000) return { error: 'base' };
    out.base = Math.round(base * 100) / 100;
  }
  return out;
}

function cleanText(v, max) {
  if (v == null || v === '') return '';
  if (typeof v !== 'string') return null;
  const s = v.replace(/[\u0000-\u001f\u007f-\u009f]/g, ' ').replace(/\s+/g, ' ').trim();
  return s.length > max ? null : s;
}

function toNumber(v) {
  if (typeof v === 'number') return v;
  if (typeof v === 'string' && /^\s*\d{1,6}(?:[.,]\d{1,2})?\s*$/.test(v)) return Number(v.trim().replace(',', '.'));
  return NaN;
}

// ---------- confirmation mail ----------
async function sendConfirmation(env, request, rec, token) {
  const api = new URL(siteUrl(env, request)).origin + '/api/alerts';
  const confirmUrl = `${api}/confirm?id=${rec.id}&t=${token}&lc=${rec.lc}`;
  const stopUrl = `${api}/stop?id=${rec.id}&t=${rec.stop_token}&lc=${rec.lc}`;
  const fromName = env.ALERT_FROM_NAME || SITE.name;
  const when = rec.target ? MAIL.atMost(euro(rec.target, true)) : rec.base ? MAIL.below(euro(rec.base)) : MAIL.cheaper;
  const sentence = MAIL.sentence(rec.name, SITE.locales[rec.lc].name, when, rec.stock);
  const textContent = [sentence, '', MAIL.link, confirmUrl, '', MAIL.ignore, '', MAIL.stopLine, stopUrl, '', fromName].join('\n');
  const htmlContent = '<!DOCTYPE html><html lang="nl"><head><meta charset="utf-8"></head>'
    + '<body style="margin:0;padding:24px 12px;background:#fbf8f7;font-family:Arial,Helvetica,sans-serif;color:#1f1520">'
    + '<div style="max-width:520px;margin:0 auto;background:#ffffff;border-radius:10px;padding:24px">'
    + `<p style="margin:0 0 18px;font-size:16px;line-height:1.5">${esc(sentence)}</p>`
    + `<p style="margin:0 0 18px"><a href="${esc(confirmUrl)}" style="display:inline-block;background:#b3264f;color:#ffffff;font-weight:bold;text-decoration:none;padding:12px 20px;border-radius:8px">${esc(MAIL.button)}</a></p>`
    + `<p style="margin:0 0 18px;font-size:14px;line-height:1.5;color:#5d5060">${esc(MAIL.fallback)}<br><a href="${esc(confirmUrl)}" style="color:#7a2f6b;word-break:break-all">${esc(confirmUrl)}</a></p>`
    + `<p style="margin:0 0 18px;font-size:14px;line-height:1.5;color:#5d5060">${esc(MAIL.ignore)}</p>`
    + `<p style="margin:0;font-size:13px;line-height:1.5;color:#5d5060">${esc(MAIL.noAlarm)} <a href="${esc(stopUrl)}" style="color:#5d5060">${esc(MAIL.stop)}</a>.</p>`
    + `<p style="margin:18px 0 0;font-size:13px;color:#5d5060">${esc(fromName)}</p></div></body></html>`;
  const payload = {
    sender: { name: fromName, email: env.ALERT_FROM },
    ...(env.REPLY_TO ? { replyTo: { email: env.REPLY_TO } } : {}),
    to: [{ email: rec.email }],
    subject: MAIL.subject(rec.name),
    htmlContent,
    textContent,
    headers: { 'List-Unsubscribe': `<${stopUrl}>`, 'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click' },
  };
  try {
    const timeout = typeof AbortSignal !== 'undefined' && AbortSignal.timeout ? AbortSignal.timeout(10000) : undefined;
    const r = await fetch(BREVO_URL, {
      method: 'POST',
      headers: { 'api-key': env.BREVO_API_KEY, 'content-type': 'application/json', accept: 'application/json' },
      body: JSON.stringify(payload),
      signal: timeout,
    });
    if (!r.ok) console.error('alerts: brevo answered', r.status);
    return r.ok;
  } catch (e) {
    console.error('alerts: brevo unreachable', e && e.message);
    return false;
  }
}

// ---------- confirm and stop ----------
const page = (env, request, lc, slug) => `${siteUrl(env, request)}${(SITE.locales[lc] || {}).prefix || ''}/${slug}/`;

async function confirm(request, url, env) {
  const fail = lc => redirect(page(env, request, lc, 'alarm-gestopt') + '?fout=1');
  if (!env.KV) return fail(lcHint(url));
  const rec = await load(env, url.searchParams.get('id'));
  if (!rec || !(await tokenOk(rec, url.searchParams.get('t'), false))) return fail(rec ? rec.lc : lcHint(url));
  if (rec.status !== 'active') {
    rec.status = 'active';
    rec.confirmed = new Date().toISOString();
    await env.KV.put('sub:' + rec.id, JSON.stringify(rec)); // no expirationTtl: an active alert lasts until it is stopped
    await supersede(env, rec);
  }
  return redirect(page(env, request, rec.lc, 'alarm-bevestigd'));
}

async function stop(request, url, env) {
  const oneClick = request.method === 'POST'; // List-Unsubscribe=One-Click from the mail program
  if (oneClick) await readBody(request); // only enforces the size limit; the content does not matter
  const done = lc => (oneClick ? json({ ok: true }) : redirect(page(env, request, lc, 'alarm-gestopt')));
  const fail = lc => (oneClick ? json({ error: 'invalid_token' }, 403) : redirect(page(env, request, lc, 'alarm-gestopt') + '?fout=1'));
  const id = url.searchParams.get('id') || '';
  if (!env.KV) return oneClick ? json({ error: 'unavailable' }, 503) : fail(lcHint(url));
  if (!ID_RE.test(id)) return fail(lcHint(url));
  const rec = await env.KV.get('sub:' + id, 'json');
  if (!rec) return done(lcHint(url)); // already stopped or expired: there is nothing left to send
  if (!(await tokenOk(rec, url.searchParams.get('t'), true))) return fail(rec.lc);
  await env.KV.delete('sub:' + id);
  const key = await indexKey(rec.email);
  const ids = await env.KV.get(key, 'json');
  const left = Array.isArray(ids) ? ids.filter(x => x !== id) : [];
  await (left.length ? env.KV.put(key, JSON.stringify(left)) : env.KV.delete(key));
  return done(rec.lc);
}

// A newly confirmed alert replaces older alerts of the same address for the same product in the same country.
async function supersede(env, rec) {
  const key = await indexKey(rec.email);
  const stored = await env.KV.get(key, 'json');
  const ids = Array.isArray(stored) ? stored : [];
  const recs = await Promise.all(ids.map(id => (id === rec.id ? rec : env.KV.get('sub:' + id, 'json'))));
  const keep = [];
  const drop = [];
  ids.forEach((id, i) => {
    const o = recs[i];
    if (!o) return; // expired pending request
    if (id !== rec.id && o.lc === rec.lc && o.n === rec.n && String(o.created) <= String(rec.created)) drop.push(id);
    else keep.push(id);
  });
  await Promise.all(drop.map(id => env.KV.delete('sub:' + id)));
  if (!keep.includes(rec.id)) keep.push(rec.id);
  await env.KV.put(key, JSON.stringify(keep));
}

// ---------- admin: export and mark ----------
async function exportSubs(request, url, env) {
  if (!env.KV) return json({ error: 'unavailable' }, 503);
  if (!authorized(request, env)) return json({ error: 'unauthorized' }, 401);
  const subs = [];
  let cursor = url.searchParams.get('cursor') || undefined;
  let ops = 0;
  for (;;) {
    const list = await env.KV.list({ prefix: 'sub:', cursor, limit: PAGE });
    const recs = await Promise.all(list.keys.map(k => env.KV.get(k.name, 'json')));
    ops += 1 + list.keys.length;
    for (const r of recs) {
      if (r && r.status === 'active') {
        const { token_hash, ...pub } = r; // eslint-disable-line no-unused-vars
        subs.push(pub);
      }
    }
    if (list.list_complete || !list.cursor) return json({ subs });
    cursor = list.cursor;
    if (ops + 1 + PAGE > KV_BUDGET) return json({ subs, cursor }); // the caller asks again with ?cursor=
  }
}

async function mark(request, env) {
  if (!env.KV) return json({ error: 'unavailable' }, 503);
  if (!authorized(request, env)) return json({ error: 'unauthorized' }, 401);
  const body = await readJson(request);
  if (!Array.isArray(body.updates)) return json({ error: 'invalid', field: 'updates' }, 400);
  let updated = 0;
  let skipped = 0;
  for (const u of body.updates.slice(0, 400)) {
    const last = u && cleanLast(u.last);
    const rec = last && ID_RE.test(String(u.id)) ? await env.KV.get('sub:' + u.id, 'json') : null;
    if (!rec || rec.status !== 'active') {
      skipped++;
      continue;
    }
    rec.last = { ...(rec.last || {}), ...last };
    await env.KV.put('sub:' + rec.id, JSON.stringify(rec));
    updated++;
  }
  return json({ ok: true, updated, skipped });
}

function cleanLast(last) {
  if (!last || typeof last !== 'object' || Array.isArray(last)) return null;
  const out = {};
  if (typeof last.sent_at === 'string' && last.sent_at.length <= 40) out.sent_at = last.sent_at;
  if (last.price === null || (typeof last.price === 'number' && Number.isFinite(last.price))) out.price = last.price;
  if (typeof last.stock === 'boolean') out.stock = last.stock;
  return out;
}

function authorized(request, env) {
  const secret = env.ALERTS_ADMIN_SECRET;
  return Boolean(secret) && safeEqual(request.headers.get('authorization') || '', `Bearer ${secret}`);
}

// ---------- helpers ----------
async function load(env, id) {
  return typeof id === 'string' && ID_RE.test(id) ? env.KV.get('sub:' + id, 'json') : null;
}

async function liveIds(env, key) {
  const ids = await env.KV.get(key, 'json');
  if (!Array.isArray(ids)) return [];
  const recs = await Promise.all(ids.map(id => env.KV.get('sub:' + id, 'json')));
  return ids.filter((_, i) => recs[i]); // unconfirmed requests expire after 7 days; their ids drop out here
}

const indexKey = async email => 'em:' + (await sha256Hex(email.toLowerCase()));

async function tokenOk(rec, t, allowStop) {
  if (typeof t !== 'string' || t.length < 24 || t.length > 200) return false;
  const viaConfirm = safeEqual(await sha256Hex(t), String(rec.token_hash || ''));
  const viaStop = allowStop && safeEqual(t, String(rec.stop_token || ''));
  return viaConfirm || viaStop;
}

function safeEqual(a, b) {
  let diff = a.length ^ b.length;
  for (let i = 0; i < Math.max(a.length, b.length); i++) diff |= (a.charCodeAt(i) || 0) ^ (b.charCodeAt(i) || 0);
  return diff === 0;
}

async function sha256Hex(s) {
  const d = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(s));
  return hex(new Uint8Array(d));
}

const randomHex = n => hex(crypto.getRandomValues(new Uint8Array(n)));
const hex = bytes => Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');

async function readBody(request) {
  if (Number(request.headers.get('content-length') || 0) > MAX_BODY) throw new HttpError(413, { error: 'too_large' });
  if (!request.body) return '';
  const reader = request.body.getReader();
  const chunks = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > MAX_BODY) {
      await reader.cancel().catch(() => {});
      throw new HttpError(413, { error: 'too_large' });
    }
    chunks.push(value);
  }
  const buf = new Uint8Array(size);
  let offset = 0;
  for (const c of chunks) {
    buf.set(c, offset);
    offset += c.byteLength;
  }
  return new TextDecoder().decode(buf);
}

async function readJson(request) {
  if (!/^application\/json\b/i.test(request.headers.get('content-type') || '')) throw new HttpError(415, { error: 'content_type' });
  let body;
  try {
    body = JSON.parse(await readBody(request));
  } catch (e) {
    if (e instanceof HttpError) throw e;
    throw new HttpError(400, { error: 'invalid', field: 'body' });
  }
  if (!body || typeof body !== 'object' || Array.isArray(body)) throw new HttpError(400, { error: 'invalid', field: 'body' });
  return body;
}

function json(obj, status = 200, extra = {}) {
  return new Response(JSON.stringify(obj), { status, headers: { 'content-type': 'application/json; charset=utf-8', ...BASE_HEADERS, ...extra } });
}

function redirect(location) {
  return new Response(null, { status: 302, headers: { location, ...BASE_HEADERS } });
}

const siteUrl = (env, request) => (env.SITE_URL || new URL(request.url).origin).replace(/\/+$/, '');

function lcHint(url) {
  const lc = url.searchParams.get('lc');
  return lc && Object.hasOwn(SITE.locales, lc) ? lc : Object.keys(SITE.locales)[0];
}

function euro(v, short = false) {
  const n = Number(v);
  const s = short && Number.isInteger(n) ? String(n) : n.toFixed(2).replace('.', ',');
  return '€ ' + s.replace(/^\d+/, d => d.replace(/\B(?=(\d{3})+$)/g, '.'));
}

const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
