from pathlib import Path
import json
import os

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from nexus import __version__
from nexus.github import GitHubIntelligence
from nexus.monitor import LocalMonitor
from nexus.task_api import default_store, task_router

ROOT = Path(__file__).resolve().parent
PROJECTS = json.loads((ROOT / "projects.json").read_text(encoding="utf-8"))
github = GitHubIntelligence([p["repository"] for p in PROJECTS], os.getenv("NEXUS_GITHUB_TOKEN", ""))

monitor = LocalMonitor()

app = FastAPI(title="LKNZMZD NEXUS", version=__version__)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
app.include_router(task_router(github.allowed, default_store()))
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "nexus", "version": __version__}


@app.get("/api/projects")
def projects():
    return {"source": "static_registry", "projects": PROJECTS}


@app.get("/api/github/{owner}/{repository}")
def github_project(owner: str, repository: str):
    repo = owner + "/" + repository
    if repo not in github.allowed:
        raise HTTPException(status_code=404, detail="Repository is not allowlisted")
    return github.snapshot(repo)


@app.get("/api/server/metrics")
def server_metrics():
    return monitor.snapshot()
