"""Pull contact details out of one HTML page. Nothing in this module touches the network."""
from __future__ import annotations

import base64
import codecs
import html as html_lib
import json
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

import phonenumbers
import tldextract
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from . import constants as c

_TLD = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)

_LOCAL = r"[A-Za-z0-9](?:[A-Za-z0-9._%+\-]{0,62}[A-Za-z0-9_%+\-])?"
_LABEL = r"[A-Za-z0-9À-ɏ](?:[A-Za-z0-9À-ɏ\-]{0,61}[A-Za-z0-9À-ɏ])?"
_DOMAIN = rf"(?:{_LABEL}\.)+[A-Za-z]{{2,24}}"
_EMAIL_RE = re.compile(rf"(?<![A-Za-z0-9._%+\-])({_LOCAL})@({_DOMAIN})(?![A-Za-z0-9\-])")
_SPACED_EMAIL_RE = re.compile(rf"(?<![A-Za-z0-9._%+\-@])({_LOCAL}) ?@ ?({_DOMAIN})(?![A-Za-z0-9\-])")


def _alternation(words):
    return "|".join(re.escape(word) for word in sorted(words, key=len, reverse=True))


_OPEN, _CLOSE = r"[\[\(\{<]", r"[\]\)\}>]"
_AT_STRONG_RE = re.compile(rf"\s*{_OPEN}\s*(?:{_alternation(c.AT_WORDS_STRONG)})\s*{_CLOSE}\s*", re.I)
_AT_WEAK_RE = re.compile(rf"\s*{_OPEN}\s*(?:{_alternation(c.AT_WORDS_WEAK)})\s*{_CLOSE}\s*", re.I)
_DOT_RE = re.compile(rf"\s*{_OPEN}\s*(?:{_alternation(c.DOT_WORDS)})\s*{_CLOSE}\s*", re.I)
_JS_ESCAPE_RE = re.compile(r"\\u([0-9a-fA-F]{4})")
_JOOMLA_CLOAK_RE = re.compile(
    r"var\s+(addy\w*)\s*=\s*((?:'[^']*'\s*\+\s*)*'[^']*')\s*;\s*\1\s*=\s*\1\s*\+\s*((?:'[^']*'\s*\+\s*)*'[^']*')")
_HEX_RE = re.compile(r"^[0-9a-f]{16,}$")
_DATE_RE = re.compile(r"^\s*(?:\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{4}[./-]\d{1,2}[./-]\d{1,2})\s*$")
_WORD_BEFORE_RE = re.compile(r"([^\W\d_][\w.\-]*)\W*$")
_TYPO3_CALL_RE = re.compile(r"UnCryptMailto\(\s*['\"](.+?)['\"]", re.I)
_NANP_RE = re.compile(r"^(?:\+?1[\s.\-]?)?\(?[2-9]\d{2}\)?[\s.\-]{1,2}[2-9]\d{2}[\s.\-]\d{4}$")
_NANP_DIGITS_RE = re.compile(r"^1?[2-9]\d{2}[2-9]\d{6}$")
_META_EMAIL_RE = re.compile(r"(?:^|[:_.])e?-?mail$|^reply-to$")
_META_PHONE_RE = re.compile(r"(?:^|[:_.])(?:phone_number|phone|telephone)$")
_META_FAX_RE = re.compile(r"(?:^|[:_.])fax(?:_number)?$")
_META_COUNTRY_RE = re.compile(r"(?:^|[:_.])country[-_]name$")


def registrable(host: str) -> str:
    """firma.co.uk for www.shop.firma.co.uk; the host itself when it has no known suffix."""
    host = (host or "").lower().strip(".")
    parts = _TLD(host)
    return f"{parts.domain}.{parts.suffix}" if parts.domain and parts.suffix else host


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


@dataclass
class Hit:
    value: str
    source: str
    kind: str = ""          # phones: fixed-line, mobile ...; fax numbers use kind "fax"
    display: str = ""


@dataclass
class PageData:
    url: str
    emails: list[Hit] = field(default_factory=list)
    phones: list[Hit] = field(default_factory=list)
    socials: list[tuple[str, str]] = field(default_factory=list)   # (network, address)
    links: list[tuple[str, str]] = field(default_factory=list)     # (address, link text)
    title: str = ""
    site_name: str = ""
    org_name: str = ""
    description: str = ""
    language: str = ""
    locale: str = ""
    address: str = ""
    country: str = ""
    has_form: bool = False
    text_length: int = 0
    script_count: int = 0


# ---------------------------------------------------------------------------- emails

def clean_email(local: str, domain: str) -> str | None:
    """Return a tidy address, or None when the match is a file name, a placeholder or a machine address."""
    local, domain = local.strip(".").lower(), domain.strip(".").lower()
    labels = domain.split(".")
    while len(labels) > 1 and not _TLD(".".join(labels)).suffix:
        labels.pop()                      # "firma.de.wir" (text glued to the address) becomes "firma.de"
    if len(labels) < 2 or labels[-1] in c.FILE_SUFFIXES:
        return None
    domain = ".".join(labels)
    parts = _TLD(domain)
    if not parts.domain or not parts.suffix or ".." in local or len(local) > 64:
        return None
    root = f"{parts.domain}.{parts.suffix}"
    if root in c.JUNK_DOMAINS or domain in c.JUNK_DOMAINS:
        return None
    if local in c.PLACEHOLDER_LOCALS and root in ("email.com", "mail.com", "domain.com", "company.com", "website.com"):
        return None
    if _HEX_RE.match(local) or (local == "git" and root in ("github.com", "gitlab.com", "bitbucket.org")):
        return None
    return f"{local}@{domain}"


def _find(text: str, pattern=_EMAIL_RE):
    for match in pattern.finditer(text):
        email = clean_email(match.group(1), match.group(2))
        if email:
            yield email


def decode_cfemail(hex_string: str) -> str | None:
    """Cloudflare hides addresses as hex: the first byte is the key for the rest."""
    try:
        data = bytes.fromhex(hex_string.strip())
    except ValueError:
        return None
    if len(data) < 4:
        return None
    return bytes(byte ^ data[0] for byte in data[1:]).decode("utf-8", errors="ignore")


def decode_typo3(token: str, vector: int | None = None) -> str | None:
    """TYPO3 hides addresses by shifting characters inside three ranges. Returns the address without mailto:."""
    def shift(offset: int) -> str:
        out = []
        for ch in token:
            n = ord(ch)
            for start, end in ((0x2B, 0x3A), (0x40, 0x5A), (0x61, 0x7A)):
                if start <= n <= end:
                    n = start + (n - start + offset) % (end - start + 1)
                    break
            out.append(chr(n))
        return "".join(out)

    offsets = ([-vector] if vector else []) + [offset for step in range(1, 11) for offset in (-step, step)]
    for offset in offsets:
        plain = shift(offset)
        if plain.lower().startswith("mailto:"):
            return plain[7:]
    return None


def _b64(value: str) -> str:
    try:
        return base64.b64decode(value + "=" * (-len(value) % 4)).decode("utf-8", errors="ignore")
    except Exception:
        return ""


def _js_string(expression: str) -> str:
    return html_lib.unescape("".join(re.findall(r"'([^']*)'", expression)))


def email_kind(email: str) -> str:
    local = email.split("@", 1)[0]
    base = re.sub(r"[\d._\-]+$", "", local)
    if local in c.NOREPLY_LOCALS or base in c.NOREPLY_LOCALS:
        return "noreply"
    if local in c.ROLE_LOCALS or base in c.ROLE_LOCALS or local.split("-")[0] in c.ROLE_LOCALS or local.split(".")[0] in c.ROLE_LOCALS:
        return "generic"
    if re.fullmatch(r"[a-z]+[._\-][a-z]+(?:[._\-][a-z]+)?", local):
        return "personal"
    return "other"


def email_relation(email: str, site_domain: str) -> str:
    root = registrable(email.split("@", 1)[1])
    if root == site_domain:
        return "same-domain"
    if root in c.VENDOR_DOMAINS:
        return "vendor"
    if root in c.FREE_MAIL:
        return "free-mail"
    if site_domain and root.split(".")[0] == site_domain.split(".")[0]:
        return "related-domain"
    return "other-domain"


# ---------------------------------------------------------------------------- phones

_TYPE_NAMES = {
    phonenumbers.PhoneNumberType.FIXED_LINE: "fixed-line",
    phonenumbers.PhoneNumberType.MOBILE: "mobile",
    phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE: "fixed-line-or-mobile",
    phonenumbers.PhoneNumberType.TOLL_FREE: "toll-free",
    phonenumbers.PhoneNumberType.PREMIUM_RATE: "premium-rate",
    phonenumbers.PhoneNumberType.SHARED_COST: "shared-cost",
    phonenumbers.PhoneNumberType.VOIP: "voip",
    phonenumbers.PhoneNumberType.UAN: "company-number",
}


def parse_phone(raw: str, region: str | None):
    """A valid phonenumbers object or None. Numbers without a country code need a region."""
    raw = unquote(raw or "").strip()
    raw = re.split(r"[;,]|ext\.?|x(?=\d)", raw, maxsplit=1, flags=re.I)[0].strip()
    if sum(ch.isdigit() for ch in raw) < 6:
        return None
    attempts = ["+" + raw[2:]] if raw.startswith("00") else []
    attempts.append(raw)
    for attempt in attempts:
        try:
            number = phonenumbers.parse(attempt, None if attempt.startswith("+") else region)
        except phonenumbers.NumberParseException:
            continue
        if phonenumbers.is_valid_number(number):
            return number
    return None


def _phone_hit(number, source: str, kind: str = "") -> Hit:
    return Hit(
        value=phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164),
        source=source,
        kind=kind or _TYPE_NAMES.get(phonenumbers.number_type(number), "unknown"),
        display=phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.INTERNATIONAL),
    )


def _word_before(text: str, start: int) -> str:
    match = _WORD_BEFORE_RE.search(text[max(0, start - 28):start])
    return match.group(1).lower().rstrip(".:-") if match else ""


def phones_in_text(text: str, region: str | None, contact_page: bool, nanp: bool = False) -> list[Hit]:
    """Numbers in running text. Only kept when the wording, the format or the page makes a phone likely."""
    hits = []
    try:
        matches = list(phonenumbers.PhoneNumberMatcher(text, region or ("US" if nanp else None),
                                                       leniency=phonenumbers.Leniency.VALID))
    except Exception:
        return hits
    for match in matches:
        raw = match.raw_string.strip()
        if _DATE_RE.match(raw):
            continue
        if region is None and not raw.startswith("+") and not _NANP_RE.match(raw):
            continue                      # no country known: only the North American 3-3-4 layout is trusted
        word = _word_before(text, match.start)
        before = text[max(0, match.start - 28):match.start].lower()
        if any(word.startswith(stop) for stop in c.NOT_PHONE_WORDS) or any(stop in before[-16:] for stop in ("iban", "ust-id", "vat", "hrb")):
            continue
        if word in c.FAX_WORDS or "fax" in before[-10:]:
            hits.append(_phone_hit(match.number, "text", "fax"))
        elif word in c.PHONE_WORDS or word in ("t", "p", "m", "tel.") or any(mark in before[-6:] for mark in ("☎", "\U0001f4de", "✆")):
            hits.append(_phone_hit(match.number, "text-labelled"))
        elif raw.startswith("+") or raw.startswith("00"):
            hits.append(_phone_hit(match.number, "text-international"))
        elif contact_page and len(re.findall(r"[\s\-/.()]", raw)) >= 2:
            hits.append(_phone_hit(match.number, "text-contact-page"))
    return hits


# ---------------------------------------------------------------------------- social links

def _first(path: str) -> str:
    return path.strip("/").split("/")[0] if path.strip("/") else ""


def classify_social(url: str) -> tuple[str, str] | None:
    """(network, tidy address) for a profile link; None for share buttons, posts and anything else."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    host = host[4:] if host.startswith("www.") else host
    path = parts.path or ""
    segs = [seg for seg in path.split("/") if seg]
    low = [seg.lower() for seg in segs]
    first = low[0] if low else ""
    if host == "wa.me" and first.isdigit():
        return "whatsapp", f"https://wa.me/{first}"
    if host in ("api.whatsapp.com", "web.whatsapp.com") and "phone" in parse_qs(parts.query):
        digits = re.sub(r"\D", "", parse_qs(parts.query)["phone"][0])
        return ("whatsapp", f"https://wa.me/{digits}") if digits else None
    if not segs:
        return None
    if host.endswith("linkedin.com"):
        if first in ("company", "in", "school", "showcase") and len(segs) > 1:
            return "linkedin", f"https://www.linkedin.com/{first}/{segs[1]}"
        return None
    if host in ("facebook.com", "m.facebook.com", "fb.com", "fb.me", "web.facebook.com", "de-de.facebook.com", "business.facebook.com"):
        if first in ("sharer", "sharer.php", "share", "share.php", "dialog", "plugins", "tr", "login", "login.php", "l.php", "hashtag", "watch", "events", "policy.php", "privacy", "help", "ads", "legal", "story.php", "photo.php", "permalink.php"):
            return None
        if first == "profile.php":
            ident = parse_qs(parts.query).get("id", [""])[0]
            return ("facebook", f"https://www.facebook.com/profile.php?id={ident}") if ident else None
        if first in ("pages", "people", "groups", "p") and len(segs) > 1:
            return "facebook", "https://www.facebook.com/" + "/".join(segs[:3])
        return "facebook", f"https://www.facebook.com/{segs[0]}"
    if host == "m.me":
        return "messenger", f"https://m.me/{segs[0]}"
    if host == "instagram.com":
        if first in ("p", "reel", "reels", "explore", "accounts", "tv", "stories", "share", "legal", "about"):
            return None
        return "instagram", f"https://www.instagram.com/{segs[0]}"
    if host in ("twitter.com", "x.com", "mobile.twitter.com"):
        if first in ("intent", "share", "home", "search", "hashtag", "i", "privacy", "tos", "login", "signup", "explore", "settings"):
            return None
        return "x", f"https://x.com/{segs[0].lstrip('@')}"
    if host in ("youtube.com", "m.youtube.com"):
        if first.startswith("@"):
            return "youtube", f"https://www.youtube.com/{segs[0]}"
        if first in ("channel", "c", "user") and len(segs) > 1:
            return "youtube", f"https://www.youtube.com/{first}/{segs[1]}"
        return None
    if host == "tiktok.com" and first.startswith("@") and len(segs) == 1:
        return "tiktok", f"https://www.tiktok.com/{segs[0]}"
    if host.endswith("pinterest.com") or re.fullmatch(r"pinterest\.[a-z.]{2,6}", host):
        return None if first in ("pin", "search", "ideas") else ("pinterest", f"https://www.pinterest.com/{segs[0]}")
    if host == "github.com":
        skip = ("features", "about", "pricing", "login", "join", "orgs", "topics", "sponsors", "marketplace", "explore", "site", "security")
        return None if first in skip else ("github", f"https://github.com/{segs[0]}")
    if host in ("t.me", "telegram.me"):
        return None if first in ("share", "joinchat", "addstickers", "s") else ("telegram", f"https://t.me/{segs[0]}")
    if host in ("threads.net", "threads.com") and first.startswith("@"):
        return "threads", f"https://www.threads.net/{segs[0]}"
    if host == "bsky.app" and first == "profile" and len(segs) > 1:
        return "bluesky", f"https://bsky.app/profile/{segs[1]}"
    if host in ("discord.gg",) or (host in ("discord.com", "discordapp.com") and first == "invite" and len(segs) > 1):
        return "discord", f"https://discord.gg/{segs[-1]}"
    if host.endswith("xing.com") and first in ("companies", "pages", "profile", "company") and len(segs) > 1:
        return "xing", f"https://www.xing.com/{first}/{segs[1]}"
    if host == "vk.com" and first not in ("share.php", "share"):
        return "vk", f"https://vk.com/{segs[0]}"
    if host == "snapchat.com" and first == "add" and len(segs) > 1:
        return "snapchat", f"https://www.snapchat.com/add/{segs[1]}"
    if host == "twitch.tv" and len(segs) == 1:
        return "twitch", f"https://www.twitch.tv/{segs[0]}"
    if host == "medium.com" and first.startswith("@"):
        return "medium", f"https://medium.com/{segs[0]}"
    if host.endswith("yelp.com") and first == "biz" and len(segs) > 1:
        return "yelp", f"https://www.yelp.com/biz/{segs[1]}"
    return None


# ---------------------------------------------------------------------------- structured data

def _walk_jsonld(node, out: dict) -> None:
    if isinstance(node, list):
        for item in node:
            _walk_jsonld(item, out)
        return
    if not isinstance(node, dict):
        return
    types = node.get("@type") or ""
    types = " ".join(types) if isinstance(types, list) else str(types)
    for key in ("email",):
        value = node.get(key)
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, str):
                out["emails"].append(item.replace("mailto:", "").strip())
    for key, bucket in (("telephone", "phones"), ("faxNumber", "faxes")):
        value = node.get(key)
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, str) and item.strip():
                out[bucket].append(item.strip())
    same_as = node.get("sameAs")
    for item in same_as if isinstance(same_as, list) else [same_as]:
        if isinstance(item, str):
            out["same_as"].append(item.strip())
    is_org = any(word in types for word in ("Organization", "Business", "Corporation", "Store", "Restaurant", "Hotel", "Service", "Dentist", "Physician", "Attorney", "Agency", "NGO", "School"))
    if is_org and isinstance(node.get("name"), str) and not out["name"]:
        out["name"] = node["name"].strip()
    address = node.get("address")
    for item in address if isinstance(address, list) else [address]:
        if isinstance(item, dict) and not out["address"]:
            country = item.get("addressCountry")
            country = country.get("name") if isinstance(country, dict) else country
            bits = [item.get("streetAddress"), " ".join(str(x) for x in (item.get("postalCode"), item.get("addressLocality")) if x),
                    item.get("addressRegion"), country]
            out["address"] = ", ".join(str(bit).strip() for bit in bits if bit and str(bit).strip())
            out["country"] = str(country or "").strip()
        elif isinstance(item, str) and item.strip() and not out["address"]:
            out["address"] = item.strip()
    for value in node.values():
        if isinstance(value, (dict, list)):
            _walk_jsonld(value, out)


def read_jsonld(tree: HTMLParser) -> dict:
    out = {"emails": [], "phones": [], "faxes": [], "same_as": [], "name": "", "address": "", "country": ""}
    for script in tree.css('script[type="application/ld+json"]'):
        raw = (script.text() or "").strip()
        raw = re.sub(r"^\s*(?:<!--|//<!\[CDATA\[|<!\[CDATA\[)|(?:-->|//\]\]>|\]\]>)\s*$", "", raw).strip()
        if not raw:
            continue
        try:
            _walk_jsonld(json.loads(raw, strict=False), out)
        except (ValueError, RecursionError):
            out["emails"] += re.findall(r'"email"\s*:\s*"([^"]+)"', raw)
            out["phones"] += re.findall(r'"telephone"\s*:\s*"([^"]+)"', raw)
            out["same_as"] += re.findall(r'"(https?://[^"]+)"', raw)
    return out


# ---------------------------------------------------------------------------- the page

def guess_region(url: str, language: str = "", locale: str = "", country: str = "", default: str | None = None) -> str | None:
    """Two-letter country used to read phone numbers that are written without a country code."""
    suffix = _TLD(host_of(url)).suffix.split(".")[-1] if host_of(url) else ""
    if len(suffix) == 2 and suffix not in c.GENERIC_CCTLDS:
        return "GB" if suffix == "uk" else suffix.upper()
    if suffix in c.CITY_TLDS:
        return c.CITY_TLDS[suffix]
    if country:
        code = country.strip().upper() if len(country.strip()) == 2 else c.COUNTRY_NAMES.get(country.strip().lower())
        if code:
            return code
    for tag in (locale, language):
        match = re.fullmatch(r"[A-Za-z]{2,3}[_\-]([A-Za-z]{2})", (tag or "").strip())
        if match:
            return match.group(1).upper()
    if default:
        return default.strip().upper()[:2]
    return c.LANG_DEFAULT_REGION.get((language or "")[:2].lower())


def page_kind(address: str, text: str = "") -> tuple[str, int]:
    """What a link probably leads to, with a priority. ("", 0) when it is not worth a visit."""
    parts = urlsplit(address)
    haystack = unquote(parts.path).lower() + " " + (text or "").lower()
    for kind, score, words in c.PAGE_KINDS:
        if any(word in haystack for word in words):
            return kind, score
    return "", 0


def parse_page(html: str, url: str, *, site_domain: str = "", region: str | None = None, default_region: str | None = None,
               kind: str = "") -> PageData:
    """Read one page. `site_domain` is the site's registrable domain; `kind` is home, contact, imprint ..."""
    page = PageData(url=url)
    tree = HTMLParser(html or "")
    site_domain = site_domain or registrable(host_of(url))
    root = tree.root
    if root is None:
        return page

    html_node = tree.css_first("html")
    page.language = ((html_node.attributes.get("lang") if html_node else "") or "").strip()
    title_node = tree.css_first("title")
    page.title = (title_node.text(strip=True) if title_node else "")[:200]
    meta_emails, meta_phones, meta_faxes, meta_country = [], [], [], ""
    for meta in tree.css("meta"):
        name = (meta.attributes.get("property") or meta.attributes.get("name") or "").lower()
        content = (meta.attributes.get("content") or "").strip()
        if name == "og:site_name" and content:
            page.site_name = content[:120]
        elif name in ("description", "og:description") and content and not page.description:
            page.description = content[:300]
        elif name == "og:locale" and content:
            page.locale = content
        elif content and _META_EMAIL_RE.search(name):
            meta_emails.append(content)
        elif content and _META_PHONE_RE.search(name):
            meta_phones.append(content)
        elif content and _META_FAX_RE.search(name):
            meta_faxes.append(content)
        elif content and _META_COUNTRY_RE.search(name):
            meta_country = content

    base_node = tree.css_first("base[href]")
    if base_node is not None:
        url = urljoin(url, base_node.attributes.get("href") or "")
    jsonld = read_jsonld(tree)
    page.org_name, page.address, page.country = jsonld["name"][:120], jsonld["address"][:300], jsonld["country"] or meta_country
    region = region or guess_region(url, page.language, page.locale, page.country, default_region)

    emails, phones = page.emails, page.phones

    def add_email(candidate: str, source: str) -> None:
        candidate = html_lib.unescape(unquote(candidate or "")).strip()
        for email in _find(candidate):
            emails.append(Hit(email, source))

    nanp_ok = region is None and page.language[:2].lower() in ("", "en")

    def add_phone(raw: str, source: str, kind_: str = "") -> None:
        number = parse_phone(raw, region)
        tidy = unquote(raw or "").strip()
        if number is None and nanp_ok and (_NANP_RE.match(tidy) or _NANP_DIGITS_RE.match(tidy)):
            number = parse_phone(tidy, "US")
        if number:
            phones.append(_phone_hit(number, source, kind_))

    for value in jsonld["emails"] + meta_emails:
        add_email(value, "structured-data")
    for value in jsonld["phones"] + meta_phones:
        add_phone(value, "structured-data")
    for value in jsonld["faxes"] + meta_faxes:
        add_phone(value, "structured-data", "fax")

    # Links: mailto, tel, social profiles, and same-site pages worth a visit.
    seen_links = set()
    for anchor in tree.css("a[href], area[href]"):
        href = (anchor.attributes.get("href") or "").strip()
        if not href:
            continue
        lower = href.lower()
        if "uncryptmailto" in lower:
            match = _TYPO3_CALL_RE.search(unquote(href))
            if match:
                add_email(decode_typo3(match.group(1)) or "", "script-protected")
            continue
        if lower.startswith("mailto:"):
            add_email(href[7:].split("?", 1)[0], "mailto-link")
            continue
        if lower.startswith(("tel:", "callto:")):
            add_phone(href.split(":", 1)[1].lstrip("/"), "tel-link")
            continue
        if "/cdn-cgi/l/email-protection#" in lower:
            add_email(decode_cfemail(href.rsplit("#", 1)[1]) or "", "cloudflare-protected")
            continue
        if lower.startswith(("javascript:", "#", "data:", "sms:", "skype:")):
            continue
        absolute = urljoin(url, href).split("#", 1)[0]
        if not absolute.startswith(("http://", "https://")):
            continue
        social = classify_social(absolute)
        if social:
            page.socials.append(social)
            if social[0] == "whatsapp":
                add_phone("+" + social[1].rsplit("/", 1)[1], "whatsapp-link", "whatsapp")
            continue
        if registrable(host_of(absolute)) == site_domain and absolute not in seen_links:
            seen_links.add(absolute)
            page.links.append((absolute, anchor.text(separator=" ", strip=True)[:80]))
    for address in jsonld["same_as"]:
        social = classify_social(address)
        if social:
            page.socials.append(social)

    # Addresses hidden in attributes or behind small scripts.
    for node in tree.css("[data-cfemail]"):
        add_email(decode_cfemail(node.attributes.get("data-cfemail") or "") or "", "cloudflare-protected")
    for node in tree.css("[data-mailto-token]"):
        vector = (node.attributes.get("data-mailto-vector") or "").strip()
        token = node.attributes.get("data-mailto-token") or ""
        add_email(decode_typo3(token, int(vector) if vector.lstrip("-").isdigit() else None) or "", "script-protected")
    for node in tree.css("[data-enc-email]"):
        hidden = (node.attributes.get("data-enc-email") or "").replace("[at]", "@")
        add_email(codecs.decode(hidden, "rot13"), "script-protected")
    for node in tree.css("joomla-hidden-mail"):
        first, last = _b64(node.attributes.get("first") or ""), _b64(node.attributes.get("last") or "")
        if first and last:
            add_email(f"{first}@{last}", "script-protected")
    for node in tree.css("[data-user][data-domain], [data-name][data-domain], [data-local][data-domain]"):
        attrs = node.attributes
        local = attrs.get("data-user") or attrs.get("data-name") or attrs.get("data-local") or ""
        domain = (attrs.get("data-domain") or "") + ("." + attrs["data-tld"] if attrs.get("data-tld") else "")
        add_email(f"{local}@{domain}", "data-attribute")
    for attribute in ("data-email", "data-mail"):
        for node in tree.css(f"[{attribute}]"):
            add_email(_deobfuscate(node.attributes.get(attribute) or ""), "data-attribute")
    for node in tree.css('[itemprop="email"]'):
        add_email(node.attributes.get("content") or node.text(strip=True), "structured-data")
    for node in tree.css('[itemprop="telephone"]'):
        add_phone(node.attributes.get("content") or node.text(strip=True), "structured-data")
    for node in tree.css('[itemprop="faxNumber"]'):
        add_phone(node.attributes.get("content") or node.text(strip=True), "structured-data", "fax")

    for script in tree.css("script"):
        page.script_count += 1
        kind_attr = (script.attributes.get("type") or "").lower()
        body = script.text() or ""
        if "addy" in body:
            for match in _JOOMLA_CLOAK_RE.finditer(body):
                add_email(_js_string(match.group(2)) + _js_string(match.group(3)), "script-protected")
        if kind_attr == "application/json" and "@" in body:
            decoded = _JS_ESCAPE_RE.sub(lambda m: chr(int(m.group(1), 16)), body[:400_000]).replace("\\/", "/")
            for email in _find(decoded):
                emails.append(Hit(email, "page-data"))

    # Visible text.
    page.has_form = any(form.css_first("textarea") or (form.css_first('input[type="email"]') and len(form.css('input[type="text"], input:not([type])')) >= 1)
                        for form in tree.css("form"))
    for junk in tree.css("script, style, template, svg, head, iframe, select"):
        junk.decompose()
    body_node = tree.body or root
    text = body_node.text(separator=" ", strip=True)
    text = re.sub(r"[ \t\r\f\v ]+", " ", text).replace("＠", "@")
    page.text_length = len(text)

    known = {hit.value for hit in emails}
    for email in _find(text):
        emails.append(Hit(email, "page-text"))
        known.add(email)
    unmasked = _deobfuscate(text)
    if unmasked != text:
        for email in _find(unmasked):
            if email not in known:
                emails.append(Hit(email, "page-text-unmasked"))
                known.add(email)
    weak = _AT_WEAK_RE.sub("@", _DOT_RE.sub(".", text))
    for source_text, pattern in ((weak, _EMAIL_RE), (text, _SPACED_EMAIL_RE)):
        for email in _find(source_text, pattern):
            root_domain = registrable(email.split("@", 1)[1])
            if email not in known and (root_domain == site_domain or root_domain in c.FREE_MAIL):
                emails.append(Hit(email, "page-text-unmasked"))
                known.add(email)

    phones.extend(phones_in_text(text, region, contact_page=kind in ("contact", "imprint"), nanp=nanp_ok))
    return page


def _deobfuscate(text: str) -> str:
    """info [at] firma [dot] de -> info@firma.de"""
    if not text:
        return ""
    return _DOT_RE.sub(".", _AT_STRONG_RE.sub("@", text)) if _AT_STRONG_RE.search(text) else text
