"""Sets up Cloudflare and Brevo from the GitHub secrets, so nobody has to click through their dashboards.

Runs in GitHub Actions before the build (workflow step "Cloudflare en mail instellen"). Every part is idempotent and is
skipped when its secret or the domain is missing. A failure is reported in the run summary (and as a warning when Marvin
has to act) and never stops the deploy.

- Cloudflare account: CLOUDFLARE_ACCOUNT_ID, or looked up with the token (the first account it can see).
- Pages project: created when missing. Its pages.dev address comes from the project, because Cloudflare adds a few
  characters when the name is already taken.
- KV namespace (prijsalarmen, gedeelde lijsten): the one the project already binds as KV, else one titled like the project.
- Pages settings: the KV binding, SITE_URL, REPLY_TO, ALERT_FROM_NAME, and with a Brevo key also BREVO_API_KEY,
  ALERTS_ADMIN_SECRET (derived from the Brevo key unless set) and ALERT_FROM.
- Own domain (site.json "domain"), once it is a zone in the same account: Pages custom domains for apex and www, and
  their CNAMEs. As soon as the apex is active the site builds with that address and keeps it (util.CLOUD_STATE), so a
  hiccup in one run never flips the canonical URLs back to pages.dev.
- Brevo: sender domain, its DNS records in Cloudflare (DNS only), authentication, then one test mail from
  alarm@<domain> to contact_email. Transactional mail from an authenticated domain needs no declared sender.
  ALERT_FROM is only set after that test, so the alarm forms never show too early. When Brevo later says no for sure
  (key refused, domain not authenticated, mail not active), ALERT_FROM is deleted again; a hiccup changes nothing.

Token rights: Account / Cloudflare Pages / Edit, Account / Workers KV Storage / Edit, Zone / Zone / Read, Zone / DNS / Edit.
"""
import os
from urllib.parse import urlparse

import requests

from . import util
from .util import derived_admin_secret, env, load_json, log, save_json, setup_logging, site_config

CF = "https://api.cloudflare.com/client/v4"
BREVO = "https://api.brevo.com/v3"
TIMEOUT = 30
RIGHTS = (("/dns_records", "Zone / DNS / Edit"), ("/storage/kv", "Account / Workers KV Storage / Edit"),
          ("/pages/", "Account / Cloudflare Pages / Edit"), ("/zones", "Zone / Zone / Read"))


class ApiError(Exception):
    def __init__(self, msg, status=None):
        super().__init__(msg)
        self.status = status


class Notes(list):
    """Lines for the run summary; warn() marks the ones that ask Marvin to do something."""

    def __init__(self):
        super().__init__()
        self.warnings = []

    def warn(self, text):
        self.append(text)
        self.warnings.append(text)


def cf(method, path, token, params=None, body=None):
    r = requests.request(method, CF + path, params=params, json=body, timeout=TIMEOUT,
                         headers={"Authorization": f"Bearer {token}"})
    try:
        data = r.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise ApiError(f"{method} {path}: HTTP {r.status_code}", r.status_code)
    if r.status_code >= 400 or not data.get("success", False):
        errs = "; ".join(f"{e.get('code')} {e.get('message')}" for e in data.get("errors") or []) or f"HTTP {r.status_code}"
        right = next((name for part, name in RIGHTS if part in path), None)
        if r.status_code in (401, 403) and right:
            errs += f" (ontbreekt het tokenrecht {right}?)"
        raise ApiError(f"{method} {path}: {errs}", r.status_code)
    return data


def brevo(method, path, key, body=None):
    r = requests.request(method, BREVO + path, json=body, timeout=TIMEOUT,
                         headers={"api-key": key, "accept": "application/json", "content-type": "application/json"})
    try:
        data = r.json() if r.content else {}
    except ValueError:
        data = {}
    return r.status_code, data if isinstance(data, dict) else {}


def why(status, data):
    return f"HTTP {status}" + (f", {data['message']}" if data.get("message") else "")


def problem(notes, what, e):
    """A refused token (401/403: a right is missing) needs Marvin; anything else retries by itself in the next run."""
    (notes.warn if getattr(e, "status", None) in (401, 403) else notes.append)(f"{what}: {e}")


def find_account(token, given=None):
    if given:
        return given
    accounts = cf("GET", "/accounts", token, params={"per_page": 50}).get("result") or []
    if not accounts:
        raise ApiError("the token sees no Cloudflare account")
    if len(accounts) > 1:
        log.warning("cloud: %d accounts visible, using %s", len(accounts), accounts[0].get("name"))
    return accounts[0]["id"]


def ensure_project(token, acct, name):
    try:
        return cf("GET", f"/accounts/{acct}/pages/projects/{name}", token)["result"], False
    except ApiError as e:
        if e.status != 404:
            raise
    return cf("POST", f"/accounts/{acct}/pages/projects", token, body={"name": name, "production_branch": "main"})["result"], True


def bound_kv(project):
    """The namespace the project already binds as KV (a binding made by hand included), so its data is never orphaned."""
    prod = ((project or {}).get("deployment_configs") or {}).get("production") or {}
    return ((prod.get("kv_namespaces") or {}).get("KV") or {}).get("namespace_id")


def ensure_kv(token, acct, title):
    page, per_page = 1, 100
    while True:
        found = cf("GET", f"/accounts/{acct}/storage/kv/namespaces", token,
                   params={"per_page": per_page, "page": page}).get("result") or []
        for ns in found:
            if ns.get("title") == title:
                return ns["id"], False
        if len(found) < per_page:  # the list gives no page count: a short page is the last one
            break
        page += 1
    return cf("POST", f"/accounts/{acct}/storage/kv/namespaces", token, body={"title": title})["result"]["id"], True


def set_pages_env(token, acct, project, kv_id, plain, secret, remove=()):
    """PATCH merges with what Pages already has: empty values leave a setting alone, names in remove are deleted (null)."""
    env_vars = {k: {"type": "plain_text", "value": v} for k, v in plain.items() if v}
    env_vars.update({k: {"type": "secret_text", "value": v} for k, v in secret.items() if v})
    env_vars.update({k: None for k in remove})
    prod = {"env_vars": env_vars, "kv_namespaces": {"KV": {"namespace_id": kv_id}}}
    cf("PATCH", f"/accounts/{acct}/pages/projects/{project}", token, body={"deployment_configs": {"production": prod}})
    return sorted(k for k, v in env_vars.items() if v)


def find_zone(token, domain):
    zones = cf("GET", "/zones", token, params={"name": domain}).get("result") or []
    return zones[0]["id"] if zones else None


def ensure_pages_domains(token, acct, project, names):
    have = {d.get("name"): d.get("status") for d in
            cf("GET", f"/accounts/{acct}/pages/projects/{project}/domains", token).get("result") or []}
    for n in names:
        if n not in have:
            have[n] = cf("POST", f"/accounts/{acct}/pages/projects/{project}/domains", token, body={"name": n})["result"].get("status")
    return have


def unquote(s):
    s = (s or "").strip()
    return s[1:-1] if len(s) >= 2 and s[0] == s[-1] == '"' else s


def upsert_dns(token, zone, rtype, name, content, proxied=False, prefix=None):
    """Creates the record, or fixes it when a record of that type and name (and, for TXT, that prefix) differs.
    Returns 'ok', 'nieuw' or 'aangepast'."""
    recs = cf("GET", f"/zones/{zone}/dns_records", token, params={"type": rtype, "name": name}).get("result") or []
    norm = (lambda v: unquote(v).rstrip(".").lower()) if rtype == "CNAME" else unquote
    for r in recs:
        if norm(r.get("content")) == norm(content):
            return "ok"
    body = {"type": rtype, "name": name, "content": content, "ttl": 1}
    if rtype in ("A", "AAAA", "CNAME"):
        body["proxied"] = proxied
    match = recs if rtype == "CNAME" else [r for r in recs if prefix and unquote(r.get("content")).startswith(prefix)]
    if match:
        cf("PUT", f"/zones/{zone}/dns_records/{match[0]['id']}", token, body=body)
        return "aangepast"
    cf("POST", f"/zones/{zone}/dns_records", token, body=body)
    return "nieuw"


def point_to_site(token, zone, name, target, notes):
    try:
        if upsert_dns(token, zone, "CNAME", name, target, proxied=True) != "ok":
            notes.append(f"DNS: {name} wijst nu naar de site")
    except ApiError as e:
        if e.status in (401, 403):
            notes.warn(f"DNS: {name}: {e}")
        else:
            notes.warn(f"DNS: {name} niet gezet ({e}). Staat er nog een A- of AAAA-record voor {name}? "
                       "Verwijder dat in Cloudflare bij DNS; de volgende run zet de site erop.")


def fqdn(host, domain):
    h = (host or "").strip().rstrip(".")
    if h in ("", "@"):
        return domain
    return h if h == domain or h.endswith("." + domain) else f"{h}.{domain}"


def brevo_records(dns_records, domain):
    """[(type, name, value)] from Brevo's dns_records (brevo_code, dkim_record or dkim1/dkim2, dmarc_record)."""
    out = []
    for rec in (dns_records or {}).values():
        if isinstance(rec, dict) and rec.get("type") and rec.get("value"):
            out.append((rec["type"].upper(), fqdn(rec.get("host_name"), domain), rec["value"].strip()))
    return out


def setup_brevo(token, zone, key, domain, sender, site_name, contact, notes, state):
    """Brevo domain, its DNS, authentication and a one-time test mail. True: mail works. False: Brevo says not (yet), so
    the forms must be hidden. None: unknown in this run (a hiccup), so nothing changes."""
    status, d = brevo("GET", f"/senders/domains/{domain}", key)
    if status in (400, 404):  # "Domain does not exist": add it
        status, made = brevo("POST", "/senders/domains", key, {"name": domain})
        if status not in (200, 201):
            notes.warn(f"Brevo: domein toevoegen lukte niet ({why(status, made)})")
            return False
        status, d = brevo("GET", f"/senders/domains/{domain}", key)
    if status in (401, 403):
        notes.warn(f"Brevo weigert de sleutel ({why(status, d)}): controleer BREVO_API_KEY en zet de IP-blokkering uit")
        return False
    if status != 200:
        notes.append(f"Brevo: domein ophalen lukte niet ({why(status, d)})")
        return None
    changed = []
    for rtype, name, value in brevo_records(d.get("dns_records"), domain):
        if rtype == "TXT" and value.lower().startswith("v=dmarc1"):
            existing = cf("GET", f"/zones/{zone}/dns_records", token, params={"type": "TXT", "name": name}).get("result") or []
            if any(unquote(r.get("content")).lower().startswith("v=dmarc1") for r in existing):
                continue  # keep a DMARC policy that is already there
        prefix = "brevo-code:" if value.startswith("brevo-code:") else None
        if upsert_dns(token, zone, rtype, name, value, proxied=False, prefix=prefix) != "ok":
            changed.append(name)
    if changed:
        notes.append(f"Brevo-records in DNS gezet: {', '.join(sorted(set(changed)))}")
    if not d.get("authenticated"):
        status, _ = brevo("PUT", f"/senders/domains/{domain}/authenticate", key)
        if status != 200:
            notes.append("Brevo: domein nog niet geauthenticeerd (DNS heeft tijd nodig; volgende run probeert opnieuw)")
            return False
    status, acc = brevo("GET", "/account", key)
    relay = acc.get("relay") if status == 200 else None
    if isinstance(relay, dict) and relay.get("enabled") is False:
        notes.warn("Brevo: transactionele mail nog niet actief: vraag activatie aan bij Brevo-support")
        return False
    if state.get("mail_ok") == sender or not contact:
        return True
    status, res = brevo("POST", "/smtp/email", key, {
        "sender": {"name": site_name, "email": sender}, "to": [{"email": contact}],
        "subject": f"{site_name}: prijsalarmen staan aan",
        "textContent": f"Deze testmail kwam van {sender} via Brevo. De prijsalarmen op de site staan nu aan. "
                       "Je krijgt deze mail maar één keer."})
    if status in (200, 201, 202):
        state["mail_ok"] = sender
        notes.append(f"Testmail naar {contact} verstuurd: prijsalarmen staan aan")
        return True
    if status in (400, 401, 403):
        notes.warn(f"Brevo: testmail mislukt ({why(status, res)})")
        return False
    notes.append(f"Brevo: testmail lukte nu niet ({why(status, res)}); volgende run opnieuw")
    return None


def export(name, value):
    path = os.environ.get("GITHUB_ENV")
    if path and value:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{name}={value}\n")


def mask(value):
    """Hides a derived secret in the rest of the job's log, like GitHub does for real secrets."""
    if value and os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::add-mask::{value}", flush=True)


def summary(lines):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    text = "### Cloudflare en mail\n" + "".join(f"- {line}\n" for line in lines)
    for line in lines:
        log.info("cloud: %s", line)
    for line in getattr(lines, "warnings", []):  # shown as an annotation on the run
        msg = line.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::warning title=Cloudflare en mail::{msg}", flush=True)
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)


def run():
    notes = Notes()
    token = env("CLOUDFLARE_API_TOKEN")
    if not token:
        log.info("cloud: CLOUDFLARE_API_TOKEN not set: skipped")
        return notes
    cfg = site_config()
    project = env("CF_PROJECT") or "eaudeprix"
    domain = (cfg.get("domain") or "").strip().lower()
    state = load_json(util.CLOUD_STATE, {}) or {}
    try:
        acct = find_account(token, env("CLOUDFLARE_ACCOUNT_ID"))
        export("CLOUDFLARE_ACCOUNT_ID", acct)
        proj, created = ensure_project(token, acct, project)
        if created:
            notes.append(f"Pages-project {project} aangemaakt")
    except (ApiError, requests.RequestException) as e:
        problem(notes, "Cloudflare", e)
        return notes
    pages_host = (proj or {}).get("subdomain") or f"{project}.pages.dev"

    saved = state.get("base_url") or ""
    base = saved if domain and urlparse(saved).hostname in (domain, "www." + domain) else None  # the own domain sticks
    zone = None
    if domain:
        try:
            zone = find_zone(token, domain)
            if not zone:
                notes.append(f"{domain} staat nog niet in Cloudflare: domeinstap overgeslagen")
        except (ApiError, requests.RequestException) as e:
            problem(notes, "Domein opzoeken lukte niet", e)
        if zone:
            try:
                names = [domain, "www." + domain]
                status = ensure_pages_domains(token, acct, project, names)
                for n in names:
                    point_to_site(token, zone, n, pages_host, notes)
                if status.get(domain) == "active":
                    base = f"https://{domain}"
                else:
                    notes.append(f"{domain}: status {status.get(domain)} (wordt vanzelf actief)")
            except (ApiError, requests.RequestException) as e:
                problem(notes, "Eigen domein koppelen lukte niet", e)
    base = base or f"https://{pages_host}"
    state["base_url"] = base
    export("CF_LIVE_BASE_URL", base)
    notes.append(f"Adres van de site: {base}")

    key = env("BREVO_API_KEY")
    sender = f"alarm@{domain}" if domain else ""
    mail = None
    if key and zone:
        try:
            mail = setup_brevo(token, zone, key, domain, sender, cfg.get("name") or "Eau de Prix",
                               cfg.get("contact_email") or "", notes, state)
        except (ApiError, requests.RequestException) as e:
            problem(notes, "Brevo instellen lukte niet", e)
    if mail is False:
        state.pop("mail_ok", None)  # once Brevo is fine again, the next run tests anew
    try:
        kv = bound_kv(proj)
        if not kv:
            kv, created = ensure_kv(token, acct, project)
            if created:
                notes.append(f"KV-opslag {project} aangemaakt")
        plain = {"SITE_URL": base, "REPLY_TO": cfg.get("contact_email") or "", "ALERT_FROM_NAME": cfg.get("name") or "",
                 "ALERT_FROM": sender if mail else ""}
        # the key that lets eaudeprix.clicks read the click counts: set by hand, or derived from the Brevo key or else
        # from the Cloudflare token, so nobody has to paste a second secret (both steps of the run know the token)
        admin = env("ALERTS_ADMIN_SECRET") or derived_admin_secret(key or token)
        mask(admin)
        secret = {"ALERTS_ADMIN_SECRET": admin, **({"BREVO_API_KEY": key} if key else {})}
        names = set_pages_env(token, acct, project, kv, plain, secret, remove=["ALERT_FROM"] if mail is False else [])
        notes.append("Pages-instellingen: KV, " + ", ".join(names))
        if mail is False:
            notes.append("Prijsalarmen verborgen tot Brevo klaar is")
    except (ApiError, requests.RequestException) as e:
        problem(notes, "Pages-instellingen lukten niet", e)
    save_json(util.CLOUD_STATE, state)
    return notes


def main():
    setup_logging()
    summary(run() or ["niets te doen"])


if __name__ == "__main__":
    main()
