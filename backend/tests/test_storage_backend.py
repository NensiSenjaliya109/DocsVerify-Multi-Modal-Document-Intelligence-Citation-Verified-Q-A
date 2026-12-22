"""Tests for pluggable Local / Supabase file storage backend selection."""

import pytest

from app.config import get_settings
from app.storage import LocalFileStorage, SupabaseStorage, get_storage


def test_storage_defaults_to_local(monkeypatch):
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    get_settings.cache_clear()
    try:
        storage = get_storage()
        assert isinstance(storage, LocalFileStorage)
        assert not isinstance(storage, SupabaseStorage)
    finally:
        get_settings.cache_clear()


def test_supabase_storage_requires_credentials(monkeypatch):
    monkeypatch.setenv("STORAGE_BACKEND", "supabase")
    monkeypatch.setenv("SUPABASE_URL", "")
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "")
    get_settings.cache_clear()
    try:
        with pytest.raises(ValueError, match="SUPABASE_URL and SUPABASE_SERVICE_KEY"):
            get_storage()
    finally:
        get_settings.cache_clear()


def test_supabase_storage_instantiates_with_credentials(monkeypatch, tmp_path):
    monkeypatch.setenv("STORAGE_BACKEND", "supabase")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "test-service-key")
    monkeypatch.setenv("SUPABASE_STORAGE_BUCKET", "pdf-docs")
    get_settings.cache_clear()
    try:
        storage = get_storage()
        assert isinstance(storage, SupabaseStorage)
        assert storage.bucket == "pdf-docs"
        assert storage.supabase_url == "https://example.supabase.co"
    finally:
        get_settings.cache_clear()
