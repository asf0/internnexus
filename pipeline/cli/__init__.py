"""Pipeline command-line entry points."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from . import (
        args,
        consolidate_categories,
        run_pipeline,
    )

__all__ = ["args", "consolidate_categories", "run_pipeline"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        return importlib.import_module(f"{__name__}.{name}")
    raise AttributeError(f"module '{__name__}' has no attribute {name!r}")
