import json

import httpx
import pytest

from lead_pipeline import pipeline
from lead_pipeline.http import ApiError
from lead_pipeline.hubspot import HubSpotClient
from lead_pipeline.models import Company, utcnow


class FakeHubSpot:
    """Just enough of the HubSpot API to check we never create a duplicate."""

    def __init__(self):
        self.companies: dict[str, dict] = {}
        self.properties: set[str] = set()
        self.fail_domains: set[str] = set()
        self.status_override: int | None = None
        self.writes = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.status_override:
            return httpx.Response(self.status_override, text="denied")
        path, method = request.url.path, request.method
        body = json.loads(request.content) if request.content else {}

        if path.startswith("/crm/v3/properties/companies"):
            if method == "GET":
                name = path.rsplit("/", 1)[1]
                return httpx.Response(200 if name in self.properties else 404, json={})
            self.properties.add(body["name"])
            return httpx.Response(201, json={})
        if path.endswith("/search"):
            domain = body["filterGroups"][0]["filters"][0]["value"]
            hits = [{"id": i} for i, p in self.companies.items() if p.get("domain") == domain]
            return httpx.Response(200, json={"results": hits})
        if method == "POST":
            if body["properties"].get("domain") in self.fail_domains:
                return httpx.Response(400, text="bad record")
            new_id = str(1000 + len(self.companies))
            self.companies[new_id] = body["properties"]
            self.writes += 1
            return httpx.Response(201, json={"id": new_id})
        if method == "PATCH":
            hubspot_id = path.rsplit("/", 1)[1]
            if hubspot_id not in self.companies:
                return httpx.Response(404, text="not found")
            self.companies[hubspot_id].update(body["properties"])
            self.writes += 1
            return httpx.Response(200, json={"id": hubspot_id})
        return httpx.Response(500)


@pytest.fixture
def fake():
    return FakeHubSpot()


@pytest.fixture
def client(fake):
    return HubSpotClient("test-token", transport=httpx.MockTransport(fake), sleep=lambda s: None)


def add_company(session_factory, domain, **fields):
    with session_factory() as session:
        company = Company(name=domain.split(".")[0], normalized_name=domain.split(".")[0],
                          domain=domain, sources=["yc"], score=50, score_reasons=["x (+50)"], **fields)
        session.add(company)
        session.commit()
        return company.id


def run_sync(session_factory, client):
    stats = pipeline.StepStats()
    with session_factory() as session:
        pipeline.sync(session, client, stats)
    return stats


def test_first_sync_creates_and_second_sync_sends_nothing(session_factory, client, fake):
    add_company(session_factory, "acme.de")
    add_company(session_factory, "bolt.io")

    assert run_sync(session_factory, client).records_out == 2
    assert len(fake.companies) == 2
    assert fake.properties == {"lead_score", "lead_score_reasons", "lead_source"}

    writes = fake.writes
    again = run_sync(session_factory, client)
    assert again.records_in == 0
    assert fake.writes == writes


def test_changed_company_is_updated_in_place(session_factory, client, fake):
    company_id = add_company(session_factory, "acme.de")
    run_sync(session_factory, client)

    with session_factory() as session:
        company = session.get(Company, company_id)
        company.score, company.updated_at = 90, utcnow()
        session.commit()

    assert run_sync(session_factory, client).records_out == 1
    assert len(fake.companies) == 1
    assert next(iter(fake.companies.values()))["lead_score"] == "90"


def test_company_already_in_hubspot_is_adopted_not_duplicated(session_factory, client, fake):
    fake.companies["77"] = {"domain": "acme.de", "name": "Entered by hand"}
    company_id = add_company(session_factory, "acme.de")
    run_sync(session_factory, client)

    assert list(fake.companies) == ["77"]
    with session_factory() as session:
        assert session.get(Company, company_id).hubspot_id == "77"


def test_record_deleted_in_hubspot_is_recreated(session_factory, client, fake):
    add_company(session_factory, "acme.de", hubspot_id="999")
    run_sync(session_factory, client)
    assert len(fake.companies) == 1 and "999" not in fake.companies


def test_one_bad_record_does_not_block_the_rest(session_factory, client, fake):
    add_company(session_factory, "bad.de")
    add_company(session_factory, "good.de")
    fake.fail_domains.add("bad.de")

    stats = run_sync(session_factory, client)
    assert (stats.records_out, stats.records_failed) == (1, 1)
    fake.fail_domains.clear()
    assert run_sync(session_factory, client).records_out == 1  # retried on the next run


def test_bad_token_aborts_the_step(session_factory, client, fake):
    add_company(session_factory, "acme.de")
    fake.status_override = 401
    with pytest.raises(ApiError):
        run_sync(session_factory, client)


def test_without_a_token_nothing_is_marked_synced(session_factory):
    add_company(session_factory, "acme.de")
    assert run_sync(session_factory, None).records_in == 1
    assert run_sync(session_factory, None).records_in == 1
