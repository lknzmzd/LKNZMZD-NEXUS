"""Loopback-only task preview API. No authenticated user identity yet."""
import os
import sqlite3
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from nexus.tasks import ROLES, TaskError, TaskStore
from nexus.runs import RunControl

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class TaskInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title
    description: Description = ""
    repository: Annotated[str, StringConstraints(max_length=150)]
    max_tokens: Annotated[int, Field(strict=True, ge=1, le=100000)] = 10000
    max_seconds: Annotated[int, Field(strict=True, ge=1, le=1800)] = 300
    max_cost_cents: Annotated[int, Field(strict=True, ge=0, le=500)] = 100


class TransitionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "cancel", "close"]
    note: Note


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal["plan_check"]
    note: Note


class RunAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "cancel", "start"]
    note: Note


def protect_write(request: Request):
    # Browsers cannot send this custom header cross-origin without a successful CORS preflight.
    # No CORS middleware is enabled. Reject foreign Origin and Fetch Metadata as well.
    if request.headers.get("x-nexus-local") != "1":
        raise HTTPException(403, "Local write header required")
    origin = request.headers.get("origin")
    if origin is not None and origin != "http://" + request.headers.get("host", ""):
        raise HTTPException(403, "Cross-origin write denied")
    if request.headers.get("sec-fetch-site") not in (None, "same-origin", "none"):
        raise HTTPException(403, "Cross-site write denied")
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "JSON required")


def default_store():
    return TaskStore(Path(os.getenv("NEXUS_DATA_DIR", str(Path(__file__).resolve().parent.parent / "data"))) / "tasks.sqlite3")


def run(operation):
    try:
        return operation()
    except TaskError as error:
        status = {"not_found": 404, "invalid_transition": 409, "capacity_reached": 409,
                  "unsupported_schema": 503, "active_run": 409, "run_exists": 409}.get(error.code, 400)
        raise HTTPException(status, error.code) from None
    except (sqlite3.Error, OSError):
        raise HTTPException(503, "Task storage unavailable") from None


def task_router(allowed, store):
    router = APIRouter(prefix="/api")
    controls = RunControl(store, allowed)

    @router.get("/agents")
    def agents():
        return {"execution": "disabled", "roles": ROLES, "local_runner": "deterministic_plan_check"}

    @router.get("/tasks")
    def tasks(limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0, le=500)):
        return run(lambda: store.list(limit, offset))

    @router.post("/tasks", status_code=201, dependencies=[Depends(protect_write)])
    def create(data: TaskInput):
        if data.repository not in allowed:
            raise HTTPException(400, "Repository is not allowlisted")
        return run(lambda: store.create(data.model_dump()))

    @router.get("/tasks/{task_id}")
    def detail(task_id: UUID):
        return run(lambda: store.get(str(task_id)))

    @router.post("/tasks/{task_id}/transition", dependencies=[Depends(protect_write)])
    def transition(task_id: UUID, data: TransitionInput):
        return run(lambda: store.transition(str(task_id), data.action, data.note))

    @router.get("/tasks/{task_id}/run")
    def run_detail(task_id: UUID):
        return run(lambda: controls.detail(str(task_id)))

    @router.post("/tasks/{task_id}/run", status_code=201, dependencies=[Depends(protect_write)])
    def request_run(task_id: UUID, data: RunRequest):
        return run(lambda: controls.request(str(task_id), data.operation, data.note))

    @router.post("/tasks/{task_id}/run/transition", dependencies=[Depends(protect_write)])
    def run_transition(task_id: UUID, data: RunAction):
        if data.action == "start":
            return run(lambda: controls.start(str(task_id), data.note))
        return run(lambda: controls.transition(str(task_id), data.action, data.note))

    return router
