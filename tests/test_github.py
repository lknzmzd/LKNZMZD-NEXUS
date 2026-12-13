import httpx
import pytest

from nexus.github import GitHubIntelligence, GitHubError

REPO = "lknzmzd/LKNZMZD-NEXUS"


def fake_api(request):
    path = request.url.path
    assert request.method == "GET"
    assert request.url.host == "api.github.com"
    if path == "/repos/" + REPO:
        return httpx.Response(200, json={"full_name": REPO, "private": False, "visibility": "public", "default_branch": "main"})
    if path.endswith("/commits"):
        return httpx.Response(200, json=[{"sha": "abc", "commit": {"message": "Test\nbody", "author": {"date": "2026-01-01"}}}])
    if path.endswith("/issues"):
        if request.url.params["page"] == "1":
            return httpx.Response(200, json=[{"number": n, "pull_request": {}} for n in range(30)])
        return httpx.Response(200, json=[{"number": 42, "title": "Issue"}])
    if path.endswith("/actions/runs"):
        assert request.url.params["branch"] == "main"
        return httpx.Response(200, json={"workflow_runs": [{"name": "CI", "conclusion": "success"}]})
    return httpx.Response(200, json=[])


def test_snapshot_and_cache():
    calls = []
    def handler(request):
        calls.append(request)
        return fake_api(request)
    service = GitHubIntelligence([REPO], transport=httpx.MockTransport(handler))
    first = service.snapshot(REPO)
    assert first["state"] == "fresh" and first["coverage"] == "complete"
    assert first["sections"]["issues"]["items"][0]["number"] == 42
    assert first["sections"]["commits"]["items"][0]["message"] == "Test"
    assert len(calls) == 7
    assert service.snapshot(REPO)["state"] == "cached"
    assert len(calls) == 7
    assert all("authorization" not in r.headers for r in calls)


def test_allowlist():
    service = GitHubIntelligence([REPO])
    with pytest.raises(GitHubError, match="not_allowlisted"):
        service.snapshot("other/repo")


def test_private_rejected_even_with_token():
    def handler(request):
        assert request.headers["authorization"] == "Bearer test-only"
        return httpx.Response(200, json={"full_name": REPO, "private": True, "visibility": "private"})
    service = GitHubIntelligence([REPO], "test-only", httpx.MockTransport(handler))
    result = service.snapshot(REPO)
    assert result["state"] == "unavailable"
    assert "metadata" not in result
    assert "test-only" not in str(result)


def test_stale_on_network_failure_and_purge_on_private():
    now = [0]
    mode = ["ok"]
    def handler(request):
        if mode[0] == "offline":
            raise httpx.ConnectError("offline", request=request)
        if mode[0] == "private":
            return httpx.Response(200, json={"private": True, "visibility": "private", "full_name": REPO})
        return fake_api(request)
    service = GitHubIntelligence([REPO], transport=httpx.MockTransport(handler), clock=lambda: now[0])
    service.snapshot(REPO)
    now[0] += 1801
    mode[0] = "offline"
    assert service.snapshot(REPO)["state"] == "stale"
    mode[0] = "private"
    assert service.snapshot(REPO)["state"] == "unavailable"
    assert REPO not in service.cache


def test_partial_and_rate_limit():
    calls = []
    def handler(request):
        calls.append(request)
        if request.url.path.endswith("/commits"):
            return httpx.Response(429, headers={"retry-after": "120"})
        return fake_api(request)
    service = GitHubIntelligence([REPO], transport=httpx.MockTransport(handler))
    result = service.snapshot(REPO)
    assert result["coverage"] == "partial"
    assert result["sections"]["issues"]["state"] == "unavailable"
    assert len(calls) == 2


def test_redirect_not_followed():
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(302, headers={"location": "https://example.com"})
    service = GitHubIntelligence([REPO], transport=httpx.MockTransport(handler))
    assert service.snapshot(REPO)["state"] == "unavailable"
    assert len(calls) == 1
