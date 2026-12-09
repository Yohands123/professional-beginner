import pytest

from pb.redact import PATTERNS, redact


EXAMPLES = {
    "AWS access key": "AK" + "IA" + "A" * 16,
    "AWS secret key": "aws_secret_key=" + "B" * 40,
    "Private key": "-----BEGIN " + "PRIVATE KEY-----\nplaceholder\n-----END " + "PRIVATE KEY-----",
    "GitHub token": "gh" + "p_" + "c" * 36,
    "API key": "s" + "k-" + "d" * 24,
    "Slack token": "xox" + "b-" + "1" * 15,
    "Google API key": "AI" + "za" + "e" * 35,
    "Password": "password" + "=" + "example-value",
    "Connection string": "postgres" + "://" + "example:" + "example@localhost/db",
}


def test_examples_cover_all_patterns():
    assert set(EXAMPLES) == {kind for kind, _ in PATTERNS}


@pytest.mark.parametrize(("kind", "sample"), EXAMPLES.items())
def test_secret_is_replaced(kind, sample):
    clean, found = redact(f"Before {sample} after")
    assert found == [kind]
    assert clean == f"Before [{kind.upper()} REMOVED] after"
    assert sample not in clean


def test_normal_text_is_unchanged():
    text = "I use Flask and PostgreSQL. See https://example.com/setup for the password policy."
    assert redact(text) == (text, [])
