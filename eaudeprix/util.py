"""Shared helpers: paths, config, JSON storage, polite HTTP fetching, text helpers."""
import hashlib
import hmac
import json
import logging
import os
import random
import re
import time
import unicodedata
import urllib.robotparser
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
DATA = Path(os.environ.get("EAUDEPRIX_DATA") or ROOT / "data")  # tests point this to a temporary folder
CACHE = DATA / "cache"
HISTORY = DATA / "history"
CLOUD_STATE = CACHE / "cloud.json"  # what eaudeprix.cloud established in earlier runs: the live address, the mail test

log = logging.getLogger("eaudeprix")


def setup_logging(verbose=False):
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def load_json(path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def save_json(path, obj, compact=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        if compact:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        else:
            json.dump(obj, f, ensure_ascii=False, indent=1, sort_keys=True)
    tmp.replace(path)


def site_config():
    cfg = load_json(CONFIG / "site.json")
    if os.environ.get("SITE_BASE_URL"):  # manual override (repository variable)
        cfg["base_url"] = os.environ["SITE_BASE_URL"].rstrip("/")
    elif os.environ.get("CF_LIVE_BASE_URL"):  # set by eaudeprix.cloud: the own domain once active, else the pages.dev address
        cfg["base_url"] = os.environ["CF_LIVE_BASE_URL"].rstrip("/")
    elif (load_json(CLOUD_STATE, {}) or {}).get("base_url"):  # the same, from an earlier run (when this run's step failed)
        cfg["base_url"] = load_json(CLOUD_STATE)["base_url"].rstrip("/")
    if os.environ.get("CONTACT_EMAIL"):
        cfg["contact_email"] = os.environ["CONTACT_EMAIL"]
    if "voorbeeld" in (cfg.get("contact_email") or ""):
        cfg["contact_email"] = ""  # placeholder: pages leave the e-mail sentence out until a real address is set
    cfg["bot_user_agent"] = cfg["bot_user_agent"].replace("{base_url}", cfg["base_url"])  # shops can see who we are
    return cfg


def shop_enabled(shop):
    """"enabled": true/false, or "enabled_with": an environment flag that must be "true". The workflow sets such a flag
    (HAS_AWIN_FEED) for every step when the matching secret exists, so adding the secret is all it takes."""
    if shop.get("enabled_with"):
        return os.environ.get(shop["enabled_with"], "").lower() == "true"
    return shop.get("enabled", True)


def shops_config():
    """The shops of config/shops.json that are switched on, plus the shops that came by themselves out of a network's
    product feed (data/auto_shops.json, written by sources/feed.adopt). A shop in the config wins from one with its name."""
    own = load_json(CONFIG / "shops.json")["shops"]
    auto = (load_json(DATA / "auto_shops.json", {}) or {}).get("shops", [])
    return [s for s in own if shop_enabled(s)] + [s for s in auto if s["id"] not in {o["id"] for o in own}]


def now_utc():
    return datetime.now(timezone.utc)


def today():
    return now_utc().strftime("%Y-%m-%d")


def slugify(text, maxlen=70):
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text[:maxlen].rstrip("-")


def parse_price(value):
    """Accepts 499.99, '499,99', '€ 1.299,00', '1,299.00'. Returns float or None."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if value >= 0 else None
    s = re.sub(r"[^\d,.]", "", str(value)).strip(",.")  # '€ 19,-' -> '19'
    if not s:
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        head, _, tail = s.rpartition(",")
        s = head.replace(",", "") + "." + tail if len(tail) <= 2 else s.replace(",", "")
    elif s.count(".") >= 1 and len(s.rpartition(".")[2]) == 3 and s.rpartition(".")[0].replace(".", "").isdigit():
        s = s.replace(".", "")  # '1.299' is a European thousands separator: prices have two decimals
    try:
        v = float(s)
    except ValueError:
        return None
    return v if v >= 0 else None


class Blocked(Exception):
    """robots.txt disallows the URL or the site refused us."""


class Fetcher:
    """Polite HTTP client: honours robots.txt, waits between requests per host, counts requests."""

    def __init__(self, user_agent, min_delay=2.5, timeout=25, max_requests=None):
        import requests
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "nl-BE,nl;q=0.9,en;q=0.7",
        })
        self.user_agent = user_agent
        self.min_delay = min_delay
        self.timeout = timeout
        self.max_requests = max_requests
        self.count = 0
        self._robots = {}
        self._refused = {}
        self._last = {}

    def _robots_for(self, url):
        p = urlparse(url)
        base = f"{p.scheme}://{p.netloc}"
        if base not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self.session.get(base + "/robots.txt", timeout=self.timeout)
                if r.status_code == 200:
                    rp.parse(r.text.splitlines())
                elif r.status_code in (401, 403) or r.status_code >= 500:
                    log.warning("robots.txt for %s answered %s: treating the site as off-limits this run", base, r.status_code)
                    rp.disallow_all = True
                    self._refused[base] = f"robots.txt answered {r.status_code}: the shop refuses our crawler"
                else:  # 404 and other 4xx: no robots.txt, everything allowed
                    rp.parse([])
            except Exception as e:  # network trouble: stay off the site this run
                log.warning("robots.txt not readable for %s: %s", base, e)
                rp.disallow_all = True
                self._refused[base] = "robots.txt was not readable"
            self._robots[base] = rp
        return self._robots[base]

    def allowed(self, url):
        return self._robots_for(url).can_fetch(self.user_agent, url)

    def refusal(self, url):
        """Why the whole site is off-limits this run, or None: its robots.txt was refused or unreadable."""
        self._robots_for(url)
        p = urlparse(url)
        return self._refused.get(f"{p.scheme}://{p.netloc}")

    def sitemaps(self, url):
        """Sitemap URLs listed in the site's robots.txt."""
        return list(self._robots_for(url).site_maps() or [])

    def get(self, url, check_robots=True, **kw):
        if self.max_requests is not None and self.count >= self.max_requests:
            raise Blocked("request budget for this run is used up")
        if check_robots and not self.allowed(url):
            raise Blocked(f"robots.txt disallows {url}")
        host = urlparse(url).netloc
        wait = self.min_delay - (time.time() - self._last.get(host, 0))
        if wait > 0:
            time.sleep(wait + random.random() * 0.7)
        self._last[host] = time.time()
        self.count += 1
        r = self.session.get(url, timeout=self.timeout, **kw)
        if r.status_code in (403, 429):
            raise Blocked(f"{r.status_code} from {host}")
        return r


def derived_admin_secret(brevo_key):
    """ALERTS_ADMIN_SECRET when none is set: derived from the Brevo key, so the GitHub run and the Pages Function share it
    without anyone pasting a second secret. Whoever holds the Brevo key can already mail as us."""
    return hmac.new(brevo_key.encode(), b"eaudeprix-admin", hashlib.sha256).hexdigest() if brevo_key else ""


def env(name, default=None):
    v = os.environ.get(name)
    return v if v not in (None, "") else default
