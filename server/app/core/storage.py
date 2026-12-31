from __future__ import annotations

import abc
import hashlib
import io
import os
from pathlib import Path
from typing import BinaryIO

from app.core.config import Settings, get_settings


class StorageBackend(abc.ABC):
    """Abstract storage interface allowing local filesystem or self-hosted MinIO."""

    @abc.abstractmethod
    def save_bytes(self, storage_key: str, data: bytes, content_type: str = "application/octet-stream") -> int:
        raise NotImplementedError

    @abc.abstractmethod
    def read_bytes(self, storage_key: str) -> bytes:
        raise NotImplementedError

    @abc.abstractmethod
    def exists(self, storage_key: str) -> bool:
        raise NotImplementedError

    @abc.abstractmethod
    def delete(self, storage_key: str) -> bool:
        raise NotImplementedError

    @abc.abstractmethod
    def resolve_local_path(self, storage_key: str) -> Path | None:
        """Return a local filesystem Path if directly accessible (used by Docling/PDF viewer)."""
        raise NotImplementedError


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_storage_key(workspace_id: str, document_id: str, version: int, safe_ext: str) -> str:
    ext = safe_ext.lower()
    if ext and not ext.startswith("."):
        ext = f".{ext}"
    return f"{workspace_id}/{document_id}/v{version}/original{ext}"


class LocalFilesystemStorage(StorageBackend):
    def __init__(self, root_dir: str | Path) -> None:
        self.root = Path(root_dir).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _safe_path(self, storage_key: str) -> Path:
        if not storage_key or os.path.isabs(storage_key):
            raise ValueError(f"Invalid storage key: {storage_key!r}")
        normalized = storage_key.replace("\\", "/").lstrip("/")
        candidate = (self.root / normalized).resolve()
        try:
            candidate.relative_to(self.root)
        except ValueError as exc:
            raise ValueError(f"Path traversal blocked for storage key: {storage_key!r}") from exc
        return candidate

    def save_bytes(self, storage_key: str, data: bytes, content_type: str = "application/octet-stream") -> int:
        target = self._safe_path(storage_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.with_suffix(target.suffix + ".tmp")
        tmp_path.write_bytes(data)
        tmp_path.replace(target)
        return len(data)

    def save_stream(self, storage_key: str, stream: BinaryIO) -> tuple[int, str]:
        target = self._safe_path(storage_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.with_suffix(target.suffix + ".tmp")
        hasher = hashlib.sha256()
        total = 0
        with tmp_path.open("wb") as out:
            while chunk := stream.read(1024 * 1024):
                out.write(chunk)
                hasher.update(chunk)
                total += len(chunk)
        tmp_path.replace(target)
        return total, hasher.hexdigest()

    def read_bytes(self, storage_key: str) -> bytes:
        target = self._safe_path(storage_key)
        return target.read_bytes()

    def exists(self, storage_key: str) -> bool:
        return self._safe_path(storage_key).is_file()

    def delete(self, storage_key: str) -> bool:
        target = self._safe_path(storage_key)
        if not target.is_file():
            return False
        target.unlink()
        # Clean up empty parent version/document folders safely inside root
        parent = target.parent
        while parent != self.root:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
        return True

    def resolve_local_path(self, storage_key: str) -> Path | None:
        return self._safe_path(storage_key)


class MinIOStorage(StorageBackend):
    """Optional self-hosted MinIO backend (when STORAGE_BACKEND=minio)."""

    def __init__(self, settings: Settings) -> None:
        from minio import Minio

        self.bucket = settings.minio_bucket
        self.client = Minio(
            settings.minio_endpoint,
            access_key=settings.minio_access_key,
            secret_key=settings.minio_secret_key,
            secure=settings.minio_secure,
        )
        if not self.client.bucket_exists(self.bucket):
            self.client.make_bucket(self.bucket)

    def save_bytes(self, storage_key: str, data: bytes, content_type: str = "application/octet-stream") -> int:
        stream = io.BytesIO(data)
        self.client.put_object(self.bucket, storage_key, stream, length=len(data), content_type=content_type)
        return len(data)

    def read_bytes(self, storage_key: str) -> bytes:
        resp = self.client.get_object(self.bucket, storage_key)
        try:
            return resp.read()
        finally:
            resp.close()
            resp.release_conn()

    def exists(self, storage_key: str) -> bool:
        try:
            self.client.stat_object(self.bucket, storage_key)
            return True
        except Exception:
            return False

    def delete(self, storage_key: str) -> bool:
        if not self.exists(storage_key):
            return False
        self.client.remove_object(self.bucket, storage_key)
        return True

    def resolve_local_path(self, storage_key: str) -> Path | None:
        return None


def get_storage_backend(settings: Settings | None = None) -> StorageBackend:
    cfg = settings or get_settings()
    if cfg.storage_backend.lower() == "minio":
        return MinIOStorage(cfg)
    return LocalFilesystemStorage(cfg.documents_dir)
