"""Bounded read-only GitHub REST integration for public allowlisted repositories."""
from datetime import datetime, timezone
from threading import Lock
from time import monotonic, time
import re

import httpx

REPO_PATTERN = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", re.ASCII)


class GitHubError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def select(item, keys):
    if not isinstance(item, dict):
        raise GitHubError("invalid_response")
    return {key: item.get(key) for key in keys}


class GitHubIntelligence:
    def __init__(self, repositories, token="", transport=None, clock=monotonic):
        self.allowed = frozenset(repositories)
        if any(not REPO_PATTERN.fullmatch(r) for r in self.allowed):
            raise ValueError("Invalid repository allowlist")
        self.token = token.strip()
        self.transport = transport
        self.clock = clock
        self.ttl = 300 if self.token else 1800
        self.cache = {}
        self.locks = {r: Lock() for r in self.allowed}
        self.rate_lock = Lock()
        self.blocked_until = 0

    def request(self, client, repo, suffix="", params=None):
        with self.rate_lock:
            if self.clock() < self.blocked_until:
                raise GitHubError("rate_limited")
        try:
            response = client.get("/repos/" + repo + suffix, params=params)
        except httpx.RequestError:
            raise GitHubError("network_error") from None
        if response.status_code in (403, 429):
            # Also respect secondary rate limits without a remaining header.
            try:
                delay = int(response.headers.get("retry-after", "60"))
                if response.headers.get("x-ratelimit-remaining") == "0":
                    delay = max(delay, int(response.headers.get("x-ratelimit-reset", "0")) - int(time()))
            except ValueError:
                delay = 60
            with self.rate_lock:
                self.blocked_until = max(self.blocked_until, self.clock() + max(60, min(delay, 3600)))
            raise GitHubError("rate_limited_or_forbidden")
        if response.status_code == 404:
            raise GitHubError("not_found")
        if response.status_code != 200:
            raise GitHubError("upstream_error")
        try:
            return response.json()
        except ValueError:
            raise GitHubError("invalid_response") from None

    def snapshot(self, repo):
        if repo not in self.allowed:
            raise GitHubError("not_allowlisted")
        with self.locks[repo]:
            old = self.cache.get(repo)
            if old and self.clock() - old[0] < self.ttl:
                return {**old[1], "state": "cached"}
            headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                       "User-Agent": "LKNZMZD-NEXUS"}
            if self.token:
                headers["Authorization"] = "Bearer " + self.token
            with httpx.Client(base_url="https://api.github.com", headers=headers, timeout=4.0,
                              follow_redirects=False, trust_env=False, transport=self.transport) as client:
                try:
                    meta = self.request(client, repo)
                    if (not isinstance(meta, dict) or meta.get("private") is not False
                            or meta.get("visibility") != "public"
                            or str(meta.get("full_name", "")).lower() != repo.lower()):
                        raise GitHubError("not_public_or_mismatch")
                except GitHubError as error:
                    if error.code in ("not_found", "not_public_or_mismatch"):
                        self.cache.pop(repo, None)
                    elif old and self.clock() - old[0] <= 86400:
                        return {**old[1], "state": "stale", "error": error.code}
                    return {"repository": repo, "state": "unavailable", "error": error.code}
                sections = {}

                def section(name, loader):
                    try:
                        sections[name] = {"state": "available", "items": loader()}
                    except GitHubError as error:
                        sections[name] = {"state": "unavailable", "error": error.code, "items": []}

                def rows(suffix, keys, params=None, nested=None):
                    data = self.request(client, repo, suffix, params or {"per_page": 5})
                    if nested:
                        data = data.get(nested) if isinstance(data, dict) else None
                    if not isinstance(data, list):
                        raise GitHubError("invalid_response")
                    return [select(item, keys) for item in data[:5]]

                def commits():
                    data = self.request(client, repo, "/commits", {"per_page": 5})
                    if not isinstance(data, list):
                        raise GitHubError("invalid_response")
                    result = []
                    for item in data[:5]:
                        if not isinstance(item, dict):
                            raise GitHubError("invalid_response")
                        commit = item.get("commit")
                        if not isinstance(commit, dict):
                            raise GitHubError("invalid_response")
                        author = commit.get("author") or {}
                        result.append({"sha": item.get("sha"), "message": str(commit.get("message", "")).split("\n")[0][:200],
                                       "date": author.get("date") if isinstance(author, dict) else None})
                    return result

                def issues():
                    # GitHub's issues endpoint also contains pull requests. Scan at most two pages.
                    result = []
                    for page in (1, 2):
                        data = self.request(client, repo, "/issues", {"state": "open", "per_page": 30, "page": page})
                        if not isinstance(data, list) or any(not isinstance(i, dict) for i in data):
                            raise GitHubError("invalid_response")
                        result.extend(select(i, ("number", "title", "updated_at")) for i in data if "pull_request" not in i)
                        if len(result) >= 5 or len(data) < 30:
                            break
                    return result[:5]

                section("commits", commits)
                section("issues", issues)
                section("pull_requests", lambda: rows("/pulls", ("number", "title", "updated_at"), {"state": "open", "per_page": 5}))
                section("workflows", lambda: rows("/actions/runs", ("name", "status", "conclusion", "updated_at", "head_sha"), {"per_page": 5, "branch": meta.get("default_branch") or "main"}, "workflow_runs"))
                section("releases", lambda: rows("/releases", ("tag_name", "name", "published_at", "prerelease"), {"per_page": 5}))
                result = {"repository": repo, "state": "fresh",
                          "coverage": "partial" if any(s["state"] != "available" for s in sections.values()) else "complete",
                          "fetched_at": datetime.now(timezone.utc).isoformat(),
                          "metadata": select(meta, ("description", "default_branch", "language", "pushed_at", "archived")),
                          "sections": sections}
                self.cache[repo] = (self.clock(), result)
                return result
