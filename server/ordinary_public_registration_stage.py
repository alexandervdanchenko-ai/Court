"""Public free registration composition, separate from paid release gates."""
from dataclasses import dataclass
from admincenter import registration_contract_v2 as V2
from admincenter import public_free_registration as Public
from ordinary_registration_stage import _read_document, TERMS_PATH, PRIVACY_NOTICE_PATH
PREFIX = "COMMERCIAL_ORDINARY_PUBLIC_"
FIELDS = frozenset(PREFIX+x for x in (
    "ENABLED","CONTRACT","RELEASE_REF","PILOT_ACCEPTANCE_REF","PROXY_REVIEW_REF",
    "TERMS_VERSION","TERMS_SHA256","PRIVACY_NOTICE_VERSION","PRIVACY_NOTICE_SHA256"))
@dataclass(frozen=True, repr=False)
class PublicConfig:
    release: Public.Release
    terms_bytes: bytes
    privacy_notice_bytes: bytes
def from_env(env, *, mail, trusted_proxy):
    if (mail is not True or trusted_proxy is not True or env.get(PREFIX+"ENABLED")!="1"
            or env.get(PREFIX+"CONTRACT")!=V2.CONTRACT
            or {k for k in env if k.startswith(PREFIX)}!=FIELDS):
        return None
    try:
        policy=V2.ContractPolicy(True,env[PREFIX+"TERMS_VERSION"],env[PREFIX+"TERMS_SHA256"],
                                 env[PREFIX+"PRIVACY_NOTICE_VERSION"],env[PREFIX+"PRIVACY_NOTICE_SHA256"])
        release=Public.Release(True,env[PREFIX+"RELEASE_REF"],env[PREFIX+"PILOT_ACCEPTANCE_REF"],
                               env[PREFIX+"PROXY_REVIEW_REF"],policy)
        release.validate()
        terms,notice=_read_document(TERMS_PATH),_read_document(PRIVACY_NOTICE_PATH)
        V2.documents(policy,terms_bytes=terms,privacy_notice_bytes=notice)
        return PublicConfig(release,terms,notice)
    except (OSError,ValueError,TypeError,KeyError,UnicodeError):
        return None
def compose(service, config):
    if type(config) is not PublicConfig:return None
    try:
        service.configure_public_contract_registration(config.release,terms_bytes=config.terms_bytes,privacy_notice_bytes=config.privacy_notice_bytes)
        return lambda: Public.available(service,config.release)
    except Exception:
        if service.db.in_transaction:service.db.rollback()
        return None
