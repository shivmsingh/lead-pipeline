import time

import httpx
import pytest
from sqlalchemy import select

from lead_pipeline import pipeline
from lead_pipeline.models import Company
from lead_pipeline.sources.github_lookup import GitHubLookupSource, is_same_company
from tests.test_pipeline import FakeSource

YC = {
    "1": {"name": "Taktile", "website": "https://taktile.com", "team_size": 150,
          "all_locations": "Berlin, Germany", "industry": "B2B"},
    "2": {"name": "Bird", "website": "https://bird.com", "team_size": 500,
          "all_locations": "Amsterdam, Netherlands", "industry": "B2B"},
    "3": {"name": "Quiet Co", "website": "https://quiet.co", "team_size": 5},
}
ORGS = {
    "taktile-org": {"id": 1, "login": "taktile-org", "name": "Taktile", "blog": "https://www.taktile.com"},
    "taktile-fans": {"id": 2, "login": "taktile-fans", "name": "Taktile fans", "blog": "https://fans.example"},
    # Same word, different company: must not be attached to bird.com.
    "oddbird": {"id": 3, "login": "oddbird", "name": "OddBird", "blog": "https://oddbird.net"},
}
SEARCH = {"Taktile": ["taktile-fans", "taktile-org"], "Bird": ["oddbird"], "Quiet Co": []}


class FakeGitHub:
    def __init__(self):
        self.searches: list[str] = []
        self.quota_left: int | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.quota_left is not None:
            if self.quota_left == 0:
                reset = str(int(time.time()) + 3000)
                return httpx.Response(403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": reset})
            self.quota_left -= 1
        if request.url.path == "/search/users":
            name = request.url.params["q"].removesuffix(" type:org")
            self.searches.append(name)
            return httpx.Response(200, json={"items": [{"login": l} for l in SEARCH[name]]})
        return httpx.Response(200, json=ORGS[request.url.path.rsplit("/", 1)[1]])


@pytest.fixture
def github():
    return FakeGitHub()


def run(session_factory, settings, github, max_lookups=25):
    lookup = GitHubLookupSource(session_factory, max_lookups=max_lookups,
                                transport=httpx.MockTransport(github), sleep=lambda s: None)
    return pipeline.run(session_factory, settings, [FakeSource("yc", YC), lookup], hubspot=None)


def by_name(session_factory):
    with session_factory() as session:
        return {c.name: c for c in session.scalars(select(Company))}


@pytest.mark.parametrize(
    "org, expected",
    [
        ({"name": "Taktile", "blog": "https://taktile.com/careers"}, True),
        ({"name": "Something Else", "blog": "taktile.com"}, True),  # the domain settles it
        ({"name": "Taktile", "blog": "https://other.io"}, False),  # same name, someone else's site
        ({"name": "Taktile GmbH", "blog": ""}, True),
        ({"login": "taktile", "name": None, "blog": None}, True),
        ({"name": "Taktile fans", "blog": ""}, False),
    ],
)
def test_is_same_company(org, expected):
    assert is_same_company(org, "Taktile", "taktile.com") is expected


def test_lookup_merges_the_right_org_and_rejects_lookalikes(session_factory, settings, github):
    run(session_factory, settings, github)  # first run only discovers the companies
    assert github.searches == []
    results = run(session_factory, settings, github)
    assert results["extract:github_lookup"] == "ok"

    found = by_name(session_factory)
    assert set(found) == {"Taktile", "Bird", "Quiet Co"}  # no new companies invented
    assert found["Taktile"].sources == ["github", "yc"]
    assert found["Bird"].sources == ["yc"]


def test_each_company_is_looked_up_only_once(session_factory, settings, github):
    for _ in range(3):
        run(session_factory, settings, github)
    assert sorted(github.searches) == ["Bird", "Quiet Co", "Taktile"]


def test_lookup_bookkeeping_does_not_trigger_a_sync(session_factory, settings, github):
    run(session_factory, settings, github)
    before = by_name(session_factory)["Bird"].updated_at
    run(session_factory, settings, github)
    bird = by_name(session_factory)["Bird"]
    assert bird.enriched_at is not None and bird.updated_at == before


def test_small_budget_covers_everything_over_several_runs(session_factory, settings, github):
    run(session_factory, settings, github, max_lookups=1)
    for expected in (1, 2, 3, 3):
        run(session_factory, settings, github, max_lookups=1)
        assert len(github.searches) == expected


def test_lookup_cut_short_by_quota_is_repeated_next_run(session_factory, settings, github):
    run(session_factory, settings, github)
    github.quota_left = 2  # enough for Taktile's search and first candidate only
    results = run(session_factory, settings, github)
    assert results["extract:github_lookup"] == "ok"
    assert all(c.enriched_at is None for c in by_name(session_factory).values())

    github.quota_left = None
    run(session_factory, settings, github)
    assert by_name(session_factory)["Taktile"].sources == ["github", "yc"]
