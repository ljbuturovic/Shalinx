"""Run Supabase auth and synchronization away from the Qt GUI thread."""

from PySide6.QtCore import QObject, Signal, Slot

from .cloud import CloudConfig, SupabaseGateway, SyncEngine
from .database import HistoryStore
from .oauth import OAuthCallback, OAuthCancelled


class CloudWorker(QObject):
    auth_changed = Signal(object, str)
    signed_out = Signal(str)
    sync_finished = Signal(str, object, str)
    recognition_ready = Signal(str, str, str)
    providers_ready = Signal(object)
    oauth_finished = Signal(object, str, bool)
    identities_ready = Signal(str, object)

    def __init__(self, config: CloudConfig, store: HistoryStore):
        super().__init__()
        self.config = config
        self.store = store
        self.gateway: SupabaseGateway | None = None
        self.pending_oauth: OAuthCallback | None = None
        self._cancel_next_oauth = False

    def _gateway(self) -> SupabaseGateway:
        if self.gateway is None:
            self.gateway = SupabaseGateway(self.config)
        return self.gateway

    @Slot()
    def restore(self) -> None:
        try:
            self.providers_ready.emit(self._gateway().provider_status())
        except Exception:
            self.providers_ready.emit({})
        try:
            if self.store.is_session_restore_blocked(self.config.url):
                self.auth_changed.emit(None, "")
                return
            account = self._gateway().restore()
            self.auth_changed.emit(account, "")
        except Exception:
            self.auth_changed.emit(None, "Saved session unavailable. Sign in again when online.")

    @Slot(str, str)
    def sign_in(self, email: str, password: str) -> None:
        try:
            account = self._gateway().sign_in(email, password)
            try:
                self.store.allow_session_restore(self.config.url)
            except Exception:
                pass  # Next launch will ask for sign-in again.
            self.auth_changed.emit(account, "")
        except Exception:
            self.auth_changed.emit(None, "Sign-in failed. Check your email, password, and connection.")

    @Slot(str, bool)
    def oauth(self, provider: str, link: bool) -> None:
        if self.pending_oauth is not None:
            self.oauth_finished.emit(None, "A browser sign-in is already in progress.", link)
            return
        callback = None
        try:
            callback = OAuthCallback()
            self.pending_oauth = callback
            if self._cancel_next_oauth:
                callback.cancel()
                raise OAuthCancelled()
            account = self._gateway().oauth(provider, callback, link)
            self.store.allow_session_restore(self.config.url)
            self.oauth_finished.emit(account, "", link)
        except OAuthCancelled:
            self.oauth_finished.emit(None, "Sign-in canceled.", link)
        except TimeoutError:
            self.oauth_finished.emit(None, "Sign-in timed out. Try again.", link)
        except ValueError as exc:
            self.oauth_finished.emit(None, str(exc), link)
        except Exception:
            self.oauth_finished.emit(None, "Browser sign-in failed. Check provider setup and connection.", link)
        finally:
            if callback:
                callback.close()
            self.pending_oauth = None
            self._cancel_next_oauth = False

    def cancel_oauth(self) -> None:
        if self.pending_oauth:
            self.pending_oauth.cancel()
        else:
            self._cancel_next_oauth = True

    @Slot()
    def load_identities(self) -> None:
        try:
            gateway = self._gateway()
            providers = gateway.linked_providers()
            self.identities_ready.emit(gateway.user_id or "", providers)
        except Exception:
            self.identities_ready.emit("", None)

    @Slot()
    def sign_out(self) -> None:
        marker_failed = False
        try:
            self.store.block_session_restore(self.config.url)
        except Exception:
            marker_failed = True
        try:
            self._gateway().sign_out()
            message = "" if not marker_failed else "Signed out, but the local sign-out marker could not be saved."
            self.signed_out.emit(message)
        except RuntimeError:
            self.signed_out.emit("Signed out locally, but saved credentials could not be cleared."
                                 + (" The local sign-out marker also failed." if marker_failed else ""))
        except Exception:
            self.signed_out.emit("Signed out locally; remote session revocation was unavailable."
                                 + (" The local sign-out marker also failed." if marker_failed else ""))

    @Slot()
    def sync(self) -> None:
        user_id = self.gateway.user_id if self.gateway else None
        gateway = None
        try:
            gateway = self._gateway()
            if not gateway.user_id:
                raise ValueError("No signed-in account.")
            user_id = gateway.user_id
            report = SyncEngine(self.store, gateway).sync(gateway.user_id)
            self.sync_finished.emit(user_id, report, "")
        except Exception as exc:
            self.sync_finished.emit(user_id or "", None,
                                    f"Sync unavailable ({type(exc).__name__}); local changes will retry.")
        finally:
            if gateway is not None:
                try:
                    gateway.persist_refreshed_session()
                except Exception:
                    pass

    @Slot()
    def prepare_recognition(self) -> None:
        try:
            token = self._gateway().recognition_access_token()
            self.recognition_ready.emit(self.gateway.user_id, token, "")
        except Exception:
            self.recognition_ready.emit(
                "", "", "Session unavailable. Check your connection, or sign out and sign in again."
            )
