from lead_pipeline.clean import CleanCompany
from lead_pipeline.dedupe import Candidate, Matcher, merge


def rec(name, domain=None, country=None, source="github", **extra):
    return CleanCompany(source=source, name=name, normalized_name=name.lower(),
                        domain=domain, country=country, **extra)


def test_same_domain_matches_even_when_names_differ():
    matcher = Matcher([Candidate(1, "zalando", "zalando.com", "Germany")])
    assert matcher.match(rec("Zalando Tech Blog", "zalando.com")) == 1


def test_similar_name_matches_when_one_side_has_no_domain():
    matcher = Matcher([Candidate(1, "circuit hub labs", "circuithub.com", None)])
    assert matcher.match(rec("circuit hub lab")) == 1


def test_different_domains_never_merge_on_name():
    matcher = Matcher([Candidate(1, "acme robotics", "acme.com", None)])
    assert matcher.match(rec("acme robotics", "acme-robotics.de")) is None


def test_different_countries_never_merge_on_name():
    matcher = Matcher([Candidate(1, "acme robotics", None, "Germany")])
    assert matcher.match(rec("acme robotics", country="France")) is None


def test_short_names_need_an_exact_match():
    matcher = Matcher([Candidate(1, "bolt", None, None)])
    assert matcher.match(rec("bolt")) == 1
    assert matcher.match(rec("volt")) is None


def test_unrelated_names_do_not_match():
    matcher = Matcher([Candidate(1, "acme robotics", None, None)])
    assert matcher.match(rec("acme analytics")) is None


def test_merge_prefers_trusted_source_and_fills_gaps_from_the_other():
    github = rec("Acme", "acme.com", "Germany", source="github", description="from github",
                 website="https://acme.com")
    yc = rec("Acme Inc", None, None, source="yc", employee_count=80, description="from yc")
    merged = merge([github, yc], ["yc", "github"])
    assert merged["name"] == "Acme Inc"
    assert merged["description"] == "from yc"
    assert merged["domain"] == "acme.com" and merged["website"] == "https://acme.com"
    assert merged["country"] == "Germany"
    assert merged["employee_count"] == 80
    assert merged["sources"] == ["github", "yc"]
