"""PostgreSQL advisory lock keys that more than one service uses."""

from __future__ import annotations

# Held by the pipeline for the whole of a run, on a connection of its own, so it
# disappears with the process. The backend looks it up to tell a live run from a
# ``pipeline_runs`` row that a crash left "running".
PIPELINE_RUN_LOCK_KEY = 0x494E5445524E0002
