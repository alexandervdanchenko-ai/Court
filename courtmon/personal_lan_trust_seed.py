"""Dormant local phone trust envelope; no filesystem, network or startup hook."""
from dataclasses import dataclass,field,replace
from datetime import datetime,timezone
import hashlib,hmac,json,re,secrets,time
from . import secretstore
from .personal_lan_trust_policy import GrantPolicy

DOMAIN="courtmon-local-phone-trust-v1"
LIMIT=64*1024*1024
class TrustError(RuntimeError):pass

def hx(v,n):
    if type(v) is not str or not re.fullmatch(r"[0-9a-f]{"+str(n)+r"}",v):
        raise TrustError("Invalid trust binding")
    return v

def epoch(v):
    if type(v) is not int or not 0<v<=4102444800:raise TrustError("Invalid time")
    return v

@dataclass(frozen=True)
class Context:
    edition:str
    profile:str
    account:str|None=None
    def __post_init__(self):
        if self.edition not in ("personal","commercial"):raise TrustError("Invalid edition")
        hx(self.profile,64)
        if self.edition=="commercial":hx(self.account,64)
        elif self.account is not None:raise TrustError("Invalid account")
    def record(self):return dict(edition=self.edition,profile=self.profile,account=self.account)

@dataclass(frozen=True)
class Identity:
    certificate:str
    key:str=field(repr=False)
    pin:str
    @classmethod
    def generate(cls):
        from .wifi import CertificateStore
        i=CertificateStore._create()
        return cls(i.certificate_pem,i.private_key_pem,i.spki_sha256)
    def validate(self,now):
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import ExtendedKeyUsageOID
        try:
            if len(self.certificate)>65536 or len(self.key)>65536:raise ValueError()
            c=x509.load_pem_x509_certificate(self.certificate.encode("ascii"))
            k=serialization.load_pem_private_key(self.key.encode("ascii"),None)
            p=c.public_key()
            if not isinstance(k,ec.EllipticCurvePrivateKey) or not isinstance(p,ec.EllipticCurvePublicKey):raise ValueError()
            enc=lambda x:x.public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
            if not hmac.compare_digest(enc(p),enc(k.public_key())) or not hmac.compare_digest(hashlib.sha256(enc(p)).hexdigest(),hx(self.pin,64)):raise ValueError()
            n=datetime.fromtimestamp(epoch(now),timezone.utc)
            if not c.not_valid_before_utc<=n<c.not_valid_after_utc or c.subject!=c.issuer:raise ValueError()
            if ExtendedKeyUsageOID.SERVER_AUTH not in c.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value:raise ValueError()
            p.verify(c.signature,c.tbs_certificate_bytes,ec.ECDSA(c.signature_hash_algorithm))
        except Exception:raise TrustError("Invalid or expired TLS identity") from None
        return self
    def record(self):return dict(certificate=self.certificate,key=self.key,pin=self.pin)

@dataclass(frozen=True)
class Grant:
    policy:GrantPolicy
    device:str
    secret:str=field(repr=False)
    created:int
    expires:int
    def __post_init__(self):
        if type(self.policy) is not GrantPolicy:raise TrustError("Invalid policy")
        hx(self.device,64);hx(self.secret,64)
        if epoch(self.created)>=epoch(self.expires):raise TrustError("Invalid lifetime")
    def record(self):return dict(policy=self.policy.as_record(),device=self.device,secret=self.secret,created=self.created,expires=self.expires)

@dataclass(frozen=True)
class Snapshot:
    context:Context
    identity:Identity
    grants:tuple=()
    revoked:tuple=()
    def __post_init__(self):
        if type(self.context) is not Context or type(self.identity) is not Identity or type(self.grants) is not tuple or type(self.revoked) is not tuple:raise TrustError("Invalid trust record")
        for g in self.grants:
            if type(g) is not Grant or (g.policy.edition,g.policy.profile,g.policy.account)!=(self.context.edition,self.context.profile,self.context.account):raise TrustError("Wrong profile")
        ids=tuple(g.policy.grant_id for g in self.grants)
        if ids!=tuple(sorted(set(ids))) or len({g.device for g in self.grants})!=len(ids):raise TrustError("Duplicate grant")
        for i in self.revoked:hx(i,32)
        if self.revoked!=tuple(sorted(set(self.revoked))) or set(ids)&set(self.revoked):raise TrustError("Revoked grant")
    def add(self,g):return replace(self,grants=tuple(sorted(self.grants+(g,),key=lambda x:x.policy.grant_id)))
    def revoke(self,i):
        hx(i,32)
        return replace(self,grants=tuple(g for g in self.grants if g.policy.grant_id!=i),revoked=tuple(sorted(set(self.revoked+(i,)))))
    def live(self,i,now):
        hx(i,32);epoch(now)
        return next((g for g in self.grants if g.policy.grant_id==i and g.created<=now<g.expires),None)
    def record(self):
        return dict(domain=DOMAIN,v=1,context=self.context.record(),identity=self.identity.record(),grants=[g.record() for g in self.grants],revoked=list(self.revoked))

def seal(s,*,now):
    if type(s) is not Snapshot or not secretstore.available():raise TrustError("Windows DPAPI required")
    s.identity.validate(now)
    raw=json.dumps(s.record(),sort_keys=True,separators=(",",":"),ensure_ascii=True)
    if len(raw)>LIMIT:raise TrustError("Envelope too large, not truncated")
    try:
        protected=secretstore.protect(raw)
        if type(protected) is not str or not protected.startswith(secretstore.PREFIX) or len(protected)>LIMIT or protected==raw:raise ValueError()
        return protected.encode("ascii")
    except (ValueError,OSError):raise TrustError("DPAPI protection failed") from None

def unseal(data,context,*,now):
    if type(context) is not Context or not secretstore.available() or type(data) is not bytes or len(data)>LIMIT or not data.startswith(secretstore.PREFIX.encode("ascii")):raise TrustError("Protected record required")
    try:
        raw=secretstore.unprotect(data.decode("ascii"))
        if not raw or len(raw)>LIMIT:raise ValueError()
        r=json.loads(raw)
        if type(r) is not dict or set(r)!={"domain","v","context","identity","grants","revoked"} or r["domain"]!=DOMAIN or type(r["v"]) is not int or r["v"]!=1 or r["context"]!=context.record() or type(r["grants"]) is not list or type(r["revoked"]) is not list:raise ValueError()
        identity=Identity(**r["identity"]).validate(now)
        gs=[]
        for g in r["grants"]:
            if set(g)!={"policy","device","secret","created","expires"}:raise ValueError()
            gs.append(Grant(GrantPolicy.parse(g["policy"]),g["device"],g["secret"],g["created"],g["expires"]))
        return Snapshot(context,identity,tuple(gs),tuple(r["revoked"]))
    except (ValueError,TypeError,KeyError,OSError,RecursionError):raise TrustError("Trust record unavailable") from None

class EnrollmentGate:
    """One-shot positive PC confirmation after independently verified QR candidate.
    No transport. PC trusted UI must supply approved, never a phone API."""
    def __init__(self,now=time.time):self.now=now;self.pending=None
    def begin(self,policy,device,*,authenticated):
        if authenticated is not True or type(policy) is not GrantPolicy or policy.edition=="test":raise TrustError("Verified candidate required")
        hx(device,64);code=f"{secrets.randbelow(1000000):06d}"
        self.pending=(policy,device,code,epoch(int(self.now()))+180)
        return code
    def confirm(self,device,code,*,approved,expires):
        p=self.pending;self.pending=None;n=epoch(int(self.now()))
        if p is None or n>=p[3] or approved is not True or type(device) is not str or type(code) is not str or not hmac.compare_digest(device,p[1]) or not hmac.compare_digest(code,p[2]):raise TrustError("Pairing not positively confirmed")
        return Grant(p[0],p[1],secrets.token_hex(32),n,expires)
