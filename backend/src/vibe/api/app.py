"""FastAPI app. Every route lives under ``/api`` so the Vite dev server can proxy it.

The OpenAPI spec is committed as ``openapi.json`` and the UI's types are generated from it:
after changing a route or a response model, run ``uv run python -m vibe.api`` (a test checks it).
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from pydantic import BaseModel

from vibe import config
from vibe.agent.llm import planner_from_env
from vibe.api import projects, settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # What the Settings page saved goes over the environment first (tests' storage override
    # included), so the check below is of the planner the app will really use.
    storage = app.dependency_overrides.get(projects.get_storage, projects.get_storage)()
    from_page = settings.apply_saved(storage)
    # A VIBE_PLANNER_LLM the app can't use (unknown, no SDK, no key) stops the server here,
    # instead of every chat request failing, or planning with templates only, unnoticed.
    try:
        planner_from_env()
    except Exception as e:
        if from_page:
            raise RuntimeError(
                f"{e} (from {storage.root / settings.SETTINGS_FILE}: fix it there or delete it)"
            ) from e
        raise
    yield


app = FastAPI(title="Vibe Editing Agent", lifespan=lifespan)
app.include_router(projects.router)
app.include_router(settings.router)


class Health(BaseModel):
    status: str
    backend: config.Backend


@app.get("/api/health")
def health() -> Health:
    return Health(status="ok", backend=config.model_backend())
