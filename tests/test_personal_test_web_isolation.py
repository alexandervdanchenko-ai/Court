"""Offline regression: legacy web, cloudflared and web case API do not run in TEST."""
import sys
import unittest
from unittest.mock import Mock, patch
from courtmon import web
from courtmon import personal_test_config as cfg, personal_test_scope as scope


class PersonalTestWebIsolation(unittest.TestCase):
    def assert_denied(self, calls):
        with patch.object(cfg, "PERSONAL_TEST_BUILD", True):
            for name, call in calls.items():
                with self.subTest(name=name), self.assertRaises(scope.PersonalTestScopeError):
                    call()

    def test_test_denies_tunnel_state_process_and_network_before_access(self):
        tunnel, server = Mock(), Mock()
        calls = {
            "constructor": lambda: web.Tunnel(server),
            "exe_path": web.Tunnel.exe_path,
            "state_file": web.Tunnel._state_file,
            "load": lambda: web.Tunnel._load_state(tunnel),
            "save": lambda: web.Tunnel._save_state(tunnel),
            "alive": lambda: web.Tunnel._alive(42),
            "terminate": lambda: web.Tunnel._terminate(42),
            "exe": lambda: web.Tunnel._exe(tunnel),
            "start": lambda: web.Tunnel.start(tunnel),
            "resolve": lambda: web.Tunnel._resolve("example.invalid"),
            "probe": lambda: web.Tunnel._probe("https://example.invalid"),
            "internet": web.Tunnel._internet,
            "restart": lambda: web.Tunnel.restart(tunnel),
            "watchdog": lambda: web.Tunnel._watchdog(tunnel),
            "stop": lambda: web.Tunnel.stop(tunnel),
            "adopt": lambda: web.Tunnel._adopt(tunnel),
            "run": lambda: web.Tunnel._run(tunnel),
        }
        psutil, requests = Mock(), Mock()
        psutil.Process.side_effect = AssertionError
        requests.get.side_effect = AssertionError
        with patch.dict(sys.modules, {"psutil": psutil, "requests": requests}), \
             patch.object(web, "Path", side_effect=AssertionError), \
             patch.object(web.threading, "Thread", side_effect=AssertionError), \
             patch.object(web.subprocess, "Popen", side_effect=AssertionError), \
             patch("builtins.open", side_effect=AssertionError):
            self.assert_denied(calls)
        self.assertEqual(psutil.mock_calls + requests.mock_calls, [])
        self.assertEqual(tunnel.mock_calls + server.mock_calls, [])

    def test_test_denies_web_server_and_all_registered_api_functions(self):
        server, db, arg, request = Mock(), Mock(), Mock(), Mock()
        h = web._handler(server)  # factory purely defines a class in stable mode; no socket
        calls = {
            "db": web._db,
            "log": lambda: web.log("synthetic"),
            "cfg": lambda: web.cfg(db),
            "secret": lambda: web.secret(db),
            "token": lambda: web.token(db),
            "handler": lambda: web._handler(server),
            "session": web._session,
            "case": lambda: web._case(db, arg),
            "constructor": lambda: web.WebServer(server),
            "status": lambda: web.WebServer.status(server),
            "apply": lambda: web.WebServer.apply(server, db),
            "start": lambda: web.WebServer.start(server, arg),
            "stop": lambda: web.WebServer.stop(server),
            "announce": lambda: web.WebServer.announce(server, "https://example.invalid"),
            "pages": lambda: web.WebServer._pages(server, db, "https://example.invalid"),
            "tell_owner": lambda: web.WebServer.tell_owner(db, "synthetic"),
            "retarget": lambda: web.WebServer.retarget(server),
            "check_login": lambda: web.WebServer.check_login(server, db, "synthetic"),
            "authed": lambda: web.WebServer.authed(server, db, "synthetic"),
            "run_check": lambda: web.WebServer.run_check(server, [1]),
            "check_running": lambda: web.WebServer.check_running(server),
            "check_refusal": lambda: web.WebServer.check_refusal(server),
            "get": lambda: h.do_GET(request),
            "head": lambda: h.do_HEAD(request),
            "post": lambda: h.do_POST(request),
            "file": lambda: h._file(request, db, "synthetic", False),
        }
        self.assertEqual(len(web.API), 35)
        calls.update({f"api/{name}": lambda fn=fn: fn(server, db, arg) for name, fn in web.API.items()})
        with patch.object(web, "ThreadingHTTPServer", side_effect=AssertionError), \
             patch.object(web, "Path", side_effect=AssertionError), \
             patch.object(web.threading, "Thread", side_effect=AssertionError), \
             patch("builtins.open", side_effect=AssertionError):
            self.assert_denied(calls)
        self.assertEqual(server.mock_calls + db.mock_calls + arg.mock_calls + request.mock_calls, [])

    def test_stable_tunnel_cannot_adopt_or_terminate_reserved_test_path(self):
        self.assertIs(cfg.PERSONAL_TEST_BUILD, False)
        proc, psutil = Mock(), Mock()
        psutil.Process.return_value = proc
        proc.name.return_value = "cloudflared.exe"
        proc.is_running.return_value = True
        proc.status.return_value = "running"
        psutil.STATUS_ZOMBIE = "zombie"
        proc.exe.return_value = r"D:\Synthetic\CourtMonitor-personal-test\data\cloudflared.exe"
        with patch.dict(sys.modules, {"psutil": psutil}):
            self.assertFalse(web.Tunnel._alive(42))
            web.Tunnel._terminate(42)
            proc.terminate.assert_not_called()
            proc.kill.assert_not_called()
            proc.exe.return_value = r"D:\Synthetic\CourtMonitor\cloudflared.exe"
            self.assertTrue(web.Tunnel._alive(42))
            web.Tunnel._terminate(42)
            proc.terminate.assert_called_once()
            proc.wait.assert_called_once_with(5)

    def test_stable_config_and_cookie_behavior_unchanged(self):
        db = Mock()
        settings = {"web_password": "synthetic", "web_secret": "fixture",
                    "web_enabled": "1", "web_port": "8912", "web_tunnel": "0"}
        db.get_setting.side_effect = lambda name, default="": settings.get(name, default)
        c = web.cfg(db)
        self.assertTrue(c["enabled"])
        self.assertEqual(c["port"], web.DEFAULT_PORT)
        self.assertFalse(c["tunnel"])
        tok = web.token(db)
        self.assertEqual(len(tok), 64)
        server = web.WebServer()
        self.assertTrue(server.authed(db, "cmweb=" + tok))
        self.assertFalse(server.authed(db, "cmweb=invalid"))
        db.set_setting.assert_not_called()


if __name__ == "__main__":
    unittest.main()
