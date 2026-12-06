from lead_pipeline.score import load_rules, score_company

RULES = load_rules("scoring.yml")


def score(**overrides):
    fields = dict(domain=None, country=None, employee_count=None, industry=None, description=None)
    return score_company(RULES, **{**fields, **overrides})


def test_ideal_lead_gets_full_marks_with_reasons():
    points, reasons = score(domain="acme.de", country="Germany", employee_count=120,
                            industry="B2B", description="Compliance platform")
    assert points == 100
    assert len(reasons) == 5


def test_unknown_company_scores_zero():
    assert score() == (0, [])


def test_employee_band_edges():
    assert score(employee_count=50)[0] == 35
    assert score(employee_count=500)[0] == 35
    assert score(employee_count=49)[0] == 20
    assert score(employee_count=5000)[0] == 0


def test_score_is_capped():
    rules = {**RULES, "max_score": 40}
    points, _ = score_company(rules, domain="a.de", country="Germany", employee_count=100,
                              industry=None, description=None)
    assert points == 40
