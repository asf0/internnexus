"""Boolean search query parser for job searches.

Supports:
- AND: "python AND remote"
- OR: "python OR java"
- NOT: "python NOT senior"
- Quoted phrases: '"software engineer"'
- Field-specific: "title:python company:google"
- Parentheses for grouping: "(python OR java) AND remote"

AND, OR and NOT are operators only as standalone words: "not-for-profit" is one term.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum, auto


class TokenType(Enum):
    WORD = auto()
    AND = auto()
    OR = auto()
    NOT = auto()
    LPAREN = auto()
    RPAREN = auto()
    QUOTE = auto()
    FIELD = auto()
    EOF = auto()


@dataclass
class Token:
    type: TokenType
    value: str
    field: str | None = None


@dataclass
class SearchTerm:
    value: str
    field: str | None = None
    is_exact: bool = False


@dataclass
class BooleanExpr:
    operator: str  # "AND", "OR", "NOT"
    terms: list[SearchTerm | BooleanExpr] = field(default_factory=list)


@dataclass
class ParsedSearch:
    is_boolean: bool
    original_query: str
    expression: BooleanExpr | None = None
    simple_terms: list[str] = field(default_factory=list)


# Limits for pipe-delimited filters. The UI's multi-selects stay far below these.
MAX_FILTER_VALUES = 50
MAX_FILTER_VALUE_LENGTH = 100
# Longest raw filter string worth accepting at the API boundary.
MAX_FILTER_LENGTH = MAX_FILTER_VALUES * (MAX_FILTER_VALUE_LENGTH + 1)


def split_pipe_values(value: str | None, *, drop_empty: bool) -> list[str]:
    """Split a pipe-delimited filter value, stripping each token.

    ``drop_empty`` distinguishes the SQL filters (which historically keep empty
    tokens) from the in-memory match filters (which drop them).
    """
    if not value:
        return []
    # Bounded on both axes: every value becomes SQL predicates
    # (index probes, regexes) or an in-memory scan, and callers are anonymous.
    raw_tokens = value.split("|", MAX_FILTER_VALUES)[:MAX_FILTER_VALUES]
    tokens = [token.strip()[:MAX_FILTER_VALUE_LENGTH] for token in raw_tokens]
    return [token for token in tokens if token] if drop_empty else tokens


# Characters that end a word, and so may surround a standalone operator.
_DELIMITERS = r'\s()"'
_OPERATOR_END = rf"(?![^{_DELIMITERS}])"
_STANDALONE_OPERATOR_RE = re.compile(rf"(?<![^{_DELIMITERS}])(?:AND|OR|NOT){_OPERATOR_END}", re.IGNORECASE)


class SearchLexer:
    _FIELD_GROUP_START_RE = re.compile(r"(\w+):\(", re.IGNORECASE)
    # Tokens start after a delimiter, so operators only need checking at their end.
    TOKEN_PATTERNS = [
        (r'"([^"]*)"', TokenType.QUOTE),
        (rf"(\bAND){_OPERATOR_END}", TokenType.AND),
        (rf"(\bOR){_OPERATOR_END}", TokenType.OR),
        (rf"(\bNOT){_OPERATOR_END}", TokenType.NOT),
        (r"(\()", TokenType.LPAREN),
        (r"(\))", TokenType.RPAREN),
        (rf'(\w+):([^{_DELIMITERS}]+|"[^"]*")', TokenType.FIELD),
        (r"([^\s()]+)", TokenType.WORD),
    ]

    def __init__(self, query: str):
        self.query = query
        self.pos = 0
        self.tokens: list[Token] = []
        self._tokenize()

    def _match_field_group(self) -> bool:
        """Match a balanced ``field:(...)`` group, including nested parentheses."""
        match = self._FIELD_GROUP_START_RE.match(self.query, self.pos)
        if not match:
            return False
        open_pos = match.end() - 1
        depth = 0
        in_quotes = False
        for idx in range(open_pos, len(self.query)):
            ch = self.query[idx]
            if ch == '"':
                in_quotes = not in_quotes
                continue
            if in_quotes:
                continue
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    if idx == open_pos + 1:
                        return False
                    self.tokens.append(
                        Token(TokenType.FIELD, self.query[open_pos : idx + 1], field=match.group(1))
                    )
                    self.pos = idx + 1
                    return True
        return False

    def _append_token(self, token_type: TokenType, match: re.Match[str]) -> None:
        if token_type == TokenType.FIELD:
            self.tokens.append(Token(token_type, match.group(2), field=match.group(1)))
        elif token_type == TokenType.QUOTE:
            self.tokens.append(Token(token_type, match.group(1)))
        else:
            self.tokens.append(Token(token_type, match.group(1)))

    def _tokenize(self) -> None:
        while self.pos < len(self.query):
            if self.query[self.pos].isspace():
                self.pos += 1
                continue

            if self._match_field_group():
                continue

            matched = False
            for pattern, token_type in self.TOKEN_PATTERNS:
                regex = re.compile(pattern, re.IGNORECASE)
                match = regex.match(self.query, self.pos)
                if match:
                    self._append_token(token_type, match)
                    self.pos = match.end()
                    matched = True
                    break

            if not matched:
                self.pos += 1

        self.tokens.append(Token(TokenType.EOF, ""))


class SearchParser:
    VALID_FIELDS = {"title", "company", "location", "description"}

    def __init__(self, tokens: list[Token]):
        self.tokens = tokens
        self.pos = 0

    def current(self) -> Token:
        return self.tokens[self.pos]

    def consume(self, expected_type: TokenType | None = None) -> Token:
        token = self.current()
        if expected_type and token.type != expected_type:
            raise ValueError(f"Expected {expected_type}, got {token.type}")
        self.pos += 1
        return token

    def parse(self) -> BooleanExpr:
        expr = self.parse_or()
        self.consume(TokenType.EOF)
        return expr

    def parse_or(self) -> BooleanExpr:
        left = self.parse_and()

        terms: list[BooleanExpr | SearchTerm] = [left]
        while self.current().type == TokenType.OR:
            self.consume(TokenType.OR)
            terms.append(self.parse_and())

        if len(terms) == 1:
            return terms[0] if isinstance(terms[0], BooleanExpr) else BooleanExpr("AND", terms)

        return BooleanExpr("OR", terms)

    def parse_and(self) -> BooleanExpr:
        left = self.parse_not()

        terms: list[BooleanExpr | SearchTerm] = [left]
        while self.current().type not in (TokenType.OR, TokenType.EOF, TokenType.RPAREN):
            if self.current().type == TokenType.AND:
                self.consume(TokenType.AND)
            terms.append(self.parse_not())

        if len(terms) == 1:
            return terms[0] if isinstance(terms[0], BooleanExpr) else BooleanExpr("AND", terms)

        return BooleanExpr("AND", terms)

    def parse_not(self) -> BooleanExpr | SearchTerm:
        if self.current().type == TokenType.NOT:
            self.consume(TokenType.NOT)
            term = self.parse_primary()
            return BooleanExpr("NOT", [term])
        return self.parse_primary()

    def parse_primary(self) -> BooleanExpr | SearchTerm:
        token = self.current()

        if token.type == TokenType.LPAREN:
            self.consume(TokenType.LPAREN)
            expr = self.parse_or()
            self.consume(TokenType.RPAREN)
            return expr

        if token.type == TokenType.FIELD:
            self.consume()
            field_name = token.field.lower() if token.field else ""
            if field_name not in self.VALID_FIELDS:
                field_name = None
            value = token.value
            if len(value) >= 2 and value[0] == "(" and value[-1] == ")":
                # field:(a OR b) scopes every term of the group to the field.
                # It used to be searched as the literal text "(a OR b)".
                group = SearchParser(SearchLexer(value[1:-1]).tokens).parse()
                _apply_field(group, field_name)
                return group
            if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
                return SearchTerm(value[1:-1], field=field_name, is_exact=True)
            return SearchTerm(value, field=field_name)

        if token.type == TokenType.QUOTE:
            self.consume()
            return SearchTerm(token.value, is_exact=True)

        if token.type == TokenType.WORD:
            self.consume()
            return SearchTerm(token.value)

        raise ValueError(f"Unexpected token: {token.type}")


def _apply_field(node: BooleanExpr | SearchTerm, field_name: str | None) -> None:
    """Scope every term under ``node`` that has no field of its own to ``field_name``."""
    if isinstance(node, SearchTerm):
        if node.field is None:
            node.field = field_name
        return
    for term in node.terms:
        _apply_field(term, field_name)


def parse_search_query(query: str) -> ParsedSearch:
    """Parse a search query and determine if it uses boolean operators.

    Args:
        query: Raw search query string

    Returns:
        ParsedSearch with boolean expression or simple terms
    """
    if not query or not query.strip():
        return ParsedSearch(is_boolean=False, original_query=query)

    original_query = query
    query = query.strip()

    has_boolean = bool(
        _STANDALONE_OPERATOR_RE.search(query)
        or ":" in query
        or '"' in query
        or "(" in query
        or ")" in query
    )

    if not has_boolean:
        simple_terms = query.split()
        return ParsedSearch(
            is_boolean=False, original_query=original_query, simple_terms=simple_terms
        )

    try:
        lexer = SearchLexer(query)
        parser = SearchParser(lexer.tokens)
        expr = parser.parse()
        return ParsedSearch(is_boolean=True, original_query=original_query, expression=expr)
    except Exception as e:  # noqa: BLE001  # intentional fallback: any parse failure degrades to simple terms
        import logging

        logging.getLogger(__name__).warning(f"Failed to parse boolean query '{query}': {e}")
        simple_terms = re.findall(r"\b\w+\b", query)
        return ParsedSearch(
            is_boolean=False, original_query=original_query, simple_terms=simple_terms
        )


def extract_search_terms(parsed: ParsedSearch) -> list[str]:
    """Extract all search terms from a parsed query for embedding."""
    terms: list[str] = []

    def extract_from_expr(expr: BooleanExpr | SearchTerm) -> None:
        if isinstance(expr, SearchTerm):
            if not expr.is_exact:
                terms.append(expr.value)
        elif isinstance(expr, BooleanExpr):
            for term in expr.terms:
                extract_from_expr(term)

    if parsed.is_boolean and parsed.expression:
        extract_from_expr(parsed.expression)
    else:
        terms.extend(parsed.simple_terms)

    return terms


def has_field_restriction(parsed: ParsedSearch, field: str) -> bool:
    """Check if query has restrictions on a specific field."""

    def check_expr(expr: BooleanExpr | SearchTerm) -> bool:
        if isinstance(expr, SearchTerm):
            return expr.field == field.lower()
        elif isinstance(expr, BooleanExpr):
            return any(check_expr(t) for t in expr.terms)
        return False

    if parsed.is_boolean and parsed.expression:
        return check_expr(parsed.expression)
    return False
