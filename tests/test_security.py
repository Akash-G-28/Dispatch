from app.core.security import token_hash, token_matches


def test_token_hash_is_stable_and_hides_the_raw_token():
    digest = token_hash("token-value")
    assert digest == token_hash("token-value")
    assert digest != "token-value"
    assert len(digest) == 64


def test_token_matches_only_the_hashed_token():
    assert token_matches(token_hash("token-value"), "token-value")
    assert not token_matches(token_hash("token-value"), "other-value")


def test_token_matches_rejects_a_run_without_a_stored_hash():
    assert not token_matches(None, "token-value")
    assert not token_matches("", "token-value")
