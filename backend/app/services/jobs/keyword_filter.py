"""The SQL condition and ranking of a keyword search with boolean syntax.

``jobs.search_vector`` holds every field, told apart only by weight. Its GIN
index does not store weights: asked for "account" in the title, PostgreSQL
finds every row with the word anywhere, then loads each one's vector (several
KB, stored outside the row) just to look at the weight. That cost four times
as many reads as searching the plain word, in each of the three queries behind
a page.

So ``title:``, ``company:`` and ``location:`` are checked on vectors made from
the short columns themselves, and the index is only asked for the plain word.
"""

from __future__ import annotations

import re

from sqlalchemy import Text, and_, cast, func, literal_column, or_
from sqlalchemy.sql.elements import ColumnElement, SQLCoreOperations

from app.models import Job
from app.services.jobs.query_parser import BooleanExpr, SearchTerm

Node = BooleanExpr | SearchTerm

# Words of a search. Text search stores "C++", "C#" and "F#" as the bare letter,
# so those are looked up as that exact word: the usual prefix match would turn
# them into "every word starting with c".
SEARCH_WORD_RE = re.compile(r"(\w+)([+#]+(?!\w))?")

# What update_job_search_vector (migration 0005) puts into jobs.search_vector
# under each weight, in its order. Descriptions (D) are too long to parse per
# row, so ``description:`` stays on the stored vector.
_SHORT_FIELDS: dict[str, tuple[str, tuple[SQLCoreOperations, ...]]] = {
    "title": ("A", (Job.title,)),
    "company": ("B", (Job.company,)),
    "location": (
        "C",
        (
            Job.location,
            Job.city,
            Job.state,
            func.get_country_search_terms(Job.country),
            func.get_region_from_country(Job.country),
        ),
    ),
}
_WEIGHTS = {field: weight for field, (weight, _) in _SHORT_FIELDS.items()} | {"description": "D"}


def tsquery_word(word: str, symbol: str, weight: str = "") -> str:
    flags = weight if symbol else f"*{weight}"
    return f"{word}:{flags}" if flags else word


def build_tsquery(node: Node, *, index_only: bool = False) -> str:
    """The search as one PostgreSQL tsquery.

    ``index_only`` leaves out what the GIN index cannot check, so that asking it
    never loads a stored vector: fields, and the order of words in a phrase.
    """
    if isinstance(node, SearchTerm):
        words = SEARCH_WORD_RE.findall(node.value.lower())[:5]
        weight = "" if index_only else _WEIGHTS.get(node.field or "", "")
        if not node.is_exact:
            return " & ".join(tsquery_word(word, symbol, weight) for word, symbol in words)
        operator = " & " if index_only else " <-> "
        return f"({operator.join(f'{word}:{weight}' if weight else word for word, _ in words)})" if words else ""

    parts = [part for term in node.terms if (part := build_tsquery(term, index_only=index_only))]
    if not parts:
        return ""
    if node.operator == "NOT":
        return f"!({parts[0]})"
    return f"({(' & ' if node.operator == 'AND' else ' | ').join(parts)})"


def keyword_filter(expression: Node) -> tuple[ColumnElement[bool], ColumnElement[float]] | None:
    """The condition and rank of a parsed search, or None if it contains no word.

    Both equal those of ``build_tsquery(expression)`` on ``search_vector``.
    """
    search = build_tsquery(expression)
    if not search:
        return None
    # The terms that must all hold, split by where they can be checked. One that
    # mixes both kinds ("title:nurse OR python") is checked on the stored vector.
    required = [term for term in _conjuncts(expression) if build_tsquery(term)]
    short = [term for term in required if _is_short(term)]
    rest = [term for term in required if not _is_short(term)]
    if not short:
        return _matches(Job.search_vector, search), func.ts_rank_cd(Job.search_vector, _to_tsquery(search))

    short_node = BooleanExpr("AND", short)
    short_vector = _short_vector(_fields(short_node))
    short_search = build_tsquery(short_node)
    conditions = []
    if candidates := _candidate_tsquery(short_node):
        conditions.append(_matches_unless_empty(Job.search_vector, candidates))
    if not rest:
        conditions.append(_matches(short_vector, short_search))
        return and_(*conditions), func.ts_rank_cd(short_vector, _to_tsquery(search))

    conditions.append(_matches_unless_empty(short_vector, short_search))
    conditions.append(_matches_unless_empty(Job.search_vector, build_tsquery(BooleanExpr("AND", rest))))
    conditions.append(_has_words(search))
    return and_(*conditions), func.ts_rank_cd(Job.search_vector, _to_tsquery(search))


def _conjuncts(node: Node) -> list[Node]:
    if isinstance(node, BooleanExpr) and node.operator == "AND":
        return [conjunct for term in node.terms for conjunct in _conjuncts(term)]
    return [node]


def _fields(node: Node) -> set[str | None]:
    if isinstance(node, SearchTerm):
        return {node.field}
    return {field for term in node.terms for field in _fields(term)}


def _is_short(node: Node) -> bool:
    return _fields(node) <= _SHORT_FIELDS.keys()


def _short_vector(fields: set[str | None]) -> ColumnElement:
    """The part of ``search_vector`` from the first to the last of ``fields``.

    Fields in between are kept: the rank depends on the distance between words.
    """
    order = list(_SHORT_FIELDS)
    used = [index for index, field in enumerate(order) if field in fields]
    vector: ColumnElement | None = None
    for field in order[used[0] : used[-1] + 1]:
        weight, columns = _SHORT_FIELDS[field]
        for column in columns:
            words = func.to_tsvector(literal_column("'english'"), func.coalesce(cast(column, Text), ""))
            part = func.setweight(words, literal_column(f"'{weight}'"))
            vector = part if vector is None else vector.op("||")(part)
    assert vector is not None
    return vector


def _candidate_tsquery(node: Node) -> str:
    """A tsquery the index can answer and every match of ``node`` satisfies; empty if there is none to offer.

    The words that must be absent are left out of a conjunction. An alternative
    that has any offers nothing: a job may match through their absence alone.
    """
    if isinstance(node, SearchTerm):
        return build_tsquery(node, index_only=True)
    if node.operator == "AND":
        parts = [part for term in node.terms if (part := _candidate_tsquery(term))]
        return f"({' & '.join(parts)})" if parts else ""
    if node.operator == "NOT" or _has_negation(node):
        return ""
    return build_tsquery(node, index_only=True)


def _has_negation(node: Node) -> bool:
    return isinstance(node, BooleanExpr) and (node.operator == "NOT" or any(map(_has_negation, node.terms)))


def _to_tsquery(search: str) -> ColumnElement:
    return func.to_tsquery("english", search)


def _matches(vector: SQLCoreOperations, search: str) -> ColumnElement[bool]:
    return vector.op("@@", is_comparison=True)(_to_tsquery(search))


def _has_words(search: str) -> ColumnElement[bool]:
    """False if ``search`` is only stop words, which PostgreSQL drops from a query."""
    return func.numnode(_to_tsquery(search)) > 0


def _matches_unless_empty(vector: SQLCoreOperations, search: str) -> ColumnElement[bool]:
    """``_matches``, but no restriction if ``search`` is only stop words, as within one tsquery.

    The planner evaluates the first part, so the index stays usable.
    """
    return or_(~_has_words(search), _matches(vector, search))
