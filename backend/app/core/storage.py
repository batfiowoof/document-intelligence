"""Object storage for uploaded documents (Phase 2, step 3).

Two interchangeable backends, selected by ``settings.storage_backend``:

- ``local``    — files on disk under ``settings.storage_dir`` (Phase 1 behaviour;
  keeps the plain-pgvector docker-compose path working without Supabase).
- ``supabase`` — Supabase Storage, reached over its REST API with ``httpx``
  (matching the "httpx for external calls" convention — no supabase-py dep). The
  API and worker no longer need a shared disk volume: the worker downloads the
  bytes back from Storage instead of reading the same path off disk.

The rest of the pipeline is unchanged: ``storage_path`` is an opaque key persisted
on ``documents.storage_path`` at upload time and handed to the worker via the ARQ
job; the worker passes it back to ``download``.
"""
from __future__ import annotations

import os
from abc import ABC, abstractmethod

import httpx

from app.core.config import settings


class Storage(ABC):
    @abstractmethod
    async def upload(self, path: str, data: bytes, content_type: str) -> None: ...

    @abstractmethod
    async def download(self, path: str) -> bytes: ...

    @abstractmethod
    async def delete(self, path: str) -> None: ...


class LocalStorage(Storage):
    """On-disk storage rooted at ``settings.storage_dir``.

    ``path`` is a relative key (e.g. ``"<org_id>/<uuid>_<name>"``); it is joined
    under the storage dir and parent directories are created on write.
    """

    def __init__(self, root: str) -> None:
        self._root = root

    def _abs(self, path: str) -> str:
        return os.path.join(self._root, path)

    async def upload(self, path: str, data: bytes, content_type: str) -> None:
        abs_path = self._abs(path)
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        with open(abs_path, "wb") as f:
            f.write(data)

    async def download(self, path: str) -> bytes:
        with open(self._abs(path), "rb") as f:
            return f.read()

    async def delete(self, path: str) -> None:
        # Best-effort: a missing file is fine (e.g. the upload never landed).
        try:
            os.remove(self._abs(path))
        except FileNotFoundError:
            pass


class SupabaseStorage(Storage):
    """Supabase Storage over the object REST API.

    Auth uses the service-role key, which bypasses Storage RLS — acceptable here
    because tenant isolation is enforced by the org-prefixed object key and the
    ``documents`` table RLS, not by Storage policies in this phase. The bucket
    (``settings.storage_bucket``, default ``documents``) is created by
    ``supabase/config.toml``'s ``[storage.buckets.documents]`` declaration.
    """

    def __init__(self, base_url: str, service_role_key: str, bucket: str) -> None:
        self._object_url = f"{base_url.rstrip('/')}/storage/v1/object"
        self._headers = {
            "Authorization": f"Bearer {service_role_key}",
            "apikey": service_role_key,
        }
        self._bucket = bucket

    def _url(self, path: str) -> str:
        return f"{self._object_url}/{self._bucket}/{path}"

    async def upload(self, path: str, data: bytes, content_type: str) -> None:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                self._url(path),
                content=data,
                headers={
                    **self._headers,
                    "Content-Type": content_type or "application/octet-stream",
                    # Idempotent re-upload (e.g. a retried ingestion) overwrites
                    # rather than 409-ing on the existing key.
                    "x-upsert": "true",
                },
            )
            resp.raise_for_status()

    async def download(self, path: str) -> bytes:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.get(self._url(path), headers=self._headers)
            resp.raise_for_status()
            return resp.content

    async def delete(self, path: str) -> None:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.delete(self._url(path), headers=self._headers)
            # Best-effort: tolerate an already-missing object (404).
            if resp.status_code != 404:
                resp.raise_for_status()


def _build_storage() -> Storage:
    if settings.storage_backend == "supabase":
        return SupabaseStorage(
            base_url=settings.supabase_url,
            service_role_key=settings.supabase_service_role_key,
            bucket=settings.storage_bucket,
        )
    return LocalStorage(settings.storage_dir)


# Module-level singleton mirroring `app.core.ollama.ollama` — imported by the
# upload endpoint and the worker.
storage: Storage = _build_storage()
