from collections.abc import Iterator
from contextlib import contextmanager

import sentry_sdk


def configure_sentry(dsn: str, environment: str) -> None:
    if dsn:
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
            include_local_variables=False,
            before_send=before_send,
        )


@contextmanager
def traced(operation: str, description: str) -> Iterator[None]:
    with sentry_sdk.start_span(op=operation, name=description):
        yield
