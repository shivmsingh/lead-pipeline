"""Looks up companies we already know on GitHub.

The other sources discover companies. This one enriches them: for each known
company it searches GitHub organisations by name and keeps an organisation
only when it is clearly the same company. Each company is looked up once;
`enriched_at` remembers that, so a small quota still covers every company
over a number of runs.
"""
import logging
from collections.abc import Iterator

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..clean import extract_domain, normalize_name
from ..http import ApiClient, RateLimitExceeded
from ..models import Company, utcnow
from .base import RawItem

log = logging.getLogger(__name__)

CANDIDATES_PER_COMPANY = 3


def is_same_company(org: dict, name: str, domain: str | None) -> bool:
    """Precision first: a missed match costs nothing, a wrong one pollutes the CRM."""
    org_domain = extract_domain(org.get("blog"))
    if org_domain and domain:
        return org_domain == domain
    org_name = normalize_name(org.get("name") or org.get("login") or "")
    return org_name == normalize_name(name)


class GitHubLookupSource:
    name = "github"  # same record shape as the city search, so the same cleaner applies
    step_name = "github_lookup"

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        max_lookups: int = 25,
        token: str | None = None,
        transport: httpx.BaseTransport | None = None,
        **client_kwargs,
    ):
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "lead-pipeline"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._session_factory = session_factory
        self._max_lookups = max_lookups
        self._client = ApiClient(
            "https://api.github.com", headers=headers, min_interval=0.5,
            transport=transport, **client_kwargs,
        )

    def _targets(self, session: Session) -> list[Company]:
        """Best leads first, skipping companies already checked or already on GitHub."""
        companies = session.scalars(
            select(Company).where(Company.enriched_at.is_(None))
            .order_by(Company.score.desc(), Company.id)
        ).all()
        return [c for c in companies if "github" not in (c.sources or [])][: self._max_lookups]

    def fetch(self) -> Iterator[RawItem]:
        with self._session_factory() as session:
            targets = self._targets(session)
            checked = 0
            try:
                for company in targets:
                    org = self._find(company.name, company.domain)
                    # Marked only after a complete lookup, so one cut short by the
                    # quota is repeated on the next run.
                    company.enriched_at = utcnow()
                    session.commit()
                    checked += 1
                    if org:
                        yield RawItem(external_id=str(org["id"]), payload=org)
            except RateLimitExceeded as exc:
                log.warning("GitHub quota used up after %d of %d lookups: %s", checked, len(targets), exc)

    def _find(self, name: str, domain: str | None) -> dict | None:
        items = self._client.get(
            "/search/users",
            params={"q": f"{name} type:org", "per_page": CANDIDATES_PER_COMPANY},
        ).json()["items"]
        for item in items:
            org = self._client.get(f"/orgs/{item['login']}").json()
            if is_same_company(org, name, domain):
                return org
        return None
