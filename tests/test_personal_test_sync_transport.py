"""Offline regression: legacy mobile, shared sync and redirect publication blocked in TEST."""
import sys
import unittest
from pathlib import PureWindowsPath
from unittest.mock import Mock, patch
from courtmon import sync, mobile, mobile_gist as gist, cfworker as cf, ghpages as pages
from courtmon import personal_test_config as cfg, personal_test_scope as scope


class PersonalTestSyncTransport(unittest.TestCase):
    def assert_denied(self, calls):
        with patch.object(cfg, "PERSONAL_TEST_BUILD", True):
            for name, call in calls.items():
                with self.subTest(name=name), self.assertRaises(scope.PersonalTestScopeError):
                    call()

    def test_test_shared_folder_and_sync_database_entrypoints_denied(self):
        db, path, conn, entry = Mock(), Mock(), Mock(), Mock()
        calls = {
            "node_id": lambda: sync.node_id(db),
            "node_name": lambda: sync.node_name(db),
            "root": lambda: sync.root(db),
            "check_key": lambda: sync.check_key(path, b"synthetic"),
            "cases_root": sync._cases_root,
            "onedrive_roots": sync._onedrive_roots,
            "path_out": lambda: sync.path_out(path),
            "path_in": lambda: sync.path_in(path),
            "out_value": lambda: sync._out_value(conn, "cases", "id", 1),
            "in_value": lambda: sync._in_value(conn, "cases", "id", 1),
            "journal": lambda: sync._journal(path, "synthetic"),
            "entry": lambda: sync._entry(conn, "cases", entry, [], 0, "synthetic"),
            "initial_entries": lambda: sync.initial_entries(conn, "synthetic"),
            "export": lambda: sync.export(db, b"synthetic", rootp=path),
            "apply_entry": lambda: sync.apply_entry(conn, entry),
            "iter_lines": lambda: next(sync._iter_lines(path, 0)),
            "peer_entries": lambda: next(sync._peer_entries(path, 0, b"synthetic", "synthetic")),
            "apply_portion": lambda: sync._apply_portion(conn, [], {}),
            "prepare": lambda: sync._prepare(conn),
            "retry_pending": lambda: sync._retry_pending(conn),
            "pending_notice": lambda: sync.pending_notice(conn),
            "warn_pending": lambda: sync._warn_pending(conn, 1, None),
            "import_peers": lambda: sync.import_peers(db, b"synthetic", rootp=path),
            "heartbeat": lambda: sync.heartbeat(db, rootp=path),
            "leave": lambda: sync.leave(db, rootp=path),
            "nodes": lambda: sync.nodes(path),
            "claim": lambda: sync.claim(db, "synthetic", rootp=path),
            "cleanup_slots": lambda: sync.cleanup_slots(path),
            "enable": lambda: sync.enable(db, path, "synthetic"),
            "disable": lambda: sync.disable(db),
            "key_of": lambda: sync.key_of(db),
            "run_once": lambda: sync.run_once(db),
        }
        with patch.object(sync, "Path", side_effect=AssertionError), patch("builtins.open", side_effect=AssertionError):
            self.assert_denied(calls)
            with patch.object(cfg, "PERSONAL_TEST_BUILD", True):
                self.assertFalse(sync.enabled(db))
                state = sync.status(db)
                self.assertFalse(state["enabled"])
                self.assertEqual(state["nodes"], [])
        self.assertEqual(db.mock_calls + path.mock_calls + conn.mock_calls + entry.mock_calls, [])

    def test_test_mobile_and_gist_direct_entrypoints_denied(self):
        db, path, cmd, sess = Mock(), Mock(), Mock(), Mock()
        calls = {
            "gid": lambda: mobile._g(db, "cases", 1),
            "rows": lambda: mobile._rows(db, "SELECT 1"),
            "build": lambda: mobile.build(db),
            "publish": lambda: mobile.publish(db, key=b"synthetic", rootp=path, force=True),
            "pair_code": lambda: mobile.pair_code(db),
            "pending": lambda: mobile.pending(db),
            "set_status": lambda: mobile.set_status(db, "synthetic", "done"),
            "case_by_gid": lambda: mobile.case_by_gid(db, "synthetic"),
            "run_command": lambda: mobile.run_command(db, cmd, sess),
            "gist_req": lambda: gist._req(sess, "synthetic", "DELETE", "/gists/fixture"),
            "gist_publish": lambda: gist.publish(db, b"fixture", session=sess),
            "gist_pull": lambda: gist.pull_journals(db, path, session=sess),
        }
        with patch.object(gist, "requests") as requests, patch.object(mobile, "Path", side_effect=AssertionError):
            requests.Session.side_effect = AssertionError
            self.assert_denied(calls)
            with patch.object(cfg, "PERSONAL_TEST_BUILD", True):
                self.assertFalse(gist.enabled(db))
                self.assertEqual(gist.token(db), "")
        self.assertEqual(db.mock_calls + path.mock_calls + cmd.mock_calls + sess.mock_calls + requests.mock_calls, [])

    def test_stable_rejects_reserved_sync_root_without_read_write_or_setting_change(self):
        path = PureWindowsPath(r"D:\Synthetic\CourtMonitor-personal-test\data\sync")
        db, sess = Mock(), Mock()
        calls = {
            "check_key": lambda: sync.check_key(path, b"synthetic"),
            "journal": lambda: sync._journal(path, "fixture"),
            "iter_lines": lambda: next(sync._iter_lines(path, 0)),
            "export": lambda: sync.export(db, b"synthetic", rootp=path),
            "import": lambda: sync.import_peers(db, b"synthetic", rootp=path),
            "heartbeat": lambda: sync.heartbeat(db, rootp=path),
            "leave": lambda: sync.leave(db, rootp=path),
            "nodes": lambda: sync.nodes(path),
            "claim": lambda: sync.claim(db, "fixture", rootp=path),
            "cleanup_slots": lambda: sync.cleanup_slots(path),
            "enable": lambda: sync.enable(db, path, "synthetic"),
            "mobile_publish": lambda: mobile.publish(db, key=b"fixture", rootp=path),
            "gist_pull": lambda: gist.pull_journals(db, path, session=sess),
        }
        for name, call in calls.items():
            with self.subTest(name=name), self.assertRaises(scope.PersonalTestScopeError):
                call()
        self.assertEqual(db.mock_calls + sess.mock_calls, [])

    def test_stable_sync_status_and_mobile_gist_shape_remain(self):
        self.assertIs(cfg.PERSONAL_TEST_BUILD, False)
        db = Mock()
        db.get_setting.side_effect = lambda name, default="": {"sync_dir":"synthetic","mobile_gist_enabled":"1",
            "mobile_token":"fixture"}.get(name, default)
        self.assertEqual(sync.root(db).name, sync.DIR_NAME)
        self.assertTrue(gist.enabled(db))
        self.assertEqual(gist.token(db), "fixture")
        session = Mock()
        session.request.return_value.status_code = 200
        response = gist._req(session, "fixture", "GET", "/gists/synthetic")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(session.request.call_args.args[1], gist.GH_API + "/gists/synthetic")
        db.set_setting.assert_not_called()


class PersonalTestRedirectIsolation(unittest.TestCase):
    def test_test_worker_pages_denied_before_credentials_and_io(self):
        db, session, client = Mock(), Mock(), Mock()
        calls = {
            "cf_constructor": lambda: cf.Cloudflare("synthetic", session=session),
            "cf_call": lambda: cf.Cloudflare.call(client, "GET", "/accounts"),
            "cf_account": lambda: cf.Cloudflare.account_id(client),
            "cf_subdomain": lambda: cf.Cloudflare.subdomain(client, "synthetic"),
            "cf_deploy": lambda: cf.Cloudflare.deploy(client, "account", "worker", "https://example.invalid"),
            "cf_subdomain_enable": lambda: cf.Cloudflare.enable_workers_dev(client, "account", "worker"),
            "cf_setup": lambda: cf.setup(db, token="fixture", session=session),
            "cf_update": lambda: cf.update_target(db, "https://example.invalid", session=session),
            "pages_req": lambda: pages._req(session, "fixture", "DELETE", "/gists/fixture"),
            "pages_setup": lambda: pages.setup(db, session=session),
            "pages_update": lambda: pages.update_target(db, "https://example.invalid", session=session),
        }
        with patch.object(cfg, "PERSONAL_TEST_BUILD", True):
            for name, call in calls.items():
                with self.subTest(name=name), self.assertRaises(scope.PersonalTestScopeError):
                    call()
            self.assertEqual(cf.stable_url(db), "")
            self.assertEqual(pages.pages_url(db), "")
            self.assertEqual(pages.token(db), "")
        self.assertEqual(db.mock_calls + session.mock_calls + client.mock_calls, [])

    def test_stable_redirect_request_formats_remain(self):
        self.assertIs(cfg.PERSONAL_TEST_BUILD, False)
        session = Mock()
        session.request.return_value.json.return_value = {"success":True,"result":[{"id":"fixture"}]}
        self.assertEqual(cf.Cloudflare("fixture", session=session).account_id(), "fixture")
        self.assertEqual(session.request.call_args.args[1], cf.API + "/accounts")
        self.assertEqual(session.request.call_args.kwargs["headers"]["Authorization"], "Bearer fixture")
        session.reset_mock()
        pages._req(session, "fixture", "GET", "/user")
        self.assertEqual(session.request.call_args.args[1], pages.GH_API + "/user")
        self.assertEqual(session.request.call_args.kwargs["headers"]["Authorization"], "Bearer fixture")


if __name__ == "__main__":
    unittest.main()
