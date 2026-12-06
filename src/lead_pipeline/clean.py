"""Turns a raw record from any source into one common, tidy shape."""
import re
import unicodedata
from collections.abc import Callable

import tldextract
from pydantic import BaseModel

# Use the suffix list bundled with the package; never fetch one at run time.
_extract = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)

LEGAL_SUFFIXES = {
    "inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation", "co", "company",
    "gmbh", "ag", "se", "ug", "kg", "ev", "bv", "nv", "sa", "sas", "sarl", "srl", "spa",
    "ab", "as", "oy", "plc", "pte", "pvt",
}

# Hosts where anyone can have a page; a link there says nothing about who owns the company.
SHARED_HOSTS = {
    "github.com", "github.io", "gitlab.com", "medium.com", "twitter.com", "x.com",
    "linkedin.com", "facebook.com", "instagram.com", "youtube.com", "notion.site",
    "notion.so", "substack.com", "wordpress.com", "blogspot.com", "google.com",
    "linktr.ee", "t.me", "discord.gg", "discord.com", "herokuapp.com", "vercel.app",
    "netlify.app", "readthedocs.io", "gitbook.io",
}

# Subdomains that still belong to the company as a whole. Anything else
# (aet.cit.tum.de, a department or a customer subdomain) is kept as its own identity.
GENERIC_SUBDOMAINS = {
    "www", "blog", "tech", "engineering", "eng", "opensource", "oss", "open", "code",
    "docs", "developer", "developers", "dev", "labs", "careers", "jobs", "about",
    "github", "app", "en", "de",
}

COUNTRY_ALIASES = {
    "germany": "Germany", "deutschland": "Germany", "de": "Germany",
    "austria": "Austria", "österreich": "Austria",
    "switzerland": "Switzerland", "schweiz": "Switzerland",
    "united kingdom": "United Kingdom", "uk": "United Kingdom", "england": "United Kingdom",
    "scotland": "United Kingdom", "wales": "United Kingdom", "great britain": "United Kingdom",
    "france": "France", "netherlands": "Netherlands", "the netherlands": "Netherlands",
    "spain": "Spain", "italy": "Italy", "sweden": "Sweden", "denmark": "Denmark",
    "norway": "Norway", "finland": "Finland", "ireland": "Ireland", "poland": "Poland",
    "portugal": "Portugal", "belgium": "Belgium", "estonia": "Estonia",
    "czech republic": "Czech Republic", "czechia": "Czech Republic",
    "usa": "United States", "us": "United States", "united states": "United States",
    "united states of america": "United States", "india": "India", "canada": "Canada",
}

CITY_COUNTRIES = {
    "berlin": "Germany", "munich": "Germany", "münchen": "Germany", "hamburg": "Germany",
    "cologne": "Germany", "köln": "Germany", "frankfurt": "Germany", "stuttgart": "Germany",
    "düsseldorf": "Germany", "leipzig": "Germany", "karlsruhe": "Germany",
    "vienna": "Austria", "wien": "Austria", "zurich": "Switzerland", "zürich": "Switzerland",
    "london": "United Kingdom", "paris": "France", "amsterdam": "Netherlands",
    "stockholm": "Sweden", "copenhagen": "Denmark", "dublin": "Ireland",
    "madrid": "Spain", "barcelona": "Spain", "lisbon": "Portugal", "helsinki": "Finland",
}


class CleanCompany(BaseModel):
    source: str
    name: str
    normalized_name: str
    domain: str | None = None
    website: str | None = None
    country: str | None = None
    employee_count: int | None = None
    industry: str | None = None
    description: str | None = None


def _text(value) -> str | None:
    if not isinstance(value, str):
        return None
    value = " ".join(value.split())
    return value or None


def normalize_name(name: str) -> str:
    """'Zalando SE' and 'zalando' both become 'zalando'."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    tokens = re.sub(r"[^a-z0-9]+", " ", ascii_name.lower()).split()
    stripped = list(tokens)
    while len(stripped) > 1 and stripped[-1] in LEGAL_SUFFIXES:
        stripped.pop()
    return " ".join(stripped)


def extract_domain(url: str | None) -> str | None:
    """'https://tech.zalando.com/blog' becomes 'zalando.com'.

    A subdomain that names a unit of a larger body is kept whole, so that four
    university departments under tum.de are not treated as one company.
    """
    url = _text(url)
    if not url:
        return None
    parts = _extract(url.lower())
    if not parts.domain or not parts.suffix:
        return None
    domain = f"{parts.domain}.{parts.suffix}"
    if domain in SHARED_HOSTS:
        return None
    labels = [label for label in parts.subdomain.split(".") if label]
    if labels and labels[0] == "www":
        labels = labels[1:]
    if any(label not in GENERIC_SUBDOMAINS for label in labels):
        return ".".join([*labels, domain])
    return domain


def parse_country(location: str | None) -> str | None:
    """Best guess at a country from free text such as 'Berlin, Germany'."""
    location = _text(location)
    if not location:
        return None
    tokens = [t.strip().lower() for t in re.split(r"[,;/|]", location) if t.strip()]
    for token in reversed(tokens):
        if token in COUNTRY_ALIASES:
            return COUNTRY_ALIASES[token]
    for token in reversed(tokens):
        if token in CITY_COUNTRIES:
            return CITY_COUNTRIES[token]
    return None


def _positive_int(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _clean_yc(p: dict) -> dict:
    first_location = (_text(p.get("all_locations")) or "").split(";")[0]
    country = parse_country(first_location)
    if country is None and "," in first_location:
        country = first_location.rsplit(",", 1)[1].strip() or None
    return {
        "name": p.get("name"),
        "website": p.get("website"),
        "country": country,
        "employee_count": _positive_int(p.get("team_size")),
        "industry": p.get("industry"),
        "description": p.get("one_liner") or p.get("long_description"),
    }


def _clean_github(p: dict) -> dict:
    return {
        "name": p.get("name") or p.get("login"),
        "website": p.get("blog"),
        "country": parse_country(p.get("location")),
        "description": p.get("description"),
    }


CLEANERS: dict[str, Callable[[dict], dict]] = {"yc": _clean_yc, "github": _clean_github}


def clean(source: str, payload: dict) -> CleanCompany:
    """Raises ValueError when the record cannot be used at all."""
    if source not in CLEANERS:
        raise ValueError(f"no cleaner for source {source!r}")
    fields = CLEANERS[source](payload)
    name = _text(fields.get("name"))
    if not name:
        raise ValueError("record has no company name")
    website = _text(fields.get("website"))
    if website and not re.match(r"^https?://", website, re.I):
        website = f"https://{website}"
    domain = extract_domain(website)
    description = _text(fields.get("description"))
    return CleanCompany(
        source=source,
        name=name[:255],
        normalized_name=normalize_name(name)[:255] or name.lower()[:255],
        domain=domain,
        website=website[:500] if website and domain else None,
        country=_text(fields.get("country")),
        employee_count=fields.get("employee_count"),
        industry=(_text(fields.get("industry")) or "")[:255] or None,
        description=description[:2000] if description else None,
    )
