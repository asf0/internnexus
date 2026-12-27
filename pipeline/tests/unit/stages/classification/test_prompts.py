"""Prompt constraints for keeping model outputs inside the job taxonomy."""

from __future__ import annotations

import re

from pipeline.stages.classification.mapping import CANONICAL_CATEGORIES
from pipeline.stages.classification.prompts import (
    CATEGORY_DEFINITIONS,
    MAX_DESCRIPTION_LENGTH,
    _build_batch_classification_prompts,
    _build_classification_prompts,
    _truncate_description,
)


def test_single_prompt_requires_job_function_not_industry() -> None:
    system_prompt, _ = _build_classification_prompts("Store Manager", "Retail operations")

    assert "Classify the job function, not its industry or workplace" in system_prompt
    assert "It is not a fallback" in system_prompt


def test_batch_prompt_requires_job_function_not_industry() -> None:
    system_prompt, _ = _build_batch_classification_prompts([("Auto Technician", "Repairs vehicles")])

    assert "Classify the job function, not its industry or workplace" in system_prompt


def test_every_canonical_category_has_exactly_one_definition() -> None:
    assert set(CATEGORY_DEFINITIONS) == set(CANONICAL_CATEGORIES)


def test_not_clauses_only_point_at_canonical_categories() -> None:
    targets = set(re.findall(r"-> ([a-z_]+)", " ".join(CATEGORY_DEFINITIONS.values())))
    assert targets
    assert targets <= set(CANONICAL_CATEGORIES)


def test_prompts_list_every_category_with_its_definition() -> None:
    _, single_user = _build_classification_prompts("Barista", "Makes coffee")
    _, batch_user = _build_batch_classification_prompts([("Barista", "Makes coffee")])

    for user_prompt in (single_user, batch_user):
        for slug, definition in CATEGORY_DEFINITIONS.items():
            assert f"- {slug}: {definition}" in user_prompt


def test_system_prompts_render_json_examples_without_stray_braces() -> None:
    single_system, _ = _build_classification_prompts("Barista", "Makes coffee")
    batch_system, _ = _build_batch_classification_prompts([("Barista", "Makes coffee")])

    assert '{"category":"<allowed_slug>"}' in single_system
    assert '[{"id":"0","category":"<allowed_slug>"}]' in batch_system
    for prompt in (single_system, batch_system):
        assert "{{" not in prompt
        assert "}}" not in prompt


def test_truncate_description_bounds_long_text_and_handles_empty() -> None:
    assert _truncate_description("") == ""
    exact = "a" * MAX_DESCRIPTION_LENGTH
    assert _truncate_description(exact) == exact
    over = "b" * (MAX_DESCRIPTION_LENGTH + 50)
    assert _truncate_description(over) == ("b" * MAX_DESCRIPTION_LENGTH) + "..."


def test_prompts_truncate_long_and_preserve_empty_descriptions() -> None:
    long_desc = "x" * (MAX_DESCRIPTION_LENGTH + 200)
    _, single_user = _build_classification_prompts("Engineer", long_desc)
    assert ("x" * MAX_DESCRIPTION_LENGTH) + "..." in single_user
    assert long_desc not in single_user

    _, batch_user = _build_batch_classification_prompts([("Engineer", ""), ("Scientist", long_desc)])
    assert '"description":""' in batch_user
    assert f'"description":"{"x" * MAX_DESCRIPTION_LENGTH}..."' in batch_user
