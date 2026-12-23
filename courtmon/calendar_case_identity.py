"""Exact local case routing for calendar selections, without Qt or IO."""
def case_identity(row):
    """Snapshot identity for a local case (not a globally permanent ID)."""
    if row is None:
        return None
    keys=row.keys()
    if ("id" not in keys or type(row["id"]) is not int or not 1<=row["id"]<=2**63-1
            or "created_at" not in keys or not isinstance(row["created_at"],str) or not row["created_at"]):
        return None
    return tuple(row[k] if k in keys else None for k in (
        "id","created_at","court_id","number","uid","url"))


def exact_case_id(db,ref,identity):
    if (not isinstance(ref,str) or not ref.isascii() or not ref.isdigit() or
            len(ref)>19 or ref.startswith("0") or identity is None):
        return None
    cid=int(ref)
    if not 1<=cid<=2**63-1:
        return None
    row=db.case(cid)
    return cid if row is not None and type(row["id"]) is int and row["id"]==cid and case_identity(row)==identity else None


