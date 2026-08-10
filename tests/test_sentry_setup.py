import sentry_sdk

from app.core.sentry_setup import configure_sentry, traced


def test_configure_sentry_is_skipped_without_a_dsn(monkeypatch):
    calls = []
    monkeypatch.setattr(sentry_sdk, "init", lambda **kwargs: calls.append(kwargs))
    configure_sentry("", "local")
    assert calls == []


def test_configure_sentry_initializes_with_dsn(monkeypatch):
    calls = []
    monkeypatch.setattr(sentry_sdk, "init", lambda **kwargs: calls.append(kwargs))
    configure_sentry("https://key@example.invalid/1", "staging")
    assert calls == [
        {
            "dsn": "https://key@example.invalid/1",
            "environment": "staging",
            "traces_sample_rate": 1.0,
        }
    ]


def test_traced_opens_a_named_span(monkeypatch):
    spans = []

    class FakeSpan:
        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

    monkeypatch.setattr(
        sentry_sdk, "start_span", lambda **kwargs: spans.append(kwargs) or FakeSpan()
    )
    with traced("connector.github", "Create starter repository"):
        pass
    assert spans == [{"op": "connector.github", "name": "Create starter repository"}]


def test_sentry_initialization_failure_does_not_break_startup(monkeypatch, caplog):
    def broken_init(**_kwargs):
        raise ValueError("bad dsn")

    monkeypatch.setattr(sentry_sdk, "init", broken_init)
    configure_sentry("not-a-dsn", "local")
    assert "Sentry initialization failed" in caplog.text
