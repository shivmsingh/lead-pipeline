"""GitHub organisations in a set of cities, most-followed first.

Search gives only logins, so each organisation costs one more request for its
profile. Without a token GitHub allows 60 requests an hour; when the quota
runs out we stop and keep what we already have.
"""
import logging
from collections.abc import Iterator

import httpx

from ..http import ApiClient, RateLimitExceeded
from .base import RawItem

log = logging.getLogger(__name__)

PAGE_SIZE = 30


class GitHubOrgsSource:
    name = "github"

    def __init__(
        self,
        locations: list[str],
        max_orgs: int = 40,
        token: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "lead-pipeline"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._locations = locations
        self._max_orgs = max_orgs
        self._client = ApiClient(
            "https://api.github.com", headers=headers, min_interval=0.5, transport=transport
        )

    def fetch(self) -> Iterator[RawItem]:
        if not self._locations:
            return
        per_location = max(self._max_orgs // len(self._locations), 1)
        seen: set[str] = set()
        fetched = 0
        try:
            for location in self._locations:
                for login in self._search(location, per_location):
                    if login in seen:
                        continue
                    seen.add(login)
                    org = self._client.get(f"/orgs/{login}").json()
                    fetched += 1
                    yield RawItem(external_id=str(org["id"]), payload=org)
        except RateLimitExceeded as exc:
            log.warning("GitHub quota used up, keeping %d organisations: %s", fetched, exc)

    def _search(self, location: str, limit: int) -> Iterator[str]:
        found, page = 0, 1
        while found < limit:
            items = self._client.get(
                "/search/users",
                params={
                    "q": f'type:org location:"{location}"',
                    "sort": "followers",
                    "order": "desc",
                    "per_page": PAGE_SIZE,
                    "page": page,
                },
            ).json()["items"]
            if not items:
                return
            for item in items[: limit - found]:
                yield item["login"]
                found += 1
            page += 1
