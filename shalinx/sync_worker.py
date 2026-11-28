"""Run Supabase auth and synchronization away from the Qt GUI thread."""

from PySide6.QtCore import QObject, Signal, Slot

from .cloud import CloudConfig, PolicyStatus, SupabaseGateway, SyncEngine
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
    account_deletion_finished = Signal(str, str, str)
    policy_status_ready = Signal(str, object, str)
    policy_accepted = Signal(str, object, str)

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
            if self.gateway.deleted_user_id:
                deleted_id = self.gateway.deleted_user_id
                self.store.block_session_restore(self.config.url)
                self.store.purge_account(deleted_id)
                self.gateway.vault.clear()
                self.auth_changed.emit(None, "Saved session is no longer valid. Its local history was cleared.")
                return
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
        deletion_requested = False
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

    @Slot(str, str)
    def delete_account(self, method: str, password: str) -> None:
        gateway = self._gateway()
        user_id = gateway.user_id
        if not user_id:
            self.account_deletion_finished.emit("", "error", "Sign in before deleting your account.")
            return
        callback = None
        try:
            if method == "email":
                gateway.reauthenticate_password(password, user_id)
            elif method in ("google", "apple"):
                if not gateway.provider_status().get(method):
                    raise ValueError(f"{method.title()} sign-in is unavailable.")
                callback = OAuthCallback()
                self.pending_oauth = callback
                gateway.oauth(method, callback, expected_user_id=user_id)
            else:
                raise ValueError("Choose a linked sign-in method.")
            deletion_requested = True
            apple_status = gateway.delete_account()
        except OAuthCancelled:
            self.account_deletion_finished.emit(user_id, "error", "Account deletion canceled.")
            return
        except Exception as exc:
            message = str(exc) if isinstance(exc, (ValueError, RuntimeError)) else (
                "Deletion could not be confirmed. Check your connection and retry."
            )
            outcome = "pending" if deletion_requested else "error"
            if deletion_requested and "pending" not in message.lower():
                message = "Deletion could not be confirmed. Recognition is blocked; retry or contact support."
            self.account_deletion_finished.emit(user_id, outcome, message)
            return
        finally:
            if callback:
                callback.close()
            self.pending_oauth = None

        problems = []
        try:
            self.store.block_session_restore(self.config.url)
        except Exception:
            problems.append("restore marker")
        try:
            self.store.purge_account(user_id)
        except Exception:
            problems.append("local history")
        try:
            gateway.sign_out()
        except Exception:
            problems.append("saved credentials")
        message = "Account deleted from Shalinx on all devices."
        if apple_status == "manual_required":
            message += (" Apple access could not be revoked automatically; remove Shalinx in "
                        "Apple Account settings under Sign in with Apple.")
        if problems:
            message += " Local cleanup was incomplete (" + ", ".join(problems) + "); contact support."
        self.account_deletion_finished.emit(user_id, "deleted", message)

    @Slot()
    def sync(self) -> None:
        user_id = self.gateway.user_id if self.gateway else None
        gateway = None
        try:
            gateway = self._gateway()
            if not gateway.user_id:
                raise ValueError("No signed-in account.")
            user_id = gateway.user_id
            if gateway.account_is_deleted():
                self.store.block_session_restore(self.config.url)
                self.store.purge_account(user_id)
                gateway.sign_out()
                self.account_deletion_finished.emit(
                    user_id, "deleted", "This account session is no longer valid. Local history was cleared."
                )
                return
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
            gateway = self._gateway()
            status = gateway.policy_status()
            if not status.accepted:
                self.policy_status_ready.emit(gateway.user_id or "", status, "")
                self.recognition_ready.emit(gateway.user_id or "", "", "Confirm age 16+, Terms and Privacy Policy before identifying songs.")
                return
            token = gateway.recognition_access_token()
            self.recognition_ready.emit(self.gateway.user_id, token, "")
        except Exception:
            self.recognition_ready.emit(
                "", "", "Policy or session check unavailable. Check your connection and try again."
            )

    @Slot()
    def load_policy_status(self) -> None:
        gateway = self._gateway()
        try:
            self.policy_status_ready.emit(gateway.user_id or "", gateway.policy_status(), "")
        except Exception:
            self.policy_status_ready.emit(gateway.user_id or "", None, "Policy status is unavailable. Try again when online.")

    @Slot(str)
    def accept_policy(self, version: str) -> None:
        gateway = self._gateway()
        try:
            status = gateway.accept_policy(version)
            self.policy_accepted.emit(gateway.user_id or "", status, "")
        except Exception:
            self.policy_accepted.emit(gateway.user_id or "", None, "Could not save policy acceptance. Try again.")
