"""Manual KAD search controller: explicit tickets and confirmation, no Qt/DB."""
from dataclasses import dataclass, field
from threading import Event

from . import kad_search as KS


@dataclass(frozen=True)
class SearchTicket:
    generation: int
    query: KS.CaseSearchQuery
    cancel: Event = field(default_factory=Event, repr=False, compare=False)


@dataclass(frozen=True)
class SearchReview:
    status: str
    match: KS.CaseSearchMatch | None = None


class ManualKadSearchController:
    """Main-thread state. The worker receives only one validated query and cancel flag."""
    def __init__(self):
        self._generation = 0
        self._pending = None
        self._review = None

    def begin(self, value):
        if self._pending is not None:
            return None
        query = KS.parse_query(value)
        if query is None:
            return None
        self._generation += 1
        self._review = None
        self._pending = SearchTicket(self._generation,query)
        return self._pending

    def cancel(self):
        if self._pending is not None:
            self._pending.cancel.set()
        self._generation += 1
        self._pending = self._review = None

    @staticmethod
    def _same_number(query, candidate):
        parsed=KS.parse_query(candidate)
        if parsed is None or not parsed.full_year:
            return False
        if query.full_year:
            return parsed.number==query.number
        a,y=query.number.rsplit("/",1)
        b,yy=parsed.number.rsplit("/",1)
        return a==b and yy[-2:]==y

    def complete(self, ticket, result, current_text):
        if ticket is not self._pending:
            return SearchReview("stale")
        self._pending=None
        self._review=None
        if ticket.cancel.is_set() or KS.parse_query(current_text)!=ticket.query:
            return SearchReview("stale")
        if not isinstance(result,KS.CaseSearchResult):
            return SearchReview("unavailable")
        if result.status not in ("match","needs_confirmation"):
            return SearchReview(result.status)
        if len(result.matches)!=1:
            return SearchReview("ambiguous")
        match=result.matches[0]
        if (not self._same_number(ticket.query,match.number) or
                KS.official_card_url(match.url)!=match.url or
                (ticket.query.full_year!=(result.status=="match"))):
            return SearchReview("unconfirmed")
        self._review=(ticket,match)
        return SearchReview("confirm",match)

    def confirm(self,ticket,current_text):
        """Call only after an affirmative explicit user action; no saving/fetching."""
        review=self._review
        self._review=None
        if (review is None or review[0] is not ticket or ticket.cancel.is_set() or
                KS.parse_query(current_text)!=ticket.query):
            return None
        match=review[1]
        return {"number":match.number,"url":match.url}

    def reject(self,ticket):
        if self._review is not None and self._review[0] is ticket:
            self._review=None
