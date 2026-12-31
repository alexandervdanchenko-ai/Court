"""Synthetic source-only tests; no production identity or reservation."""
import ast
import importlib.util
import pathlib
import unittest

_PATH = pathlib.Path(__file__).resolve().parents[1] / "tools/packaging/render_windows_version_info.py"
_SPEC = importlib.util.spec_from_file_location("version_resource_fixture", _PATH)
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)
render = _MODULE.render_windows_version_info

FIXTURE = {
    "version": "1.2.3",
    "build": 42,
    "release_id": "1.2.3-b42",
    "company_name": "Synthetic Company",
    "product_name": "Synthetic Product",
    "file_description": "Synthetic description",
    "original_filename": "Synthetic-1.2.3-b42.exe",
}


class ResourceTests(unittest.TestCase):
    def test_exact_determinism_and_lf(self):
        text = render(**FIXTURE)
        self.assertEqual(text, render(**FIXTURE))
        self.assertTrue(text.endswith("\n"))
        self.assertNotIn("\r", text)

    def test_ast_fixed_tuple_and_string_fields(self):
        expression = ast.parse(render(**FIXTURE), mode="eval").body
        self.assertEqual(expression.func.id, "VSVersionInfo")
        ffi = next(x.value for x in expression.keywords if x.arg == "ffi")
        fields = {x.arg: ast.literal_eval(x.value) for x in ffi.keywords}
        self.assertEqual(fields["filevers"], (1, 2, 3, 42))
        self.assertEqual(fields["prodvers"], fields["filevers"])
        strings = {
            ast.literal_eval(x.args[0]): ast.literal_eval(x.args[1])
            for x in ast.walk(expression)
            if isinstance(x, ast.Call) and getattr(x.func, "id", None) == "StringStruct"
        }
        self.assertEqual(strings["FileVersion"], FIXTURE["release_id"])
        self.assertEqual(strings["ProductVersion"], FIXTURE["release_id"])
        self.assertEqual(strings["OriginalFilename"], FIXTURE["original_filename"])
        self.assertEqual(strings["CompanyName"], FIXTURE["company_name"])

    def test_quote_in_label_remains_literal(self):
        text = render(**dict(FIXTURE, company_name="Synthetic 'quoted' label"))
        tree = ast.parse(text, mode="eval")
        found = [x for x in ast.walk(tree) if isinstance(x, ast.Constant)]
        self.assertIn("Synthetic 'quoted' label", [x.value for x in found])

    def test_invalid_version(self):
        for value in ("01.2.3", "1.2.3.4", "1.2.3-rc1", "65536.0.1", "", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                render(**dict(FIXTURE, version=value))

    def test_invalid_build(self):
        for value in (0, -1, 65536, True, 4.2, "42", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                render(**dict(FIXTURE, build=value))

    def test_boundary_build(self):
        text = render(**dict(FIXTURE, version="65535.0.0", build=65535,
                             release_id="65535.0.0-b65535"))
        self.assertIn("filevers=(65535, 0, 0, 65535)", text)

    def test_inconsistent_release_id(self):
        for value in ("1.2.3-b0042", "1.2.3-b43", "", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                render(**dict(FIXTURE, release_id=value))

    def test_reject_bad_labels(self):
        for value in ("", " leading", "line\nfeed", "x\u202ey", "a" * 129, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                render(**dict(FIXTURE, company_name=value))

    def test_reject_non_bmp_label(self):
        with self.assertRaises(ValueError):
            render(**dict(FIXTURE, company_name="Synthetic \U0001f600"))

    def test_reject_paths(self):
        for value in ("../a.exe", "C:\\a.exe", "a..exe", "a.dll", "a\n.exe", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                render(**dict(FIXTURE, original_filename=value))


if __name__ == "__main__":
    unittest.main()
