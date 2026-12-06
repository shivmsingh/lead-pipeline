import pytest

from lead_pipeline.clean import clean, extract_domain, normalize_name, parse_country


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Zalando SE", "zalando"),
        ("Acme, Inc.", "acme"),
        ("ACME GmbH", "acme"),
        ("Müller & Söhne GmbH & Co. KG", "muller sohne"),
        ("Inc", "inc"),  # never strip a name down to nothing
    ],
)
def test_normalize_name(raw, expected):
    assert normalize_name(raw) == expected


@pytest.mark.parametrize(
    "url, expected",
    [
        ("https://tech.zalando.com/blog", "zalando.com"),
        ("WWW.Acme.co.uk/", "acme.co.uk"),
        ("acme.io", "acme.io"),
        ("https://aet.cit.tum.de", "aet.cit.tum.de"),  # a department, not the whole university
        ("https://vision.in.tum.de/", "vision.in.tum.de"),
        ("https://www.lrg.tum.de/sipeo", "lrg.tum.de"),
        ("https://docs.dev.acme.io", "acme.io"),
        ("https://acme.github.io", None),  # shared host, not the company's own
        ("https://twitter.com/acme", None),
        ("not a url", None),
        ("", None),
        (None, None),
    ],
)
def test_extract_domain(url, expected):
    assert extract_domain(url) == expected


@pytest.mark.parametrize(
    "location, expected",
    [
        ("Berlin, Germany", "Germany"),
        ("Berlin", "Germany"),
        ("London, England, United Kingdom", "United Kingdom"),
        ("Berlin, Dublin, Hamburg", "Germany"),
        ("The Internet", None),
        (None, None),
    ],
)
def test_parse_country(location, expected):
    assert parse_country(location) == expected


def test_clean_yc_record():
    record = clean("yc", {
        "name": " CircuitHub ", "website": "https://circuithub.com",
        "all_locations": "London, England, United Kingdom", "team_size": 58,
        "industry": "Industrials", "one_liner": "On-Demand  Electronics Manufacturing",
    })
    assert record.name == "CircuitHub"
    assert record.domain == "circuithub.com"
    assert record.country == "United Kingdom"
    assert record.employee_count == 58
    assert record.description == "On-Demand Electronics Manufacturing"


def test_clean_github_record_falls_back_to_login_and_drops_shared_host():
    record = clean("github", {"login": "acme", "name": None, "blog": "acme.github.io", "location": "Munich"})
    assert record.name == "acme"
    assert record.domain is None and record.website is None
    assert record.country == "Germany"


def test_clean_rejects_record_without_a_name():
    with pytest.raises(ValueError):
        clean("yc", {"name": "  ", "website": "https://x.com"})


def test_clean_ignores_bad_team_size():
    assert clean("yc", {"name": "A Corp", "team_size": 0}).employee_count is None
    assert clean("yc", {"name": "A Corp", "team_size": "12"}).employee_count is None
