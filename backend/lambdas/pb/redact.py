"""Secret scanning. The extension runs the same patterns before anything is
sent; this server-side copy is the second line of defence, applied to every
free-text field before it reaches the model, storage or logs."""
import re

PATTERNS = [
    ("AWS access key", re.compile(r"\b(AKIA|ASIA|AGPA|AIDA|AROA|ANPA)[A-Z0-9]{16}\b")),
    ("AWS secret key", re.compile(r"(?i)aws.{0,20}(secret|key).{0,5}[:=]\s*['\"]?[A-Za-z0-9/+=]{40}")),
    ("Private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|$)")),
    ("GitHub token", re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}\b")),
    ("API key", re.compile(r"\b(sk|rk|pk)-[A-Za-z0-9_\-]{20,}\b")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b")),
    ("Password", re.compile(r"(?i)\b(password|passwd|pwd)\s*[:=]\s*\S+")),
    ("Connection string", re.compile(r"(?i)\b[a-z]+://[^\s:/@]+:[^\s@]+@[^\s]+")),
]


def redact(text: str) -> tuple[str, list[str]]:
    """Returns (clean_text, kinds_found). Never returns the secret itself."""
    if not isinstance(text, str):
        return text, []
    found = []
    for kind, pat in PATTERNS:
        if pat.search(text):
            found.append(kind)
            text = pat.sub(f"[{kind.upper()} REMOVED]", text)
    return text, found
