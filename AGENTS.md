# AGENTS.md

Agent operating guide for InternNexus. This file is optimized for autonomous coding agents and also works for human contributors.

## Purpose

- Define the safest and fastest way to ship changes in this repository.
- Provide verified commands and paths for frontend, backend, pipeline, Docker, and CI.
- Standardize behavior for repository-aware coding agents and contributors.

## Repository Map

- `frontend/`: Next.js 16, React 19, TypeScript, Tailwind CSS v4, pnpm.
- `backend/`: FastAPI, SQLAlchemy 2.0, Alembic, pytest, uv. Layered as
  `api/` (routers only) → `services/` (business logic, grouped by domain) →
  `repositories/` + `schemas/` + `infra/`, with `auth/` and `middleware/`
  alongside. See `backend/README.md` for the layout and a "where do I add X?"
  table; read it before making structural changes.
- `pipeline/`: Job ingestion, cleanup, classification, embeddings. Layered as
  `cli/` → `runtime/` (orchestration) → `stages/` (the five pipeline steps) →
  `repositories/` + `domain/` + `infra/`. See `pipeline/README.md` for the data
  flow and a "where do I add X?" table; read it before making structural changes.
- `.github/workflows/`: GitHub Actions CI, GHCR image publishing and VPS deploy (`ci.yml`).
- `deploy/compose.prod.yml`: production Compose stack (copied to `/srv/internnexus/compose.yml` on the VPS).
- Root and service `pyproject.toml` files: developer tooling and authoritative service configuration.
- `AGENTS.md`: repository-local operating guidance; agent capabilities are supplied by the execution environment.

## Non-Negotiable Rules

- Never commit secrets or hardcode tokens/credentials.
- Do not edit `.env` values unless explicitly requested.
- Avoid destructive commands (`rm -rf`, force git operations, resets) unless explicitly requested.
- Assume worktree may be dirty; do not revert unrelated user changes.
- Prefer non-mutating investigation first (read/search/inspect) before editing.
- Prefer `rg` and `rg --files` for fast codebase search.
- Keep changes focused and minimal for the requested scope.

## Verified Development Commands

Use the exact working directories below.

### Frontend (`frontend/`)

```bash
pnpm dev
pnpm run build
pnpm run lint
pnpm test
```

### Backend (`backend/`)

```bash
uv run uvicorn app.main:app --reload
uv run pytest
uv run pytest --cov=app
uv run pytest -v
uv run alembic upgrade head
```

### Pipeline (`pipeline/`)

```bash
uv run internnexus-pipeline
uv run internnexus-pipeline -c
uv run internnexus-pipeline --step ingest
uv run internnexus-pipeline --step cleanup
uv run internnexus-pipeline --step classify
uv run internnexus-pipeline --step embed
uv run internnexus-pipeline --check
uv run internnexus-consolidate-categories --dry-run
```

### Docker (repo root)

```bash
docker compose up -d
docker compose up -d --build
docker compose down
```

## Agent Workflow Playbooks

### Bug Fix

1. Reproduce issue or identify failing path.
2. Implement minimal fix at root cause.
3. Run targeted tests first, then broader checks if needed.
4. Summarize behavior change, risks, and follow-ups.

### Feature Work

1. Confirm affected interfaces (API schema, route, types, DB model).
2. Implement backend and frontend contract changes together when coupled.
3. Add or update tests around positive and negative behavior.
4. Call out migration/compatibility implications.

### Refactor

1. Lock behavior with tests before structural edits.
2. Refactor incrementally without API drift unless requested.
3. Re-run impacted tests and static checks.
4. Document what improved (complexity, duplication, readability).

### Docs-Only

- Restrict edits to docs unless code changes are explicitly requested.

## Testing and Quality Gates

- Backend test layout: `backend/tests/{unit,integration,e2e,property}/`
- Pipeline test layout: `pipeline/tests/{unit,integration}/`
- Frontend test layout: `frontend/tests/{unit,e2e}/`.
- `.github/workflows/ci.yml` runs import-chain validation, linting, typing, tests,
  browser checks, audits, and on pushes to `main` publishes `linux/amd64` images
  to GHCR and deploys them to the VPS.
- Pipeline and retention automation are not in the repo right now; production
  runs them manually on the VPS from `/srv/internnexus`:
  `docker compose --env-file .env --env-file .deploy.env run --rm pipeline`.

Recommended targeted checks:

```bash
# Backend
cd backend && uv run pytest tests/test_import_chains.py -v

# Pipeline
cd pipeline && uv run pytest tests/test_import_chains.py -v
cd pipeline && uv run internnexus-pipeline --help
cd pipeline && uv run internnexus-consolidate-categories --help

# Frontend
cd frontend && pnpm run lint && pnpm test
```

## Project Reality Notes (Keep Accurate)

- The backend has no published ports. Browsers reach it directly only through the
  allowlist in `frontend/api-rewrites.mjs` (job detail by UUID and
  `/api/maintenance`), but it is **not** private: public server actions and page
  renders forward visitor input to many other routes, and the MCP server is
  public. Keep treating every backend route as internet-facing; anonymous routes
  need their own input limits and rate limits.
- Nothing below `backend/app/api/` may import `app.api`. Response contracts live in
  `backend/app/schemas/` precisely so `services/` and `mcp_server.py` can share them.
  `TestLayering` in `backend/tests/test_import_chains.py` enforces this.
- Never resolve a path from `__file__` in `backend/`; import it from
  `backend/app/infra/paths.py` (tests use `backend/tests/paths.py`). Same rule and
  same reason as the pipeline: depth expressions break silently when a file moves.
- Every package directory under `backend/app/` needs an `__init__.py`.
  `backend/pyproject.toml` sets `namespaces = false`, so setuptools silently omits
  any directory without one from the wheel — it fails only in Docker, never in a
  source checkout.
- `backend/tests/unit/` mirrors `backend/app/`; put a new test in the directory
  matching the module it covers.
- Pipeline repo-local entrypoint is `uv run internnexus-pipeline`.
- The underlying pipeline CLI module is `pipeline/cli/run_pipeline.py`.
- Pipeline source adapters live under `pipeline/stages/ingest/sources/`; browser-heavy scrapers are not implemented.
- Pipeline step order is defined once, in `pipeline/runtime/step_order.py`. Company
  discovery was retired; the ATS slug roster is now a curated file read by
  `stages/ingest/sources/registry.py` from `$DISCOVERY_OUTPUT_DIR`. It is the only
  source of Ashby, EU Lever, Recruitee, Workable, Rippling and SmartRecruiters
  slugs, so do not remove that loader.
- Never resolve a path from `__file__` in `pipeline/`; import it from
  `pipeline/infra/paths.py` (tests use `pipeline/tests/paths.py`). Depth-based
  path expressions break silently when a file moves.
- No two modules in `pipeline/` share a basename. Keep it that way.
- A new pipeline subpackage must be added to `[tool.setuptools] packages` in
  `pipeline/pyproject.toml`, or it is missing from the wheel and fails only in Docker.
- `pipeline/tests/unit/` mirrors the source tree; put a new test in the directory
  matching the module it covers.
- Job lifecycle: per-board reconcile (two strikes) plus the orphan sweep in
  `pipeline/repositories/orphan_sweep.py`, which retires boards unverified for
  `sync.board_stale_days` and deactivates jobs no live board lists. The sweep
  refuses to deactivate more than `sync.max_sweep_ratio` of active jobs
  without `--allow-large-sweep`. The pipeline never deletes jobs. Jobs an admin
  took down (`jobs.admin_hidden_at`) are not reactivated by ingest.
- Job searches, counts, facets and the admin's job counts are cached in the backend and
  MCP processes for 3 hours, under a version read from `pipeline_runs`, the pipeline's
  advisory lock, `admin_audit_logs` and the newest `jobs.last_seen`
  (`backend/app/services/jobs/catalog_version.py`). A finished run shows within about
  20 s, an admin edit at once (MCP: 20 s), and during a run entries last 5-15 minutes.
  Commands that neither write a run row nor hold the lock (`--step cleanup`, `--step
  classify`, `--step embed`, `internnexus-consolidate-categories`), manual SQL, and a
  `--step ingest` that only took jobs down while nobody searched show only when
  entries expire. To see them at once, restart `backend` and `mcp` (with
  `REDIS_URL` set, the entries are in Redis and survive that). The frontend keeps its
  company and category lists for another hour.
- Prefer `docker compose` commands; `docker-compose` is compatibility-only.


## High-Signal Files
- `frontend/auth.ts`
- `frontend/lib/auth.server.ts`
- `frontend/lib/config.ts`
- `backend/README.md`
- `backend/app/main.py`
- `backend/app/infra/config.py`
- `backend/app/infra/paths.py`
- `backend/app/models.py`
- `backend/app/api/auth.py`
- `backend/app/api/jobs.py`
- `backend/app/schemas/`
- `backend/app/services/matching/`
- `backend/tests/test_import_chains.py`
- `pipeline/README.md`
- `pipeline/cli/run_pipeline.py`
- `pipeline/runtime/step_order.py`
- `pipeline/runtime/orchestrator/runner.py`
- `pipeline/runtime/orchestrator/sync_safety.py`
- `pipeline/infra/paths.py`
- `pipeline/infra/pipeline_config.py`
- `.github/workflows/ci.yml`
- `pipeline/stages/ingest/fetch_all.py`
- `docker-compose.yml`
- `deploy/compose.prod.yml`

## CI/CD Awareness

- `.github/workflows/ci.yml` tests Python import safety, entrypoints, typing,
  linting, service suites, and browser tests. On pushes to `main` it also builds
  `linux/amd64` images (`ghcr.io/asf0/internnexus-{backend,frontend,pipeline}:<sha>`),
  pushes them to GHCR, and the `deploy` job runs the VPS forced command
  `internnexus <sha>` (pull + `up -d --wait --wait-timeout 1800`, rollback on failure; the
  script is root-owned `/usr/local/bin/deploy-app`, not in this repo).
- **Deploys without downtime:** the server script runs `migrate` while the old version
  still serves, then replaces `backend`, `mcp` and `frontend` one at a time, starting the
  new container before stopping the old one. A failed migration leaves the running site
  untouched. So a migration always runs against live traffic: it must work with the
  previous version's code, build indexes `CONCURRENTLY`, and set a `lock_timeout` for DDL
  that takes a strong lock (see migration 0026). Old and new versions also serve side by
  side for a few seconds.
- That path is used only while `compose.yml` and `.env` on the server are those of the last
  successful deploy (their hash is in `/srv/internnexus/.deploy.inputs`). The first deploy
  after editing either one is a plain `up -d`, with about 20 seconds of downtime.
- Container numbers change with every deploy (`internnexus-backend-3`): use
  `docker compose exec backend`, not a container name.
- The deploy does **not** update `/srv/internnexus/compose.yml`: it only changes image
  tags. After merging a change to `deploy/compose.prod.yml` (CI prints a warning), back
  up the server's file, copy the new one over it, check it with
  `docker compose --env-file .env --env-file .deploy.env config -q`, and run
  `docker compose --env-file .env --env-file .deploy.env up -d --remove-orphans --wait`.
- The `backend` and `mcp` healthchecks call `/ready`, which queries the database through
  pgbouncer, so a broken role, password or pool fails the deploy and rolls it back.
  A rollback only changes image tags: undo a bad `.env` or compose edit by hand.
  The MCP server answers `/ready` only on loopback.
- `deploy/compose.prod.yml` must keep: a healthcheck on every long-running
  service, no published ports, `migrate` as a one-shot that backend/mcp wait on
  with `service_completed_successfully`, and only frontend/mcp on `edge`.
- Pipeline and retention runs are manual on the VPS.
- Admin `PipelineCommand` rows are claimed by the next bare one-shot pipeline run
  (no `--step`/`--resume`/`--fresh`/`--dry-run`/... flags) or by the continuous loop.
- Keep secret usage in workflow files via `${{ secrets.* }}` and `${{ vars.* }}` only.

### Migrate step and `MIGRATE_ALLOW_NEWER_SCHEMA`

The `migrate` one-shot in `deploy/compose.prod.yml` exits 0 when Alembic fails with
"Can't locate revision" (needed on rollback: the old image meets a newer schema). The
same message on a forward deploy means no migration ran. `MIGRATE_ALLOW_NEWER_SCHEMA`
controls it: `1` (default, current behavior) tolerates it and prints a
`WARNING: NO MIGRATION WAS APPLIED` line to the migrate logs; `0` makes it fail the
deploy. The root-owned deploy script (not in this repo) passes `0` when deploying and `1`
only when rolling back, as a process environment variable, which wins over `--env-file`. The
default matters only for an `up` by hand; it could now become `0`.

## Environment and Security

Primary runtime configuration is from repo root `.env` and service-specific env loading in code.

- Backend settings: `backend/app/infra/config.py`
- Frontend auth config: `frontend/auth.ts`
- Container orchestration env wiring: `docker-compose.yml`

Minimum security expectations:

- `AUTH_SECRET` must be strong (backend enforces minimum length).
- OAuth provider credentials and resume encryption keys must never be logged or committed.
- Avoid exposing backend tokens to client-side code paths.

### Application database role

In production `backend` and `mcp` (through `pgbouncer`) connect as `APP_DB_USER` /
`APP_DB_PASSWORD`; `db`, `migrate` and `pipeline` keep the owner role
(`POSTGRES_USER`). Both variables fall back to `POSTGRES_USER` / `POSTGRES_PASSWORD`
when unset, so until the role below exists and the `.env` lines are added,
nothing changes. Set both or neither.

What the backend needs at runtime (checked by grepping `backend/app` and
`packages/internnexus-core`): DML only (including `DELETE`, `SELECT ... FOR UPDATE`),
`pg_advisory_xact_lock`, and `set_config('hnsw.*', ..., true)` (a user-settable
pgvector GUC). No DDL, `CREATE EXTENSION`, `TRUNCATE`, `VACUUM` or session advisory
locks. Migrations and the pipeline stay on the owner role. One-off CLIs
(`app.maintenance`, `app.prune_analytics`, `app.rotate_resumes`) run through the
`backend` service and therefore as the app role.

One-time setup, as the owner on the VPS, from `/srv/internnexus`
(`docker compose --env-file .env --env-file .deploy.env exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'`);
`<owner>` is the value of `POSTGRES_USER`, `<db>` of `POSTGRES_DB`, and pick a long random
password (use hex or base64 characters so it needs no quoting in a `.env` file):

```sql
CREATE ROLE internnexus_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD '<password>';
GRANT CONNECT ON DATABASE <db> TO internnexus_app;
GRANT USAGE ON SCHEMA public TO internnexus_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO internnexus_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO internnexus_app;
-- Tables and sequences created by future migrations (run by <owner>):
ALTER DEFAULT PRIVILEGES FOR ROLE <owner> IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO internnexus_app;
ALTER DEFAULT PRIVILEGES FOR ROLE <owner> IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO internnexus_app;
REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM internnexus_app;
-- 60s, not lower: the location facet and filtered count queries have reached
-- 25-43 s in production (pg_stat_statements, Dec 2026) and would start failing.
ALTER ROLE internnexus_app SET statement_timeout = '60s';
```

Then add to `/srv/internnexus/.env` and redeploy (or run
`docker compose --env-file .env --env-file .deploy.env up -d backend mcp pgbouncer`):

```
APP_DB_USER=internnexus_app
APP_DB_PASSWORD=<password>
```

Check right away. The `/ready` healthchecks make `--wait` fail on a wrong role or
password, but only once the server's compose file has them. Run
`docker compose --env-file .env --env-file .deploy.env exec backend curl -fsS localhost:8000/ready`
(it queries the database) and confirm the site still loads. Rollback is removing those two lines. Filtered listings and
location facets stop earlier, at `HEAVY_QUERY_TIMEOUT_SECONDS` (45 s, `backend/app/infra/db.py`).
The 60 s `statement_timeout` also applies to the
one-off CLIs above; if a long admin or maintenance statement is cancelled, run it as the
owner or `ALTER ROLE internnexus_app RESET statement_timeout`.

### Maintenance Mode

- Admin panel → **Maintenance** (`/admin/maintenance`) toggles a single-row DB flag
  (`maintenance_state`). While on, the frontend proxy (`frontend/proxy.ts`) is the
  only HTTP gate: non-admins get `/maintenance` with `503` + `Retry-After` on
  pages and a `503 MAINTENANCE` JSON body on `/api/*`; signed-in admins (checked
  against the backend's `GET /admin/me` with the visitor's IP forwarded, cached
  60 s per token; if the backend can't answer, the last answer is reused for up
  to 10 min, otherwise it fails closed) see
  the normal site with `Cache-Control: private, no-store` and a banner. `/admin`,
  `/api/auth`, `/api/health` and `/api/internal` are never gated. MCP tools refuse
  to run. The backend does not gate HTTP itself: in production it is reachable
  only through the frontend (not on `edge`, no published ports), and most
  server-side fetches are anonymous, so it could not tell admin renders apart.
- Admin page views during maintenance still fill Next's shared fetch cache
  (anything fetched with `revalidate`; job details are not cached there). Avoid browsing data pages
  mid-migration, or revalidate affected pages once it is done.
- The flag is cached per process for ~5 s (backend and frontend each), so a
  change takes effect within ~10 s. Reads fail open: if the flag can't be read,
  the site stays up.
- CLI fallback (e.g. when the admin panel is broken mid-migration), on the VPS from
  `/srv/internnexus`:
  `docker compose --env-file .env --env-file .deploy.env run --rm backend python -m app.maintenance on --message "..."`
  (also `off`, `status`). Every toggle is written to `admin_audit_logs`.

### Maintenance & Data Retention

- **`RESUME_ENCRYPTION_KEY` is required in production.** New resume ciphertexts use
  this dedicated Fernet key; without it, resume uploads fail. Legacy blobs encrypted
  with the old `AUTH_SECRET`-derived key still decrypt (MultiFernet) until they are
  re-encrypted, so **do not rotate `AUTH_SECRET` before running the rotation below
  once**: rows still under the legacy key would become undecryptable.
- **Rotating the resume key.** Never just replace `RESUME_ENCRYPTION_KEY`: rows written
  under the old key could then not be read by anything. In order:
  1. Move the current key into `RESUME_ENCRYPTION_KEYS_PREVIOUS` (comma-separated,
     decrypt-only) and set the new key as `RESUME_ENCRYPTION_KEY`; redeploy.
  2. Dry run: `docker compose --env-file .env --env-file .deploy.env run --rm backend python -m app.rotate_resumes`. It must
     report `undecryptable=0`; it exits non-zero and lists the row ids otherwise.
  3. Apply: `docker compose --env-file .env --env-file .deploy.env run --rm backend python -m app.rotate_resumes --apply`.
  4. Only after a clean apply, empty `RESUME_ENCRYPTION_KEYS_PREVIOUS`.
- **`IP_HASH_SECRET`** (optional) keys the click-analytics IP pseudonym; falls back to
  `AUTH_SECRET` when unset.
- **Analytics retention.** `mcp_invocations` is pruned by
  `docker compose --env-file .env --env-file .deploy.env run --rm backend python -m app.prune_analytics --apply` (retention
  window: `MCP_INVOCATION_RETENTION_DAYS`, default 90). The former weekly Gitea
  retention job was removed with the migration and will return as a GitHub
  Actions workflow. `pipeline_runs` and job sightings are pruned inline
  during the pipeline's own cleanup step (see `pipeline/repositories/sightings.py`).
