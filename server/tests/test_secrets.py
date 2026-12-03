"""Tests for the detection of credentials."""

import pytest

from hippocampus_memory.rules.secrets import find_secrets, looks_like_credential

A_LONG_RANDOM_STRING = "a" * 36


@pytest.mark.parametrize(
    "text, pattern",
    [
        ("token: ghp_" + A_LONG_RANDOM_STRING, "github-token"),
        ("key: AKIAIOSFODNN7EXAMPLE", "aws-access-key"),
        ("Authorization: Bearer " + "x" * 24, "bearer-header"),
        ("-----BEGIN RSA PRIVATE KEY-----", "private-key"),
        ("jwt: eyJ" + "a" * 20 + "." + "b" * 20 + "." + "c" * 20, "jwt"),
        ("postgres://user:s3cr3tpw@db.example.com/app", "url-password"),
        ("value sk-" + "a" * 32, "api-key"),
        ("password: abc12345", "password-assignment"),
        ("passwd=abc12345", "passwd-assignment"),
        ("PWD: abc12345", "pwd-assignment"),
        ('API_KEY = "abcdefgh12345"', "api_key-assignment"),
        ("client-secret: ZZZZZZZZZZZZ9", "client-secret-assignment"),
    ],
)
def test_credentials_are_detected(text: str, pattern: str):
    findings = find_secrets(text)

    assert [finding.pattern for finding in findings] == [pattern]


@pytest.mark.parametrize(
    "text",
    [
        "The password is in the vault.",
        "token: stored in the vault",
        "password: <the vault entry>",
        "secret: ${VAULT_SECRET}",
        "api_key: REDACTED",
        "key: [[connected-accounts]]",
        "Contact: +55 11 99999-9999",
        "Commit 4361438cc5 was pushed to main",
        "The deploy token was rotated on Monday",
    ],
)
def test_prose_and_placeholders_are_not_flagged(text: str):
    assert find_secrets(text) == []


def test_a_finding_gives_the_pattern_and_the_line_but_never_the_text():
    text = "First line.\npassword: abc12345\nAnother line.\n"

    finding = find_secrets(text)[0]

    assert finding.line == 2
    assert finding.pattern == "password-assignment"
    assert "abc12345" not in repr(finding)


def test_a_value_must_have_the_makeup_of_a_credential():
    assert looks_like_credential("abc12345") is True
    assert looks_like_credential('"p@ssw0rd"') is True
    assert looks_like_credential("stored") is False
    assert looks_like_credential("<secret>") is False
    assert looks_like_credential("${VAR}") is False
    assert looks_like_credential("") is False
