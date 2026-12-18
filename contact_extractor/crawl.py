"""Visit one website politely, read a handful of its pages and merge what they say."""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx
from protego import Protego

from . import constants as c
from .extract import (PageData, classify_social, email_kind, email_relation, guess_region, host_of, page_kind, parse_page,
                      registrable)

_CHARSET_RE = re.compile(rb"charset\s*=\s*[\"']?\s*([A-Za-z0-9_\-]+)", re.I)
_FILE_RE = re.compile(r"\.(?:pdf|jpe?g|png|gif|svg|webp|zip|docx?|xlsx?|pptx?|mp[34]|ics|vcf|xml|rss|css|js)$", re.I)
_SCHEME_RE = re.compile(r"^https?://", re.I)
_KIND_LIMITS = {"contact": 2, "imprint": 1, "about": 2, "legal": 1, "other": 1}
_VENDOR_HANDLES = frozenset("wix wordpress wordpressdotcom squarespace shopify godaddy jimdo weebly webflow elementor sharer share".split())
_GENERIC_TITLES = frozenset("home homepage startseite start welcome willkommen accueil inicio benvenuti index welkom".split())

_EMAIL_SOURCE = {"mailto-link": 50, "structured-data": 45, "cloudflare-protected": 42, "script-protected": 42,
                 "data-attribute": 36, "page-text": 30, "page-text-unmasked": 27, "page-data": 18}
_PHONE_SOURCE = {"tel-link": 50, "structured-data": 45, "whatsapp-link": 38, "text-labelled": 30, "text-international": 24,
                 "text-contact-page": 18, "text": 10}
_PAGE_WEIGHT = {"contact": 25, "imprint": 25, "home": 15, "about": 12, "legal": 8, "other": 5}
_RELATION_WEIGHT = {"same-domain": 40, "related-domain": 30, "free-mail": 15, "other-domain": 0, "vendor": -100}
_KIND_WEIGHT = {"generic": 12, "personal": 6, "other": 6, "noreply": -60}


@dataclass
class Options:
    max_pages: int = 6
    default_country: str | None = None
    generic_only: bool = False
    check_email_domain: bool = True
    respect_robots: bool = True
    request_timeout: float = 15.0
    site_timeout: float = 60.0
    max_bytes: int = 1_500_000
    delay: float = 0.25


@dataclass
class Fetched:
    url: str
    status: int = 0
    html: str = ""
    error: str = ""
    blocked: bool = False


@dataclass
class SiteState:
    raw_input: str
    pages: list[tuple[PageData, str, int]] = field(default_factory=list)   # (data, kind, http status)
    visited: list[dict] = field(default_factory=list)
    site_domain: str = ""
    home_url: str = ""
    status: str = ""
    notes: list[str] = field(default_factory=list)


def candidate_urls(raw: str) -> list[str]:
    """Addresses to try for one input line, best first. Raises ValueError when it is not a web address."""
    raw = (raw or "").strip().strip("\"'<> ")
    if raw.startswith("//"):
        raw = "https:" + raw
    urls = [raw] if _SCHEME_RE.match(raw) else ["https://" + raw.lstrip("/"), "http://" + raw.lstrip("/")]
    host = host_of(urls[0])
    if not host or "." not in host or " " in raw or "@" in raw.split("/")[0]:
        raise ValueError("not a web address")
    twin = host[4:] if host.startswith("www.") else "www." + host
    if host.count(".") <= 2:
        urls += [url.replace("://" + host, "://" + twin, 1) for url in list(urls)]
    return sorted(urls, key=lambda url: not url.startswith("https://"))


def _decode(raw: bytes, header_charset: str | None) -> str:
    names = [header_charset] if header_charset else []
    match = _CHARSET_RE.search(raw[:4096])
    if match:
        names.append(match.group(1).decode("ascii", "ignore"))
    for name in names + ["utf-8"]:
        try:
            return raw.decode(name)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


async def fetch(client: httpx.AsyncClient, url: str, opts: Options) -> Fetched:
    try:
        async with client.stream("GET", url) as response:
            kind = response.headers.get("content-type", "").lower()
            if kind and not any(word in kind for word in ("html", "xml", "text/plain")):
                return Fetched(str(response.url), response.status_code, error="not a web page")
            chunks, size = [], 0
            async for chunk in response.aiter_bytes():
                chunks.append(chunk)
                size += len(chunk)
                if size >= opts.max_bytes:
                    break
            raw = b"".join(chunks)
            if b"\x00" in raw[:2048]:
                return Fetched(str(response.url), response.status_code, error="not a web page")
            html = _decode(raw, response.charset_encoding)
            head = html[:6000].lower()
            blocked = (response.status_code in (401, 403, 406, 429, 503) and (
                any(mark in head for mark in c.BLOCK_MARKERS) or response.status_code in (403, 406, 429))) or (
                len(html) < 30_000 and any(mark in head for mark in c.CHALLENGE_MARKERS))
            return Fetched(str(response.url), response.status_code, html, blocked=blocked)
    except httpx.TimeoutException:
        return Fetched(url, error="timeout")
    except httpx.TooManyRedirects:
        return Fetched(url, error="too many redirects")
    except httpx.HTTPError as exc:
        text = str(exc).lower()
        if "certificate" in text:
            return Fetched(url, error="certificate problem")
        return Fetched(url, error="no connection")
    except Exception as exc:    # a broken server must never stop the whole run
        return Fetched(url, error=type(exc).__name__)


class Robots:
    """robots.txt per host. A missing or unreadable file means no restrictions."""

    def __init__(self, client: httpx.AsyncClient, opts: Options) -> None:
        self._client, self._opts, self._rules = client, opts, {}

    async def allowed(self, url: str) -> bool:
        if not self._opts.respect_robots:
            return True
        parts = urlsplit(url)
        key = f"{parts.scheme}://{parts.netloc}"
        if key not in self._rules:
            got = await fetch(self._client, key + "/robots.txt", self._opts)
            usable = got.status == 200 and "<html" not in got.html[:500].lower()
            self._rules[key] = Protego.parse(got.html[:200_000]) if usable else None
        rules = self._rules[key]
        return True if rules is None else rules.can_fetch(url, c.ROBOTS_AGENT)


def _page_key(url: str) -> str:
    parts = urlsplit(url)
    host = parts.netloc.lower()
    return f"{host[4:] if host.startswith('www.') else host}{parts.path.rstrip('/').lower()}?{parts.query}"


def pick_pages(home: PageData, limit: int) -> list[tuple[str, str]]:
    """Same-site links worth a visit: contact and legal-notice pages first, then about pages."""
    scored, seen = [], {_page_key(home.url)}
    for address, text in home.links:
        if _FILE_RE.search(urlsplit(address).path):
            continue
        kind, score = page_kind(address, text)
        key = _page_key(address)
        if not score or key in seen:
            continue
        seen.add(key)
        path = urlsplit(address).path
        scored.append((-score, path.count("/"), len(path), address, kind))
    scored.sort()
    picked, used = [], {}
    for _, _, _, address, kind in scored:
        if used.get(kind, 0) < _KIND_LIMITS[kind] and len(picked) < limit:
            used[kind] = used.get(kind, 0) + 1
            picked.append((address, kind))
    return picked


async def _crawl(clients: tuple[httpx.AsyncClient, httpx.AsyncClient], state: SiteState, opts: Options) -> None:
    client = clients[0]
    robots = Robots(client, opts)
    try:
        attempts = candidate_urls(state.raw_input)
    except ValueError:
        state.status = "invalid-input"
        state.notes.append("This line is not a web address.")
        return

    got, last_error, refused = None, "", None
    for url in attempts:
        if not await robots.allowed(url):
            state.status = "robots-disallowed"
            state.notes.append("The site's robots.txt asks automated visitors to stay out.")
            return
        got = await fetch(client, url, opts)
        if got.error == "certificate problem":
            client = clients[1]
            robots = Robots(client, opts)
            got = await fetch(client, url, opts)
            if not got.error:
                state.notes.append("The site's security certificate is not valid.")
        if got.error == "not a web page":
            break
        if got.error:
            last_error = got.error
            continue
        if got.status >= 400 and not got.blocked and not urlsplit(url).path.strip("/"):
            refused = refused or got          # the home page itself answers with an error: try the other spellings
            continue
        break
    else:
        if refused is not None:
            got = refused
    if got is not None and (got.error == "not a web page" or (not got.error and got.status in (404, 410))):
        parts = urlsplit(got.url)
        root_url = f"{parts.scheme}://{parts.netloc}/"
        if parts.path.strip("/") and await robots.allowed(root_url):
            again = await fetch(client, root_url, opts)
            if not again.error and again.status < 400:
                got = again
                state.notes.append("The given page could not be read, so the site's home page was read instead.")
    if got is not None and got.error == "not a web page":
        state.status = "error"
        state.notes.append("The address leads to a file, not a web page.")
        return
    if got is None or got.error:
        state.status = "unreachable"
        state.notes.append(f"Could not open the site ({last_error or 'no connection'}).")
        return
    state.home_url = got.url
    state.site_domain = registrable(host_of(got.url))
    state.visited.append({"url": got.url, "status": got.status, "kind": "home"})
    if got.blocked:
        state.status = "blocked"
        state.notes.append(f"The site turned the request away (HTTP {got.status}), which usually means it refuses "
                           "automated visitors. No workaround is attempted.")
        return
    if got.status >= 400:
        state.status = "error"
        state.notes.append(f"The site answered with HTTP {got.status}.")
        return
    if not await robots.allowed(got.url):
        state.status = "robots-disallowed"
        state.notes.append("The site's robots.txt asks automated visitors to stay out.")
        return

    social = classify_social(got.url)
    home = parse_page(got.html, got.url, site_domain=state.site_domain, default_region=opts.default_country, kind="home")
    if social:
        home.socials.append(social)
        state.notes.append("The address forwards to a social media page.")
        state.pages.append((home, "home", got.status))
        return
    low = got.html[:20000].lower()
    if home.text_length < 3000 and any(mark in low for mark in c.PARKED_MARKERS):
        state.status = "parked"
        state.notes.append("The domain is parked or for sale.")
        return
    state.pages.append((home, "home", got.status))
    if home.text_length < 300 and home.script_count >= 3 and not home.emails and not home.phones:
        state.notes.append("The site builds its pages with JavaScript, which this tool does not run.")

    site_region = guess_region(home.url, home.language, home.locale, home.country, opts.default_country)
    budget = max(0, opts.max_pages - 1)
    targets = pick_pages(home, budget)
    probe_urls = set()
    if not any(kind in ("contact", "imprint") for _, kind in targets):
        base = f"{urlsplit(got.url).scheme}://{urlsplit(got.url).netloc}"
        known = {_page_key(address) for address, _ in targets} | {_page_key(got.url)}
        probes = [(base + path, page_kind(path)[0]) for path in c.FALLBACK_PATHS if _page_key(base + path) not in known]
        probes = probes[:max(0, min(3, budget))]
        probe_urls = {address for address, _ in probes}
        targets = probes + targets
    seen = {_page_key(got.url)}
    for address, kind in targets:
        if len(state.pages) >= opts.max_pages:
            break
        if _page_key(address) in seen or not await robots.allowed(address):
            continue
        seen.add(_page_key(address))
        await asyncio.sleep(opts.delay)
        page = await fetch(client, address, opts)
        if page.error or page.status >= 400 or page.blocked:
            continue
        final_key = _page_key(page.url)
        if final_key != _page_key(address) and final_key in seen:
            continue                      # sent back to a page that was already read
        seen.add(final_key)
        if registrable(host_of(page.url)) != state.site_domain:
            continue
        data = parse_page(page.html, page.url, site_domain=state.site_domain, region=site_region,
                          default_region=opts.default_country, kind=kind)
        if address in probe_urls and (data.title, data.text_length) == (home.title, home.text_length):
            continue                      # the site answers every address with its home page
        state.visited.append({"url": page.url, "status": page.status, "kind": kind})
        state.pages.append((data, kind, page.status))


def _company_name(pages: list[tuple[PageData, str, int]], site_domain: str) -> str:
    for data, _, _ in pages:
        if data.org_name:
            return data.org_name
    home = pages[0][0]
    if home.site_name:
        return home.site_name
    parts = [part.strip() for part in re.split(r"\s+[|–—\-:·•]+\s+|\s*\|\s*", home.title) if part.strip()]
    parts = [part for part in parts if part.lower() not in _GENERIC_TITLES and len(part) >= 2]
    if not parts:
        return ""
    label = re.sub(r"[^a-z0-9]", "", site_domain.split(".")[0])
    for part in parts:
        if label and label in re.sub(r"[^a-z0-9]", "", part.lower()):
            return part[:120]
    return min(parts, key=len)[:120]


def build_record(state: SiteState, opts: Options, mail_ok: dict[str, bool | None] | None = None) -> dict:
    """One output row for one website."""
    mail_ok = mail_ok or {}
    emails, phones, socials = {}, {}, {}
    for index, (data, kind, _) in enumerate(state.pages):
        for hit in data.emails:
            entry = emails.setdefault(hit.value, {"sources": [], "pages": [], "kinds": []})
            for key, value in (("sources", hit.source), ("pages", data.url), ("kinds", kind)):
                if value not in entry[key]:
                    entry[key].append(value)
        for hit in data.phones:
            entry = phones.setdefault(hit.value, {"display": hit.display, "types": [], "sources": [], "pages": [], "kinds": []})
            for key, value in (("types", hit.kind), ("sources", hit.source), ("pages", data.url), ("kinds", kind)):
                if value not in entry[key]:
                    entry[key].append(value)
        for network, address in data.socials:
            handle = address.rstrip("/").rsplit("/", 1)[-1].lstrip("@").lower()
            if handle in _VENDOR_HANDLES:
                continue
            counts = socials.setdefault(network, {})
            counts[address] = counts.get(address, 0) + (3 if index == 0 else 1)

    email_rows = []
    for email, entry in emails.items():
        kind, relation = email_kind(email), email_relation(email, state.site_domain)
        domain_ok = mail_ok.get(email.split("@", 1)[1])
        score = (max(_EMAIL_SOURCE.get(source, 10) for source in entry["sources"])
                 + max(_PAGE_WEIGHT.get(page, 5) for page in entry["kinds"])
                 + _RELATION_WEIGHT[relation] + _KIND_WEIGHT[kind] + min(9, 3 * (len(entry["pages"]) - 1))
                 - (80 if domain_ok is False else 0))
        if relation == "vendor" or (opts.generic_only and kind != "generic"):
            continue
        email_rows.append((score, {"email": email, "type": kind, "relation": relation, "foundAs": entry["sources"],
                                   "foundOn": entry["pages"], "domainAcceptsMail": domain_ok}))
    email_rows.sort(key=lambda row: (-row[0], row[1]["email"]))

    phone_rows, fax_rows = [], []
    for number, entry in phones.items():
        real_types = [kind for kind in entry["types"] if kind != "fax"]
        row = {"number": number, "display": entry["display"], "type": (real_types or ["fax"])[0],
               "foundAs": entry["sources"], "foundOn": entry["pages"]}
        if not real_types:
            fax_rows.append(row)
            continue
        score = (max(_PHONE_SOURCE.get(source, 10) for source in entry["sources"])
                 + max(_PAGE_WEIGHT.get(page, 5) for page in entry["kinds"]) + min(9, 3 * (len(entry["pages"]) - 1)))
        phone_rows.append((score, row))
    phone_rows.sort(key=lambda row: (-row[0], row[1]["number"]))

    best_social = {network: max(counts.items(), key=lambda item: (item[1], -len(item[0])))[0] for network, counts in socials.items()}
    main = ("linkedin", "facebook", "instagram", "x", "youtube", "tiktok", "whatsapp")
    pages = state.pages
    home = pages[0][0] if pages else None
    contact_pages = [data for data, kind, _ in pages if kind == "contact"]
    status = state.status
    if not status:
        status = "contacts-found" if email_rows or phone_rows else ("social-links-only" if best_social else "nothing-found")

    def first(attribute: str) -> str:
        return next((getattr(data, attribute) for data, _, _ in pages if getattr(data, attribute)), "")

    record = {
        "input": state.raw_input,
        "url": state.home_url or None,
        "domain": state.site_domain or None,
        "status": status,
        "companyName": _company_name(pages, state.site_domain) if pages else None,
        "email": email_rows[0][1]["email"] if email_rows else None,
        "phone": phone_rows[0][1]["number"] if phone_rows else None,
        "emails": [row["email"] for _, row in email_rows],
        "phones": [row["number"] for _, row in phone_rows],
        "faxes": [row["number"] for row in fax_rows],
    }
    for network in main:
        record[network] = best_social.get(network)
    record.update({
        "otherSocials": {network: address for network, address in sorted(best_social.items()) if network not in main},
        "contactPage": contact_pages[0].url if contact_pages else None,
        "hasContactForm": any(data.has_form for data, kind, _ in pages if kind in ("contact", "home")) if pages else None,
        "address": first("address") or None,
        "country": None,
        "language": (home.language or None) if home else None,
        "description": (home.description or None) if home else None,
        "emailDetails": [row for _, row in email_rows],
        "phoneDetails": [row for _, row in phone_rows],
        "pagesRead": state.visited,
        "notes": " ".join(state.notes) or None,
        "checkedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    })
    if home:
        record["country"] = guess_region(home.url, home.language, home.locale, first("country"), opts.default_country)
    return record


class MailCheck:
    """Does the address's domain accept mail at all? Answers are cached for the whole run."""

    def __init__(self) -> None:
        self._cache: dict[str, bool | None] = {}
        try:
            import dns.asyncresolver
            self._resolver = dns.asyncresolver.Resolver()
            self._resolver.timeout, self._resolver.lifetime = 3.0, 5.0
        except Exception:
            self._resolver = None

    async def check(self, domain: str) -> bool | None:
        if domain in self._cache or self._resolver is None:
            return self._cache.get(domain)
        import dns.exception
        import dns.resolver
        result: bool | None = None
        try:
            name = domain.encode("idna").decode("ascii")
            try:
                answers = await self._resolver.resolve(name, "MX")
                result = any(str(answer.exchange) != "." for answer in answers)
            except dns.resolver.NoAnswer:
                await self._resolver.resolve(name, "A")
                result = True                     # no MX record: mail goes to the address record
        except dns.resolver.NXDOMAIN:
            result = False
        except dns.resolver.NoAnswer:
            result = False
        except (dns.exception.DNSException, UnicodeError, OSError):
            result = None
        self._cache[domain] = result
        return result


async def crawl_site(clients: tuple[httpx.AsyncClient, httpx.AsyncClient], raw_input: str, opts: Options,
                     mail: MailCheck | None = None) -> dict:
    state = SiteState(raw_input=raw_input)
    try:
        await asyncio.wait_for(_crawl(clients, state, opts), timeout=opts.site_timeout)
    except asyncio.TimeoutError:
        state.notes.append(f"Stopped after {int(opts.site_timeout)} seconds; the result may be incomplete.")
        if not state.pages:
            state.status = state.status or "unreachable"
    mail_ok = {}
    if mail is not None and opts.check_email_domain and state.pages:
        domains = []
        for data, _, _ in state.pages:
            for hit in data.emails:
                domain = hit.value.split("@", 1)[1]
                if domain not in domains:
                    domains.append(domain)
        answers = await asyncio.gather(*(mail.check(domain) for domain in domains[:15]))
        mail_ok = dict(zip(domains[:15], answers))
    return build_record(state, opts, mail_ok)


def make_clients(concurrency: int, opts: Options) -> tuple[httpx.AsyncClient, httpx.AsyncClient]:
    """Two clients: the normal one, and one for sites whose certificate has expired."""
    def make(verify: bool) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            headers={"User-Agent": c.USER_AGENT, "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
                     "Accept-Language": "en,*;q=0.5"},
            timeout=httpx.Timeout(opts.request_timeout, connect=8.0),
            limits=httpx.Limits(max_connections=max(10, concurrency * 2), max_keepalive_connections=20),
            follow_redirects=True, max_redirects=6, verify=verify)
    return make(True), make(False)


async def crawl_many(inputs: list[str], opts: Options, concurrency: int = 20, on_result=None, *, collect: bool = True,
                     stop: asyncio.Event | None = None) -> list[dict]:
    """Read many websites, `concurrency` at a time.

    `on_result` (async) is called as each website finishes and may return False to stop the run. Set `stop` from
    outside to stop taking new websites. With `collect=False` nothing is kept in memory.
    """
    clients = make_clients(concurrency, opts)
    mail = MailCheck() if opts.check_email_domain else None
    stop = stop or asyncio.Event()
    results, pending = [], iter(inputs)

    async def worker() -> None:
        for raw in pending:
            if stop.is_set():
                return
            try:
                record = await crawl_site(clients, raw, opts, mail)
            except Exception as exc:          # one odd site must never stop the whole run
                problem = SiteState(raw_input=raw, status="error",
                                    notes=[f"Unexpected problem while reading this site ({type(exc).__name__})."])
                record = build_record(problem, opts)
            if collect:
                results.append(record)
            if on_result is not None and await on_result(record) is False:
                stop.set()

    try:
        await asyncio.gather(*(worker() for _ in range(max(1, min(concurrency, len(inputs) or 1)))))
    finally:
        for client in clients:
            await client.aclose()
    return results
