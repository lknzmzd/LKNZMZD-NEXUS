from pathlib import Path
import json
import os

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from nexus import __version__
from nexus.github import GitHubIntelligence
from nexus.monitor import LocalMonitor
from nexus.task_api import default_store, task_router
from nexus.auth import default_auth, auth_router
from nexus.dispatch import Dispatch
from nexus.dispatch_api import dispatch_router
from nexus.planning import Planning
from nexus.planning_api import planning_router
from nexus.independent_review import Reviews
from nexus.independent_review_api import review_router
from nexus.critique import Critiques
from nexus.critique_api import router_for
from nexus.project_memory import Memory
from nexus.memory_api import router_for as memory_router

ROOT = Path(__file__).resolve().parent
PROJECTS = json.loads((ROOT / "projects.json").read_text(encoding="utf-8"))
github = GitHubIntelligence([p["repository"] for p in PROJECTS], os.getenv("NEXUS_GITHUB_TOKEN", ""))

monitor = LocalMonitor()

app = FastAPI(title="LKNZMZD NEXUS", version=__version__)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
auth = default_auth()
app.include_router(auth_router(auth))
store = default_store()
app.include_router(task_router(github.allowed, store, auth.require))
app.include_router(dispatch_router(Dispatch.from_env(store, github.allowed), auth.require))
reviews = Reviews(store.path.parent / 'reviews.sqlite3', github.allowed)
planning = Planning.from_env(store.path.parent / 'planning.sqlite3', PROJECTS)
app.include_router(planning_router(planning, auth.require, reviews))
app.include_router(router_for(Critiques(reviews, planning.provider if os.getenv('NEXUS_AI_CRITIQUE')=='1' else None),auth.require))
app.include_router(review_router(reviews, auth.require))
app.include_router(memory_router(Memory(reviews), auth.require))


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"
    return response

app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "nexus", "version": __version__}


@app.get("/api/projects", dependencies=[Depends(auth.require)])
def projects():
    return {"source": "static_registry", "projects": PROJECTS}


@app.get("/api/github/{owner}/{repository}", dependencies=[Depends(auth.require)])
def github_project(owner: str, repository: str):
    repo = owner + "/" + repository
    if repo not in github.allowed:
        raise HTTPException(status_code=404, detail="Repository is not allowlisted")
    return github.snapshot(repo)


@app.get("/api/server/metrics", dependencies=[Depends(auth.require)])
def server_metrics():
    return monitor.snapshot()
