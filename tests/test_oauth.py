import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from unittest.mock import patch

import httpx

from shalinx.oauth import OAuthCallback, OAuthCancelled
from shalinx.cloud import SupabaseGateway


class CallbackTests(unittest.TestCase):
    def test_valid_callback_and_repeated_callback(self):
        callback = OAuthCallback()
        responses = []

        def visit():
            time.sleep(0.05)
            responses.append(httpx.get(callback.redirect_to + "&code=valid-code"))

        thread = threading.Thread(target=visit)
        thread.start()
        try:
            self.assertEqual(callback.wait("https://example.test", lambda url: True), "valid-code")
        finally:
            thread.join()
        self.assertEqual(responses[0].status_code, 200)
        self.assertEqual(callback.server.socket.fileno(), -1)

    def test_wrong_path_and_state_do_not_complete(self):
        callback = OAuthCallback()
        base = callback.redirect_to.split("/auth/callback")[0]

        def visit():
            time.sleep(0.05)
            self.assertEqual(httpx.get(base + "/wrong?state=" + callback.nonce + "&code=x").status_code, 400)
            self.assertEqual(httpx.get(base + "/auth/callback?state=bad&code=x").status_code, 400)
            callback.cancel()

        thread = threading.Thread(target=visit)
        thread.start()
        try:
            with self.assertRaises(OAuthCancelled):
                callback.wait("https://example.test", lambda url: True)
        finally:
            thread.join()

    def test_denial_and_missing_code(self):
        for suffix, expected in (("&error=access_denied", ValueError),
                                 ("&code=", OAuthCancelled)):
            callback = OAuthCallback()

            def visit():
                time.sleep(0.05)
                httpx.get(callback.redirect_to + suffix)
                if expected is OAuthCancelled:
                    callback.cancel()

            thread = threading.Thread(target=visit)
            thread.start()
            try:
                with self.assertRaises(expected):
                    callback.wait("https://example.test", lambda url: True)
            finally:
                thread.join()

    def test_browser_failure_closes_listener(self):
        callback = OAuthCallback()
        with self.assertRaises(RuntimeError):
            callback.wait("https://example.test", lambda url: False)
        self.assertEqual(callback.server.socket.fileno(), -1)

    def test_timeout_closes_listener(self):
        callback = OAuthCallback()
        with patch("shalinx.oauth.TIMEOUT_SECONDS", 0.01):
            with self.assertRaises(TimeoutError):
                callback.wait("https://example.test", lambda url: True)
        self.assertEqual(callback.server.socket.fileno(), -1)


class GatewayOAuthTests(unittest.TestCase):
    def _gateway(self, original_id=None, result_id="new-user"):
        original = SimpleNamespace(auth=SimpleNamespace(get_session=lambda: SimpleNamespace(
            access_token="old-access", refresh_token="old-refresh")))
        user = SimpleNamespace(id=result_id, email="new@example.test")
        auth = Mock()
        auth.sign_in_with_oauth.return_value = SimpleNamespace(url="https://example.test/start")
        auth.link_identity.return_value = SimpleNamespace(url="https://example.test/link")
        auth.exchange_code_for_session.return_value = SimpleNamespace(user=user)
        auth.get_user.return_value = SimpleNamespace(user=user)
        candidate = SimpleNamespace(auth=auth)
        gateway = object.__new__(SupabaseGateway)
        gateway.client = original
        gateway.user_id = original_id
        gateway.email = "old@example.test"
        gateway._new_client = lambda: candidate
        gateway.provider_status = lambda: {"google": True, "apple": True}
        gateway.vault = SimpleNamespace(save=lambda session: True)
        callback = SimpleNamespace(redirect_to="http://127.0.0.1:12345/auth/callback?state=x",
                                   wait=lambda url, opener: "code")
        return gateway, candidate, original, callback

    def test_sign_in_exchanges_code_and_checks_user(self):
        gateway, candidate, _, callback = self._gateway()
        account = gateway.oauth("google", callback, browser_open=lambda url: True)
        self.assertEqual(account.user_id, "new-user")
        self.assertIs(gateway.client, candidate)
        candidate.auth.exchange_code_for_session.assert_called_once_with(
            {"auth_code": "code", "redirect_to": callback.redirect_to})

    def test_link_conflict_preserves_original_session(self):
        gateway, candidate, original, callback = self._gateway("original-user", "other-user")
        with self.assertRaisesRegex(ValueError, "different account"):
            gateway.oauth("apple", callback, link=True, browser_open=lambda url: True)
        self.assertIs(gateway.client, original)
        self.assertEqual(gateway.user_id, "original-user")
        candidate.auth.set_session.assert_called_once_with("old-access", "old-refresh")

    def test_link_success_preserves_user_id(self):
        gateway, candidate, _, callback = self._gateway("original-user", "original-user")
        account = gateway.oauth("google", callback, link=True, browser_open=lambda url: True)
        self.assertEqual(account.user_id, "original-user")
        candidate.auth.link_identity.assert_called_once()

    def test_disabled_provider_never_starts_browser(self):
        gateway, candidate, original, callback = self._gateway()
        gateway.provider_status = lambda: {"google": False}
        with self.assertRaisesRegex(ValueError, "not configured"):
            gateway.oauth("google", callback, browser_open=lambda url: True)
        self.assertIs(gateway.client, original)
        candidate.auth.sign_in_with_oauth.assert_not_called()

    def test_linked_provider_status_uses_verified_identity_data(self):
        gateway, _, _, _ = self._gateway("original-user", "original-user")
        user = SimpleNamespace(id="original-user", identities=[
            SimpleNamespace(provider="email"), SimpleNamespace(provider="google")])
        gateway.client.auth.get_user = lambda: SimpleNamespace(user=user)
        self.assertEqual(gateway.linked_providers(), {"email", "google"})
        user.identities = None
        self.assertIsNone(gateway.linked_providers())
        user.id = "another-user"
        with self.assertRaisesRegex(ValueError, "account changed"):
            gateway.linked_providers()


if __name__ == "__main__":
    unittest.main()
