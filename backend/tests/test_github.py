from urllib.error import HTTPError

import pytest

from pb.github import Repo, RepoError, parse_repo_url


@pytest.mark.parametrize("url", [
    "https://github.com/example/web-app",
    "https://github.com/example/web-app/",
    " https://github.com/example/web-app.git ",
])
def test_parse_public_repo_url(url):
    assert parse_repo_url(url) == ("example", "web-app")


@pytest.mark.parametrize("url", [
    "", "http://github.com/example/web-app", "https://example.com/example/web-app",
    "https://github.com/example/web-app/tree/main", "https://github.com/example/web-app?tab=readme",
    "https://github.com/example/.git",
])
def test_reject_invalid_repo_urls(url):
    with pytest.raises(RepoError, match="Use a public repo link"):
        parse_repo_url(url)


def test_private_repo_is_rejected_without_reading_files():
    def fetch(url):
        assert url == "https://api.github.com/repos/example/web-app"
        return b'{"private": true, "default_branch": "main"}'

    repo = Repo("https://github.com/example/web-app", fetch=fetch)
    with pytest.raises(RepoError, match="private"):
        repo.list_files()


def test_inaccessible_repo_is_reported_as_not_found_or_private():
    def fetch(url):
        assert url == "https://api.github.com/repos/example/web-app"
        raise HTTPError(url, 404, "Not Found", {}, None)

    repo = Repo("https://github.com/example/web-app", fetch=fetch)
    with pytest.raises(RepoError, match="not found or private"):
        repo.branch()
