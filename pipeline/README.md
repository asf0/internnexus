# Pipeline

Job ingestion pipeline: fetches postings from ATS job boards, normalizes locations,
classifies them with an LLM, and generates embeddings for matching.

Roughly 10k lines across six top-level packages. The layout below *is* the
architecture — if you can find the right directory, you have found the code.

## Data flow

The pipeline is linear. The canonical order lives in
[`runtime/step_order.py`](runtime/step_order.py) as `PIPELINE_STEPS` and is the
single source of truth for sequencing and for resuming a failed run:

```
ingest ──> delete_inactive ──> cleanup ──> classify ──> embed
```

| Step | What it does | Code |
|---|---|---|
| `ingest` | Fetch postings, record sightings, upsert changed jobs | `stages/ingest/` |
| `delete_inactive` | Finish the snapshot bootstrap, then sweep jobs no live board lists — **guarded** | `runtime/orchestrator/sync_safety.py`, `repositories/orphan_sweep.py` |
| `cleanup` | Parse city / state / country from the free-text location, for jobs whose ATS sent no structured location | `stages/cleanup/` |
| `classify` | LLM category classification | `stages/classification/` |
| `embed` | Vector embeddings for job matching | `stages/embeddings/` |

`delete_inactive` is the only step that retires jobs in bulk. Read
`sync_safety.py` and `repositories/orphan_sweep.py` before touching it.

How a job stops being active:

1. **Per board (ingest, snapshot mode).** `reconcile_board` deactivates a
   posting after it is missing from two consecutive successful fetches of its
   board (kept as a `pending` member on the first miss).
2. **Bootstrap.** Until `pipeline_sync_state.snapshots_bootstrapped` is set,
   ingest only records snapshots. The bootstrap is handed over to per-board
   reconciliation after the first run in which every source produced jobs, at
   least `sync.bootstrap_min_board_coverage` (80%) of boards fetched, and no
   volume check failed, even if some boards failed (with ~10k boards some
   always do). On that path the old global sightings mark-stale is skipped,
   because it would also retire jobs on boards that merely failed. If the
   hand-over is blocked, the run logs why (`bootstrap_blockers`).
3. **Orphan sweep (after every run, once bootstrapped).** A board is retired
   when it has not been verified for `sync.board_stale_days` (default 14)
   **and** missed the last `sync.board_stale_runs` (3) completed runs. It is
   dead, keeps failing, or was dropped from the roster. Runs are manual, so age
   alone is not enough.
   `pipeline_runs` rows are pruned after `sync.runs_retention_days` (30), so
   with fewer than three completed runs in that window no board is ever
   retired. That fails safe; jobs that never had a snapshot are still swept. Verified means fetched successfully
   and trusted, so not a confirmed 404 and not a preserved suspicious drop.
   Every active, non-manual job that no remaining board lists (in
   `job_board_memberships`, one row per board and job) is then
   deactivated. If that would exceed `sync.max_sweep_ratio` (default 5%) of
   active jobs, nothing is written unless the run is started with
   `--allow-large-sweep`, which applies to one sweep only.

Board membership lives in `job_board_memberships`. Until a later release
drops it, `job_board_snapshots.manifest` is still written (never read) so the
previous image works after a deploy rollback. If a rollback happens **and** the
old image runs the pipeline, memberships fall behind the manifests; before the
next run on the new image, rebuild them from the manifests in one transaction:

```sql
BEGIN;
DELETE FROM job_board_memberships;
INSERT INTO job_board_memberships (source, company_slug, fingerprint, content_hash, pending)
SELECT s.source, s.company_slug, e.key,
       CASE WHEN starts_with(e.value, 'pending:') THEN substr(e.value, 9) ELSE e.value END,
       starts_with(e.value, 'pending:')
FROM job_board_snapshots s, jsonb_each_text(s.manifest) e;
COMMIT;
```

When the sweep refuses or runs dry, it logs orphan counts by source and the
top companies, so they can be checked against the roster first. A board that
truly shrinks past `ingest.suspicious_drop_ratio` keeps its old snapshot and is
never re-verified, so after the staleness window it is retired once. Its
remaining postings come back on the next run.

A deactivated job is reactivated by the normal upsert when it reappears.
Inactive jobs are never deleted by the pipeline; retention is a separate,
explicit decision.

## Layout

```
pipeline/
├── cli/            argparse + console-script entrypoints
├── runtime/        orchestration: run state, health, locking, step order
│   └── orchestrator/   PipelineRunner, assembled from mixins
├── stages/         the six work stages, in execution order
│   ├── ingest/
│   │   └── sources/    ATS adapters (Greenhouse, Lever, Ashby, Recruitee, Workable, Rippling, SmartRecruiters)
│   ├── cleanup/
│   │   └── location/   location parsing subsystem
│   ├── classification/
│   └── embeddings/
├── repositories/   database access
├── domain/         JobSchema and enums
└── infra/          settings, db, models, paths, retry, logging, lru
```

Machinery used by exactly one stage lives inside it. `sources/` is imported only
by `ingest/`, and `location/` belongs to `cleanup/`, so they are nested rather
than sitting at top level pretending to be peers. The one exception:
`ingest/board_processing.py` uses `location/source_fields.py` to normalize the
structured city / region / country that SmartRecruiters, Ashby, Recruitee and
Workable send, so those jobs are stored with exact locations and skip parsing.

Dependencies point downward: `cli → runtime → stages → {repositories, domain, infra}`.

## Where do I add …?

| Task | Where |
|---|---|
| A new ATS source | `stages/ingest/sources/` — implement the `JobSourceClient` protocol in `protocols.py` (subclass `PipelineATSClient`; use `_fetch_details` if the listing lacks descriptions), read its slugs with `get_roster_slugs` in `registry.py`, and add it to `fetch_all.py`, `runtime/health.py` and a defaulted URL in `infra/settings.py`. The source name must also be added to `JobSource` in `internnexus_core/jobs.py` and `domain/schemas.py`, to `SYNC_SOURCES` in `domain/sync_result.py`, and to the `job_source` Postgres enum with a backend Alembic migration |
| A new company to crawl | The curated roster at `$DISCOVERY_OUTPUT_DIR/discovered_companies.json` (a persistent volume in deployments), under its source's key: `greenhouse`, `lever`, `lever_eu` (boards on `jobs.eu.lever.co`), `ashby`, `recruitee`, `workable`, `rippling` or `smartrecruiters`. `data/companies.json` adds common slugs to Greenhouse/Lever only |
| A new pipeline step | Add to `PIPELINE_STEPS` in `runtime/step_order.py`, add a `step_*` method in `runtime/orchestrator/steps.py`, gate it in `runner.py` with `_should_run` |
| A tunable knob | `pipeline.yaml` plus the matching model in `infra/pipeline_config.py` |
| An environment variable | `infra/settings.py` (pydantic, reads the repo-root `.env`) |
| A new SQL query | `repositories/` — stages should not build their own statements |
| A category alias | `data/category_mapping.json`, not Python |
| A location rule | `stages/cleanup/location/data/location_constants.json` where it is data; `*_parser.py` where it is behavior |

## Two rules worth knowing

**Never resolve a path from `__file__`.** Import it from
[`infra/paths.py`](infra/paths.py) instead. Path expressions like
`Path(__file__).parents[3]` break *silently* when a file moves — no ImportError,
just the wrong file read or written. `infra/paths.py` is the one module allowed
to know its own depth. Tests have the same rule and the same anchor:
`tests/paths.py`.

Note the two data directories are deliberately different:

- `PACKAGE_DATA_DIR` — read-only lookup data shipped in the wheel
- `runtime_data_dir()` — writable output, honours `$DATA_DIR`, resolved per call

**No two modules share a basename.** A tab labelled `parser.py` tells you
nothing when there are three of them, so names say what the module is:
`response_parser.py` vs `location_parser.py`, `batch_updater.py` vs
`batch_embedder.py`, `async_retry.py` vs `db_retry.py`. Please keep it that way.

## Tests

`tests/unit/` mirrors the source tree one-for-one, so the test for
`stages/ingest/upsert.py` is under `tests/unit/stages/ingest/`. `tests/unit/architecture/`
holds the structural guards — import-graph acyclicity, wheel contents, lazy exports.

```bash
uv run pytest tests/unit -q                 # ~1040 tests, a few seconds
uv run pytest tests/integration -q          # needs Postgres
uv run pytest tests/test_import_chains.py   # entrypoint import safety
uv run ruff check . && uv run pyright --project pyproject.toml
```

Golden fixtures live in `tests/fixtures/`. Two are regenerated rather than
hand-edited — **review the diff, do not accept it blindly**, since these are the
guard against accidental import cycles and behavior drift:

```bash
uv run pytest tests/unit/architecture/test_runtime_import_graph.py --generate-import-graph
uv run pytest --generate-location-fixture
```

## Running it

```bash
uv run internnexus-pipeline                 # full run
uv run internnexus-pipeline --check         # health checks only, no mutation
uv run internnexus-pipeline --dry-run       # full path, no writes
uv run internnexus-pipeline --step ingest   # one step
uv run internnexus-pipeline --resume        # resume a failed run
uv run internnexus-pipeline -c              # continuous
```

Health checks gate a run only on the database. The AI endpoint and the ATS
APIs are reported as `WARN`. When the AI endpoint (`OPENAI_BASE_URL`, or
`OPENAI_CLASSIFICATION_URL` for classify) is unreachable, `classify` and
`embed` are skipped, not failed: the run still ingests and reconciles, and
the next run with a reachable endpoint picks up the unclassified and
unembedded jobs, which stay queued.

A job the LLM answers with something unmappable has `jobs.classification_failures`
incremented; after `classify.max_attempts` (3) such runs it is parked and no
longer sent, and each classify run logs how many are parked. Transport errors and
jobs the model left out of a batch reply do not count. The count resets when the
title or description changes. After fixing a mapping or model problem, re-queue
every parked job with
`UPDATE jobs SET classification_failures = 0 WHERE job_category IS NULL AND classification_failures > 0;`

Adding a subpackage means adding it to `[tool.setuptools] packages` in
`pyproject.toml`. Miss it and the code still works locally but is absent from the
wheel, so it fails only in Docker —
`tests/unit/architecture/test_wheel_packages.py` is the guard.

## Layer boundaries

`repositories/` imports only downward. Sync result types and source constants
live in `domain/sync_result.py`, stable identity in `domain/job_identity.py`,
and canonical board snapshots in `domain/board_snapshot.py`; job-row
preparation and upsert-statement construction live in
`repositories/job_upsert.py`. The ingestion stage imports these, so the
dependency arrow now points one way.
