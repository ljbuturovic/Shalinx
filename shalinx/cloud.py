"""Supabase authentication and append-only history synchronization."""

from dataclasses import dataclass
import hashlib
import json
import os
import time
from urllib.parse import urlparse

import keyring
from keyring.backends.SecretService import Keyring as SecretServiceKeyring
from postgrest.exceptions import APIError
from supabase import ClientOptions, create_client

from .database import HistoryStore
from .public_config import SUPABASE_PUBLISHABLE_KEY, SUPABASE_URL


@dataclass(frozen=True)
class CloudConfig:
    url: str
    publishable_key: str

    @classmethod
    def from_environment(cls) -> "CloudConfig | None":
        url = os.environ.get("SUPABASE_URL", SUPABASE_URL).strip().rstrip("/")
        key = os.environ.get("SUPABASE_PUBLISHABLE_KEY", SUPABASE_PUBLISHABLE_KEY).strip()
        if not url or not key:
            return None
        parsed = urlparse(url)
        if parsed.scheme != "https" and not (
            parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}
        ):
            raise ValueError("SUPABASE_URL must use HTTPS (or local HTTP for development).")
        return cls(url, key)


@dataclass(frozen=True)
class Account:
    user_id: str
    email: str
    session_saved: bool


@dataclass(frozen=True)
class SyncReport:
    user_id: str
    uploaded: int
    downloaded: int
    pending: int


class CredentialVault:
    """Store Supabase session tokens only when an OS keyring is usable."""

    def __init__(self, project_url: str):
        self.account_key = hashlib.sha256(project_url.encode("utf-8")).hexdigest()
        try:
            backend = keyring.get_keyring()
            self.available = isinstance(backend, SecretServiceKeyring) and backend.priority >= 1
        except Exception:
            self.available = False

    def load(self) -> dict | None:
        if not self.available:
            return None
        try:
            value = keyring.get_password("shalinx", self.account_key)
            return json.loads(value) if value else None
        except Exception:
            return None

    def save(self, session) -> bool:
        if not self.available or not session:
            return False
        try:
            keyring.set_password("shalinx", self.account_key, json.dumps({
                "access_token": session.access_token,
                "refresh_token": session.refresh_token,
            }))
            return True
        except Exception:
            return False

    def clear(self) -> None:
        if self.available:
            try:
                keyring.delete_password("shalinx", self.account_key)
            except Exception:
                try:
                    keyring.set_password("shalinx", self.account_key, "")
                except Exception as exc:
                    raise RuntimeError("Could not clear saved Shalinx credentials.") from exc


class SupabaseGateway:
    def __init__(self, config: CloudConfig, vault: CredentialVault | None = None):
        self.config = config
        self.vault = vault or CredentialVault(config.url)
        self.client = self._new_client()
        self.user_id: str | None = None
        self.email: str = ""

    def _new_client(self):
        return create_client(
            self.config.url, self.config.publishable_key,
            options=ClientOptions(postgrest_client_timeout=15),
        )

    def _set_account(self, user) -> Account:
        if user is None or not user.id:
            raise ValueError("Supabase did not return a verified user.")
        self.user_id = str(user.id)
        self.email = user.email or ""
        session = self.client.auth.get_session()
        saved = self.vault.save(session)
        return Account(self.user_id, self.email, saved)

    def restore(self) -> Account | None:
        saved = self.vault.load()
        if not saved:
            return None
        self.client.auth.set_session(saved["access_token"], saved["refresh_token"])
        verified = self.client.auth.get_user()
        return self._set_account(verified.user if verified else None)

    def sign_in(self, email: str, password: str) -> Account:
        self.client = self._new_client()
        response = self.client.auth.sign_in_with_password({"email": email, "password": password})
        return self._set_account(response.user)

    def sign_out(self) -> None:
        self.vault.clear()
        try:
            if self.user_id:
                self.client.auth.sign_out({"scope": "local"})
        finally:
            self.user_id = None
            self.email = ""
            self.client = self._new_client()

    def persist_refreshed_session(self) -> None:
        if self.user_id:
            self.vault.save(self.client.auth.get_session())

    def recognition_access_token(self) -> str:
        if not self.user_id:
            raise ValueError("Sign in to recognize music.")
        session = self.client.auth.get_session()
        if session is None:
            raise ValueError("Session expired.")
        if session.expires_at is None or session.expires_at < time.time() + 60:
            refreshed = self.client.auth.refresh_session()
            session = refreshed.session
        if session is None or not session.access_token:
            raise ValueError("Session expired.")
        verified = self.client.auth.get_user(session.access_token)
        if not verified or not verified.user or str(verified.user.id) != self.user_id:
            raise ValueError("Session account changed.")
        self.vault.save(session)
        return session.access_token

    def insert_event(self, event: dict) -> None:
        if not self.user_id or event["user_id"] != self.user_id:
            raise ValueError("Cannot upload history for another account.")
        try:
            self.client.table("recognitions").insert(event).execute()
        except APIError as exc:
            if str(exc.code) != "23505":
                raise
            existing = (
                self.client.table("recognitions")
                .select("id,user_id").eq("id", event["id"])
                .eq("user_id", self.user_id).limit(1).execute().data
            )
            if not existing:
                raise

    def fetch_page(self, user_id: str, offset: int, limit: int) -> list[dict]:
        if not self.user_id or user_id != self.user_id:
            raise ValueError("Cannot read history for another account.")
        response = (
            self.client.table("recognitions")
            .select("id,user_id,recognized_at,title,artist,album,release_date,song_link,metadata")
            .eq("user_id", user_id)
            .order("recognized_at").order("id")
            .range(offset, offset + limit - 1).execute()
        )
        return response.data or []


class SyncEngine:
    def __init__(self, store: HistoryStore, gateway: SupabaseGateway, page_size: int = 200):
        self.store = store
        self.gateway = gateway
        self.page_size = page_size

    def sync(self, user_id: str) -> SyncReport:
        if self.gateway.user_id != user_id:
            raise ValueError("Sync account changed; no data was transferred.")
        uploaded = 0
        for row in self.store.pending(user_id):
            event = {
                "id": row["event_uuid"], "user_id": user_id,
                "recognized_at": row["recognized_at"], "title": row["title"],
                "artist": row["artist"], "album": row["album"],
                "release_date": row["release_date"], "song_link": row["song_link"],
                "metadata": json.loads(row["metadata_json"]),
            }
            self.gateway.insert_event(event)
            self.store.mark_uploaded(user_id, row["event_uuid"])
            uploaded += 1

        downloaded = 0
        offset = 0
        while True:
            page = self.gateway.fetch_page(user_id, offset, self.page_size)
            if not page:
                break
            downloaded += self.store.merge_remote(user_id, page)
            offset += len(page)
        return SyncReport(user_id, uploaded, downloaded, self.store.pending_count(user_id))
