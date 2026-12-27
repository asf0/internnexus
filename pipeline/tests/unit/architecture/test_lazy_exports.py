from __future__ import annotations

import pytest

import pipeline.cli


class TestCliLazyExports:
    def test_all_contains_expected_names(self) -> None:
        assert set(pipeline.cli.__all__) == {
            "args",
            "consolidate_categories",
            "run_pipeline",
        }

    def test_each_submodule_is_accessible_via_getattr(self) -> None:
        for name in pipeline.cli.__all__:
            mod = getattr(pipeline.cli, name)
            assert mod is not None
            assert hasattr(mod, "__name__")
            assert mod.__name__ == f"pipeline.cli.{name}"
            assert pipeline.cli.__getattr__(name) is mod

    def test_no_false_positive_exports(self) -> None:
        with pytest.raises(AttributeError):
            getattr(pipeline.cli, "nonexistent_export")
