"""FastAPI app. Every route lives under ``/api`` so the Vite dev server can proxy it.

The OpenAPI spec is committed as ``openapi.json`` and the UI's types are generated from it:
after changing a route or a response model, run ``uv run python -m vibe.api`` (a test checks it).
"""

from fastapi import FastAPI
from pydantic import BaseModel

from vibe import config
from vibe.api import projects, settings, targets

app = FastAPI(title="Vibe Editing Agent")
app.include_router(projects.router)
app.include_router(targets.router)
app.include_router(settings.router)
app.include_router(settings.project_router)


class Health(BaseModel):
    status: str
    backend: config.Backend


@app.get("/api/health")
def health() -> Health:
    return Health(status="ok", backend=config.model_backend())
