"""New P0 tests only: mock transport/scope, no actual token, network or database."""
import contextlib
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
from urllib.request import Request

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from admincenter import tochka_contract as t
TOKEN="synthetic.header.signature"


class TransportP0Test(unittest.TestCase):
    def test_generic_probe_is_disabled_and_never_uses_environment_or_getpass(self):
        with patch.object(t,"TochkaClient") as client, patch("getpass.getpass") as ask, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(t.probe_cli(),2)
        client.assert_not_called();ask.assert_not_called()
        self.assertEqual(out.getvalue(),"TOCHKA_GENERIC_PROBE_DISABLED\n")

    def test_exact_lower_level_paths_only(self):
        for path in ("/uapi/../doc/openapi/static/keys/public","/uapi/unrelated",
                    "/uapi/acquiring/v1.0/payments/../x","/sandbox/v2/unrelated",
                    "/uapi/acquiring/v1.0/payments?customerCode=x"):
            with self.subTest(path=path),patch.object(t,"_direct_opener") as opener:
                with self.assertRaises(t.TochkaError):
                    t._open_json(Request("https://enter.tochka.com"+path))
                opener.assert_not_called()

    def test_low_level_cannot_bypass_read_only_or_leak_bearer_to_jwk(self):
        for req in (Request(t.LIVE+t.PAYMENTS,data=b"{}",method="POST"),
                    Request(t.LIVE+t.PAYMENTS,method="GET"),
                    Request(t.LIVE+t.RETAILERS,data=b"{}",method="GET"),
                    Request(t.PUBLIC_KEY,headers={"Authorization":"Bearer "+TOKEN},method="GET"),
                    Request(t.PUBLIC_KEY,data=b"{}",method="POST"),
                    Request(t.SANDBOX+t.PAYMENTS,data=b"{}",headers={"Authorization":"Bearer "+TOKEN},method="POST")):
            with self.subTest(method=req.get_method()),patch.object(t,"_direct_opener") as opener:
                with self.assertRaises(t.TochkaError):
                    t._open_json(req)
                opener.assert_not_called()

    def test_redirect_closes_response_before_parsing_location(self):
        handler=t._RejectRedirect()
        for code in (301,302,303,307,308):
            fp=Mock();headers=Mock()
            with self.assertRaises(t.TochkaError):
                getattr(handler,f"http_error_{code}")(None,fp,code,"",headers)
            fp.close.assert_called_once();headers.assert_not_called()
        fp=Mock();fp.close.side_effect=RuntimeError(TOKEN)
        with self.assertRaises(t.TochkaError) as err:
            handler.http_error_302(None,fp,302,"",None)
        self.assertNotIn(TOKEN,str(err.exception))

    def test_unexpected_transport_errors_sanitized_and_no_retry(self):
        client=t.TochkaClient(token=TOKEN)
        for error in (ValueError(TOKEN),RuntimeError(TOKEN),TypeError(TOKEN)):
            with self.subTest(kind=type(error)),patch.object(t,"build_opener") as build:
                build.return_value.open.side_effect=error
                with self.assertRaises(t.TochkaError) as e:
                    client.retailers()
                self.assertNotIn(TOKEN,str(e.exception))
                self.assertTrue(e.exception.__suppress_context__)
                build.return_value.open.assert_called_once()
