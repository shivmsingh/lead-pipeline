"""Decides whether a record is a company we already know.

Rules, in order:
1. Same website domain: same company.
2. Otherwise compare names, but only when at least one side has no domain.
   Two records with different domains are never merged on name alone.
3. Records known to be in different countries are never merged on name.
"""
from dataclasses import dataclass

from rapidfuzz import fuzz

from .clean import CleanCompany

# Below this length a small typo changes too much of the name to trust a fuzzy score.
MIN_FUZZY_LENGTH = 5

MERGE_FIELDS = ("name", "domain", "website", "country", "employee_count", "industry", "description")


@dataclass
class Candidate:
    id: int
    normalized_name: str
    domain: str | None
    country: str | None


class Matcher:
    def __init__(self, candidates: list[Candidate], threshold: int = 90):
        self._threshold = threshold
        self._by_id: dict[int, Candidate] = {}
        self._by_domain: dict[str, int] = {}
        for candidate in candidates:
            self.upsert(candidate)

    def upsert(self, candidate: Candidate) -> None:
        old = self._by_id.get(candidate.id)
        if old and old.domain and self._by_domain.get(old.domain) == old.id:
            del self._by_domain[old.domain]
        self._by_id[candidate.id] = candidate
        if candidate.domain:
            self._by_domain[candidate.domain] = candidate.id

    def remove(self, candidate_id: int) -> None:
        old = self._by_id.pop(candidate_id, None)
        if old and old.domain and self._by_domain.get(old.domain) == candidate_id:
            del self._by_domain[old.domain]

    def domain_owner(self, domain: str) -> int | None:
        return self._by_domain.get(domain)

    def match(self, record: CleanCompany) -> int | None:
        if record.domain and record.domain in self._by_domain:
            return self._by_domain[record.domain]

        best_id, best_score = None, 0.0
        for candidate in self._by_id.values():
            if record.domain and candidate.domain:
                continue
            if record.country and candidate.country and record.country != candidate.country:
                continue
            a, b = record.normalized_name, candidate.normalized_name
            if a == b:
                score = 100.0
            elif min(len(a), len(b)) < MIN_FUZZY_LENGTH:
                continue
            else:
                score = fuzz.token_sort_ratio(a, b)
            if score >= self._threshold and score > best_score:
                best_id, best_score = candidate.id, score
        return best_id


def merge(records: list[CleanCompany], source_priority: list[str]) -> dict:
    """One set of fields from several records: the most trusted source that has a value wins."""

    def rank(record: CleanCompany) -> int:
        try:
            return source_priority.index(record.source)
        except ValueError:
            return len(source_priority)

    ordered = sorted(records, key=rank)
    merged: dict = {}
    for field in MERGE_FIELDS:
        merged[field] = next((v for r in ordered if (v := getattr(r, field)) is not None), None)
    # Keep the website consistent with the domain it was taken from.
    merged["website"] = next(
        (r.website for r in ordered if r.domain == merged["domain"] and r.website), None
    )
    merged["sources"] = sorted({r.source for r in records})
    return merged
