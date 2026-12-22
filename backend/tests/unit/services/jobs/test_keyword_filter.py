"""How much one anonymous search may ask of the text index."""

import re

import pytest
from sqlalchemy.dialects import postgresql

from app.services.jobs.keyword_filter import MAX_SEARCH_WORDS, keyword_filter, search_words
from app.services.jobs.query_parser import parse_search_query


def _searched_words(search: str) -> list[str]:
    """The distinct words that reach PostgreSQL, in order."""
    expression = parse_search_query(search).expression
    assert expression is not None
    result = keyword_filter(expression)
    assert result is not None
    params = result.condition.compile(dialect=postgresql.dialect()).params.values()
    words = [word for value in params if isinstance(value, str) and value != "english" for word in re.findall(r"\w+(?=:|\b)", re.sub(r":\*?[A-D]*", "", value))]
    return list(dict.fromkeys(words))


@pytest.mark.parametrize(
    "template",
    ["{} OR ", "{} ", "title:{} ", "title:{} OR ", "NOT {} "],
)
def test_a_boolean_search_stops_after_the_word_limit(template):
    # Quoted first word: makes every variant a boolean search.
    search = '"w0" ' + "".join(template.format(f"w{i}") for i in range(1, 30))
    search = search.removesuffix("OR ").strip()

    assert _searched_words(search) == [f"w{i}" for i in range(MAX_SEARCH_WORDS)]


def test_a_phrase_past_the_limit_is_dropped_whole():
    search = " OR ".join(f"w{i}" for i in range(8)) + ' OR "senior staff engineer" OR nurse'

    assert _searched_words(search) == [f"w{i}" for i in range(8)]


def test_ordinary_searches_are_untouched():
    assert _searched_words('title:"software engineer" (python OR java) NOT senior') == [
        "software",
        "engineer",
        "python",
        "java",
        "senior",
    ]


@pytest.mark.parametrize("glue", ["_", "½", "²", "-", "."])
def test_glued_words_count_one_by_one(glue):
    """PostgreSQL splits "b_c_d" into three lookups, so it must not pass for one word."""
    glued = glue.join("bcdefghjklmnopqr")

    assert [word for word, _ in search_words(f"x {glued}")] == ["x", *"bcdefghjklmnopqr"]
    assert len(_searched_words(f"title:{glued} OR {glued} OR nurse")) <= MAX_SEARCH_WORDS
