# Commercial registry money summary batch

Source d18af2f: default `calc236.totals` used SELECT DISTINCT money case IDs, one item SELECT per money case, then grouped receipts. For 170 or 500 money-bearing cases with fixed amounts this is 172/502 SELECTs; the UI calls this on each registry refresh. Legal calculation itself and rates/production-calendar setting reads remain unchanged.

New default path streams one ordered money-row query grouped by case. Same per-case status DESC/id calculation order, same public reducer, exact original DISTINCT case-id folding order and rounding. Only per-case computed totals are retained, not source rows, notes, or a persistent cache. active_only=True retains its old case lookup/filter path. Receipt-only cases, archives in default view, unknown kinds, excluded entries, manual values, interest and their precision preserved; no case limit or DB migration.

Synthetic tests compare full output and case ordering to exact original algorithm at 170/500 cases, trace N+2→3 SELECTs (fixed items; already existing rate/calendar reads not included), no writes. Separate legal-fixture comparisons include workdays, Article236, manual interest, active-only and receipt-only. Times printed only for this local component, not whole registry. No user DB.
