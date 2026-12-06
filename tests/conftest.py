import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from lead_pipeline.config import Settings
from lead_pipeline.models import Base


@pytest.fixture
def session_factory():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)


@pytest.fixture
def settings():
    return Settings(_env_file=None, scoring_file="scoring.yml", slack_webhook_url=None)


@pytest.fixture(autouse=True)
def no_real_alerts(monkeypatch):
    sent = []
    monkeypatch.setattr("lead_pipeline.pipeline.notify", sent.append)
    return sent
