"""Field-scoped searches must return exactly what the weighted full-text query returned.

``title:x`` used to be one ``search_vector @@ 'x:*A'``, correct but slow. The
condition is now built from cheaper parts; this compares both, matches and
ranks, for many queries over a corpus where every word appears in every field.
"""

from __future__ import annotations

import itertools
import random
import re
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import func, insert, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Job, JobSource
from app.services.jobs.keyword_filter import MAX_SEARCH_WORDS
from app.services.jobs.query_parser import BooleanExpr, SearchTerm, parse_search_query
from app.services.jobs.search import JobSearchParams, JobSearchService

pytestmark = pytest.mark.integration

WORDS = ["nurse", "nursing", "accountant", "accounts", "C++", "C#", "python", "the", "not", "Berlin", "united", "full-stack"]
COUNTRIES = ["Germany", "United States", "United Kingdom", "India", None]


def _corpus() -> list[dict]:
    rng = random.Random(7)

    def words(low: int, high: int) -> str:
        return " ".join(rng.choices(WORDS, k=rng.randint(low, high)))

    return [
        {
            "id": uuid4(),
            "fingerprint": f"equivalence-{uuid4()}",
            "source": JobSource.greenhouse,
            "title": words(1, 3),
            "company": words(1, 2),
            "location": words(0, 2),
            "city": rng.choice(["Berlin", "Bengaluru", None]),
            "state": rng.choice(["Berlin", "Karnataka", None]),
            "country": rng.choice(COUNTRIES),
            "apply_url": "https://example.com/apply",
            "description_text": words(0, 6),
            "is_active": True,
            "posted_at": datetime.now(timezone.utc),
        }
        for _ in range(400)
    ]


HAND_WRITTEN = [
    "title:nurse",
    "TITLE:Nurse",
    "title:account",
    "company:python",
    "location:berlin",
    "location:usa",  # only from the country's search terms
    "location:emea",  # only from its region
    'location:"berlin berlin"',  # a phrase running from location into city
    'title:"accountant nurse"',
    'title:"the nurse"',
    "title:C++",
    "title:C#",
    "title:full-stack",
    "title:nurse title:python",
    "title:nurse company:python",
    "title:nurse location:germany",
    "title:nurse python",
    "python title:nurse accounts",
    "title:(nurse OR python)",
    "title:(nurse python)",
    "title:nurse OR company:nurse",
    "title:nurse OR python",
    "(title:nurse OR python) berlin",
    "(title:nurse python) berlin",
    "title:nurse NOT title:python",
    "python NOT title:nurse",
    "title:nurse NOT python",
    "NOT title:nurse",
    "NOT title:nurse NOT company:python",
    "NOT (title:nurse python)",
    "NOT (title:nurse OR python)",
    "description:nurse",
    "title:nurse description:nurse",
    "nosuchfield:nurse title:python",
    # "the" and "not" are stop words: PostgreSQL drops them from the query.
    "title:the",
    "title:the nurse",
    "the title:nurse",
    "title:the title:nurse",
    "title:the the",
    "title:the NOT title:nurse",
    "title:the NOT nurse",
    "NOT title:the",
    "nurse NOT title:the",
    "(title:the NOT title:nurse) OR title:python",
    "title:nurse OR (title:the NOT title:python)",
    "title:++",
    "title:++ nurse",
]


def _generated() -> list[str]:
    """Random nestings of fields, phrases, groups and operators."""
    rng = random.Random(11)

    def term() -> str:
        field = rng.choice(["", "", "title:", "title:", "company:", "location:", "description:"])
        word = rng.choice(WORDS)
        return f'{field}"{word} {rng.choice(WORDS)}"' if rng.random() < 0.2 else f"{field}{word}"

    def expression(depth: int) -> str:
        if depth == 0 or rng.random() < 0.3:
            return term()
        left, right = expression(depth - 1), expression(depth - 1)
        return rng.choice(
            [f"({left} {right})", f"({left} AND {right})", f"({left} OR {right})", f"({left} NOT {right})", f"NOT ({left})"]
        )

    return [query for query in (expression(3) for _ in range(400)) if len(query) <= 100][:200]


def _weighted_tsquery(node: BooleanExpr | SearchTerm) -> str:
    """The reference: the whole search as one weighted tsquery."""
    if isinstance(node, SearchTerm):
        weight = {"title": "A", "company": "B", "location": "C", "description": "D"}.get(node.field or "", "")
        words = re.findall(r"(\w+)([+#]+(?!\w))?", node.value.lower())[:5]
        if node.is_exact:
            return "(" + " <-> ".join(f"{word}:{weight}" if weight else word for word, _ in words) + ")" if words else ""
        flags = [weight if symbol else f"*{weight}" for _, symbol in words]
        return " & ".join(f"{word}:{flag}" if flag else word for (word, _), flag in zip(words, flags, strict=True))
    parts = [part for part in map(_weighted_tsquery, node.terms) if part]
    if not parts:
        return ""
    if node.operator == "NOT":
        return f"!({parts[0]})"
    return "(" + (" & " if node.operator == "AND" else " | ").join(parts) + ")"


@pytest.fixture
async def corpus(db_session: AsyncSession) -> AsyncSession:
    await db_session.execute(insert(Job), _corpus())
    return db_session


async def test_matches_and_ranks_are_those_of_the_weighted_query(corpus: AsyncSession) -> None:
    service = JobSearchService()
    ours = Job.fingerprint.like("equivalence-%")
    nonempty = 0
    for search in itertools.chain(HAND_WRITTEN, _generated()):
        parsed = parse_search_query(search)
        if not parsed.is_boolean or not parsed.expression or not (reference := _weighted_tsquery(parsed.expression)):
            continue
        query = func.to_tsquery("english", reference)
        expected = await corpus.execute(
            select(Job.id, func.ts_rank_cd(Job.search_vector, query)).where(ours, Job.search_vector.op("@@")(query))
        )

        stmt, _ = service.build_filtered_stmt(JobSearchParams(search=search, posted_within="all"))
        rank = stmt._order_by_clauses[0].element  # ORDER BY <rank> DESC, id
        actual = await corpus.execute(stmt.where(ours).order_by(None).with_only_columns(Job.id, rank))

        matches = dict(expected.tuples().all())
        assert dict(actual.tuples().all()) == matches, search
        nonempty += 0 < len(matches) < 400
    assert nonempty > 100  # the comparison is not between empty (or full) sets


def _sql(search: str) -> str:
    stmt, _ = JobSearchService().build_filtered_stmt(JobSearchParams(search=search))
    compiled = stmt.compile(dialect=postgresql.dialect())
    return str(compiled) % {name: repr(value) for name, value in compiled.params.items()}


@pytest.mark.parametrize(
    "search",
    ["title:nurse", "company:acme", "location:berlin", "title:(nurse OR clerk) location:usa"],
)
def test_a_scoped_search_never_reads_the_full_vector_for_its_field(search: str) -> None:
    """Weights are not in the GIN index: a weighted term makes PostgreSQL load every candidate's vector."""
    assert not re.search(r"jobs\.search_vector (@@|, )[^)]*'[^']*:\*[ABC]", _sql(search))
    assert "ts_rank_cd(jobs.search_vector" not in _sql(search)


def test_a_mixed_search_keeps_the_field_out_of_the_full_vector_condition() -> None:
    where = _sql("title:engineer python").split("WHERE", 1)[1].split("ORDER BY", 1)[0]
    searched = re.findall(r"jobs\.search_vector @@ to_tsquery\('english'::REGCONFIG, '([^']*)'", where)
    assert searched == ["(engineer:*)", "(python:*)"]


def test_a_scoped_phrase_asks_the_index_for_its_words_only() -> None:
    """Checking a phrase on ``search_vector`` loads it: word positions are not in the index either."""
    where = _sql('title:"software engineer" python').split("WHERE", 1)[1].split("ORDER BY", 1)[0]
    assert re.findall(r"jobs\.search_vector @@ to_tsquery\('english'::REGCONFIG, '([^']*)'", where) == [
        "((software & engineer))",
        "(python:*)",
    ]


@pytest.mark.parametrize("search", ["title:it", "location:it"])
async def test_a_field_search_of_only_stop_words_reads_nothing(corpus: AsyncSession, search: str) -> None:
    """ "title:it" matches nothing, and must not look at every job to find that out."""
    compiled = (
        JobSearchService()
        .build_filtered_stmt(JobSearchParams(search=search))[0]
        .with_only_columns(Job.id)
        .compile(dialect=postgresql.asyncpg.dialect())
    )
    arguments = tuple(compiled.params[name] for name in compiled.positiontup)
    connection = await corpus.connection()
    plan = (await connection.exec_driver_sql(f"EXPLAIN {compiled}", arguments)).scalars().all()

    # Either refused outright, or left to the title index, which has no entry for it.
    assert any("One-Time Filter: false" in line or "idx_jobs_title_words" in line for line in plan), plan


def test_alternatives_with_a_negation_stay_on_the_index() -> None:
    """Short columns cannot offer the index any candidates for these; the weighted query can."""
    where = _sql("(title:nurse NOT title:senior) OR title:physician").split("WHERE", 1)[1]
    assert "to_tsvector" not in where
    assert "jobs.search_vector @@ to_tsquery('english'::REGCONFIG, '((nurse:*A & !(senior:*A)) | (physician:*A))'" in where


@pytest.mark.parametrize("template", ["{}", "title:{}", "title:{} OR {}", '"{}" OR {}', "NOT {}"])
async def test_postgres_never_looks_up_more_than_the_word_limit(engine, template) -> None:
    """Counted by PostgreSQL itself, which splits words where Python does not."""
    glued = "_".join("bcdefghjklmnopqruvwxyz0123456789")
    params = JobSearchParams(search=template.format(glued, "½".join("bcdefghjklmnopqr")))
    statement, _ = JobSearchService(cache=None).build_filtered_stmt(params)
    queries = [
        value
        for value in statement.compile(dialect=postgresql.dialect()).params.values()
        if isinstance(value, str) and re.search(r":\*|&|\||<->", value)
    ]
    assert queries
    async with engine.connect() as connection:
        for query in queries:
            words = await connection.scalar(select(func.numnode(func.to_tsquery("simple", query))))
            assert words <= 2 * MAX_SEARCH_WORDS  # n words, n - 1 operators, one NOT
