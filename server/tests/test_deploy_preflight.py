"""Offline POSIX metadata simulation. No filesystem/network/service operations."""
from dataclasses import dataclass, replace
import io
import os
from pathlib import Path
import stat
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from deploy_preflight import assess, main, STATE_DIR, DB_PATH, KEY_DIR, KEY_PATH, ENV_PATH


@dataclass(frozen=True)
class Meta:
    st_mode: int
    st_uid: int
    st_nlink: int = 1
    st_size: int = 4096
    st_dev: int = 7


class DeploymentChecks(unittest.TestCase):
    def setUp(self):
        self.uid = 700
        self.env = {
            "COURTMON_VPS_DEPLOYMENT_STAGE": "licensing-pilot",
            "COURTMON_LICENSE_MODE": "production",
            "ADMINCENTER_DB": DB_PATH,
            "LICENSE_PRIVATE_KEY": KEY_PATH,
            "PUBLIC_BASE_URL": "https://license.synthetic-courtmonitor.ru",
        }
        self.paths = {
            **{x: Meta(stat.S_IFDIR | 0o755, 0) for x in ("/", "/var", "/var/lib", "/etc")},
            STATE_DIR: Meta(stat.S_IFDIR | 0o700, self.uid),
            KEY_DIR: Meta(stat.S_IFDIR | 0o750, 0),
            DB_PATH: Meta(stat.S_IFREG | 0o600, self.uid),
            KEY_PATH: Meta(stat.S_IFREG | 0o600, self.uid, st_size=120),
            ENV_PATH: Meta(stat.S_IFREG | 0o600, 0, st_size=200),
        }
        self.probes = []

    def probe(self, path):
        self.probes.append(path)
        if path not in self.paths:
            raise FileNotFoundError("sensitive path must not be shown")
        return self.paths[path]

    def assess(self, *, env=None, **kw):
        return assess(self.env if env is None else env, platform=kw.pop("platform", "linux"),
                      uid=kw.pop("uid", self.uid), service_user=kw.pop("service_user", "courtlic"),
                      probe=self.probe, **kw)

    def test_exact_pilot_and_private_path_shape(self):
        result = self.assess()
        self.assertTrue(result.ready)
        self.assertEqual(self.probes, ["/", "/var", "/var/lib", "/etc", STATE_DIR, KEY_DIR, ENV_PATH, DB_PATH, KEY_PATH])

    def test_nonlinux_root_wrong_user_are_rejected_without_path_probe(self):
        for attrs in ({"platform": "win32"}, {"uid": 0}, {"uid": None}, {"service_user": "root"}):
            with self.subTest(attrs=attrs):
                self.assertEqual(self.assess(**attrs).errors, ("LINUX_UNPRIVILEGED_COURTLIC_REQUIRED",))
        self.assertEqual(self.probes, [])

    def test_live_credentials_reject_even_with_production_mode(self):
        for var in ("YOOKASSA_SECRET_KEY", "YOOKASSA_SHOP_ID", "ROBOKASSA_PASSWORD_1",
                    "TOCHKA_API_TOKEN", "TOCHKA_OTHER_CREDENTIAL",
                    "PAYMENT_PROVIDER", "WEBHOOK_SECRET"):
            with self.subTest(var=var):
                self.assertIn("PAYMENT_CREDENTIALS_FORBIDDEN",
                              self.assess(env={**self.env, var:"SENSITIVE-DO-NOT-PRINT"}).errors)
        self.assertIn("SMTP_FORBIDDEN",
                      self.assess(env={**self.env, "ACCOUNT_SMTP_HOST": "smtp.example.net"}).errors)
        for key in ("STAFF_MFA_FERNET_KEY", "STAFF_DASHBOARD_ENABLED"):
            self.assertIn("STAFF_DASHBOARD_FORBIDDEN", self.assess(env={**self.env, key: "1"}).errors)
        self.assertEqual(self.probes, [])

    def test_wrong_profile_production_debug_paths_and_host_fail_before_probes(self):
        for key, value, expected in (
            ("COURTMON_VPS_DEPLOYMENT_STAGE", "", "STAGE_NOT_LICENSING_PILOT"),
            ("COURTMON_LICENSE_MODE", "development", "PRODUCTION_REQUIRED"),
            ("FLASK_DEBUG", "1", "DEBUG_FORBIDDEN"),
            ("HOST", "0.0.0.0", "NON_LOOPBACK_HOST_FORBIDDEN"),
            ("ADMINCENTER_DB", "admincenter.db", "DEDICATED_DB_PATH_REQUIRED"),
            ("ADMINCENTER_DB", "/private/unrelated.sqlite", "DEDICATED_DB_PATH_REQUIRED"),
            ("LICENSE_PRIVATE_KEY", "/different/private.pem", "DEDICATED_KEY_PATH_REQUIRED"),
        ):
            with self.subTest(key=key):
                self.assertIn(expected, self.assess(env={**self.env,key:value}).errors)
        self.assertEqual(self.probes, [])

    def test_bad_origins_do_not_print_credentials(self):
        for value in ("http://example.ru", "https://example.ru", "https://123.4.5.6",
                      "https://license.synthetic-courtmonitor.ru/account", "https://license.synthetic-courtmonitor.ru?x=y",
                      "https://name:secret@license.synthetic-courtmonitor.ru", "https://license.test",
                      "https://license.synthetic-courtmonitor.ru:8443", "https://license.synthetic-courtmonitor.ru#token",
                      "https://license.synthetic-courtmonitor.ru\\bad", " https://license.synthetic-courtmonitor.ru"):
            with self.subTest(value=value):
                self.assertEqual(self.assess(env={**self.env, "PUBLIC_BASE_URL": value}).errors,
                                 ("FIXED_HTTPS_ORIGIN_REQUIRED",))
        self.assertEqual(self.probes, [])

    def test_symlink_or_group_write_on_any_ancestor_denies_before_files(self):
        for path, replacement in (
            ("/var/lib", Meta(stat.S_IFLNK | 0o777, 0)),
            ("/etc", Meta(stat.S_IFDIR | 0o775, 0)),
            (KEY_DIR, Meta(stat.S_IFDIR | 0o775, 0)),
            (STATE_DIR, Meta(stat.S_IFDIR | 0o755, self.uid)),
            (STATE_DIR, Meta(stat.S_IFDIR | 0o700, 0)),
        ):
            original = self.paths[path]
            self.paths[path] = replacement
            self.probes.clear()
            with self.subTest(path=path):
                self.assertFalse(self.assess().ready)
                self.assertNotIn(DB_PATH, self.probes)
                self.assertNotIn(KEY_PATH, self.probes)
            self.paths[path] = original

    def test_missing_empty_linked_or_unprivate_db_is_never_fresh_install(self):
        original = self.paths[DB_PATH]
        for replacement in (None, replace(original, st_size=0), replace(original, st_nlink=2),
                            replace(original, st_uid=0), replace(original, st_dev=8),
                            replace(original, st_mode=stat.S_IFLNK | 0o777),
                            replace(original, st_mode=stat.S_IFREG | 0o644)):
            with self.subTest(replacement=replacement):
                if replacement is None:
                    self.paths.pop(DB_PATH)
                else:
                    self.paths[DB_PATH] = replacement
                self.assertIn("MISSING_OR_UNSAFE_DB", self.assess().errors)
                self.paths[DB_PATH] = original

    def test_key_must_be_private_regular_single_link(self):
        original = self.paths[KEY_PATH]
        for replacement in (None, replace(original, st_size=0), replace(original, st_nlink=2),
                            replace(original, st_uid=0), replace(original, st_dev=8),
                            replace(original, st_mode=stat.S_IFLNK | 0o777),
                            replace(original, st_mode=stat.S_IFREG | 0o640)):
            with self.subTest(replacement=replacement):
                if replacement is None:
                    self.paths.pop(KEY_PATH)
                else:
                    self.paths[KEY_PATH] = replacement
                self.assertIn("MISSING_OR_UNSAFE_KEY", self.assess().errors)
                self.paths[KEY_PATH] = original

    def test_runtime_overrides_reject_before_any_path_or_secret_read(self):
        for name in ("GUNICORN_CMD_ARGS", "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP",
                     "PYTHONINSPECT", "PYTHONUSERBASE", "LD_PRELOAD", "LD_LIBRARY_PATH"):
            with self.subTest(name=name):
                self.assertEqual(self.assess(env={**self.env, name:"SYNTHETIC-HIDDEN-VALUE"}).errors,
                                 ("RUNTIME_OVERRIDE_FORBIDDEN",))
        self.assertEqual(self.probes, [])
        self.assertTrue(self.assess(env={**self.env, "GUNICORN_CMD_ARGS":""}).ready)

    def test_environment_file_must_be_root_private_regular_single_link(self):
        original = self.paths[ENV_PATH]
        for replacement in (None, replace(original, st_size=0), replace(original, st_nlink=2),
                            replace(original, st_uid=self.uid), replace(original, st_dev=8),
                            replace(original, st_mode=stat.S_IFLNK | 0o777),
                            replace(original, st_mode=stat.S_IFREG | 0o644),
                            replace(original, st_mode=stat.S_IFREG | 0o640)):
            with self.subTest(replacement=replacement):
                self.probes.clear()
                if replacement is None:
                    self.paths.pop(ENV_PATH)
                else:
                    self.paths[ENV_PATH] = replacement
                self.assertEqual(self.assess().errors, ("MISSING_OR_UNSAFE_ENV_FILE",))
                # Reject before any DB/signing key metadata or artifact read.
                self.assertNotIn(DB_PATH, self.probes)
                self.assertNotIn(KEY_PATH, self.probes)
                self.paths[ENV_PATH] = original

    def test_actual_readiness_entrypoint_blocks_untrusted_env_without_artifact_read(self):
        from types import SimpleNamespace
        import deploy_readiness as readiness
        fake_pwd = SimpleNamespace(getpwuid=lambda uid: SimpleNamespace(pw_name="courtlic"))
        # The real assess implementation runs on synthetic metadata; only
        # service identity/path probe is replaced, not admission logic.
        def checked(env, **kw):
            return assess(env, probe=self.probe, **kw)

        self.paths[ENV_PATH] = replace(self.paths[ENV_PATH], st_mode=stat.S_IFREG | 0o644)
        with patch.dict(sys.modules, {"pwd":fake_pwd}), \
                patch("deploy_readiness.sys.platform", "linux"), \
                patch("deploy_readiness.os.geteuid", return_value=self.uid, create=True), \
                patch.dict(os.environ, self.env, clear=True), \
                patch("deploy_readiness.assess", side_effect=checked), \
                patch("deploy_readiness._check_artifacts", side_effect=AssertionError("artifact read")) as artifact, \
                patch("sys.stdout", new_callable=io.StringIO) as stdout:
            self.assertEqual(readiness.main(), 2)
            self.assertEqual(stdout.getvalue(), '{"ready":false}\n')
            artifact.assert_not_called()
        self.assertNotIn(DB_PATH, self.probes)
        self.assertNotIn(KEY_PATH, self.probes)

    def test_unit_template_keeps_pilot_local_and_preflight_first(self):
        import configparser
        config = configparser.ConfigParser(interpolation=None)
        unit = Path(__file__).resolve().parent.parent / "deploy" / "courtlic-pilot.service.example"
        config.read(unit, encoding="utf-8")
        service = config["Service"]
        self.assertEqual(service["User"], "courtlic")
        self.assertEqual(service["Group"], "courtlic")
        self.assertEqual(service["UMask"], "0077")
        self.assertEqual(service["ExecStartPre"], "/opt/courtlic/.venv/bin/python /opt/courtlic/server/deploy_readiness.py")
        self.assertEqual(service["WorkingDirectory"], "/opt/courtlic/server")
        self.assertIn("--bind 127.0.0.1:8000 ", service["ExecStart"])
        self.assertEqual(service["EnvironmentFile"], "/etc/courtlic/pilot.env")
        self.assertEqual(service["ProtectSystem"], "strict")
        self.assertEqual(service["ReadWritePaths"], STATE_DIR)
        self.assertEqual(service["NoNewPrivileges"], "true")
        self.assertNotIn("Environment", service)
        self.assertNotIn("access-logfile", service["ExecStart"])

    def test_service_readiness_calls_preflight_once_before_artifacts_and_emits_only_boolean(self):
        # Pure Windows/Linux-compatible test of the actual readiness entrypoint.
        # Only the OS identity and approved artifact result are injected; no VPS
        # files, private key bytes or network/service calls are made.
        from types import SimpleNamespace
        import deploy_readiness as readiness
        from deploy_preflight import Readiness
        fake_pwd = SimpleNamespace(getpwuid=lambda uid: SimpleNamespace(pw_name="courtlic"))
        pin = "f"*64
        env = {**self.env, "COURTMON_LICENSE_PUBLIC_KEY_SHA256": pin}
        with patch.dict(sys.modules, {"pwd": fake_pwd}), \
                patch("deploy_readiness.sys.platform", "linux"), \
                patch("deploy_readiness.os.geteuid", return_value=self.uid, create=True), \
                patch.dict(os.environ, env, clear=True):
            for assessed, artifacts_ok, code in (
                (Readiness(("REJECTED",)), True, 2),
                (Readiness(()), False, 2),
                (Readiness(()), True, 0),
            ):
                with self.subTest(assessed=assessed.ready, artifacts_ok=artifacts_ok), \
                        patch("deploy_readiness.assess", return_value=assessed) as preflight, \
                        patch("deploy_readiness._check_artifacts", return_value=artifacts_ok) as check, \
                        patch("sys.stdout", new_callable=io.StringIO) as stdout:
                    self.assertEqual(readiness.main(), code)
                    preflight.assert_called_once_with(os.environ, platform="linux", uid=self.uid,
                                                     service_user="courtlic")
                    if assessed.ready:
                        check.assert_called_once_with(DB_PATH, KEY_PATH, pin)
                    else:
                        check.assert_not_called()
                    self.assertEqual(stdout.getvalue(), '{"ready":true}\n' if code == 0 else '{"ready":false}\n')

    def test_cli_fails_closed_and_does_not_disclose_env(self):
        with patch("sys.platform", "win32"), patch.dict(os.environ, {"WEBHOOK_SECRET": "hidden-abcxxx"}), \
                patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertEqual(main(), 2)
            self.assertEqual(err.getvalue(), "REJECT LINUX_UNPRIVILEGED_COURTLIC_REQUIRED\n")


if __name__ == "__main__":
    unittest.main()
