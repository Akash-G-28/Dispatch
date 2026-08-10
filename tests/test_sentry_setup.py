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
    assert calls[0]["dsn"] == "https://key@example.invalid/1"
    assert calls[0]["environment"] == "staging"
    assert calls[0]["traces_sample_rate"] == 1.0
    assert calls[0]["send_default_pii"] is False
    assert calls[0]["include_local_variables"] is False
    assert callable(calls[0]["before_send"])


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
