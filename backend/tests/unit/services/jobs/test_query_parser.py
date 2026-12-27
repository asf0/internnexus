"""Unit tests for search parser module."""

from app.services.jobs.query_parser import (
    TokenType,
    SearchTerm,
    BooleanExpr,
    ParsedSearch,
    SearchLexer,
    SearchParser,
    parse_search_query,
    extract_search_terms,
    has_field_restriction,
)


class TestSearchLexer:
    """Test suite for SearchLexer."""

    def test_tokenize_simple_word(self):
        """Test tokenizing a simple word."""
        # Act
        lexer = SearchLexer("python")

        # Assert
        assert len(lexer.tokens) == 2  # WORD + EOF
        assert lexer.tokens[0].type == TokenType.WORD
        assert lexer.tokens[0].value == "python"

    def test_tokenize_and_operator(self):
        """Test tokenizing AND operator."""
        # Act
        lexer = SearchLexer("python AND developer")

        # Assert
        assert lexer.tokens[0].type == TokenType.WORD
        assert lexer.tokens[0].value == "python"
        assert lexer.tokens[1].type == TokenType.AND
        assert lexer.tokens[2].type == TokenType.WORD
        assert lexer.tokens[2].value == "developer"

    def test_tokenize_or_operator(self):
        """Test tokenizing OR operator."""
        # Act
        lexer = SearchLexer("python OR java")

        # Assert
        assert lexer.tokens[1].type == TokenType.OR

    def test_tokenize_not_operator(self):
        """Test tokenizing NOT operator."""
        # Act
        lexer = SearchLexer("NOT junior")

        # Assert
        assert lexer.tokens[0].type == TokenType.NOT
        assert lexer.tokens[1].type == TokenType.WORD
        assert lexer.tokens[1].value == "junior"

    def test_tokenize_quoted_phrase(self):
        """Test tokenizing quoted phrase."""
        # Act
        lexer = SearchLexer('"software engineer"')

        # Assert
        assert lexer.tokens[0].type == TokenType.QUOTE
        assert lexer.tokens[0].value == "software engineer"

    def test_tokenize_field(self):
        """Test tokenizing field-specific search."""
        # Act
        lexer = SearchLexer("title:python")

        # Assert
        assert lexer.tokens[0].type == TokenType.FIELD
        assert lexer.tokens[0].field == "title"
        assert lexer.tokens[0].value == "python"

    def test_tokenize_parentheses(self):
        """Test tokenizing parentheses."""
        # Act
        lexer = SearchLexer("(python OR java)")

        # Assert
        assert lexer.tokens[0].type == TokenType.LPAREN
        assert lexer.tokens[-2].type == TokenType.RPAREN

    def test_tokenize_case_insensitive_operators(self):
        """Test that operators are case insensitive."""
        # Act
        lexer = SearchLexer("python and java OR cpp not senior")

        # Assert
        assert lexer.tokens[1].type == TokenType.AND
        assert lexer.tokens[3].type == TokenType.OR
        assert lexer.tokens[5].type == TokenType.NOT

    def test_tokenize_complex_query(self):
        """Test tokenizing a complex query."""
        # Arrange
        query = '(python OR "machine learning") AND title:senior NOT junior'

        # Act
        lexer = SearchLexer(query)

        # Assert
        token_types = [t.type for t in lexer.tokens[:-1]]  # Exclude EOF
        assert token_types == [
            TokenType.LPAREN,
            TokenType.WORD,
            TokenType.OR,
            TokenType.QUOTE,
            TokenType.RPAREN,
            TokenType.AND,
            TokenType.FIELD,
            TokenType.NOT,
            TokenType.WORD,
        ]


class TestSearchParser:
    """Test suite for SearchParser."""

    def test_parse_simple_term(self):
        """Test parsing a simple term."""
        # Arrange
        lexer = SearchLexer("python")
        parser = SearchParser(lexer.tokens)

        # Act
        result = parser.parse()

        # Assert
        assert isinstance(result, BooleanExpr)
        assert result.operator == "AND"
        assert len(result.terms) == 1
        assert isinstance(result.terms[0], SearchTerm)
        assert result.terms[0].value == "python"

    def test_parse_and_expression(self):
        """Test parsing AND expression."""
        # Arrange
        lexer = SearchLexer("python AND developer")
        parser = SearchParser(lexer.tokens)

        # Act
        result = parser.parse()

        # Assert
        assert result.operator == "AND"
        assert len(result.terms) == 2
        assert result.terms[0].value == "python"
        assert result.terms[1].value == "developer"

    def test_parse_or_expression(self):
        """Test parsing OR expression."""
        # Arrange
        lexer = SearchLexer("python OR java")
        parser = SearchParser(lexer.tokens)

        # Act
        result = parser.parse()

        # Assert
        assert result.operator == "OR"
        assert len(result.terms) == 2

    def test_parse_not_expression(self):
        """Test parsing NOT expression."""
        # Arrange
        lexer = SearchLexer("NOT junior")
        parser = SearchParser(lexer.tokens)

        # Act
        result = parser.parse()

        # Assert
        assert result.operator == "NOT"
        assert len(result.terms) == 1
        assert result.terms[0].value == "junior"

    def test_parse_parentheses(self):
        """Test parsing parenthesized expression."""
        # Arrange
        lexer = SearchLexer("(python OR java) AND developer")
        parser = SearchParser(lexer.tokens)

        # Act
        result = parser.parse()

        # Assert
        assert result.operator == "AND"
        assert len(result.terms) == 2
        # First term should be the OR expression
        assert isinstance(result.terms[0], BooleanExpr)
        assert result.terms[0].operator == "OR"

    def test_parse_quoted_phrase(self):
        """Test parsing quoted phrase."""
        # Arrange
        lexer = SearchLexer('"software engineer"')
        parser = SearchParser(lexer.tokens)

        # Act
        result = parser.parse()

        # Assert
        assert result.terms[0].value == "software engineer"
        assert result.terms[0].is_exact is True

    def test_parse_field_restriction(self):
        """Test parsing field-specific search."""
        # Arrange
        lexer = SearchLexer("title:python")
        parser = SearchParser(lexer.tokens)

        # Act
        result = parser.parse()

        # Assert
        assert result.terms[0].value == "python"
        assert result.terms[0].field == "title"

    def test_parse_invalid_field(self):
        """Test that invalid fields are treated as None."""
        # Arrange
        lexer = SearchLexer("invalid:python")
        parser = SearchParser(lexer.tokens)

        # Act
        result = parser.parse()

        # Assert
        assert result.terms[0].field is None


class TestParseSearchQuery:
    """Test suite for parse_search_query function."""

    def test_empty_query(self):
        """Test parsing empty query."""
        # Act
        result = parse_search_query("")

        # Assert
        assert result.is_boolean is False
        assert result.original_query == ""
        assert result.expression is None

    def test_whitespace_only_query(self):
        """Test parsing whitespace-only query."""
        # Act
        result = parse_search_query("   ")

        # Assert
        assert result.is_boolean is False

    def test_simple_terms_query(self):
        """Test parsing simple terms without boolean operators."""
        # Act
        result = parse_search_query("python developer remote")

        # Assert
        assert result.is_boolean is False
        assert result.simple_terms == ["python", "developer", "remote"]

    def test_boolean_query(self):
        """Test parsing query with boolean operators."""
        # Act
        result = parse_search_query("python AND developer")

        # Assert
        assert result.is_boolean is True
        assert result.expression is not None

    def test_query_with_quotes(self):
        """Test parsing query with quotes triggers boolean mode."""
        # Act
        result = parse_search_query('"software engineer"')

        # Assert
        assert result.is_boolean is True

    def test_query_with_fields(self):
        """Test parsing query with field specifiers triggers boolean mode."""
        # Act
        result = parse_search_query("title:python")

        # Assert
        assert result.is_boolean is True

    def test_invalid_query_fallback(self):
        """Test that invalid queries fall back to simple terms."""
        # Act
        result = parse_search_query("AND OR NOT")  # Invalid boolean expression

        # Assert
        assert result.is_boolean is False
        assert len(result.simple_terms) > 0

    def test_reserved_operator_words_are_searchable_when_quoted(self):
        """Quoted reserved words remain valid Boolean operands."""
        cases = (
            ('python AND "NOT"', "AND"),
            ('python OR "AND"', "OR"),
            ('NOT "OR"', "NOT"),
        )

        for query, expected_operator in cases:
            result = parse_search_query(query)

            assert result.is_boolean is True
            assert result.expression is not None
            assert result.expression.operator == expected_operator


class TestExtractSearchTerms:
    """Test suite for extract_search_terms function."""

    def test_extract_from_simple_terms(self):
        """Test extracting from simple terms query."""
        # Arrange
        parsed = ParsedSearch(
            is_boolean=False,
            original_query="python developer",
            simple_terms=["python", "developer"],
        )

        # Act
        terms = extract_search_terms(parsed)

        # Assert
        assert terms == ["python", "developer"]

    def test_extract_from_boolean_expr(self):
        """Test extracting from boolean expression."""
        # Arrange
        parsed = parse_search_query("python OR java NOT cpp")

        # Act
        terms = extract_search_terms(parsed)

        # Assert
        assert "python" in terms
        assert "java" in terms
        assert "cpp" in terms

    def test_extract_excludes_exact_phrases(self):
        """Test that exact phrases are excluded."""
        # Arrange
        parsed = parse_search_query('python "exact phrase" developer')

        # Act
        terms = extract_search_terms(parsed)

        # Assert
        assert "python" in terms
        assert "developer" in terms
        assert "exact phrase" not in terms  # Exact phrases excluded


class TestHasFieldRestriction:
    """Test suite for has_field_restriction function."""

    def test_has_field_restriction_true(self):
        """Test detecting field restriction."""
        # Arrange
        parsed = parse_search_query("title:python")

        # Act
        result = has_field_restriction(parsed, "title")

        # Assert
        assert result is True

    def test_has_field_restriction_false(self):
        """Test when no field restriction."""
        # Arrange
        parsed = parse_search_query("python developer")

        # Act
        result = has_field_restriction(parsed, "title")

        # Assert
        assert result is False

    def test_has_field_restriction_different_field(self):
        """Test with different field restriction."""
        # Arrange
        parsed = parse_search_query("company:google")

        # Act
        result = has_field_restriction(parsed, "title")

        # Assert
        assert result is False

    def test_has_field_in_nested_expr(self):
        """Test detecting field in nested expression."""
        # Arrange
        parsed = parse_search_query("(title:python OR company:google)")

        # Act
        result = has_field_restriction(parsed, "title")

        # Assert
        assert result is True


def test_split_pipe_values_caps_count_and_length() -> None:
    from app.services.jobs.query_parser import MAX_FILTER_VALUE_LENGTH, MAX_FILTER_VALUES, split_pipe_values

    values = split_pipe_values("|".join(["x" * 500] * 9_000), drop_empty=True)

    assert len(values) == MAX_FILTER_VALUES
    assert all(len(value) == MAX_FILTER_VALUE_LENGTH for value in values)
    assert split_pipe_values("a| b |", drop_empty=True) == ["a", "b"]
    assert split_pipe_values("a||b", drop_empty=False) == ["a", "", "b"]


def _leaves(node) -> list[tuple[str, str | None]]:
    """(value, field) of every term under a node, in order."""
    if hasattr(node, "value"):
        return [(node.value, node.field)]
    return [leaf for term in node.terms for leaf in _leaves(term)]


class TestFieldGroups:
    """`field:(a OR b)` was searched as the literal text "(a OR b)" and matched nothing."""

    def test_group_scopes_each_term_to_the_field(self):
        parsed = parse_search_query("company:(google OR meta)")

        assert parsed.is_boolean
        assert parsed.expression.operator == "OR"
        assert _leaves(parsed.expression) == [("google", "company"), ("meta", "company")]

    def test_group_combines_with_other_terms(self):
        parsed = parse_search_query("intern title:(python OR java) NOT senior")

        assert parsed.is_boolean
        assert parsed.expression.operator == "AND"
        intern, group, negated = parsed.expression.terms
        assert _leaves(intern) == [("intern", None)]
        assert group.operator == "OR"
        assert _leaves(group) == [("python", "title"), ("java", "title")]
        assert negated.operator == "NOT"
        assert _leaves(negated) == [("senior", None)]

    def test_single_term_group_and_implicit_and(self):
        assert _leaves(parse_search_query("company:(stripe)").expression) == [("stripe", "company")]

        both = parse_search_query("title:(data engineer)").expression
        assert both.operator == "AND"
        assert _leaves(both) == [("data", "title"), ("engineer", "title")]

    def test_quoted_field_value_is_an_exact_phrase_without_the_quotes(self):
        (term,) = parse_search_query('title:"software engineer"').expression.terms

        assert (term.value, term.field, term.is_exact) == ("software engineer", "title", True)

    def test_unknown_field_group_falls_back_to_unscoped_terms(self):
        assert _leaves(parse_search_query("nosuchfield:(a OR b)").expression) == [("a", None), ("b", None)]

    def test_no_term_is_left_holding_the_raw_group_text(self):
        for query in ("company:(google OR meta)", "x title:(a b) y", "location:(remote)"):
            assert all("(" not in value for value, _ in _leaves(parse_search_query(query).expression))

    def test_nested_parentheses_inside_field_group(self):
        parsed = parse_search_query("title:((python OR java) AND remote)")

        assert parsed.is_boolean is True
        assert parsed.expression is not None
        assert parsed.expression.operator == "AND"
        assert _leaves(parsed.expression) == [
            ("python", "title"),
            ("java", "title"),
            ("remote", "title"),
        ]

    def test_quoted_closing_paren_inside_field_group(self):
        parsed = parse_search_query('title:(python OR "c)++")')

        assert parsed.is_boolean is True
        assert parsed.expression is not None
        assert _leaves(parsed.expression) == [("python", "title"), ("c)++", "title")]

    def test_unclosed_field_group_falls_back_to_simple_terms(self):
        parsed = parse_search_query("title:(python OR java")

        assert parsed.is_boolean is False
        assert parsed.simple_terms == ["title", "python", "OR", "java"]

    def test_stray_closing_paren_does_not_truncate_trailing_terms(self):
        for query, expected_terms in (
            ("python) django", ["python", "django"]),
            ("(python OR java)) AND remote", ["python", "OR", "java", "AND", "remote"]),
            ("C) engineer", ["C", "engineer"]),
        ):
            parsed = parse_search_query(query)
            assert parsed.is_boolean is False
            assert parsed.simple_terms == expected_terms
