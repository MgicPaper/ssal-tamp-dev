import hashlib
import re

from ssal_tamp.core.security import (
    constant_time_equals,
    generate_token,
    hash_token,
    verify_token,
)


def test_generate_token_shape_and_uniqueness() -> None:
    tokens = {generate_token() for _ in range(1000)}
    assert len(tokens) == 1000
    for t in tokens:
        assert re.fullmatch(r"[A-Za-z0-9_-]{43}", t)


def test_hash_token_is_sha256_hex() -> None:
    assert hash_token("abc") == hashlib.sha256(b"abc").hexdigest()
    h = hash_token(generate_token())
    assert re.fullmatch(r"[0-9a-f]{64}", h)


def test_hash_token_deterministic_and_distinct() -> None:
    assert hash_token("x") == hash_token("x")
    assert hash_token("x") != hash_token("y")


def test_constant_time_equals() -> None:
    assert constant_time_equals("abc", "abc")
    assert not constant_time_equals("abc", "abd")
    assert not constant_time_equals("abc", "abcd")
    assert constant_time_equals("한글", "한글")


def test_verify_token() -> None:
    t = generate_token()
    assert verify_token(t, hash_token(t))
    assert not verify_token(t + "x", hash_token(t))
