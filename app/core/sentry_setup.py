import logging
from collections.abc import Iterator
from contextlib import contextmanager

import sentry_sdk

logger = logging.getLogger(__name__)


def configure_sentry(dsn: str, environment: str) -> None:
    """Initialize error reporting. A misconfigured DSN is logged rather than
    preventing the service from starting, since tracing is not required to serve requests."""
    if not dsn:
        logger.info("SENTRY_DSN is not set; error reporting is disabled")
        return
    try:
        sentry_sdk.init(dsn=dsn, environment=environment, traces_sample_rate=1.0)
    except Exception:
        logger.exception("Sentry initialization failed; continuing without error reporting")


@contextmanager
def traced(operation: str, description: str) -> Iterator[None]:
    with sentry_sdk.start_span(op=operation, name=description):
        yield
