# Registry blank filter

Only normalized empty text bypasses construction of the search haystack. The existing text search, field order, cross-field matching, groups, case normalization, category/state filtering, and synchronous refresh behavior remain unchanged. No debounce, cache, database or Qt model changes are included.

Synthetic regression checks exact matching against the preceding implementation and counts search field reads for 170 and 500 rows: 1,530/4,500 before, zero after (blank filter only). This is not a measurement of overall GUI speed: table cells and all other derived computations remain unchanged.
