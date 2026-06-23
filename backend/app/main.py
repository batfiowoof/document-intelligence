from __future__ import annotations

from contextlib import asynccontextmanager

from arq import create_pool
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import collections, conversations, documents, invites, members, orgs, query
from app.db.database import close_pool, get_pool
from app.worker import redis_settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    await get_pool()
    # ARQ pool for enqueuing ingestion jobs onto the worker.
    app.state.arq = await create_pool(redis_settings())
    yield
    await app.state.arq.close()
    await close_pool()


app = FastAPI(title="Document Intelligence API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(documents.router)
app.include_router(collections.router)
app.include_router(conversations.router)
app.include_router(query.router)
app.include_router(members.router)
app.include_router(invites.router)
app.include_router(orgs.router)


@app.get("/health")
async def health():
    return {"status": "ok"}
