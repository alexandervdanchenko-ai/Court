"""Production-shaped *unregistered*, single-order pilot transport.

Only an owner-approved, protected operator manifest and rotated runtime JWT
may construct this adapter. The ordinary account WSGI never imports it or
passes bank configuration. No environment flag enables a bank request.
There is no public configurable URL, generic request or retry API.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from threading import Lock
from time import monotonic, time
from urllib.request import Request
from urllib.parse import urlencode
from urllib.error import HTTPError

from . import tochka_contract as TC
from . import tochka_provider_contract as P
from . import tochka_production_readiness as M
from . import tochka_purchase_reservation as R
from . import tochka_retailer_fiscal_admission as A
from . import tochka_checkout_quote as Q

_CONFIG = Path("/etc/courtmonitor/tochka-pilot.json")
_CA = Path("/etc/courtmonitor/tochka-ca.pem")
_CREDENTIAL = Path("/run/credentials/courtmonitor-tochka-pilot.service/tochka-jwt")
_DB = Path("/var/lib/courtmon-commercial/admincenter.db")
_MARKER = object()
_PILOT_KEYS = frozenset(("mode","metadata","metadata_sha256","approval_ref",
                         "rotation_confirmed","approved_order_id","approved_request_digest",
                         "approved_until","ca_sha256","database_path"))


class LiveTransportError(ValueError):
    """Fixed diagnostic codes only; never raw provider response or credential."""


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _canonical(value):
    return json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(",",":"),allow_nan=False).encode("ascii")


def _protected_read(path, *, maximum, root_owned):
    """Open fixed regular file, no symlink or writable parent, bounded bytes.

    Trust comes from provisioning/OS ownership, not a caller JSON flag.
    The separate reviewed service must be non-root. Credential may be owned
    by its systemd service UID or root and is never read into an environment.
    """
    try:
        if os.geteuid()==0 or path != path.resolve(strict=True):
            raise LiveTransportError("protected_file_unavailable")
        for parent in path.parents:
            st=parent.stat()
            if not stat.S_ISDIR(st.st_mode) or st.st_uid not in (0,os.geteuid()) or st.st_mode&0o022:
                raise LiveTransportError("protected_file_unavailable")
            if root_owned and st.st_uid!=0:
                raise LiveTransportError("protected_file_unavailable")
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
        try:
            st=os.fstat(fd)
            if (not stat.S_ISREG(st.st_mode) or st.st_nlink!=1
                    or st.st_uid not in ((0,) if root_owned else (0,os.geteuid()))
                    or st.st_mode & (0o022 if root_owned else 0o077)
                    or not 1<=st.st_size<=maximum):
                raise LiveTransportError("protected_file_unavailable")
            if root_owned and st.st_mode&0o007:
                raise LiveTransportError("protected_file_unavailable")
            with os.fdopen(fd,"rb",closefd=False) as handle:
                value=handle.read(maximum+1)
            if len(value)!=st.st_size or len(value)>maximum:
                raise LiveTransportError("protected_file_unavailable")
            return value
        finally:
            os.close(fd)
    except (OSError,ValueError,TypeError):
        raise LiveTransportError("protected_file_unavailable") from None


@dataclass(frozen=True)
class PilotAuthority:
    metadata: dict = field(repr=False)
    metadata_sha256: str
    approval_ref: str
    order_id: str
    request_digest: str
    approved_until: int
    ca_sha256: str
    _marker: object = field(repr=False,compare=False)


def _load_authority():
    """Only trusted, local operator manifest; never called by WSGI."""
    raw=_protected_read(_CONFIG,maximum=16384,root_owned=True)
    try:
        v=TC._parse_json(raw)
        if type(v) is not dict or set(v)!=_PILOT_KEYS or v["mode"]!="single_order_pilot":
            raise ValueError()
        if (v["rotation_confirmed"] is not True or not M.inspect_metadata(v["metadata"]).metadata_valid
                or v["metadata_sha256"]!=_digest(_canonical(v["metadata"]))
                or v["approval_ref"]!=v["metadata"]["approval_ref"]
                or v["database_path"]!=str(_DB)
                or not P._match(v["approved_order_id"],TC._ORDER)
                or not P._match(v["approved_request_digest"],P._DIGEST)
                or not P._match(v["ca_sha256"],P._DIGEST)
                or type(v["approved_until"]) is not int
                or not 0<v["approved_until"]<=int(time())+86400):
            raise ValueError()
        return PilotAuthority(v["metadata"],v["metadata_sha256"],v["approval_ref"],
            v["approved_order_id"],v["approved_request_digest"],v["approved_until"],v["ca_sha256"],_MARKER)
    except (ValueError,TypeError,KeyError):
        raise LiveTransportError("pilot_authority_required") from None


def _secret():
    try:
        value=_protected_read(_CREDENTIAL,maximum=TC.MAX_JWT,root_owned=False).decode("ascii").strip()
        if value==TC.TEST_TOKEN or not re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+",value,re.ASCII):
            raise ValueError()
        return value
    except (ValueError,UnicodeError):
        raise LiveTransportError("credential_unavailable") from None


def _ca(authority):
    try:
        pem=_protected_read(_CA,maximum=TC.MAX_JSON,root_owned=True)
        if _digest(pem)!=authority.ca_sha256:
            raise ValueError()
        return TC._scoped_ca_bundle(pem.decode("ascii"))
    except (ValueError,UnicodeError):
        raise LiveTransportError("bank_ca_unavailable") from None


@dataclass(frozen=True)
class DirectBankResponse:
    method: str
    path: str
    request_digest: str
    claim_digest: str
    observed_at: int
    raw: bytes = field(repr=False)
    _marker: object = field(repr=False,compare=False)


class ProductionTransport:
    """Actual fixed HTTPS request boundary; intentionally not registered."""
    def __init__(self, *, authority=None):
        if type(authority) is not PilotAuthority or authority._marker is not _MARKER:
            raise P.ProductionProviderDisabled("production_provider_disabled")
        self.authority=authority
        self._sent=set()
        self._review_operations=set()
        self._lock=Lock()

    @classmethod
    def from_protected_pilot(cls, *, enabled=False):
        if enabled is not True:
            raise P.ProductionProviderDisabled("production_provider_disabled")
        return cls(authority=_load_authority())

    def _bind(self,prepared,*,dispatch=False):
        a=self.authority
        if (type(prepared) is not P.PreparedCreate or _digest(_canonical(a.metadata))!=a.metadata_sha256
                or (dispatch and int(time())>=a.approved_until) or prepared.order.order_id!=a.order_id
                or prepared.request_digest!=a.request_digest):
            raise LiveTransportError("approved_pilot_order_required")
        o,p,m=prepared.order,prepared.policy,a.metadata
        if ((o.customer_code,o.merchant_id,o.amount_minor,o.period_days,o.ttl_minutes,
                p.policy_id,p.evidence_digest,p.tax_system,p.vat_type,p.payment_object,p.payment_method,
                p.payment_link_origins)!=(m["customer_code"],m["merchant_id"],m["amount_minor"],
                m["period_days"],m["payment_ttl_minutes"],m["policy_id"],m["policy_evidence_digest"],
                m["tax_system"],m["vat_type"],m["payment_object"],m["payment_method"],tuple(m["payment_link_origins"]))
                or o.receipt_email.endswith("@example.invalid")):
            raise LiveTransportError("approved_pilot_order_required")

    @staticmethod
    def _check_database(reservations):
        if type(reservations) is not R.PurchaseReservations:
            raise LiveTransportError("canonical_database_required")
        rows=reservations.c.execute("PRAGMA database_list").fetchall()
        if len(rows)!=1 or rows[0][1]!="main" or rows[0][2]!=str(_DB):
            raise LiveTransportError("canonical_database_required")
        try:
            if _DB!=_DB.resolve(strict=True) or not _DB.is_file():
                raise ValueError()
        except (ValueError,OSError):
            raise LiveTransportError("canonical_database_required") from None

    def _approved_offer(self,reservations,prepared):
        self._check_database(reservations)
        a,o=reservations._bound(prepared)
        quotes=Q.CheckoutQuotes(reservations.c)
        offer,fiscal,binding=quotes._offer(a["version"],a["accepted_at"])
        m=self.authority.metadata
        quote=reservations.c.execute(f"SELECT * FROM {Q.QUOTE} WHERE quote_id=?",(a["quote_id"],)).fetchone()
        accepted=reservations.c.execute(f"SELECT * FROM {Q.ACCEPT} WHERE order_id=?",(a["order_id"],)).fetchone()
        if (quote is None or accepted is None
                or (quote["account_id"],quote["firm_id"],quote["offer_digest"],quote["version"])!=(a["account_id"],a["firm_id"],binding,a["version"])
                or (accepted["quote_id"],accepted["consent_digest"],accepted["request_digest"],accepted["accepted_at"])!=(a["quote_id"],a["consent_digest"],a["request_digest"],a["accepted_at"])
                or (offer["version"],offer["approval_ref"],offer["terms_version"],offer["terms_sha256"])!=(m["tariff_version"],m["approval_ref"],m["terms_version"],m["terms_sha256"])
                or fiscal!=prepared.policy):
            raise LiveTransportError("approved_offer_required")

    def _authorize_attempt(self,reservations,prepared,method,operation,claim_digest):
        self._check_database(reservations)
        if reservations.c.in_transaction:
            raise LiveTransportError("transport_requires_committed_claim")
        self._approved_offer(reservations,prepared)
        row=reservations._attempt(prepared.order.order_id)
        if (row is None or row["request_digest"]!=prepared.request_digest
                or row["claim_digest"]!=claim_digest or row["claimed_at"] is None
                or (method=="POST" and row["phase"]!="possibly_sent")
                or (method=="GET" and not (row["phase"]=="possibly_sent" or
                    (row["phase"]=="operation_bound" and row["operation_id"]==operation)))):
            raise LiveTransportError("dispatch_claim_required")

    def _admit(self,prepared):
        self._bind(prepared,dispatch=True)
        try:
            m=self.authority.metadata
            client=TC.TochkaClient(token=_secret(),ca_bundle_pem=_ca(self.authority))
            expected=A.ExpectedAgency(m["customer_code"],m["merchant_id"],m["seller_inn"],m["seller_kpp"])
            context=A.ReadOnlyContext(m["customer_code"],True,True)
            result=A.assess_retailer(client.customers(),client.retailers(),expected=expected,context=context)
            if not result.retailer_admitted or result.receipt_mode!="payments_with_receipt":
                raise ValueError()
        except Exception:
            raise LiveTransportError("merchant_admission_required") from None

    def _request(self, prepared, *, method, operation=None, claim_digest,reservations,claim=None):

        self._bind(prepared,dispatch=method=="POST")
        if not P._match(claim_digest,P._DIGEST):
            raise LiveTransportError("dispatch_claim_required")
        self._authorize_attempt(reservations,prepared,method,operation,claim_digest)
        if method=="POST" and operation is None:
            path=P.CREATE_PATH
            body=_canonical(prepared.body())
        elif method=="GET" and P._match(operation,TC._ID):
            path=TC.PAYMENTS+"/"+operation
            body=None
        else:
            raise LiveTransportError("operation_not_allowed")
        return self._http(prepared,method=method,path=path,body=body,claim_digest=claim_digest,
                          reservations=reservations,claim=claim)

    @staticmethod
    def _review_page_path(prepared,row,page):
        date=datetime.fromtimestamp(row["claimed_at"],timezone.utc).date()
        start=(date-timedelta(days=1)).isoformat()
        end=(date+timedelta(days=1)).isoformat()
        return TC.PAYMENTS+"?"+urlencode({"customerCode":prepared.order.customer_code,"fromDate":start,
                                          "toDate":end,"page":page,"perPage":50})

    def _http(self,prepared,*,method,path,body,claim_digest,reservations,review=False,page=None,claim=None):
        # Enforce method/path and committed order even at the low-level I/O
        # boundary. No arbitrary URL, body, date, method, or pagination link.
        self._bind(prepared,dispatch=method=="POST")
        op_path=re.fullmatch(re.escape(TC.PAYMENTS)+r"/([A-Za-z0-9_-]{1,128})",path) if type(path) is str else None
        if method=="POST" and path==P.CREATE_PATH and body==_canonical(prepared.body()) and review is False and page is None:
            self._authorize_attempt(reservations,prepared,"POST",None,claim_digest)
            # Stored digest alone is deliberately insufficient after restart.
            # Only the one live claim key returned by committed claim() can
            # authorize dispatch; never recover it from the journal.
            if (type(claim) is not R.DispatchClaim or claim.order_id!=prepared.order.order_id
                    or claim.request_digest!=prepared.request_digest
                    or type(claim.claim_key) is not str
                    or not re.fullmatch(r"[A-Za-z0-9_-]{43}",claim.claim_key,re.ASCII)
                    or _digest(claim.claim_key.encode("ascii"))!=claim_digest):
                raise LiveTransportError("dispatch_claim_required")
            with self._lock:
                if claim_digest in self._sent:
                    raise LiveTransportError("dispatch_already_consumed")
                self._sent.add(claim_digest)
        elif method=="GET" and body is None and review is False and page is None and op_path:
            self._authorize_attempt(reservations,prepared,"GET",op_path.group(1),claim_digest)
        elif method=="GET" and body is None and review is True:
            row=self._review_attempt(reservations,prepared)
            if (claim_digest!=row["claim_digest"] or not (
                    (type(page) is int and 1<=page<=10 and path==self._review_page_path(prepared,row,page))
                    or (page is None and op_path and (claim_digest,op_path.group(1)) in self._review_operations))):
                raise LiveTransportError("operation_not_allowed")
        else:
            raise LiveTransportError("operation_not_allowed")
        try:
            headers={"Accept":"application/json","Accept-Encoding":"identity"}
            if body is not None:
                headers["Content-Type"]="application/json"
            request=Request(TC.LIVE+path,method=method,headers=headers,data=body)
            request.add_unredirected_header("Authorization","Bearer "+_secret())
            deadline=monotonic()+TC.REQUEST_TIMEOUT
            with TC._direct_opener(_ca(self.authority)).open(request,timeout=TC.REQUEST_TIMEOUT) as response:
                if response.status!=200 or response.geturl()!=TC.LIVE+path:
                    raise LiveTransportError("unexpected_bank_response")
                media=response.headers.get("Content-Type","").split(";",1)[0].strip().lower()
                encoding=response.headers.get("Content-Encoding","identity").strip().lower()
                length=response.headers.get("Content-Length")
                if (media!="application/json" or encoding not in ("","identity")
                        or (length is not None and (not re.fullmatch(r"[0-9]{1,10}",length) or int(length)>TC.MAX_JSON))):
                    raise LiveTransportError("unexpected_bank_response")
                chunks=bytearray()
                while True:
                    if monotonic()>=deadline:
                        raise LiveTransportError("bank_timeout")
                    chunk=response.read1(min(65536,TC.MAX_JSON+1-len(chunks)))
                    if monotonic()>=deadline or type(chunk) is not bytes:
                        raise LiveTransportError("unexpected_bank_response")
                    if not chunk:break
                    chunks.extend(chunk)
                    if len(chunks)>TC.MAX_JSON:
                        raise LiveTransportError("unexpected_bank_response")
                if length is not None and len(chunks)!=int(length):
                    raise LiveTransportError("unexpected_bank_response")
                raw=bytes(chunks)
                TC._parse_json(raw)
                return DirectBankResponse(method,path,prepared.request_digest,claim_digest,int(time()),raw,_MARKER)
        except HTTPError as exc:
            try: exc.close()
            except Exception: pass
            raise LiveTransportError("bank_request_unconfirmed") from None
        except Exception:
            # Never include exception text/headers/token/URL/body. Any uncertain
            # POST result is a manual review event, not permission to resend.
            raise LiveTransportError("bank_request_unconfirmed") from None

    def _verify(self,response,prepared,*,method,operation=None,claim_digest):
        self._bind(prepared)
        path=P.CREATE_PATH if method=="POST" and operation is None else TC.PAYMENTS+"/"+operation if method=="GET" and P._match(operation,TC._ID) else None
        if (path is None or type(response) is not DirectBankResponse or response._marker is not _MARKER
                or response.method!=method or response.path!=path
                or response.request_digest!=prepared.request_digest or response.claim_digest!=claim_digest
                or type(response.observed_at) is not int or type(response.raw) is not bytes):
            raise LiveTransportError("direct_response_required")
        return response.raw

    def _review_attempt(self,reservations,prepared):
        self._bind(prepared)
        self._check_database(reservations)
        self._approved_offer(reservations,prepared)
        if reservations.c.in_transaction:
            raise LiveTransportError("transport_requires_committed_claim")
        row=reservations._attempt(prepared.order.order_id)
        if (row is None or row["phase"]!="needs_review" or row["request_digest"]!=prepared.request_digest
                or row["claimed_at"] is None or not P._match(row["claim_digest"],P._DIGEST)):
            raise LiveTransportError("review_attempt_required")
        return row

    def _review_list(self,reservations,prepared):
        """Read only one reviewed order's bounded claim-date window.

        Official List supports customerCode/fromDate/toDate/page/perPage.
        No status filter (would hide a paid/refunded record), no arbitrary
        dates, no following response Links, no returning unrelated rows.
        Incomplete/ambiguous listing is not proof of absence.
        """
        row=self._review_attempt(reservations,prepared)
        found=[]
        seen=set()
        page=1
        total=None
        while page<=10:
            path=self._review_page_path(prepared,row,page)
            response=self._http(prepared,method="GET",path=path,body=None,claim_digest=row["claim_digest"],
                                reservations=reservations,review=True,page=page)
            value=TC._parse_json(response.raw)
            data=TC._data(value).get("Operation")
            meta=value.get("Meta")
            pages=meta.get("totalPages") if type(meta) is dict else None
            if (type(data) is not list or len(data)>50 or type(pages) is not int
                    or not 1<=pages<=10 or (total is not None and total!=pages)
                    or (page<pages and len(data)!=50)):
                raise LiveTransportError("operation_list_incomplete")
            total=pages
            for item in data:
                if type(item) is not dict or item.get("customerCode")!=prepared.order.customer_code:
                    raise LiveTransportError("operation_list_incomplete")
                op=item.get("operationId")
                if not P._match(op,TC._ID) or op in seen:
                    raise LiveTransportError("operation_list_incomplete")
                seen.add(op)
                if item.get("paymentLinkId")==prepared.order.order_id:
                    found.append(item)
            if page==total:break
            page+=1
        if len(found)!=1:
            raise LiveTransportError("original_operation_unconfirmed")
        item=found[0]
        if (item.get("merchantId")!=prepared.order.merchant_id
                or TC._minor(item.get("amount"))!=prepared.order.amount_minor
                or not P._link_allowed(item.get("paymentLink"),prepared.policy.payment_link_origins)
                or not row["claimed_at"]<=TC._utc_time(item.get("createdAt")).timestamp()<=int(time())):
            raise LiveTransportError("original_operation_unconfirmed")
        # Independent exact GET by the uniquely matched operation.
        operation=item["operationId"]
        key=(row["claim_digest"],operation)
        with self._lock:
            self._review_operations.add(key)
        try:
            direct=self._http(prepared,method="GET",path=TC.PAYMENTS+"/"+operation,body=None,
                              claim_digest=row["claim_digest"],reservations=reservations,review=True)
        finally:
            with self._lock:
                self._review_operations.discard(key)
        raw=self._verify(direct,prepared,method="GET",operation=operation,claim_digest=row["claim_digest"])
        expected=TC.ExpectedOrder(prepared.order.customer_code,prepared.order.merchant_id,
                                  prepared.order.order_id,operation,prepared.order.amount_minor)
        value=TC._operation_value(TC._parse_json(raw),expected)
        if (value.get("paymentLink")!=item["paymentLink"] or value.get("createdAt")!=item["createdAt"]
                or not row["claimed_at"]<=TC._utc_time(value.get("createdAt")).timestamp()<=direct.observed_at):
            raise LiveTransportError("original_operation_unconfirmed")
        # Status may advance between list and GET; use fresh GET only.
        status=value.get("status")
        if status=="CREATED":
            if value.get("Order")!=[] or value.get("paymentMode",["sbp"])!=["sbp"]:
                raise LiveTransportError("original_operation_unconfirmed")
        elif status=="APPROVED":
            TC.get_payment_candidate(TC._parse_json(raw),expected)
        else:
            raise LiveTransportError("original_operation_unconfirmed")
        # Do not return or expose a payable link, nor manufacture a durable
        # operation binding. The terminal review journal remains held until
        # an explicitly reviewed recovery migration can bind the original.
        return OriginalOperationReview(operation,status)


@dataclass(frozen=True)
class OriginalOperationReview:
    operation_id: str = field(repr=False)
    status: str
    replacement_permitted: bool = False
