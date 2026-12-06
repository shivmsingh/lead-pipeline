import argparse
import logging
import sys

from sqlalchemy import func, select

from . import pipeline
from .config import get_settings
from .db import make_session_factory
from .hubspot import HubSpotClient
from .models import Company, RawRecord, RunLog
from .sources.base import Source
from .sources.github_lookup import GitHubLookupSource
from .sources.github_orgs import GitHubOrgsSource
from .sources.yc import YCSource


def build_sources(names: list[str], session_factory) -> list[Source]:
    settings = get_settings()
    available = {
        "github_lookup": lambda: GitHubLookupSource(
            session_factory, max_lookups=settings.github_max_lookups, token=settings.github_token
        ),
        "yc": lambda: YCSource(region=settings.yc_region),
        "github": lambda: GitHubOrgsSource(
            locations=[s.strip() for s in settings.github_locations.split(",") if s.strip()],
            max_orgs=settings.github_max_orgs,
            token=settings.github_token,
        ),
    }
    unknown = [n for n in names if n not in available]
    if unknown:
        sys.exit(f"unknown source(s): {', '.join(unknown)}. Available: {', '.join(available)}")
    return [available[n]() for n in names]


def cmd_run(args: argparse.Namespace) -> int:
    settings = get_settings()
    hubspot = HubSpotClient(settings.hubspot_token) if settings.hubspot_token else None
    session_factory = make_session_factory()
    results = pipeline.run(
        session_factory,
        settings,
        build_sources([s for s in args.sources.split(",") if s], session_factory),
        hubspot,
        skip_sync=args.skip_sync,
        reprocess_all=args.reprocess,
    )
    return 1 if "failed" in results.values() else 0


def cmd_stats(args: argparse.Namespace) -> int:
    with make_session_factory()() as session:
        raw = session.execute(
            select(RawRecord.source, func.count()).group_by(RawRecord.source)
        ).all()
        total = session.scalar(select(func.count()).select_from(Company))
        multi = sum(1 for c in session.scalars(select(Company)) if len(c.sources or []) > 1)
        waiting = len(session.scalars(pipeline.needs_sync()).all())
        top = session.scalars(select(Company).order_by(Company.score.desc()).limit(args.top)).all()
        last = session.scalars(select(RunLog).order_by(RunLog.id.desc()).limit(6)).all()

    print("Raw records:", ", ".join(f"{s}={n}" for s, n in raw) or "none")
    print(f"Companies: {total} ({multi} merged from more than one source)")
    print(f"Waiting to sync: {waiting}")
    print(f"\nTop {args.top} leads:")
    for c in top:
        print(f"  {c.score:>3}  {c.name[:30]:<30} {c.domain or '-':<28} {'; '.join(c.score_reasons)}")
    print("\nLatest steps:")
    for r in reversed(last):
        print(f"  {r.started_at:%Y-%m-%d %H:%M} {r.step:<16} {r.status:<8} "
              f"in={r.records_in} out={r.records_out} failed={r.records_failed}")
    return 0


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    parser = argparse.ArgumentParser(prog="lead-pipeline")
    commands = parser.add_subparsers(required=True)

    run = commands.add_parser("run", help="run the whole pipeline once")
    run.add_argument("--sources", default="yc,github_lookup,github",
                     help="comma-separated, default: yc,github_lookup,github; pass '' to fetch nothing")
    run.add_argument("--reprocess", action="store_true",
                     help="re-clean every stored record, after changing cleaning or matching rules")
    run.add_argument("--skip-sync", action="store_true", help="stop before the HubSpot step")
    run.set_defaults(func=cmd_run)

    stats = commands.add_parser("stats", help="show what is in the database")
    stats.add_argument("--top", type=int, default=10)
    stats.set_defaults(func=cmd_stats)

    args = parser.parse_args()
    sys.exit(args.func(args))
