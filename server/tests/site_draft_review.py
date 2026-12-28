"""Local synthetic review of the pinned draft head. JSON bytes only."""
import json

import site_draft_registry as registry


def _reference(version):
    return {"generation": version.receipt.generation, "revision": version.receipt.revision}


def _fields(content):
    for key in ("billing_revision", "windows_download"):
        yield (key,), content[key]
    for group in ("texts", "screens"):
        for key, value in content[group].items():
            yield (group, key), value
    yield ("news_order",), [item["id"] for item in content["news"]]
    for item in content["news"]:
        yield ("news", item["id"]), item


def export_review(store, grant, expected):
    """Compare with the preceding saved draft, never a live or published version.

    The caller passes the receipt selected from the trusted registry history.
    Historical descriptors are evidence of past content only. All assets actually
    referenced by the selected draft must still match the current catalog.
    """
    with store._access(grant, "read") as (_, _, history, _):
        if (not history or type(expected) is not registry.Receipt
                or type(expected.generation) is not int
                or not registry._hex(expected.revision) or not registry._hex(expected.receipt_id)
                or expected != history[-1].receipt):
            raise ValueError("draft head changed or missing")
        selected = history[-1]
        draft, _ = registry._restore(selected.canonical)
        if registry._preview(draft, store.adapter.catalog()) != (selected.canonical, expected.revision):
            raise ValueError("preview changed")

        content = json.loads(selected.canonical)
        previous, changes = None, []
        if len(history) > 1:
            previous = _reference(history[-2])
            old = dict(_fields(json.loads(history[-2].canonical)))
            new = dict(_fields(content))
            changes = [{"path": path, "before": old.get(path), "after": new.get(path)}
                       for path in sorted(old.keys() | new.keys()) if old.get(path) != new.get(path)]
        return registry._encode({"kind": "synthetic-draft-review", "schema": 1,
                                 "selected": _reference(selected), "previous": previous,
                                 "content": content, "changes": changes})
