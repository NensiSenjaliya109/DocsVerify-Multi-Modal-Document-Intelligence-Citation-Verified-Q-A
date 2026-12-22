"""Safe file storage layer supporting local disk and Supabase Storage.

Set STORAGE_BACKEND=local (default) or STORAGE_BACKEND=supabase in .env.
When using Supabase Storage, objects are mirrored into a local cache folder on
demand so PyMuPDF and pdfplumber can open PDFs via standard filesystem paths.
"""

import hashlib
import mimetypes
import re
import uuid
from pathlib import Path
from typing import Tuple

import httpx
from fastapi import HTTPException, UploadFile, status

from app.config import get_settings


SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def sanitize_filename(filename: str) -> str:
    base = Path(filename or "document.pdf").name
    cleaned = SAFE_FILENAME_RE.sub("_", base).strip("._")
    if not cleaned:
        cleaned = f"document_{uuid.uuid4().hex[:8]}.pdf"
    if not cleaned.lower().endswith(".pdf"):
        cleaned += ".pdf"
    return cleaned[:180]


def validate_pdf_header(content: bytes) -> bool:
    return content[:5] == b"%PDF-"


def compute_sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


class LocalFileStorage:
    def __init__(self, base_dir: Path | None = None):
        settings = get_settings()
        self.base_dir = (base_dir or settings.storage_path).resolve()
        self.uploads_dir = (self.base_dir / "uploads").resolve()
        self.figures_dir = (self.base_dir / "figures").resolve()
        self.pages_dir = (self.base_dir / "pages").resolve()
        for d in (self.uploads_dir, self.figures_dir, self.pages_dir):
            d.mkdir(parents=True, exist_ok=True)

    def _ensure_within(self, target: Path, parent: Path) -> Path:
        resolved = target.resolve()
        if parent not in resolved.parents and resolved != parent:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid storage path detected.",
            )
        return resolved

    async def save_upload(self, upload_file: UploadFile) -> Tuple[str, str, str, int]:
        """Validate and save uploaded PDF. Returns (safe_name, relative_path, sha256, size_bytes)."""
        settings = get_settings()
        raw_name = upload_file.filename or "document.pdf"
        ext = Path(raw_name).suffix.lower()
        if ext not in settings.allowed_extensions_list:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported file type '{ext}'. Allowed: {settings.allowed_extensions_list}",
            )

        # Stream upload in 1 MB chunks to avoid loading huge PDFs into memory at once
        hasher = hashlib.sha256()
        size = 0
        chunk_size = 1024 * 1024
        temp_name = f".tmp_{uuid.uuid4().hex}.pdf"
        temp_dest = self._ensure_within(self.uploads_dir / temp_name, self.uploads_dir)
        header = b""
        try:
            with temp_dest.open("wb") as out_f:
                while True:
                    chunk = await upload_file.read(chunk_size)
                    if not chunk:
                        break
                    if not header:
                        header = chunk[:8]
                    size += len(chunk)
                    if size > settings.max_upload_bytes:
                        raise HTTPException(
                            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            detail=f"File exceeds maximum allowed size of {settings.max_upload_size_mb} MB.",
                        )
                    hasher.update(chunk)
                    out_f.write(chunk)

            if size == 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Uploaded file is empty.",
                )
            if not validate_pdf_header(header):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid PDF file: missing %PDF- header signature.",
                )

            sha256 = hasher.hexdigest()
            safe_name = sanitize_filename(raw_name)
            stored_name = f"{sha256[:16]}_{safe_name}"
            dest = self._ensure_within(self.uploads_dir / stored_name, self.uploads_dir)
            if dest.exists():
                temp_dest.unlink(missing_ok=True)
            else:
                temp_dest.replace(dest)
        except Exception:
            if temp_dest.exists():
                temp_dest.unlink(missing_ok=True)
            raise

        rel_path = f"uploads/{stored_name}"
        return safe_name, rel_path, sha256, size

    def save_bytes(self, content: bytes, category: str, filename: str) -> str:
        category_dir = {
            "uploads": self.uploads_dir,
            "figures": self.figures_dir,
            "pages": self.pages_dir,
        }.get(category)
        if category_dir is None:
            raise ValueError(f"Unknown storage category: {category}")
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename).name)
        dest = self._ensure_within(category_dir / safe, category_dir)
        dest.write_bytes(content)
        return f"{category}/{safe}"

    def resolve_path(self, relative_path: str) -> Path:
        target = (self.base_dir / relative_path).resolve()
        return self._ensure_within(target, self.base_dir)

    def delete_file(self, relative_path: str | None) -> None:
        if not relative_path:
            return
        try:
            target = self.resolve_path(relative_path)
            if target.exists() and target.is_file():
                target.unlink()
        except Exception:
            pass


class SupabaseStorage(LocalFileStorage):
    """Supabase Storage backend via official Storage REST API.

    Inherits LocalFileStorage validation & path safety and caches downloaded PDFs
    under storage_dir/uploads so PyMuPDF/pdfplumber work seamlessly.
    """

    def __init__(self, base_dir: Path | None = None):
        super().__init__(base_dir=base_dir)
        settings = get_settings()
        if not settings.supabase_url or not settings.supabase_service_key:
            raise ValueError(
                "SUPABASE_URL and SUPABASE_SERVICE_KEY must be set when STORAGE_BACKEND=supabase."
            )
        self.supabase_url = settings.supabase_url.rstrip("/")
        self.service_key = settings.supabase_service_key
        self.bucket = settings.supabase_storage_bucket

    def _headers(self, content_type: str | None = None) -> dict:
        hdrs = {
            "Authorization": f"Bearer {self.service_key}",
            "apikey": self.service_key,
        }
        if content_type:
            hdrs["Content-Type"] = content_type
        return hdrs

    def _upload_remote(self, rel_path: str, content: bytes) -> None:
        mime = mimetypes.guess_type(rel_path)[0] or "application/octet-stream"
        url = f"{self.supabase_url}/storage/v1/object/{self.bucket}/{rel_path}"
        with httpx.Client(timeout=60.0) as client:
            resp = client.post(
                url,
                content=content,
                headers={**self._headers(mime), "x-upsert": "true"},
            )
            if resp.status_code not in (200, 201):
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f"Supabase Storage upload failed ({resp.status_code}): {resp.text[:200]}",
                )

    def _download_remote(self, rel_path: str) -> bytes:
        url = f"{self.supabase_url}/storage/v1/object/{self.bucket}/{rel_path}"
        with httpx.Client(timeout=60.0) as client:
            resp = client.get(url, headers=self._headers())
            if resp.status_code != 200:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"File not found in Supabase Storage ({resp.status_code}).",
                )
            return resp.content

    async def save_upload(self, upload_file: UploadFile) -> Tuple[str, str, str, int]:
        safe_name, rel_path, sha256, size = await super().save_upload(upload_file)
        local_path = super().resolve_path(rel_path)
        self._upload_remote(rel_path, local_path.read_bytes())
        return safe_name, rel_path, sha256, size

    def save_bytes(self, content: bytes, category: str, filename: str) -> str:
        rel_path = super().save_bytes(content, category, filename)
        self._upload_remote(rel_path, content)
        return rel_path

    def resolve_path(self, relative_path: str) -> Path:
        local_path = super().resolve_path(relative_path)
        if not local_path.exists():
            local_path.parent.mkdir(parents=True, exist_ok=True)
            local_path.write_bytes(self._download_remote(relative_path))
        return local_path

    def delete_file(self, relative_path: str | None) -> None:
        super().delete_file(relative_path)
        if not relative_path:
            return
        try:
            url = f"{self.supabase_url}/storage/v1/object/{self.bucket}/{relative_path}"
            with httpx.Client(timeout=30.0) as client:
                client.delete(url, headers=self._headers())
        except Exception:
            pass


def get_storage() -> LocalFileStorage:
    """Return configured storage backend (local or supabase)."""
    settings = get_settings()
    if settings.storage_backend.lower() == "supabase":
        return SupabaseStorage()
    return LocalFileStorage()
