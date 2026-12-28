from dataclasses import dataclass
from . import infra_health, product_update_summary
@dataclass(frozen=True, repr=False)
class ProductProjection:
    observed_at: int
    targets: tuple
    installations: tuple
    attempts: tuple
@dataclass(frozen=True, repr=False)
class InfraReadPrincipal:
    """Synthetic contract only: not an authentication mechanism."""
    domain: str
    permission: str
    mfa_verified: bool
MAX_SNAPSHOT_AGE=300
def product_release_panel(user, *, stage, projection, now):
    if stage!='read-only' or user is None:return None
    try:
        if user['role']!='owner':return None
    except (TypeError,KeyError,IndexError):return None
    if projection is None:return None
    unavailable={'available':False,'groups':[]}
    try:
        if (type(projection) is not ProductProjection or type(now) is not int or type(projection.observed_at) is not int
            or not 0<=projection.observed_at<=now or now-projection.observed_at>MAX_SNAPSHOT_AGE):return unavailable
        result=product_update_summary.summary(projection.targets,projection.installations,projection.attempts,now)
        return {'available':True,'groups':result['groups']}
    except (ValueError,TypeError,KeyError,OverflowError):return unavailable
def infra_panel(principal, *, enabled, adapter, now, policy=None):
    if (enabled is not True or type(principal) is not InfraReadPrincipal or principal.domain!='infrastructure'
        or principal.permission!='read' or principal.mfa_verified is not True or adapter is None):return None
    return infra_health.render_adapter(adapter,now,policy)
