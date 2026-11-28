import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from uuid import UUID, uuid4

from postgrest.exceptions import APIError
from supabase_auth.errors import AuthApiError
from shalinx.cloud import CloudConfig, CredentialVault, SupabaseGateway, SyncEngine
from shalinx.database import HistoryStore
from shalinx.provider import Song
from shalinx.sync_worker import CloudWorker


ACCOUNT_A = str(uuid4())
ACCOUNT_B = str(uuid4())


class PolicyGatewayTests(unittest.TestCase):
    def test_status_and_acceptance_are_confirmed_by_server(self):
        gateway = object.__new__(SupabaseGateway)
        gateway.user_id = ACCOUNT_A
        calls = []
        state = {"accepted": False}

        class Rpc:
            def __init__(self, name, params):
                self.name, self.params = name, params

            def execute(self):
                calls.append((self.name, self.params))
                if self.name == "accept_account_policy":
                    self_outer.assertEqual(self.params, {
                        "p_expected_user_id": ACCOUNT_A,
                        "p_policy_version": "2026-11-27", "p_age_16_plus": True,
                        "p_terms_accepted": True, "p_privacy_acknowledged": True,
                    })
                    state["accepted"] = True
                    return SimpleNamespace(data=None)
                return SimpleNamespace(data=[{"policy_version": "2026-11-27",
                                              "accepted": state["accepted"],
                                              "enforcement_enabled": False}])

        self_outer = self
        gateway.client = SimpleNamespace(rpc=lambda name, params=None: Rpc(name, params))
        self.assertFalse(gateway.policy_status().accepted)
        self.assertTrue(gateway.accept_policy("2026-11-27").accepted)
        self.assertEqual([name for name, _ in calls],
                         ["account_policy_status", "accept_account_policy", "account_policy_status"])


def song(title="Track"):
    return Song(title, "Artist", "Album", "2026-01-01", "https://lis.tn/Track", {"title": title})


def remote_event(owner, title="Remote"):
    return {
        "id": str(uuid4()), "user_id": owner, "recognized_at": "2026-01-02T12:00:00Z",
        "title": title, "artist": "Artist", "album": None, "release_date": None,
        "song_link": None, "metadata": {"source": "remote"},
    }


class FakeGateway:
    def __init__(self, user_id):
        self.user_id = user_id
        self.remote = {}
        self.fail_next_insert = False
        self.fail_next_delete = False
        self.fetch_offsets = []
        self.server_cap = None

    def insert_event(self, event):
        if self.fail_next_insert:
            self.fail_next_insert = False
            raise ConnectionError("offline")
        existing = self.remote.get(event["id"])
        if existing and existing["user_id"] != event["user_id"]:
            raise ValueError("owner mismatch")
        self.remote.setdefault(event["id"], event)

    def delete_event(self, user_id, event_uuid):
        if user_id != self.user_id:
            raise ValueError("owner mismatch")
        if self.fail_next_delete:
            self.fail_next_delete = False
            raise ConnectionError("offline")
        if self.remote.get(event_uuid, {}).get("user_id") == user_id:
            del self.remote[event_uuid]

    def fetch_page(self, user_id, offset, limit):
        self.fetch_offsets.append(offset)
        rows = sorted(
            (r for r in self.remote.values() if r["user_id"] == user_id),
            key=lambda r: (r["recognized_at"], r["id"]),
        )
        return rows[offset:offset + min(limit, self.server_cap or limit)]

    def event_exists(self, user_id, event_uuid):
        return self.remote.get(event_uuid, {}).get("user_id") == user_id

    def persist_refreshed_session(self):
        pass


class MigrationTests(unittest.TestCase):
    def test_desktop_confirmed_deletion_clears_only_the_selected_account(self):
        with tempfile.TemporaryDirectory() as folder:
            store = HistoryStore(Path(folder) / "history.sqlite3")
            store.add(song("Anonymous"))
            store.add(song("A"), ACCOUNT_A)
            store.add(song("B"), ACCOUNT_B)
            store.delete(store.recent(ACCOUNT_A)[0]["id"], ACCOUNT_A)
            calls = []

            class Gateway:
                user_id = ACCOUNT_A
                vault = SimpleNamespace(clear=lambda: calls.append("credentials"))

                def reauthenticate_password(self, password, expected):
                    self.test_values = (password, expected)

                def delete_account(self):
                    calls.append("server_confirmed")
                    return "not_linked"

                def sign_out(self):
                    self.vault.clear()

            gateway = Gateway()
            worker = CloudWorker(CloudConfig("https://example.test", "public"), store)
            worker.gateway = gateway
            outcomes = []
            worker.account_deletion_finished.connect(lambda *args: outcomes.append(args))
            worker.delete_account("email", "dummy-password")
            self.assertEqual(gateway.test_values, ("dummy-password", ACCOUNT_A))
            self.assertEqual(calls, ["server_confirmed", "credentials"])
            self.assertEqual(outcomes[0][1], "deleted")
            self.assertEqual(store.recent(ACCOUNT_A), [])
            self.assertEqual(store.pending_deletions(ACCOUNT_A), [])
            self.assertEqual([row["title"] for row in store.recent(ACCOUNT_B)], ["B"])
            self.assertEqual([row["title"] for row in store.recent()], ["Anonymous"])
            self.assertTrue(store.is_session_restore_blocked("https://example.test"))

    def test_invalid_remote_session_is_cleared_without_treating_network_error_as_deletion(self):
        self.assertTrue(SupabaseGateway._deleted_auth_error(
            AuthApiError("old session", 401, "session_not_found")))
        self.assertTrue(SupabaseGateway._deleted_auth_error(
            AuthApiError("old token", 400, "refresh_token_not_found")))
        self.assertFalse(SupabaseGateway._deleted_auth_error(
            AuthApiError("service unavailable", 503, "service_unavailable")))

    def test_account_purge_keeps_anonymous_and_other_account_data(self):
        with tempfile.TemporaryDirectory() as folder:
            store = HistoryStore(Path(folder) / "history.sqlite3")
            store.add(song("Anonymous"))
            store.add(song("A"), ACCOUNT_A)
            store.add(song("B"), ACCOUNT_B)
            store.mark_claim_prompted(ACCOUNT_A)
            store.mark_claim_prompted(ACCOUNT_B)
            store.delete(store.recent(ACCOUNT_A)[0]["id"], ACCOUNT_A)
            store.purge_account(ACCOUNT_A)
            self.assertEqual(store.recent(ACCOUNT_A), [])
            self.assertEqual(store.pending_deletions(ACCOUNT_A), [])
            self.assertFalse(store.was_claim_prompted(ACCOUNT_A))
            self.assertEqual([row["title"] for row in store.recent(ACCOUNT_B)], ["B"])
            self.assertTrue(store.was_claim_prompted(ACCOUNT_B))
            self.assertEqual([row["title"] for row in store.recent()], ["Anonymous"])

    def test_existing_local_deletion_becomes_pending_cloud_deletion(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.sqlite3"
            store = HistoryStore(path)
            event_uuid = store.add(song(), ACCOUNT_A)
            store.delete(store.recent(ACCOUNT_A)[0]["id"], ACCOUNT_A)
            connection = sqlite3.connect(path)
            connection.execute("ALTER TABLE local_tombstones DROP COLUMN remote_deleted_at")
            connection.commit()
            connection.close()
            reopened = HistoryStore(path)
            self.assertEqual(reopened.pending_deletions(ACCOUNT_A), [event_uuid])

    def test_v1_rows_keep_content_and_gain_stable_uuid(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.sqlite3"
            connection = sqlite3.connect(path)
            connection.execute("""
                CREATE TABLE recognitions (
                    id INTEGER PRIMARY KEY, recognized_at TEXT NOT NULL,
                    title TEXT NOT NULL, artist TEXT NOT NULL, album TEXT,
                    release_date TEXT, song_link TEXT, metadata_json TEXT NOT NULL
                )
            """)
            for title in ("First", "夜に駆ける"):
                connection.execute("""
                    INSERT INTO recognitions(recognized_at,title,artist,metadata_json)
                    VALUES (?,?,?,?)
                """, ("2026-01-01T12:00:00+00:00", title, "Artist", json.dumps({"title": title})))
            connection.commit()
            connection.close()

            rows = HistoryStore(path).recent()
            self.assertEqual([r["title"] for r in rows], ["夜に駆ける", "First"])
            identifiers = {r["id"]: r["event_uuid"] for r in rows}
            self.assertEqual(len(set(identifiers.values())), 2)
            for identifier in identifiers.values():
                UUID(identifier)
            self.assertEqual({r["id"]: r["event_uuid"] for r in HistoryStore(path).recent()}, identifiers)
            self.assertEqual(json.loads(rows[0]["metadata_json"])["title"], "夜に駆ける")

    def test_sign_out_marker_survives_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.sqlite3"
            store = HistoryStore(path)
            project = "https://example.supabase.co"
            store.block_session_restore(project)
            reopened = HistoryStore(path)
            self.assertTrue(reopened.is_session_restore_blocked(project))
            self.assertFalse(reopened.is_session_restore_blocked("https://other.supabase.co"))
            reopened.allow_session_restore(project)
            self.assertFalse(HistoryStore(path).is_session_restore_blocked(project))


class ConfigurationTests(unittest.TestCase):
    def test_public_project_defaults_and_environment_overrides(self):
        with patch.dict(os.environ, {}, clear=True):
            default = CloudConfig.from_environment()
        self.assertEqual(default.url, "https://boqsucwgrskzaegnalss.supabase.co")
        self.assertTrue(default.publishable_key.startswith("sb_publishable_"))
        with patch.dict(os.environ, {"SUPABASE_URL": "http://localhost:54321",
                                  "SUPABASE_PUBLISHABLE_KEY": "local-key"}):
            override = CloudConfig.from_environment()
        self.assertEqual(override, CloudConfig("http://localhost:54321", "local-key"))


class SyncTests(unittest.TestCase):
    def test_offline_retry_keeps_one_cloud_event(self):
        with tempfile.TemporaryDirectory() as folder:
            store = HistoryStore(Path(folder) / "history.sqlite3")
            event_uuid = store.add(song(), ACCOUNT_A)
            gateway = FakeGateway(ACCOUNT_A)
            gateway.fail_next_insert = True
            with self.assertRaises(ConnectionError):
                SyncEngine(store, gateway).sync(ACCOUNT_A)
            self.assertEqual(store.pending_count(ACCOUNT_A), 1)
            self.assertEqual(store.pending(ACCOUNT_A)[0]["event_uuid"], event_uuid)

            report = SyncEngine(HistoryStore(store.path), gateway).sync(ACCOUNT_A)
            self.assertEqual((report.uploaded, report.downloaded, report.pending), (1, 0, 0))
            self.assertEqual(list(gateway.remote), [event_uuid])
            self.assertEqual(SyncEngine(store, gateway).sync(ACCOUNT_A).uploaded, 0)

    def test_retry_after_remote_insert_is_idempotent(self):
        with tempfile.TemporaryDirectory() as folder:
            store = HistoryStore(Path(folder) / "history.sqlite3")
            event_uuid = store.add(song(), ACCOUNT_A)
            gateway = FakeGateway(ACCOUNT_A)
            with patch.object(store, "mark_uploaded", side_effect=RuntimeError("local write failed")):
                with self.assertRaises(RuntimeError):
                    SyncEngine(store, gateway).sync(ACCOUNT_A)
            self.assertEqual(store.pending_count(ACCOUNT_A), 1)
            SyncEngine(store, gateway).sync(ACCOUNT_A)
            self.assertEqual(list(gateway.remote), [event_uuid])
            self.assertEqual(store.pending_count(ACCOUNT_A), 0)

    def test_pagination_account_isolation_and_local_tombstone(self):
        with tempfile.TemporaryDirectory() as folder:
            store = HistoryStore(Path(folder) / "history.sqlite3")
            gateway = FakeGateway(ACCOUNT_A)
            for index in range(5):
                event = remote_event(ACCOUNT_A, f"Remote {index}")
                gateway.remote[event["id"]] = event
            other = remote_event(ACCOUNT_B, "Private B")
            gateway.remote[other["id"]] = other
            report = SyncEngine(store, gateway, page_size=2).sync(ACCOUNT_A)
            self.assertEqual(report.downloaded, 5)
            self.assertEqual(gateway.fetch_offsets, [0, 2, 4, 5])
            self.assertEqual(len(store.recent(ACCOUNT_A)), 5)
            self.assertEqual(store.recent(ACCOUNT_B), [])
            self.assertEqual(SyncEngine(store, gateway, page_size=2).sync(ACCOUNT_A).downloaded, 0)
            with self.assertRaises(ValueError):
                store.merge_remote(ACCOUNT_A, [other])

            first = store.recent(ACCOUNT_A)[0]
            store.delete(first["id"], ACCOUNT_B)
            self.assertEqual(len(store.recent(ACCOUNT_A)), 5)
            store.delete(first["id"], ACCOUNT_A)
            self.assertEqual(SyncEngine(store, gateway, page_size=2).sync(ACCOUNT_A).downloaded, 0)
            self.assertEqual(len(store.recent(ACCOUNT_A)), 4)
            self.assertNotIn(first["event_uuid"], gateway.remote)

    def test_existing_local_deletion_retries_and_removes_cloud_event(self):
        with tempfile.TemporaryDirectory() as folder:
            store = HistoryStore(Path(folder) / "history.sqlite3")
            gateway = FakeGateway(ACCOUNT_A)
            event = remote_event(ACCOUNT_A, "Deleted on Linux")
            gateway.remote[event["id"]] = event
            SyncEngine(store, gateway).sync(ACCOUNT_A)
            store.delete(store.recent(ACCOUNT_A)[0]["id"], ACCOUNT_A)
            gateway.fail_next_delete = True
            with self.assertRaises(ConnectionError):
                SyncEngine(store, gateway).sync(ACCOUNT_A)
            self.assertEqual(store.pending_deletions(ACCOUNT_A), [event["id"]])
            self.assertIn(event["id"], gateway.remote)
            report = SyncEngine(HistoryStore(store.path), gateway).sync(ACCOUNT_A)
            self.assertEqual(report.deleted, 1)
            self.assertEqual(report.pending_deletions, 0)
            self.assertNotIn(event["id"], gateway.remote)

    def test_remote_deletion_removes_uploaded_linux_copy_but_keeps_pending_and_other_account(self):
        with tempfile.TemporaryDirectory() as folder:
            store = HistoryStore(Path(folder) / "history.sqlite3")
            gateway = FakeGateway(ACCOUNT_A)
            event = remote_event(ACCOUNT_A, "Deleted on iPhone")
            gateway.remote[event["id"]] = event
            SyncEngine(store, gateway).sync(ACCOUNT_A)
            pending = store.add(song("Still pending"), ACCOUNT_A)
            other = store.add(song("Other account"), ACCOUNT_B)
            del gateway.remote[event["id"]]
            gateway.fail_next_insert = True
            with self.assertRaises(ConnectionError):
                SyncEngine(store, gateway).sync(ACCOUNT_A)
            self.assertEqual(len(store.recent(ACCOUNT_A)), 2)
            SyncEngine(store, gateway).sync(ACCOUNT_A)
            self.assertEqual([row["event_uuid"] for row in store.recent(ACCOUNT_A)], [pending])
            self.assertEqual(store.recent(ACCOUNT_B)[0]["event_uuid"], other)

    def test_incomplete_page_does_not_delete_a_still_present_cloud_row(self):
        with tempfile.TemporaryDirectory() as folder:
            store = HistoryStore(Path(folder) / "history.sqlite3")
            gateway = FakeGateway(ACCOUNT_A)
            event = remote_event(ACCOUNT_A)
            gateway.remote[event["id"]] = event
            SyncEngine(store, gateway).sync(ACCOUNT_A)
            with patch.object(gateway, "fetch_page", return_value=[]):
                report = SyncEngine(store, gateway).sync(ACCOUNT_A)
            self.assertEqual(report.deleted, 0)
            self.assertEqual(store.recent(ACCOUNT_A)[0]["event_uuid"], event["id"])

    def test_server_row_cap_does_not_truncate_pagination(self):
        with tempfile.TemporaryDirectory() as folder:
            store = HistoryStore(Path(folder) / "history.sqlite3")
            gateway = FakeGateway(ACCOUNT_A)
            gateway.server_cap = 1
            for index in range(4):
                event = remote_event(ACCOUNT_A, f"Track {index}")
                gateway.remote[event["id"]] = event
            report = SyncEngine(store, gateway, page_size=3).sync(ACCOUNT_A)
            self.assertEqual(report.downloaded, 4)
            self.assertEqual(gateway.fetch_offsets, [0, 1, 2, 3, 4])

    def test_unowned_history_claim_requires_explicit_call(self):
        with tempfile.TemporaryDirectory() as folder:
            store = HistoryStore(Path(folder) / "history.sqlite3")
            event_uuid = store.add(song("Old"))
            self.assertEqual(store.pending_count(ACCOUNT_A), 0)
            self.assertEqual(store.unowned_count(), 1)
            self.assertEqual(store.claim_unowned(ACCOUNT_A), 1)
            self.assertEqual(store.pending(ACCOUNT_A)[0]["event_uuid"], event_uuid)
            self.assertEqual(store.recent(), [])
            self.assertEqual(store.recent(ACCOUNT_B), [])


class AuthenticationTests(unittest.TestCase):
    def test_recognition_token_refreshes_before_expiry_and_checks_owner(self):
        old = SimpleNamespace(access_token="old", expires_at=time.time() + 5)
        fresh = SimpleNamespace(access_token="fresh", expires_at=time.time() + 3600)
        calls = []
        auth = SimpleNamespace(
            get_session=lambda: old,
            refresh_session=lambda: SimpleNamespace(session=fresh),
            get_user=lambda token: (calls.append(token) or
                                    SimpleNamespace(user=SimpleNamespace(id=ACCOUNT_A))),
        )
        vault = SimpleNamespace(save=lambda session: calls.append(session.access_token))
        gateway = object.__new__(SupabaseGateway)
        gateway.client = SimpleNamespace(auth=auth)
        gateway.vault = vault
        gateway.user_id = ACCOUNT_A
        self.assertEqual(gateway.recognition_access_token(), "fresh")
        self.assertEqual(calls, ["fresh", "fresh"])
        gateway.user_id = ACCOUNT_B
        with self.assertRaisesRegex(ValueError, "account changed"):
            gateway.recognition_access_token()

    def test_unavailable_keyring_uses_private_local_file(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict(os.environ, {"XDG_STATE_HOME": folder}):
                with patch("shalinx.cloud.keyring.get_keyring", return_value=SimpleNamespace(priority=0)):
                    vault = CredentialVault("https://example.supabase.co")
                self.assertFalse(vault.available)
                self.assertIsNone(vault.load())
                self.assertTrue(vault.save(SimpleNamespace(access_token="secret", refresh_token="secret")))
                self.assertEqual(vault.load()["access_token"], "secret")
                self.assertEqual(vault.path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(vault.path.parent.stat().st_mode & 0o777, 0o700)

    def test_sign_out_targets_only_current_session(self):
        calls = []
        first = SimpleNamespace(auth=SimpleNamespace(sign_out=lambda options: calls.append(options)))
        second = SimpleNamespace()
        vault = SimpleNamespace(clear=lambda: None)
        with patch("shalinx.cloud.create_client", side_effect=[first, second]):
            gateway = SupabaseGateway(CloudConfig("https://example.supabase.co", "public-key"), vault)
            gateway.user_id = ACCOUNT_A
            gateway.sign_out()
        self.assertEqual(calls, [{"scope": "local"}])
        self.assertIsNone(gateway.user_id)

    def test_duplicate_upload_requires_matching_visible_owner(self):
        class Query:
            def __init__(self):
                self.mode = ""
                self.visible = True

            def insert(self, _event):
                self.mode = "insert"
                return self

            def select(self, _columns):
                self.mode = "select"
                return self

            def eq(self, *_args):
                return self

            def limit(self, _count):
                return self

            def execute(self):
                if self.mode == "insert":
                    raise APIError({"code": "23505", "message": "duplicate key"})
                return SimpleNamespace(data=[{"user_id": ACCOUNT_A}] if self.visible else [])

        query = Query()
        client = SimpleNamespace(table=lambda _name: query)
        with patch("shalinx.cloud.create_client", return_value=client):
            gateway = SupabaseGateway(
                CloudConfig("https://example.supabase.co", "public-key"),
                SimpleNamespace(available=False),
            )
        gateway.user_id = ACCOUNT_A
        gateway.insert_event({"id": str(uuid4()), "user_id": ACCOUNT_A})
        query.visible = False
        with self.assertRaises(APIError):
            gateway.insert_event({"id": str(uuid4()), "user_id": ACCOUNT_A})


if __name__ == "__main__":
    unittest.main()
