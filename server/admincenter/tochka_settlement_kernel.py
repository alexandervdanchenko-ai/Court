"""Canonical payment credit transaction, not authorization.

Callers must independently authenticate financial evidence, prove the bound
reservation, and enter an immediate transaction before calling this kernel.
No route, transport, configuration or claim of receipt delivery.
"""
from datetime import datetime,timedelta
from .versioned_tariff import amount_text

FIXTURE_EVIDENCE="tochka_financial_settlement_rehearsal_evidence"
PRODUCTION_EVIDENCE="tochka_financial_settlement_evidence"

class KernelError(ValueError):
    pass

def _iso(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")

def commit_credit(connection,reservations,table,a,o,b,moment,now,*,prepared,live_proof=None):
    if table not in (FIXTURE_EVIDENCE,PRODUCTION_EVIDENCE) or not connection.in_transaction:
        raise KernelError("settlement_transaction_required")
    from . import tochka_canonical_settlement_rehearsal as S
    from . import tochka_provider_contract as P
    if table==FIXTURE_EVIDENCE:
        S._gate(connection,True)
        if (live_proof is not None or prepared.order.customer_code!=S._FIXTURE_CUSTOMER
                or prepared.order.merchant_id!=S._FIXTURE_MERCHANT
                or not prepared.order.receipt_email.endswith("@example.invalid")
                or prepared.policy.payment_link_origins!=("https://pay.example.invalid",)):
            raise KernelError("settlement_authority_required")
    else:
        from . import tochka_production_transport as L
        if type(live_proof) is not tuple or len(live_proof)!=2 or type(live_proof[0]) is not L.ProductionTransport:
            raise KernelError("settlement_authority_required")
        transport,response=live_proof
        transport._check_database(reservations)
        bound_a,bound_o=reservations._bound(prepared)
        attempt=reservations._attempt(a["order_id"])
        if (bound_a!=a or bound_o!=o or attempt is None or attempt["phase"]!="operation_bound"):
            raise KernelError("settlement_authority_required")
        raw=transport._verify(response,prepared,method="GET",operation=attempt["operation_id"],
                              claim_digest=attempt["claim_digest"])
        observation=P.observe_known_operation(reservations._view(attempt),prepared,raw)
        if (observation.status!="sbp_approved_candidate" or observation.candidate!=b
                or not attempt["claimed_at"]<=S._stamp(b.created_at)<=min(S._stamp(b.paid_at),S._stamp(b.approval_at))
                or not max(S._stamp(b.paid_at),S._stamp(b.approval_at))<=response.observed_at<=now):
            raise KernelError("settlement_authority_required")
    binding=b.receipt_binding()
    prior=connection.execute(f"SELECT * FROM {table} WHERE order_id=?",(a["order_id"],)).fetchone()
    evid=(a["firm_id"],a["request_digest"],b.expected.operation_id,b.payment_id,
          b.transaction_id,b.approval_id,binding)
    if prior is not None:
        saved=tuple(prior[k] for k in ("firm_id","request_digest","operation_id","payment_id",
                   "transaction_id","approval_id","financial_binding"))
        ledger=connection.execute("SELECT * FROM payments WHERE id=?",(prior["ledger_id"],)).fetchone()
        if (saved!=evid or ledger is None
                or (ledger["firm_id"],ledger["provider"],ledger["ext_id"],ledger["amount"],ledger["period_days"],
                    ledger["new_paid_until"])!=(a["firm_id"],"tochka",b.payment_id,o["amount"],30,prior["credited_until"])
                or (o["provider_payment_id"],o["credited_until"])!=(b.payment_id,prior["credited_until"])):
            raise KernelError("settlement_settlement_mismatch")
        return ("settled_replay",prior["credited_until"])
    # New credit is forbidden for complimentary/blocked owners, on
    # refund/review holds, or when any preexisting payment evidence exists.
    reservations._admit_firm(a)
    if (o["provider_payment_id"] is not None or o["provider_status"] is not None
            or o["credited_until"] is not None or o["refunded_amount"]!="0.00"
            or connection.execute("SELECT 1 FROM payment_review_holds WHERE firm_id=? AND resolved_at IS NULL",
                              (a["firm_id"],)).fetchone()):
        raise KernelError("settlement_order_not_settleable")
    if connection.execute(f"""SELECT 1 FROM {table} WHERE operation_id=? OR payment_id=? OR transaction_id=?
        OR approval_id=? OR financial_binding=?""",
        (b.expected.operation_id,b.payment_id,b.transaction_id,b.approval_id,binding)).fetchone():
        raise KernelError("settlement_evidence_collision")
    if connection.execute("SELECT 1 FROM payments WHERE provider='tochka' AND ext_id=?",(b.payment_id,)).fetchone():
        raise KernelError("settlement_evidence_collision")
    account=connection.execute("SELECT created_at,trial_until FROM personal_accounts WHERE id=?",(a["account_id"],)).fetchone()
    if (account is None or type(account["created_at"]) is not int or type(account["trial_until"]) is not int
            or account["created_at"]<0 or account["trial_until"]!=account["created_at"]+7*86400
            or now<account["created_at"]):
        raise KernelError("settlement_registration_invalid")
    firm=connection.execute("SELECT paid_until FROM firms WHERE id=?",(a["firm_id"],)).fetchone()
    prior_payment=connection.execute("SELECT 1 FROM payments WHERE firm_id=? LIMIT 1",(a["firm_id"],)).fetchone()
    end=moment
    if prior_payment is not None:
        try:
            old=datetime.strptime(firm["paid_until"],"%Y-%m-%d %H:%M:%S")
            if _iso(old)!=firm["paid_until"]:
                raise ValueError()
        except (TypeError,ValueError):
            raise KernelError("settlement_prior_term_invalid") from None
        end=max(moment,old)
    try:
        until=_iso(end+timedelta(days=30))
    except OverflowError:
        raise KernelError("invalid_fixture_time") from None
    ledger=connection.execute("""INSERT INTO payments(firm_id,provider,ext_id,amount,
        period_days,received_at,new_paid_until) VALUES(?,'tochka',?,?,30,?,?)""",
        (a["firm_id"],b.payment_id,amount_text(a["amount_minor"]),_iso(moment),until)).lastrowid
    changed=connection.execute("""UPDATE payment_orders SET provider_payment_id=?,provider_status='succeeded',
        credited_until=?,observed_at=? WHERE order_id=? AND provider_payment_id IS NULL
        AND credited_until IS NULL AND provider_status IS NULL AND refunded_amount='0.00'""",
        (b.payment_id,until,_iso(moment),a["order_id"])).rowcount
    if changed!=1:
        raise KernelError("settlement_order_changed")
    changed=connection.execute("UPDATE firms SET paid_until=? WHERE id=? AND status='active'",
                           (until,a["firm_id"])).rowcount
    if changed!=1:
        raise KernelError("settlement_firm_changed")
    connection.execute(f"""INSERT INTO {table}(order_id,firm_id,request_digest,operation_id,
        payment_id,transaction_id,approval_id,financial_binding,
        ledger_id,credited_until,settled_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (a["order_id"],*evid,ledger,until,now))
    return ("settled",until)
