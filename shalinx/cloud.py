"""Supabase authentication and history synchronization."""

from dataclasses import dataclass
import base64
import hashlib
import json
import os
from pathlib import Path
import stat
import time
from urllib.parse import urlparse

import httpx
import keyring
from keyring.backends.SecretService import Keyring as SecretServiceKeyring
from postgrest.exceptions import APIError
from supabase import ClientOptions, create_client
from supabase_auth.errors import AuthApiError

from .database import HistoryStore
from .oauth import OAuthCallback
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
    deleted: int = 0
    pending_deletions: int = 0


@dataclass(frozen=True)
class PolicyStatus:
    version: str
    accepted: bool
    enforcement_enabled: bool


class CredentialVault:
    """Store Supabase tokens in Secret Service or a private local file."""

    def __init__(self, project_url: str):
        self.account_key = hashlib.sha256(project_url.encode("utf-8")).hexdigest()
        try:
            backend = keyring.get_keyring()
            self.available = isinstance(backend, SecretServiceKeyring) and backend.priority >= 1
        except Exception:
            self.available = False
        base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
        resolved = base.expanduser().resolve()
        if ("dropbox" in (part.lower() for part in resolved.parts)
                or any((part / ".git").exists() for part in (resolved, *resolved.parents))):
            base = Path.home() / ".local/state"
        self.path = base / "shalinx" / f"session-{self.account_key}.json"

    def _private_directory(self):
        directory = self.path.parent
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if directory.is_symlink() or not directory.is_dir():
            raise RuntimeError("Unsafe credential directory.")
        if "dropbox" in (part.lower() for part in directory.resolve().parts):
            raise RuntimeError("Credential directory cannot be in Dropbox.")
        directory.chmod(0o700)

    def _file_load(self):
        if self.path.is_symlink():
            return None
        try:
            if "dropbox" in (part.lower() for part in self.path.parent.resolve().parts):
                return None
            if stat.S_IMODE(self.path.parent.stat().st_mode) != 0o700:
                return None
            if stat.S_IMODE(self.path.stat().st_mode) != 0o600:
                return None
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return None

    def _file_save(self, value: str) -> bool:
        try:
            self._private_directory()
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w") as file:
                file.write(value)
            self.path.chmod(0o600)
            return True
        except OSError:
            return False

    def load(self) -> dict | None:
        if self.available:
            try:
                value = keyring.get_password("shalinx", self.account_key)
                if value:
                    return json.loads(value)
            except Exception:
                pass
        return self._file_load()

    def save(self, session) -> bool:
        if not session:
            return False
        value = json.dumps({"access_token": session.access_token,
                            "refresh_token": session.refresh_token})
        if not self.available:
            return self._file_save(value)
        try:
            keyring.set_password("shalinx", self.account_key, value)
            return True
        except Exception:
            return self._file_save(value)

    def clear(self) -> None:
        if self.path.exists():
            self.path.unlink()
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
        self.deleted_user_id: str | None = None

    @staticmethod
    def _deleted_auth_error(error: AuthApiError) -> bool:
        # Auth may reject an old device's refresh token before getUser can
        # return user_not_found. An invalid session is no longer a safe owner
        # for cached rows or pending uploads; a later sign-in can resync.
        return str(error.code) in {
            "user_not_found", "session_not_found", "refresh_token_not_found",
            "invalid_grant", "bad_jwt",
        } or error.status in {401, 404}

    @staticmethod
    def _saved_token_user_id(token: str) -> str | None:
        try:
            payload = token.split(".")[1]
            decoded = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
            from uuid import UUID
            return str(UUID(decoded["sub"]))
        except (IndexError, KeyError, TypeError, ValueError):
            return None

    def _new_client(self):
        return create_client(
            self.config.url, self.config.publishable_key,
            options=ClientOptions(postgrest_client_timeout=15, flow_type="pkce"),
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
        try:
            self.client.auth.set_session(saved["access_token"], saved["refresh_token"])
            verified = self.client.auth.get_user()
        except AuthApiError as exc:
            if self._deleted_auth_error(exc):
                self.deleted_user_id = self._saved_token_user_id(saved.get("access_token", ""))
                return None
            raise
        return self._set_account(verified.user if verified else None)

    def account_is_deleted(self) -> bool:
        if not self.user_id:
            raise ValueError("No signed-in account.")
        try:
            response = self.client.auth.get_user()
        except AuthApiError as exc:
            if self._deleted_auth_error(exc):
                return True
            raise
        if not response or not response.user:
            return True
        if str(response.user.id) != self.user_id:
            raise ValueError("Session account changed.")
        return False

    def sign_in(self, email: str, password: str) -> Account:
        self.client = self._new_client()
        response = self.client.auth.sign_in_with_password({"email": email, "password": password})
        return self._set_account(response.user)

    def provider_status(self) -> dict[str, bool]:
        response = httpx.get(f"{self.config.url}/auth/v1/settings",
                             headers={"apikey": self.config.publishable_key}, timeout=8)
        response.raise_for_status()
        external = response.json().get("external", {})
        return {name: external.get(name) is True for name in ("google", "apple")}

    def linked_providers(self) -> set[str] | None:
        if not self.user_id:
            raise ValueError("No signed-in account.")
        response = self.client.auth.get_user()
        user = response.user if response else None
        if user is None or str(user.id) != self.user_id:
            raise ValueError("Session account changed.")
        if user.identities is None:
            return None
        return {identity.provider for identity in user.identities if identity.provider}

    def oauth(self, provider: str, callback: OAuthCallback, link: bool = False,
              browser_open=None, expected_user_id: str | None = None) -> Account:
        if provider not in ("google", "apple"):
            raise ValueError("Unsupported sign-in provider.")
        if link and not self.user_id:
            raise ValueError("Sign in before linking an account.")
        if not self.provider_status().get(provider):
            raise ValueError(f"{provider.title()} sign-in is not configured yet.")
        candidate = self._new_client()
        original_id = self.user_id
        if link:
            session = self.client.auth.get_session()
            if session is None:
                raise ValueError("Current session unavailable.")
            candidate.auth.set_session(session.access_token, session.refresh_token)
        credentials = {"provider": provider, "options": {"redirect_to": callback.redirect_to}}
        response = (candidate.auth.link_identity(credentials) if link
                    else candidate.auth.sign_in_with_oauth(credentials))
        code = callback.wait(response.url, browser_open) if browser_open else callback.wait(response.url)
        exchanged = candidate.auth.exchange_code_for_session(
            {"auth_code": code, "redirect_to": callback.redirect_to})
        user = exchanged.user if exchanged else None
        verified = candidate.auth.get_user()
        if not user or not verified or not verified.user or str(user.id) != str(verified.user.id):
            raise ValueError("Supabase did not verify the signed-in account.")
        if link and str(user.id) != original_id:
            raise ValueError("Linking returned a different account. Original session preserved.")
        if expected_user_id is not None and str(user.id) != expected_user_id:
            raise ValueError("That provider identity belongs to another Shalinx account.")
        self.client = candidate
        return self._set_account(user)

    def reauthenticate_password(self, password: str, expected_user_id: str) -> None:
        if self.user_id != expected_user_id or not self.email or not password:
            raise ValueError("Sign in again before deleting this account.")
        candidate = self._new_client()
        response = candidate.auth.sign_in_with_password({"email": self.email, "password": password})
        verified = candidate.auth.get_user()
        if not response.user or not verified or not verified.user or (
            str(response.user.id) != expected_user_id or str(verified.user.id) != expected_user_id
        ):
            raise ValueError("Password verification did not match this account.")
        self.client = candidate
        self._set_account(response.user)

    def delete_account(self) -> str:
        """Return Apple revocation status only after server-confirmed deletion."""
        token = self.recognition_access_token()
        response = httpx.post(
            f"{self.config.url}/functions/v1/delete-account",
            headers={"apikey": self.config.publishable_key, "authorization": f"Bearer {token}"},
            json={}, timeout=30,
        )
        try:
            body = response.json()
        except ValueError as exc:
            raise RuntimeError("Deletion response could not be verified.") from exc
        if body.get("version") != 1:
            raise RuntimeError("Deletion response could not be verified.")
        if response.status_code == 200 and body.get("code") == "deleted":
            status = body.get("apple_revocation")
            if status not in ("revoked", "manual_required", "not_linked"):
                raise RuntimeError("Apple revocation status was not reported.")
            return status
        if body.get("code") == "reauthentication_required":
            raise ValueError("Sign in again to confirm account deletion.")
        if body.get("code") in ("deletion_pending", "deletion_unconfirmed", "deletion_not_started"):
            raise RuntimeError("Deletion is pending. Recognition is blocked; retry or contact support.")
        raise RuntimeError("Deletion could not be confirmed. Check your connection and retry.")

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

    def policy_status(self) -> PolicyStatus:
        if not self.user_id:
            raise ValueError("Sign in to review the Terms and Privacy Policy.")
        data = self.client.rpc("account_policy_status").execute().data
        if not isinstance(data, list) or len(data) != 1:
            raise RuntimeError("Policy status is unavailable. Try again when online.")
        row = data[0]
        if not isinstance(row, dict) or not isinstance(row.get("policy_version"), str) or not row["policy_version"]:
            raise RuntimeError("Policy status is unavailable. Try again when online.")
        return PolicyStatus(row["policy_version"], row.get("accepted") is True,
                            row.get("enforcement_enabled") is True)

    def accept_policy(self, version: str) -> PolicyStatus:
        if not self.user_id or not version:
            raise ValueError("Sign in before accepting the current policy.")
        self.client.rpc("accept_account_policy", {
            "p_expected_user_id": self.user_id, "p_policy_version": version, "p_age_16_plus": True,
            "p_terms_accepted": True, "p_privacy_acknowledged": True,
        }).execute()
        status = self.policy_status()
        if not status.accepted or status.version != version:
            raise RuntimeError("Policy acceptance could not be confirmed. Try again.")
        return status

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

    def delete_event(self, user_id: str, event_uuid: str) -> None:
        if not self.user_id or user_id != self.user_id:
            raise ValueError("Cannot delete history for another account.")
        removed = (self.client.table("recognitions").delete()
                   .eq("id", event_uuid).eq("user_id", user_id).select("id").execute().data)
        if not removed:
            existing = (self.client.table("recognitions").select("id")
                        .eq("id", event_uuid).eq("user_id", user_id).limit(1).execute().data)
            if existing:
                raise PermissionError("Cloud deletion was not permitted for this recognition.")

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

    def event_exists(self, user_id: str, event_uuid: str) -> bool:
        if not self.user_id or user_id != self.user_id:
            raise ValueError("Cannot read history for another account.")
        response = (self.client.table("recognitions").select("id")
                    .eq("id", event_uuid).eq("user_id", user_id).limit(1).execute())
        return bool(response.data)


class SyncEngine:
    def __init__(self, store: HistoryStore, gateway: SupabaseGateway, page_size: int = 200):
        self.store = store
        self.gateway = gateway
        self.page_size = page_size

    def sync(self, user_id: str) -> SyncReport:
        if self.gateway.user_id != user_id:
            raise ValueError("Sync account changed; no data was transferred.")
        deleted = 0
        for event_uuid in self.store.pending_deletions(user_id):
            self.gateway.delete_event(user_id, event_uuid)
            self.store.mark_deletion_synced(user_id, event_uuid)
            deleted += 1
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
        remote_ids: set[str] = set()
        while True:
            page = self.gateway.fetch_page(user_id, offset, self.page_size)
            if not page:
                break
            remote_ids.update(str(record["id"]) for record in page)
            downloaded += self.store.merge_remote(user_id, page)
            offset += len(page)
        missing = self.store.uploaded_ids(user_id) - remote_ids
        confirmed_deleted = {event_uuid for event_uuid in missing
                             if not self.gateway.event_exists(user_id, event_uuid)}
        deleted += self.store.prune_remote_deleted(user_id, confirmed_deleted)
        return SyncReport(user_id, uploaded, downloaded, self.store.pending_count(user_id),
                          deleted, len(self.store.pending_deletions(user_id)))
