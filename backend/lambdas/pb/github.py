"""Read-only access to PUBLIC GitHub repos.

Private repos are never accessed: the user describes the project in a prompt
instead, so no GitHub token is ever needed or stored.
Repo contents are untrusted data: size-capped, secret-scanned, and passed to
the model wrapped as data.
"""
import json
import re
import urllib.request
import urllib.error

from .redact import redact

REPO_RE = re.compile(r"^https://github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100})/?$")
MAX_FILE_BYTES = 20_000      # one repo file shown to the model
MAX_LISTING_BYTES = 3_000_000  # GitHub API JSON (repo info, recursive tree): paths only, never shown whole
MAX_FILES_LISTED = 300

# Files that reveal architecture without needing the whole codebase.
INTERESTING = re.compile(
    r"(^|/)(requirements[^/]*\.txt|pyproject\.toml|Pipfile|setup\.py|package\.json|go\.mod|Gemfile|pom\.xml|"
    r"build\.gradle|Cargo\.toml|composer\.json|Dockerfile|docker-compose[^/]*\.ya?ml|Procfile|serverless\.ya?ml|"
    r"template\.ya?ml|cdk\.json|[^/]+\.tf|\.env\.example|README(\.md)?|app\.py|main\.py|server\.js|index\.js|"
    r"settings\.py|config\.py|manage\.py|next\.config\.js|vite\.config\.[jt]s)$",
    re.IGNORECASE,
)


class RepoError(ValueError):
    pass


def parse_repo_url(url: str) -> tuple[str, str]:
    m = REPO_RE.match((url or "").strip())
    if not m:
        raise RepoError("Use a public repo link like https://github.com/owner/repo")
    owner, repo = m.group(1), m.group(2)
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not repo or set(repo) <= {"."}:
        raise RepoError("Use a public repo link like https://github.com/owner/repo")
    return owner, repo


def _get(url: str, timeout: int = 8) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "ProfessionalBeginner", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # nosec: fixed github hosts only
        # File contents are capped small; API listings (a tree is ~100 bytes per file) need more room to parse.
        return r.read((MAX_LISTING_BYTES if url.startswith("https://api.github.com/") else MAX_FILE_BYTES) + 1)


class Repo:
    def __init__(self, url: str, fetch=_get):
        self.owner, self.name = parse_repo_url(url)
        self._fetch = fetch
        self._branch = None
        self._paths = None

    def branch(self) -> str:
        if self._branch is None:
            try:
                meta = json.loads(self._fetch(f"https://api.github.com/repos/{self.owner}/{self.name}"))
            except urllib.error.HTTPError as e:
                raise RepoError("Repo not found or private. Describe the project in a prompt instead.") from e
            except (urllib.error.URLError, TimeoutError, ValueError) as e:
                raise RepoError("Couldn't reach GitHub just now. Try again, or describe the project instead.") from e
            if meta.get("private"):
                raise RepoError("This repo is private. Describe the project in a prompt instead.")
            self._branch = meta.get("default_branch", "main")
        return self._branch

    def list_files(self) -> list[str]:
        if self._paths is None:
            branch = self.branch()  # its own RepoErrors (private, not found) pass through unchanged
            try:
                tree = json.loads(self._fetch(
                    f"https://api.github.com/repos/{self.owner}/{self.name}/git/trees/{branch}?recursive=1"))
            except (urllib.error.URLError, TimeoutError, ValueError) as e:  # incl. a listing over the size cap
                raise RepoError("Couldn't list this repo's files (it may be very large). "
                                "Describe the project instead.") from e
            self._paths = [t["path"] for t in tree.get("tree", []) if t.get("type") == "blob"][:5000]
        interesting = [p for p in self._paths if INTERESTING.search(p) and "node_modules/" not in p]
        return interesting[:MAX_FILES_LISTED]

    def read_file(self, path: str) -> str:
        if path not in (self._paths or []):
            self.list_files()
        if path not in (self._paths or []):
            return "[file not in repo]"
        try:
            raw = self._fetch(f"https://raw.githubusercontent.com/{self.owner}/{self.name}/{self.branch()}/{path}")
        except (urllib.error.URLError, TimeoutError):
            return "[couldn't read this file]"
        text = raw[:MAX_FILE_BYTES].decode("utf-8", errors="replace")
        if len(raw) > MAX_FILE_BYTES:
            text += "\n[truncated]"
        text, _ = redact(text)
        return text
