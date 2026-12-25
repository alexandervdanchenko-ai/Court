"""Actual extracted Flask route/startup functions, mocked store; no database or provider."""
import ast
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from urllib.parse import urlsplit
from flask import Flask, jsonify, request

ADMIN=Path(__file__).resolve().parents[1]/"admincenter"


def install(source, names, context):
    """Compile the exact selected definitions, not a reimplementation of them."""
    parsed=ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    selected=[node for node in ast.walk(parsed)
              if isinstance(node,ast.FunctionDef) and node.name in names]
    if len(selected)!=len(names) or {n.name for n in selected}!=set(names):
        raise AssertionError("Unexpected source shape")
    module=ast.Module(body=selected,type_ignores=[])
    exec(compile(module,str(source),"exec"),context)


class LegacyBoundaryTest(unittest.TestCase):
    def setUp(self):
        self.app=Flask(__name__)
        self.app.testing=True
        self.secret=b"synthetic-only-hmac-key"
        self.app.config["WEBHOOK_SECRET"]=self.secret
        self.store=Mock()
        self.store.firm.return_value={"id":7,"tariff":json.dumps({"price":"2000.00","period_days":30})}
        self.store.is_personal_firm.return_value=False
        self.store.record_payment.return_value="synthetic-date"
        self.store_factory=Mock(return_value=self.store)
        install(ADMIN/"app.py",{"_tariff","_payment_firm","_amount_matches","_record_tariff_payment","webhook_payment"},
                dict(app=self.app,store=self.store_factory,jsonify=jsonify,request=request,
                     hmac=hmac,hashlib=hashlib,json=json,Decimal=Decimal,InvalidOperation=InvalidOperation))

    def post(self,provider):
        data=json.dumps({"provider":provider,"firm_id":7,"amount":"2000.00","ext_id":"synthetic-order"}).encode()
        sig=hmac.new(self.secret,data,hashlib.sha256).hexdigest()
        return self.app.test_client().post("/api/webhook/payment",data=data,
                         headers={"X-Signature":sig,"Content-Type":"application/json"})

    def test_signed_nonpersonal_tochka_rejected_before_store(self):
        for provider in ("tochka","Tochka"," TOCHKA "):
            with self.subTest(provider=provider):
                self.assertEqual(self.post(provider).status_code,400)
                self.store_factory.assert_not_called()
                self.store.record_payment.assert_not_called()

    def test_existing_legacy_fixture_still_works_and_yookassa_remains_denied(self):
        self.assertEqual(self.post("yookassa").status_code,400)
        self.store_factory.assert_not_called()
        result=self.post("legacy-fixture")
        self.assertEqual(result.status_code,200)
        self.store.record_payment.assert_called_once_with(7,"legacy-fixture","synthetic-order","2000.00",30)


class StartupBoundaryTest(unittest.TestCase):
    def register(self,env):
        app=Flask(__name__)
        app.testing=True
        app.config["PUBLIC_BASE_URL"]="https://fixture.invalid"
        app.config["WEBHOOK_SECRET"]=b""
        service=SimpleNamespace(st=SimpleNamespace(_existing_identity=None))
        ctx=dict(FLAG="SYNTHETIC_TARIFF_CABINET_REGISTERED",enabled=lambda:True,
                 os=SimpleNamespace(environ=env),urlsplit=urlsplit)
        install(ADMIN/"synthetic_tariff_cabinet.py",{"_invalid_origin","register_synthetic_tariff_cabinet"},ctx)
        return app,lambda:ctx["register_synthetic_tariff_cabinet"](app,service)

    def test_synthetic_startup_denies_tochka_credentials_before_registration(self):
        for key in ("TOCHKA_API_TOKEN","TOCHKA_ROTATED_TOKEN","TOCHKA_CA_BUNDLE"):
            app,register=self.register({key:"synthetic-private"})
            with self.subTest(key=key):
                with self.assertRaises(RuntimeError) as err:
                    register()
                self.assertNotIn("synthetic-private",str(err.exception))
                self.assertFalse(app.config["SYNTHETIC_TARIFF_CABINET_REGISTERED"])
                self.assertFalse(any("tariff-preview" in str(rule) for rule in app.url_map.iter_rules()))

    def test_no_credentials_preserves_fixture_registration(self):
        app,register=self.register({})
        register()
        self.assertTrue(app.config["SYNTHETIC_TARIFF_CABINET_REGISTERED"])
        self.assertTrue(any("tariff-preview" in str(rule) for rule in app.url_map.iter_rules()))
