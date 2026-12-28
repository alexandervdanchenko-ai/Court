"""Dormant reviewed route registrar; no production composition or signer loader."""
import base64
import binascii
import json
import re
from flask import Response, request
from werkzeug.exceptions import BadRequest, RequestEntityTooLarge
from . import mobile_key_authority as M
from .keys import canonical

MAX_BODY=4096

def _invalid():
    raise ValueError("Cabinet unavailable")

def _duplicates(pairs):
    value={}
    for key,item in pairs:
        if key in value:
            _invalid()
        value[key]=item
    return value

def _body(fields):
    request.max_content_length=MAX_BODY
    if request.mimetype!="application/json" or request.content_length is None or not 1<=request.content_length<=MAX_BODY:
        _invalid()
    raw=request.get_data(cache=False)
    if len(raw)!=request.content_length or len(raw)>MAX_BODY:
        _invalid()
    body=json.loads(raw.decode("utf-8"), object_pairs_hook=_duplicates,
        parse_constant=lambda _: _invalid())
    if type(body) is not dict or set(body)!=fields or any(type(v) is not str for v in body.values()):
        _invalid()
    return body

def _grant():
    header=request.headers.get("Authorization","")
    if not re.fullmatch(r"Bearer pm2_[A-Za-z0-9_-]{43}",header):
        _invalid()
    return header[7:]

def _signature(value):
    if len(value)!=88:
        _invalid()
    sig=base64.b64decode(value,validate=True)
    if len(sig)!=64 or base64.b64encode(sig).decode("ascii")!=value:
        _invalid()
    return sig

def _response(body,status=200):
    response=Response(canonical(body),status=status,content_type="application/json")
    response.headers["Cache-Control"]="no-store, private"
    response.headers["Pragma"]="no-cache"
    response.headers["X-Content-Type-Options"]="nosniff"
    return response

def register_mobile_cabinet(app, *, authority, reviewed=False):
    """Explicit trusted local composition only; never called by default startup."""
    if (reviewed is not True or type(authority) is not M.MobileKeyAuthority
            or authority.cabinet_enabled is not True
            or type(authority.cabinet_signing) is not M.CabinetSigningAuthority
            or authority.accounts is not app.config.get("ACCOUNTS")):
        _invalid()
    routes={"/api/account/mobile/cabinet/challenge","/api/account/mobile/cabinet/complete"}
    endpoints={"mobile_cabinet_challenge","mobile_cabinet_complete"}
    if any(rule.rule in routes or rule.endpoint in endpoints for rule in app.url_map.iter_rules()):
        _invalid()
    with authority._transaction() as db:
        authority._schema_locked(db)

    @app.post("/api/account/mobile/cabinet/challenge",endpoint="mobile_cabinet_challenge",provide_automatic_options=False)
    def challenge():
        try:
            raw=_grant()
            body=_body({"device_id","status_nonce","key_id"})
            if body["key_id"]!=authority.cabinet_signing.cabinet_key_id:
                _invalid()
            payload=M.cabinet_payload(body["status_nonce"],body["key_id"])
            reply=authority.request_challenge(raw,body["device_id"],"cabinet",payload)
            return _response({"nonce":reply["nonce"],"expires_at":reply["expires_at"],
                "transcript":base64.b64encode(reply["transcript"]).decode("ascii")})
        except (M.Unavailable,ValueError,TypeError,UnicodeError,RecursionError,binascii.Error,BadRequest,RequestEntityTooLarge):
            return _response({"error":"unavailable"},403)

    @app.post("/api/account/mobile/cabinet/complete",endpoint="mobile_cabinet_complete",provide_automatic_options=False)
    def complete():
        try:
            raw=_grant()
            body=_body({"device_id","status_nonce","proof_nonce","signature"})
            reply=authority.issue_cabinet(raw,body["device_id"],body["proof_nonce"],
                _signature(body["signature"]),body["status_nonce"])
            # Exact canonical UTF-8 envelope for the native decoder; no Flask
            # serializer escaping or response metadata is used as authority.
            return _response(reply)
        except (M.Unavailable,ValueError,TypeError,UnicodeError,RecursionError,binascii.Error,BadRequest,RequestEntityTooLarge):
            return _response({"error":"unavailable"},403)

    return app
