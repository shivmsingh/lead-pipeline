"""Y Combinator company directory, from the community-maintained yc-oss dataset.

One static JSON file, no key needed. It carries team size, industry and
location, which is what the scoring step needs.
"""
from collections.abc import Iterator

import httpx

from ..http import ApiClient
from .base import RawItem


class YCSource:
    name = "yc"

    def __init__(self, region: str = "Europe", transport: httpx.BaseTransport | None = None):
        self._region = region
        self._client = ApiClient("https://yc-oss.github.io", timeout=60, transport=transport)

    def fetch(self) -> Iterator[RawItem]:
        companies = self._client.get("/api/companies/all.json").json()
        for company in companies:
            if company.get("status") != "Active":
                continue
            if self._region not in (company.get("regions") or []):
                continue
            yield RawItem(external_id=str(company["id"]), payload=company)
