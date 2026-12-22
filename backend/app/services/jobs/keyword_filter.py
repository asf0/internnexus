"""The SQL condition and ranking of a keyword search with boolean syntax.

``jobs.search_vector`` holds every field, told apart only by weight. Its GIN
index does not store weights: asked for "account" in the title, PostgreSQL
finds every row with the word anywhere, then loads each one's vector (several
KB, stored outside the row) just to look at the weight. That cost four times
as many reads as searching the plain word, in each of the three queries behind
a page.

So ``title:``, ``company:`` and ``location:`` are checked on vectors made from
the short columns themselves, and the index is only asked for the plain word.
A search of titles alone has its own index and needs neither.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Select, Text, and_, cast, func, literal_column, or_, select
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement, SQLCoreOperations

from app.models import Job
from app.services.jobs.query_parser import BooleanExpr, SearchTerm

Node = BooleanExpr | SearchTerm

# Words of a search. Text search stores "C++", "C#" and "F#" as the bare letter,
# so those are looked up as that exact word: the usual prefix match would turn
# them into "every word starting with c".
_WORD_RE = re.compile(r"(\w+)([+#]+(?!\w))?")

# Words of one search that are looked up; any after that are ignored. Every short
# prefix makes PostgreSQL collect a large part of the index in memory, and callers
# are anonymous.
MAX_SEARCH_WORDS = 10
_MAX_WORDS_PER_TERM = 5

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
# The expression of idx_jobs_title_words (migration 0027), which only serves
# conditions written exactly like it.
TITLE_WORDS = func.to_tsvector(literal_column("'english'"), Job.title)
_WEIGHTS = {field: weight for field, (weight, _) in _SHORT_FIELDS.items()} | {"description": "D"}


@dataclass(frozen=True)
class KeywordSearch:
    """The parts of a query that a keyword search contributes."""

    condition: ColumnElement[bool]
    rank: ColumnElement[float] | None
    # What a title must match to count as a title match; empty if no title can.
    title_tsquery: str


def search_words(text: str) -> list[tuple[str, str]]:
    """The words of ``text``, each with its trailing ``+`` or ``#``.

    PostgreSQL also splits at "_", "½", "²" and the like, which Python counts as
    part of a word: "b_c_d" is three lookups, not one.
    """
    separated = re.sub(r"\w", lambda char: char[0] if char[0].isalpha() or char[0].isdecimal() else " ", text.lower())
    return _WORD_RE.findall(separated)


def tsquery_word(word: str, symbol: str, weight: str = "") -> str:
    flags = weight if symbol else f"*{weight}"
    return f"{word}:{flags}" if flags else word


def build_tsquery(node: Node, *, fields: bool = True, phrases: bool = True) -> str:
    """The search as one PostgreSQL tsquery.

    The index of ``search_vector`` cannot check fields or the order of words in a
    phrase. Without both, asking it never loads a stored vector.
    """
    if isinstance(node, SearchTerm):
        words = search_words(node.value)[:_MAX_WORDS_PER_TERM]
        weight = _WEIGHTS.get(node.field or "", "") if fields else ""
        if not node.is_exact:
            return " & ".join(tsquery_word(word, symbol, weight) for word, symbol in words)
        operator = " <-> " if phrases else " & "
        return f"({operator.join(f'{word}:{weight}' if weight else word for word, _ in words)})" if words else ""

    parts = [part for term in node.terms if (part := build_tsquery(term, fields=fields, phrases=phrases))]
    if not parts:
        return ""
    if node.operator == "NOT":
        return f"!({parts[0]})"
    return f"({(' & ' if node.operator == 'AND' else ' | ').join(parts)})"


def plain_search(tsquery: str) -> KeywordSearch:
    """A search without fields: ``tsquery`` on everything."""
    return KeywordSearch(
        condition=_matches(Job.search_vector, tsquery),
        rank=func.ts_rank_cd(Job.search_vector, _to_tsquery(tsquery)),
        title_tsquery=tsquery,
    )


def keyword_filter(expression: Node) -> KeywordSearch | None:
    """A parsed search, or None if it contains no word.

    Condition and rank equal those of ``build_tsquery(expression)`` on ``search_vector``, for
    the first ``MAX_SEARCH_WORDS`` words.
    """
    limited = _first_words(expression)
    if limited is None or not (search := build_tsquery(limited)):
        return None
    condition, rank = _condition_and_rank(limited, search)
    return KeywordSearch(condition, rank, _title_tsquery(limited))


def _condition_and_rank(expression: Node, search: str) -> tuple[ColumnElement[bool], ColumnElement[float]]:
    # The terms that must all hold, split by where they can be checked.
    required = [term for term in _conjuncts(expression) if build_tsquery(term)]
    short = [term for term in required if _is_short(term)]
    rest = [term for term in required if not _is_short(term)]
    if not short:
        return _matches(Job.search_vector, search), func.ts_rank_cd(Job.search_vector, _to_tsquery(search))

    short_node = BooleanExpr("AND", short)
    short_vector = _short_vector(_fields(short_node))
    if not rest and _fields(short_node) == {"title"}:
        rank = func.ts_rank_cd(short_vector, _to_tsquery(search))
        return _matches(TITLE_WORDS, build_tsquery(short_node, fields=False)), rank

    short_search = build_tsquery(short_node)
    # Nothing but stop words matches nothing; said first, it saves looking.
    conditions = [_has_words(search)]
    # The index finds the words that must be present. Absent ones only narrow that down.
    present = [term for term in short if not _is_negation(term)]
    if candidates := build_tsquery(BooleanExpr("AND", present), fields=False, phrases=False):
        conditions.append(_matches_unless_empty(Job.search_vector, candidates))
    conditions.append(_matches_unless_empty(short_vector, short_search))
    if not rest:
        return and_(*conditions), func.ts_rank_cd(short_vector, _to_tsquery(search))

    conditions.append(_matches_unless_empty(Job.search_vector, build_tsquery(BooleanExpr("AND", rest))))
    return and_(*conditions), func.ts_rank_cd(Job.search_vector, _to_tsquery(search))


def title_matches(tsquery: str) -> Select[UUID]:
    """The ids of the jobs whose title matches."""
    # An alias of its own: this is joined to a query on jobs.
    titled = aliased(Job)
    words = func.to_tsvector(literal_column("'english'"), titled.title)
    return select(titled.id).where(_matches(words, tsquery))


def _title_tsquery(node: Node) -> str:
    """The part of a search that a title alone can satisfy.

    Words of other fields and words that must be absent have no say in it.
    """
    if isinstance(node, SearchTerm):
        return build_tsquery(node, fields=False) if node.field in (None, "title") else ""
    if node.operator == "NOT":
        return ""
    parts = [part for term in node.terms if (part := _title_tsquery(term))]
    return f"({(' & ' if node.operator == 'AND' else ' | ').join(parts)})" if parts else ""


def _first_words(node: Node) -> Node | None:
    """``node`` up to the first term that would pass ``MAX_SEARCH_WORDS``, or None if nothing is left."""
    left = MAX_SEARCH_WORDS

    def keep(node: Node) -> Node | None:
        nonlocal left
        if isinstance(node, SearchTerm):
            words = len(search_words(node.value)[:_MAX_WORDS_PER_TERM])
            # Whole terms only: half a phrase is a different search. Nothing after it either.
            left = left - words if words <= left else -1
            return node if left >= 0 else None
        terms = [kept for term in node.terms if (kept := keep(term)) is not None]
        return BooleanExpr(node.operator, terms) if terms else None

    return keep(node)


def _conjuncts(node: Node) -> list[Node]:
    if isinstance(node, BooleanExpr) and node.operator == "AND":
        return [conjunct for term in node.terms for conjunct in _conjuncts(term)]
    return [node]


def _fields(node: Node) -> set[str | None]:
    if isinstance(node, SearchTerm):
        return {node.field}
    return {field for term in node.terms for field in _fields(term)}


def _is_short(node: Node) -> bool:
    """Whether to check ``node``, one of the terms that must hold, on the short columns.

    Not if it reaches beyond them ("title:nurse OR python"). Nor if it is a choice
    involving an absent word ("(title:nurse NOT title:senior) OR title:clerk"):
    no word is sure to be present then, so the index would have nothing to find.
    """
    if not _fields(node) <= _SHORT_FIELDS.keys():
        return False
    return _is_negation(node) or not _has_negation(node)


def _is_negation(node: Node) -> bool:
    return isinstance(node, BooleanExpr) and node.operator == "NOT"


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


def _has_negation(node: Node) -> bool:
    return isinstance(node, BooleanExpr) and (_is_negation(node) or any(map(_has_negation, node.terms)))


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
