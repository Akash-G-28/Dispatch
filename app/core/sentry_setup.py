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
        def before_send(event, hint):
            request = event.get("request")
            if request:
                request.pop("data", None)
                request.pop("cookies", None)
            return event

        sentry_sdk.init(
            dsn=dsn,
            environment=environment,
            traces_sample_rate=1.0,
            send_default_pii=False,
            include_local_variables=False,
            before_send=before_send,
        )
    except Exception:
        logger.exception("Sentry initialization failed; continuing without error reporting")


@contextmanager
def traced(operation: str, description: str) -> Iterator[None]:
    with sentry_sdk.start_span(op=operation, name=description):
        yield
