"""The four steps, and the bookkeeping around them.

extract    fetch from each source, store records untouched
transform  clean new records, match them to companies, merge
score      apply the scoring rules
sync       send new and changed companies to HubSpot

Every step can be run again at any time without changing the result.
"""
import hashlib
import json
import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from .alerts import notify
from .clean import CleanCompany, clean
from .config import Settings
from .dedupe import Candidate, Matcher, merge
from .http import ApiError
from .hubspot import HubSpotClient
from .models import Company, RawRecord, RunLog, utcnow
from .score import load_rules, score_company
from .sources.base import Source

log = logging.getLogger(__name__)


@dataclass
class StepStats:
    records_in: int = 0
    records_out: int = 0
    records_failed: int = 0


@contextmanager
def run_step(
    session_factory: sessionmaker[Session], run_id: str, name: str, results: dict[str, str]
) -> Iterator[StepStats]:
    """Records the step in run_log and alerts on failure. Does not re-raise, so
    the caller decides whether later steps still make sense."""
    stats = StepStats()
    started_at = utcnow()
    error = None
    try:
        yield stats
        status = "partial" if stats.records_failed else "ok"
    except Exception as exc:
        log.exception("step %s failed", name)
        status, error = "failed", f"{type(exc).__name__}: {exc}"

    results[name] = status
    log.info(
        "step=%s status=%s in=%d out=%d failed=%d",
        name, status, stats.records_in, stats.records_out, stats.records_failed,
    )
    with session_factory() as session:
        session.add(
            RunLog(
                run_id=run_id, step=name, status=status, error=error,
                records_in=stats.records_in, records_out=stats.records_out,
                records_failed=stats.records_failed,
                started_at=started_at, finished_at=utcnow(),
            )
        )
        session.commit()
    if status == "failed":
        notify(f"step {name} failed: {error}")
    elif status == "partial":
        notify(f"step {name}: {stats.records_failed} of {stats.records_in} records failed")


def payload_hash(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def extract(session: Session, source: Source, stats: StepStats) -> None:
    """records_out counts records that are new or whose content changed."""
    existing = {
        r.external_id: r
        for r in session.scalars(select(RawRecord).where(RawRecord.source == source.name))
    }
    try:
        for item in source.fetch():
            stats.records_in += 1
            digest = payload_hash(item.payload)
            record = existing.get(item.external_id)
            if record is None:
                record = RawRecord(
                    source=source.name, external_id=item.external_id,
                    payload=item.payload, payload_hash=digest,
                )
                session.add(record)
                existing[item.external_id] = record
                stats.records_out += 1
            elif record.payload_hash != digest:
                record.payload = item.payload
                record.payload_hash = digest
                record.fetched_at = utcnow()
                record.processed_at = None  # hand it back to the transform step
                stats.records_out += 1
    finally:
        # If the source dies halfway, what it already returned is still good data.
        session.commit()


def _apply(company: Company, values: dict) -> bool:
    """Set only the fields that differ. Returns whether anything changed."""
    changed = False
    for field, value in values.items():
        if getattr(company, field) != value:
            setattr(company, field, value)
            changed = True
    if changed:
        company.updated_at = utcnow()
    return changed


def _is_only_record(session: Session, raw: RawRecord) -> bool:
    others = session.scalar(
        select(func.count()).select_from(RawRecord).where(
            RawRecord.company_id == raw.company_id, RawRecord.id != raw.id
        )
    )
    return others == 0


def reprocess(session: Session) -> int:
    """Hand every stored record back to the transform step, for use after a
    change to the cleaning or matching rules. No API calls needed."""
    records = session.scalars(select(RawRecord)).all()
    for raw in records:
        raw.processed_at = None
    session.commit()
    return len(records)


def transform(session: Session, settings: Settings, stats: StepStats) -> None:
    """records_out counts companies created or changed."""
    pending = session.scalars(
        select(RawRecord).where(RawRecord.processed_at.is_(None)).order_by(RawRecord.id)
    ).all()
    stats.records_in = len(pending)
    if not pending:
        return

    companies = {c.id: c for c in session.scalars(select(Company))}
    matcher = Matcher(
        [Candidate(c.id, c.normalized_name, c.domain, c.country) for c in companies.values()],
        threshold=settings.fuzzy_threshold,
    )
    touched: set[int] = set()
    created: set[int] = set()

    for raw in pending:
        raw.processed_at = utcnow()
        try:
            record = clean(raw.source, raw.payload)
        except ValueError as exc:
            log.warning("skipping %s/%s: %s", raw.source, raw.external_id, exc)
            stats.records_failed += 1
            continue

        company_id = matcher.match(record)
        if company_id is None and raw.company_id and _is_only_record(session, raw):
            # The company changed its name or website; it is still the same company.
            company_id = raw.company_id
        if company_id is None:
            company = Company(
                name=record.name, normalized_name=record.normalized_name, domain=record.domain,
                country=record.country, sources=[], score=0, score_reasons=[],
            )
            session.add(company)
            session.flush()
            companies[company.id] = company
            company_id = company.id
            created.add(company_id)
            matcher.upsert(Candidate(company_id, record.normalized_name, record.domain, record.country))

        if raw.company_id and raw.company_id != company_id:
            touched.add(raw.company_id)  # the record moved; its old company must be rebuilt
        raw.company_id = company_id
        touched.add(company_id)

    session.flush()
    changed = set(created)
    for company_id in touched:
        company = companies[company_id]
        linked = session.scalars(select(RawRecord).where(RawRecord.company_id == company_id)).all()
        records: list[CleanCompany] = []
        for raw in linked:
            try:
                records.append(clean(raw.source, raw.payload))
            except ValueError:
                continue
        if not records:
            # Every record moved elsewhere, so this row no longer describes anything.
            if company.hubspot_id:
                log.warning("removing %s; HubSpot record %s is now stale", company.name, company.hubspot_id)
            session.delete(company)
            matcher.remove(company_id)
            changed.discard(company_id)
            continue
        values = merge(records, settings.source_priority)
        owner = matcher.domain_owner(values["domain"]) if values["domain"] else None
        if owner not in (None, company_id):
            log.warning("company %d keeps its domain: %s belongs to %d", company_id, values["domain"], owner)
            values["domain"], values["website"] = company.domain, company.website
        values["normalized_name"] = next(
            r.normalized_name for r in records if r.name == values["name"]
        )
        if _apply(company, values):
            changed.add(company_id)
        matcher.upsert(Candidate(company_id, company.normalized_name, company.domain, company.country))

    stats.records_out = len(changed)
    session.commit()


def score(session: Session, rules: dict, stats: StepStats) -> None:
    """records_out counts companies whose score changed."""
    for company in session.scalars(select(Company)):
        stats.records_in += 1
        points, reasons = score_company(
            rules, domain=company.domain, country=company.country,
            employee_count=company.employee_count, industry=company.industry,
            description=company.description,
        )
        if _apply(company, {"score": points, "score_reasons": reasons}):
            stats.records_out += 1
    session.commit()


def needs_sync():
    return select(Company).where(
        Company.domain.is_not(None),
        or_(Company.last_synced_at.is_(None), Company.updated_at > Company.last_synced_at),
    ).order_by(Company.score.desc(), Company.id)


def sync(session: Session, client: HubSpotClient | None, stats: StepStats) -> None:
    """Sends only companies that are new or changed since their last sync."""
    pending = session.scalars(needs_sync()).all()
    stats.records_in = len(pending)
    if client is None:
        log.info("no HUBSPOT_TOKEN set: %d companies would be synced, nothing sent", len(pending))
        return
    if not pending:
        return

    client.ensure_properties()
    for company in pending:
        try:
            company.hubspot_id = client.upsert(company)
        except ApiError as exc:
            if exc.status_code in (401, 403):
                raise  # wrong or under-scoped token: every other record would fail too
            log.warning("could not sync %s: %s", company.domain, exc)
            stats.records_failed += 1
            continue
        company.last_synced_at = utcnow()
        session.commit()  # per company, so a crash never loses a HubSpot id
        stats.records_out += 1


def run(
    session_factory: sessionmaker[Session],
    settings: Settings,
    sources: list[Source],
    hubspot: HubSpotClient | None,
    skip_sync: bool = False,
    reprocess_all: bool = False,
) -> dict[str, str]:
    """Runs every step and returns each step's status."""
    run_id = str(uuid.uuid4())
    results: dict[str, str] = {}
    log.info("run %s started", run_id)

    # One failing source must not stop the others, or the rest of the run.
    for source in sources:
        step = f"extract:{getattr(source, 'step_name', source.name)}"
        with run_step(session_factory, run_id, step, results) as stats:
            with session_factory() as session:
                extract(session, source, stats)

    with run_step(session_factory, run_id, "transform", results) as stats:
        with session_factory() as session:
            if reprocess_all:
                log.info("reprocessing all %d stored records", reprocess(session))
            transform(session, settings, stats)

    if results["transform"] != "failed":
        with run_step(session_factory, run_id, "score", results) as stats:
            with session_factory() as session:
                score(session, load_rules(settings.scoring_file), stats)

    # Never push to the CRM on top of a failed transform or score.
    if not skip_sync and results.get("score") == "ok" and results["transform"] != "failed":
        with run_step(session_factory, run_id, "sync", results) as stats:
            with session_factory() as session:
                sync(session, hubspot, stats)

    log.info("run %s finished: %s", run_id, results)
    return results
