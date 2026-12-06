from sqlalchemy import select

from lead_pipeline import pipeline
from lead_pipeline.models import Company, RawRecord, RunLog
from lead_pipeline.sources.base import RawItem


class FakeSource:
    def __init__(self, name, payloads, fail_after=None):
        self.name, self.payloads, self.fail_after = name, payloads, fail_after

    def fetch(self):
        for index, (external_id, payload) in enumerate(self.payloads.items()):
            if self.fail_after is not None and index >= self.fail_after:
                raise RuntimeError("source went down")
            yield RawItem(external_id, payload)


YC = {
    "1": {"name": "Acme Robotics", "website": "https://acme-robotics.de", "team_size": 120,
          "all_locations": "Berlin, Germany", "industry": "B2B", "one_liner": "Robot security platform"},
    "2": {"name": "Bolt Labs", "website": "https://boltlabs.io", "team_size": 8,
          "all_locations": "Paris, France", "industry": "Consumer", "one_liner": "Games"},
}
GITHUB = {
    "10": {"login": "acme-robotics", "name": "Acme Robotics GmbH", "blog": "", "location": "Berlin"},
    "11": {"login": "bolt", "name": "Bolt Labs", "blog": "https://www.boltlabs.io/blog", "location": None},
    "12": {"login": "solo", "name": "Solo Org", "blog": "https://solo.dev", "location": "Hamburg"},
}


def run(session_factory, settings, yc=YC, github=GITHUB):
    sources = [FakeSource("yc", yc), FakeSource("github", github)]
    return pipeline.run(session_factory, settings, sources, hubspot=None)


def companies(session_factory):
    with session_factory() as session:
        return {c.name: c for c in session.scalars(select(Company))}


def test_five_records_become_three_companies(session_factory, settings):
    results = run(session_factory, settings)
    assert set(results.values()) == {"ok"}

    found = companies(session_factory)
    assert set(found) == {"Acme Robotics", "Bolt Labs", "Solo Org"}
    acme = found["Acme Robotics"]  # merged on name: the GitHub record had no website
    assert acme.sources == ["github", "yc"]
    assert acme.domain == "acme-robotics.de" and acme.employee_count == 120
    assert acme.score == 100
    assert found["Bolt Labs"].sources == ["github", "yc"]  # merged on domain
    assert found["Solo Org"].country == "Germany"


def test_running_twice_changes_nothing(session_factory, settings):
    run(session_factory, settings)
    before = {n: (c.id, c.updated_at, c.score) for n, c in companies(session_factory).items()}
    run(session_factory, settings)
    after = {n: (c.id, c.updated_at, c.score) for n, c in companies(session_factory).items()}
    assert before == after

    with session_factory() as session:
        assert len(session.scalars(select(RawRecord)).all()) == 5
        second_run = session.scalars(select(RunLog).order_by(RunLog.id.desc()).limit(5)).all()
    assert {r.step: r.records_out for r in second_run if r.step != "sync"} == {
        "extract:yc": 0, "extract:github": 0, "transform": 0, "score": 0}


def test_only_the_changed_company_is_touched(session_factory, settings):
    run(session_factory, settings)
    before = {n: c.updated_at for n, c in companies(session_factory).items()}

    changed = {**YC, "2": {**YC["2"], "team_size": 60}}
    run(session_factory, settings, yc=changed)
    after = companies(session_factory)

    assert after["Bolt Labs"].employee_count == 60
    assert after["Bolt Labs"].updated_at > before["Bolt Labs"]
    assert after["Acme Robotics"].updated_at == before["Acme Robotics"]
    assert after["Solo Org"].updated_at == before["Solo Org"]


def test_volatile_source_fields_do_not_mark_a_company_changed(session_factory, settings):
    run(session_factory, settings)
    before = companies(session_factory)["Solo Org"].updated_at
    noisy = {**GITHUB, "12": {**GITHUB["12"], "followers": 999}}
    run(session_factory, settings, github=noisy)
    assert companies(session_factory)["Solo Org"].updated_at == before


def test_bad_record_is_counted_and_skipped(session_factory, settings, no_real_alerts):
    results = run(session_factory, settings, yc={**YC, "3": {"name": None}})
    assert results["transform"] == "partial"
    assert len(companies(session_factory)) == 3
    assert any("1 of 6 records failed" in alert for alert in no_real_alerts)
    # The bad record is not retried forever.
    assert run(session_factory, settings, yc={**YC, "3": {"name": None}})["transform"] == "ok"


def test_failing_source_keeps_its_partial_data_and_the_run_goes_on(session_factory, settings, no_real_alerts):
    sources = [FakeSource("yc", YC, fail_after=1), FakeSource("github", GITHUB)]
    results = pipeline.run(session_factory, settings, sources, hubspot=None)

    assert results["extract:yc"] == "failed" and results["extract:github"] == "ok"
    assert results["transform"] == "ok"
    assert len(companies(session_factory)) == 3
    assert any("extract:yc failed" in alert for alert in no_real_alerts)
    with session_factory() as session:
        failed = session.scalars(select(RunLog).where(RunLog.status == "failed")).one()
    assert "source went down" in failed.error


def test_departments_of_one_university_stay_separate(session_factory, settings):
    labs = {
        "20": {"login": "zhu", "name": "Zhu Lab", "blog": "https://www.lrg.tum.de/sipeo"},
        "21": {"login": "cv", "name": "TUM Computer Vision Group", "blog": "https://vision.in.tum.de/"},
    }
    run(session_factory, settings, yc={}, github=labs)
    assert set(companies(session_factory)) == {"Zhu Lab", "TUM Computer Vision Group"}


def test_company_that_changes_website_keeps_its_row(session_factory, settings):
    run(session_factory, settings)
    with session_factory() as session:
        solo = session.scalars(select(Company).where(Company.name == "Solo Org")).one()
        solo.hubspot_id = "555"
        session.commit()

    moved = {**GITHUB, "12": {**GITHUB["12"], "blog": "https://solo.io"}}
    run(session_factory, settings, github=moved)
    after = companies(session_factory)
    assert len(after) == 3
    assert (after["Solo Org"].id, after["Solo Org"].domain, after["Solo Org"].hubspot_id) == (solo.id, "solo.io", "555")


def test_reprocess_rebuilds_companies_without_fetching(session_factory, settings):
    run(session_factory, settings)
    before = {n: (c.id, c.updated_at) for n, c in companies(session_factory).items()}
    results = pipeline.run(session_factory, settings, [], hubspot=None, reprocess_all=True)
    assert results["transform"] == "ok"
    assert {n: (c.id, c.updated_at) for n, c in companies(session_factory).items()} == before


def test_company_left_with_no_records_is_removed(session_factory, settings):
    alone = {"30": {"login": "boltlabs", "name": "Bolt Laboratories", "blog": ""}}
    run(session_factory, settings, yc=YC, github=alone)
    assert "Bolt Laboratories" in companies(session_factory)

    # The organisation adds its website, which shows it is the existing Bolt Labs.
    alone["30"]["blog"] = "https://boltlabs.io"
    run(session_factory, settings, yc=YC, github=alone)
    after = companies(session_factory)
    assert set(after) == {"Acme Robotics", "Bolt Labs"}
    assert after["Bolt Labs"].sources == ["github", "yc"]
