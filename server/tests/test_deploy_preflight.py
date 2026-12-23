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
from deploy_preflight import assess, main, STATE_DIR, DB_PATH, KEY_DIR, KEY_PATH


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
        self.assertEqual(self.probes, ["/", "/var", "/var/lib", "/etc", STATE_DIR, KEY_DIR, DB_PATH, KEY_PATH])

    def test_nonlinux_root_wrong_user_are_rejected_without_path_probe(self):
        for attrs in ({"platform": "win32"}, {"uid": 0}, {"uid": None}, {"service_user": "root"}):
            with self.subTest(attrs=attrs):
                self.assertEqual(self.assess(**attrs).errors, ("LINUX_UNPRIVILEGED_COURTLIC_REQUIRED",))
        self.assertEqual(self.probes, [])

    def test_live_credentials_reject_even_with_production_mode(self):
        for var in ("YOOKASSA_SECRET_KEY", "YOOKASSA_SHOP_ID", "ROBOKASSA_PASSWORD_1",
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

    def test_unit_template_keeps_pilot_local_and_preflight_first(self):
        import configparser
        config = configparser.ConfigParser(interpolation=None)
        unit = Path(__file__).resolve().parent.parent / "deploy" / "courtlic-pilot.service.example"
        config.read(unit, encoding="utf-8")
        service = config["Service"]
        self.assertEqual(service["User"], "courtlic")
        self.assertEqual(service["Group"], "courtlic")
        self.assertEqual(service["UMask"], "0077")
        self.assertTrue(service["ExecStartPre"].endswith("/deploy_preflight.py"))
        self.assertIn("--bind 127.0.0.1:8000 ", service["ExecStart"])
        self.assertEqual(service["EnvironmentFile"], "/etc/courtlic/pilot.env")
        self.assertEqual(service["ProtectSystem"], "strict")
        self.assertEqual(service["ReadWritePaths"], STATE_DIR)
        self.assertEqual(service["NoNewPrivileges"], "true")
        self.assertNotIn("Environment", service)
        self.assertNotIn("access-logfile", service["ExecStart"])

    def test_cli_fails_closed_and_does_not_disclose_env(self):
        with patch("sys.platform", "win32"), patch.dict(os.environ, {"WEBHOOK_SECRET": "hidden-abcxxx"}), \
                patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertEqual(main(), 2)
            self.assertEqual(err.getvalue(), "REJECT LINUX_UNPRIVILEGED_COURTLIC_REQUIRED\n")


if __name__ == "__main__":
    unittest.main()
