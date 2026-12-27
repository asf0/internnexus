"""Property-based tests for search parser using Hypothesis."""

from hypothesis import given, strategies as st, settings
from app.services.jobs.query_parser import (
    parse_search_query,
    extract_search_terms,
    has_field_restriction,
    SearchLexer,
)

_RESERVED_BOOLEAN_OPERATORS = frozenset({"and", "or", "not"})
_BOOLEAN_OPERAND = st.text(
    alphabet=st.characters(whitelist_categories=("L",)),
    min_size=3,
    max_size=15,
).filter(lambda value: value.casefold() not in _RESERVED_BOOLEAN_OPERATORS)


class TestSearchParserProperties:
    """Property-based tests for search parser."""

    @given(st.text(min_size=1, max_size=100))
    @settings(max_examples=100)
    def test_parse_never_crashes(self, query):
        """Test that any input doesn't crash the parser."""
        # Act
        result = parse_search_query(query)

        # Assert - should not raise exception
        assert result is not None
        assert isinstance(result.is_boolean, bool)
        assert result.original_query == query

    @given(st.lists(_BOOLEAN_OPERAND, min_size=1, max_size=5))
    @settings(max_examples=50)
    def test_simple_terms_concatenation(self, terms):
        """Test that simple terms are parsed correctly."""
        query = " ".join(terms)

        result = parse_search_query(query)

        assert result.is_boolean is False
        assert result.simple_terms == terms

    @given(
        st.text(
            alphabet=st.characters(whitelist_categories=("L", "N")),
            min_size=1,
            max_size=20,
        ).filter(lambda value: value.casefold() not in _RESERVED_BOOLEAN_OPERATORS)
    )
    @settings(max_examples=50)
    def test_single_word_parsing(self, word):
        """Test that single words are parsed correctly."""
        result = parse_search_query(word)

        assert result.is_boolean is False
        assert result.simple_terms == [word]

    @given(
        _BOOLEAN_OPERAND,
        _BOOLEAN_OPERAND,
    )
    @settings(max_examples=50)
    def test_and_operator_parsing(self, term1, term2):
        """Test that AND operator is recognized."""
        # Arrange
        query = f"{term1} AND {term2}"

        # Act
        result = parse_search_query(query)

        # Assert
        assert result.is_boolean is True
        assert result.expression is not None

    @given(
        _BOOLEAN_OPERAND,
        _BOOLEAN_OPERAND,
    )
    @settings(max_examples=50)
    def test_or_operator_parsing(self, term1, term2):
        """Test that OR operator is recognized."""
        # Arrange
        query = f"{term1} OR {term2}"

        # Act
        result = parse_search_query(query)

        # Assert
        assert result.is_boolean is True
        assert result.expression is not None

    @given(_BOOLEAN_OPERAND)
    @settings(max_examples=30)
    def test_not_operator_parsing(self, term):
        """Test that NOT operator is recognized."""
        # Arrange
        query = f"NOT {term}"

        # Act
        result = parse_search_query(query)

        # Assert
        assert result.is_boolean is True

    @given(st.text(alphabet=st.characters(whitelist_categories=("L", "N")), min_size=3, max_size=20))
    @settings(max_examples=30)
    def test_quoted_phrase_parsing(self, phrase):
        """Test that quoted phrases are parsed correctly."""
        # Arrange
        query = f'"{phrase}"'

        # Act
        result = parse_search_query(query)

        # Assert
        assert result.is_boolean is True

    @given(
        st.sampled_from(["title", "company", "location", "description"]),
        st.text(alphabet=st.characters(whitelist_categories=("L", "N")), min_size=3, max_size=20),
    )
    @settings(max_examples=50)
    def test_field_restriction_parsing(self, field, value):
        """Test that field restrictions are parsed correctly."""
        # Arrange
        query = f"{field}:{value}"

        # Act
        result = parse_search_query(query)
        has_field = has_field_restriction(result, field)

        # Assert
        assert result.is_boolean is True
        assert has_field is True

    @given(st.text(min_size=1, max_size=50))
    @settings(max_examples=50)
    def test_extract_terms_never_crashes(self, query):
        """Test that extract_search_terms never crashes."""
        # Arrange
        parsed = parse_search_query(query)

        # Act
        terms = extract_search_terms(parsed)

        # Assert
        assert isinstance(terms, list)
        assert all(isinstance(term, str) for term in terms)

    @given(st.text(min_size=0, max_size=200))
    @settings(max_examples=50)
    def test_lexer_never_crashes(self, query):
        """Test that lexer never crashes."""
        lexer = SearchLexer(query)

        assert len(lexer.tokens) >= 1  # At least EOF token
        assert lexer.tokens[-1].value == ""  # Last token is EOF

    @given(st.lists(st.text(min_size=1, max_size=10), min_size=0, max_size=3))
    @settings(max_examples=30)
    def test_empty_and_short_queries(self, terms):
        """Test handling of empty and very short queries."""
        query = " ".join(terms)

        result = parse_search_query(query)

        assert result is not None
        if not query.strip():
            assert result.is_boolean is False
