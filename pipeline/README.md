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
ingest ──> delete_inactive ──> cleanup ──> embed ──> classify
```

| Step | What it does | Code |
|---|---|---|
| `ingest` | Fetch postings, record sightings, upsert changed jobs | `stages/ingest/` |
| `delete_inactive` | Finish the snapshot bootstrap, then sweep jobs no live board lists — **guarded** | `runtime/orchestrator/sync_safety.py`, `repositories/orphan_sweep.py` |
| `cleanup` | Parse city / state / country from the free-text location, for jobs whose ATS sent no structured location; fill `job_type` / `work_mode` from the title and location | `stages/cleanup/`, `repositories/filter_fields_fill.py` |
| `embed` | Vector embeddings for job matching (and local classification) | `stages/embeddings/` |
| `classify` | Confidence-gated local embedding+title classifier with LLM fallback | `stages/classification/` |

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
   alone is not enough. For a source with a refresh cadence (Workable, see
   below) both limits start only once the board was due: its boards retire after
   24 days instead of 14, so the time they were skipped on purpose never counts
   as time they were failing. With daily runs, a dead board on any other source
   retires on day 14.
   An ingest in which at least `sync.max_failed_board_ratio` (90%) of the boards it
   requested failed or came back incomplete is recorded as a *failed* run (an
   outage, not a run), so it never counts as one of those completed runs.
   `pipeline_runs` rows are pruned after `sync.runs_retention_days` (60) (and old sightings after `sync.sightings_retention_days`) at the end of every non-dry run, so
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
truly shrinks past `ingest.suspicious_drop_ratio` (or comes back empty) never
deactivates anything: new and changed postings are still upserted, but every
posting missing from the fetch stays in the snapshot untouched and the board is
not re-verified, so after the staleness window it is retired once. Its
remaining postings come back on the next run.

Admin `PipelineCommand` rows are claimed by a bare one-shot `internnexus-pipeline`
(no `--step`, `--resume`, `--fresh`, `--dry-run`, `--limit`, `--all`, `--test`,
`--delete-inactive` or `--allow-large-sweep`) and by the continuous loop. A bare
run executes every pending command first (each with its own options, for that
command only). At most one command that ingests (a non-dry-run full run or the
`ingest` step) runs per invocation, so two ingests never run minutes apart (that would compress the two-strike
window). A later full-run command is merged into an earlier full-run one
(completed, pointing at its run); after an `ingest`-step command it is put back
to pending for the next invocation. If any command ingested, successfully or
not, the normal full run is skipped. A failed command does not stop the rest; the process exits non-zero.
In continuous mode a failed run is resumed at most `MAX_CONSECUTIVE_RESUMES`
(3) times before a fresh run starts. After an admin command that only ingests (the `ingest` step), cleanup, classify and
embed run on the next invocation.

Ingest fetches every source at once (each is a different provider with its
own rate limits), so it takes about as long as the slowest source rather than
the sum of all of them. Each source keeps its own window of
`ingest.slug_chunk_size` boards and `api.fetch_concurrency` requests; boards
are ingested one at a time, on one database session, in the order they
arrive. If one source's stream fails, the others are cancelled and ingest
fails as before.

SmartRecruiters does not fetch a posting's detail again when the stored job
on the same board has the same title and release date (about 400,000 detail
requests a run otherwise). The posting is returned as an unchanged id and its
stored manifest entry is kept, so an unchanged board still hashes the same and
takes the zero-write path. Only settled entries qualify (not pending, not
carried). Each run still fetches a different ~1/`ingest.smartrecruiters_refresh_days`
(default 7) of them in full, which picks up edits that keep both fields. The
skip is off during the snapshot bootstrap, whose global mark-stale relies on
every listed job being sighted. A posting whose stored entry has gone by the
time its board is processed makes the board partial (below). A SmartRecruiters
posting whose detail request fails is handled the same way: it is still listed,
so its stored entry is kept, and only postings gone from the listing are struck.
Such a board is partial only while a failed posting has no stored entry (a new
posting), so even a long outage of the detail endpoint deactivates nothing that
is still listed. When every detail request fails beside skipped postings, the
board is not failed either (which would stop it verifying over one broken
posting).

Settled boards that rarely change are not requested on every run: empty boards
(`ingest.empty_board_refresh_days`, 10) and, for the sources listed in
`ingest.source_board_refresh_days` (Workable, 10), boards unchanged for
`ingest.source_board_active_window_days`. Such a board is requested on the
first run at which it was last verified that long ago, minus a fixed per-slug
amount of up to half the interval, which spreads out boards verified together.
This depends on the board's age only, so it works for any run schedule. A
skipped board keeps its jobs but is **not** verified: only an answer from the
provider (including a 304 or an identical body) refreshes `last_verified_at`.
So a board that was emptied is requested on every run once due, is never
verified again, and is retired by the sweep. Empty boards of other sources get no extra
time in the sweep: they hold no jobs, and one that answers again is simply stored anew. Both
cadences must be below `sync.board_stale_days`; the config is rejected otherwise.
The admin panel flags boards unverified for 11 days, just above the longest cadence.

Rippling and SmartRecruiters fetch one detail request per posting. A failed
detail request (other than 404/410, which mean closed) skips that posting and
marks the board *partial*: new and changed postings are upserted, nothing on
the board is deactivated, and the board stays verified, so one permanently
failing posting cannot get the board retired. A posting missing from a partial
fetch is carried without a strike at most `MAX_CARRIES` (3) runs in a row,
counted in its manifest entry as `c<N>:`; after that the normal two-strike rule
applies, so the manifest cannot grow forever and a posting whose detail keeps
failing is eventually deactivated (on its own; the rest of the board is
untouched). Carried entries do not count towards the board's `job_count`.
A suspicious drop is different: its missing entries are carried uncounted and
still count towards `job_count`, so the next identical fetch is suspicious
again, nothing is ever deactivated through reconcile, and the board stays
unverified and ages into sweep retirement. A board that is both partial and
suspicious follows the suspicious rules. If every detail request fails the
board fails like any failed fetch. During the bootstrap a partial board is
treated as a failed fetch.

A deactivated job is reactivated by the normal upsert when it reappears, unless
an admin took it down: `jobs.admin_hidden_at` is set by the admin panel, cleared
only there, and keeps the job inactive however often it is listed.

`job_type` and `work_mode` follow the rules in `domain/filter_fields.py`: an
intern title means `internship`, except where Dutch or German "intern" means
"internal" and the source sent a type; otherwise the title and location only
fill a value the source did not send. Ingest applies them to every row it
writes, so cleanup finds work only in rows stored by an older release. Fill
those once, in a quiet period (no ingest running, few visitors):

1. `internnexus-pipeline --step cleanup --all --dry-run` logs how many rows it
   would update. It reads every active job and writes nothing.
2. `internnexus-pipeline --step cleanup --all` updates them (and re-parses all
   locations). Every updated row writes to all indexes of `jobs`, the embedding
   and search ones included, so it is much slower than the dry run. It commits
   every 1000 rows examined, and running it again after an interruption is safe.
3. `VACUUM (ANALYZE) jobs;` as the owner. Until then the filters' index-only
   scans still have to visit the table for the pages that changed.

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
| A job-type or work-mode rule | `domain/filter_fields.py` — used by ingest and cleanup alike, so they never undo each other |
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
longer sent, and each classify run logs how many are parked. A run counts at most
once per job, however many background sweeps it makes during ingest (a `--resume` in
a new process may count once more). A job whose own request the endpoint refuses
(400/403/413/422) also counts, unless the endpoint never answered anything. After
five refusals in a row a harmless check job is sent first: if that is refused too, the
problem is not the job and nothing is counted. Transport errors and
jobs the model left out of a batch reply do not count. The count resets when the
title or description changes. After fixing a mapping or model problem, re-queue
every parked job with
`UPDATE jobs SET classification_failures = 0 WHERE job_category IS NULL AND classification_failures > 0;`

A batch the LLM answers unparseably is retried job by job. If it refuses a batch
(400/403/413/422) or the batch times out, one of its jobs is tried alone, and the
others follow if that gets an answer. After any other failure (its own retries included; `Retry-After` is
honoured up to 60 s) the whole batch stays pending. After 5 failed requests in a
row, requests wait behind one probe every 10 s, so a restart of the model server
costs only a few batches. Once the endpoint has looked down for 180 s, or after one
401 (or a 403 to the check job), no more requests are sent: during ingest, the background
sweeps go on with the local classifier only, and the `classify` step tries the
LLM again. In the `classify` step itself, the local classifier finishes the
backlog (without embedding more jobs if embeddings come from the same server), jobs that need the LLM stay pending, and the step and the run are then
recorded as **failed**, as with a rejected embedding key. Failed runs do not
count towards `sync.board_stale_runs`, so while a bad key fails every run no
board is retired. Resume it with `--resume`, or let the next run pick up
the pending jobs.

The `cleanup` step only parses jobs that have no city, state or country yet, so a
changed location rule does not reach jobs parsed before it. After deploying one,
run a full pass once: `uv run internnexus-pipeline --step cleanup --all`. That pass
never re-parses a job whose ATS sent a structured location (SmartRecruiters,
Ashby, Recruitee, Workable); those, like the job type, are corrected by ingest
after a bump of `NORMALIZATION_VERSION` in `stages/ingest/response_cache.py`, which
makes the next run parse every fetched board again. Postings and boards that ingest
does not fetch on every run (`*_refresh_days` in `pipeline.yaml`: SmartRecruiters,
Rippling, dormant Workable boards) follow only when they are next refreshed.

A city named after a state or country ("Victoria, British Columbia", "Peru,
Indiana") is kept when its state is a different place (an unexpanded code such as
"QLD" does not count), and cleared otherwise. That
rule lives in three places that must agree: `_is_state_named_city` in
`location/normalize.py`, `_drop_city` in `location/source_fields.py` and the SQL in
`normalizer.py` (all under `stages/cleanup/`).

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
