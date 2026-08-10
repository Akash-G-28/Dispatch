import hashlib
import secrets


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def token_matches(expected_hash: str | None, token: str) -> bool:
    if not expected_hash:
        return False
    return secrets.compare_digest(expected_hash, token_hash(token))
