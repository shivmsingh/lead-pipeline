"""Writes companies to HubSpot without ever creating a duplicate.

For each company: if we stored its HubSpot id on an earlier run, update that
record. Otherwise look it up in HubSpot by domain, and only create a new
record when nothing is found.
"""
import logging

import httpx

from .http import ApiClient, ApiError
from .models import Company

log = logging.getLogger(__name__)

COMPANIES = "/crm/v3/objects/companies"
PROPERTIES = "/crm/v3/properties/companies"

CUSTOM_PROPERTIES = [
    {"name": "lead_score", "label": "Lead score", "type": "number", "fieldType": "number"},
    {"name": "lead_score_reasons", "label": "Lead score reasons", "type": "string", "fieldType": "textarea"},
    {"name": "lead_source", "label": "Lead source", "type": "string", "fieldType": "text"},
]


def to_properties(company: Company) -> dict[str, str]:
    values = {
        "name": company.name,
        "domain": company.domain,
        "website": company.website,
        "country": company.country,
        "numberofemployees": company.employee_count,
        "description": company.description,
        "lead_score": company.score,
        "lead_score_reasons": "; ".join(company.score_reasons or []),
        "lead_source": ", ".join(company.sources or []),
    }
    return {k: str(v) for k, v in values.items() if v not in (None, "")}


class HubSpotClient:
    def __init__(self, token: str, transport: httpx.BaseTransport | None = None, **client_kwargs):
        # HubSpot allows about 10 requests a second per key; stay well under it.
        self._api = ApiClient(
            "https://api.hubapi.com",
            headers={"Authorization": f"Bearer {token}"},
            min_interval=0.15,
            transport=transport,
            **client_kwargs,
        )

    def ensure_properties(self) -> None:
        """Create our custom company fields in HubSpot if they are not there yet."""
        for prop in CUSTOM_PROPERTIES:
            try:
                self._api.get(f"{PROPERTIES}/{prop['name']}")
            except ApiError as exc:
                if exc.status_code != 404:
                    raise
                self._api.post(PROPERTIES, json={**prop, "groupName": "companyinformation"})
                log.info("created HubSpot property %s", prop["name"])

    def find_by_domain(self, domain: str) -> str | None:
        body = {
            "filterGroups": [
                {"filters": [{"propertyName": "domain", "operator": "EQ", "value": domain}]}
            ],
            "properties": ["domain"],
            "limit": 1,
        }
        results = self._api.post(f"{COMPANIES}/search", json=body).json().get("results", [])
        return results[0]["id"] if results else None

    def upsert(self, company: Company) -> str:
        """Create or update the company and return its HubSpot id."""
        properties = to_properties(company)
        hubspot_id = company.hubspot_id
        if hubspot_id:
            try:
                self._api.patch(f"{COMPANIES}/{hubspot_id}", json={"properties": properties})
                return hubspot_id
            except ApiError as exc:
                if exc.status_code != 404:
                    raise
                log.warning("HubSpot record %s is gone, looking it up again", hubspot_id)

        hubspot_id = self.find_by_domain(company.domain) if company.domain else None
        if hubspot_id:
            self._api.patch(f"{COMPANIES}/{hubspot_id}", json={"properties": properties})
            return hubspot_id
        return self._api.post(COMPANIES, json={"properties": properties}).json()["id"]
