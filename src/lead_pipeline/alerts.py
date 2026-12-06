import logging

import httpx

from .config import get_settings

log = logging.getLogger(__name__)


def notify(message: str) -> None:
    """Failure alert: always logged, also posted to Slack when a webhook is configured."""
    log.error("ALERT: %s", message)
    url = get_settings().slack_webhook_url
    if not url:
        return
    try:
        httpx.post(url, json={"text": f":rotating_light: lead-pipeline: {message}"}, timeout=10)
    except httpx.HTTPError as exc:
        # An alert that cannot be delivered must not take the pipeline down with it.
        log.warning("could not deliver Slack alert: %s", exc)
