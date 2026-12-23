"""Pure, dormant policy model for future persistent local phone grants.

No filesystem/network, no credential storage, no application startup hook.
The caller must already verify authenticated TLS peer and a fresh device proof.
Never use this policy by itself as authorization.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re

_HEX32=re.compile(r"[0-9a-f]{32}\Z")
_HEX64=re.compile(r"[0-9a-f]{64}\Z")
_SCOPE_FIELDS={"v","grant_id","edition","profile","account","source","all_cases",
               "case_refs","public_links","public_details"}
_EDITION={"personal","commercial","test"}

class GrantPolicyError(ValueError):
    pass

def _id(value,pattern):
    if not isinstance(value,str) or not pattern.fullmatch(value):
        raise GrantPolicyError("Invalid opaque grant binding")
    return value

@dataclass(frozen=True)
class GrantPolicy:
    grant_id:str
    edition:str
    profile:str
    account:str|None
    source:str
    all_cases:bool
    case_refs:tuple[str,...]
    public_links:bool
    public_details:bool

    def __post_init__(self):
        # Direct constructor cannot bypass policy validation.
        _id(self.grant_id,_HEX32); _id(self.profile,_HEX64); _id(self.source,_HEX64)
        if type(self.edition) is not str or self.edition not in _EDITION:
            raise GrantPolicyError("Invalid edition")
        if self.edition=="commercial":
            _id(self.account,_HEX64)
        elif self.account is not None:
            raise GrantPolicyError("Personal/test grants do not carry account binding")
        if any(type(flag) is not bool for flag in (self.all_cases,self.public_links,self.public_details)):
            raise GrantPolicyError("Explicit scope flags required")
        if self.public_details and not self.public_links:
            raise GrantPolicyError("Details require public link identity")
        if type(self.case_refs) is not tuple:
            raise GrantPolicyError("Invalid case scope")
        for ref in self.case_refs:_id(ref,_HEX64)
        if self.case_refs!=tuple(sorted(set(self.case_refs))) or self.all_cases==bool(self.case_refs):
            raise GrantPolicyError("Invalid case scope")

    @classmethod
    def parse(cls,data):
        if not isinstance(data,dict) or set(data)!=_SCOPE_FIELDS or type(data["v"]) is not int or data["v"]!=1:
            raise GrantPolicyError("Invalid grant shape")
        edition=data["edition"]
        if not isinstance(edition,str) or edition not in _EDITION:
            raise GrantPolicyError("Invalid edition")
        account=data["account"]
        if edition=="commercial":
            _id(account,_HEX64)
        elif account is not None:
            raise GrantPolicyError("Personal/test grants do not carry account binding")
        if any(type(data[k]) is not bool for k in ("all_cases","public_links","public_details")):
            raise GrantPolicyError("Explicit scope flags required")
        if data["public_details"] and not data["public_links"]:
            raise GrantPolicyError("Details require public link identity")
        refs=data["case_refs"]
        if not isinstance(refs,list):
            raise GrantPolicyError("Invalid case scope")
        refs=tuple(_id(v,_HEX64) for v in refs)
        if refs!=tuple(sorted(set(refs))):
            raise GrantPolicyError("Case scope must be unique and canonical")
        if data["all_cases"]==bool(refs):
            raise GrantPolicyError("Choose future cases or a fixed nonempty scope")
        return cls(_id(data["grant_id"],_HEX32),edition,_id(data["profile"],_HEX64),
                   account,_id(data["source"],_HEX64),data["all_cases"],refs,
                   data["public_links"],data["public_details"])

    def as_record(self):
        return dict(v=1,grant_id=self.grant_id,edition=self.edition,profile=self.profile,
                    account=self.account,source=self.source,all_cases=self.all_cases,
                    case_refs=list(self.case_refs),public_links=self.public_links,
                    public_details=self.public_details)

    def digest(self):
        # ASCII-only values; keys sorted; separators exactly , and :.
        # A digest binds proof to the grant without broadcasting policy.
        canonical=json.dumps(self.as_record(),sort_keys=True,separators=(",",":"),ensure_ascii=True)
        return hashlib.sha256(canonical.encode("ascii")).hexdigest()

    def admits(self, *, edition, profile, account, source, current_commercial_allowed,
               revoked, requested, case_ref):
        """Policy gate only, downstream of verified fresh authentication.

        current_commercial_allowed must come from a fresh current guard,
        never stored alongside a grant or inferred from offline cache.
        TEST is deliberately never active. Revoked/missing context fails closed.
        """
        if type(revoked) is not bool or revoked or self.edition=="test":
            return False
        if (edition,profile,account,source)!=(self.edition,self.profile,self.account,self.source):
            return False
        if self.edition=="commercial" and current_commercial_allowed is not True:
            return False
        if not isinstance(case_ref,str) or not _HEX64.fullmatch(case_ref):
            return False
        if not self.all_cases and case_ref not in self.case_refs:
            return False
        # Only narrowly named public read capabilities, never write/filing/desktop/payment.
        if requested=="registry":
            return True
        if requested=="public_link":
            return self.public_links
        if requested=="public_details":
            return self.public_details
        return False
