# Platform automation: branch, testing and code layout

One stable system (`dev`). One **single platform at a time** is built in its own
branch, fully tested, and then merged into `dev`. LinkedIn is already done —
other platform code must never be mixed into LinkedIn modules. Shared
infrastructure (Chrome, DB, settings, answer engine, scoring, exports) is
reused, not copied.

## Branches

| Branch | Purpose |
|---|---|
| `dev` | Stable, green system. Holds LinkedIn plus every platform that has passed testing. |
| `feature/naukri-apply-automation` | Naukri work; merge into `dev` after complete testing. |
| `feature/indeed-apply-automation` | Indeed work, started later from the then-current `dev`. |

Rules:
1. **One platform per branch.** Start from the latest `dev` and merge `dev`
   into the branch regularly to pick up core fixes.
2. **Finish and test the whole platform in the branch** — unit tests, dry run,
   then a small live smoke test. Only after it works end-to-end do we merge
   that single platform into `dev`.
3. **Never mix platform code into LinkedIn.** Platform selectors, stages,
   commands and tables live under their own module, not in
   `src/jobpilot/browser/linkedin/**`.
4. **Reuse common infrastructure**: browser driver, DB factory (SQLite /
   PostgreSQL), settings, profile, answer engine, scorer, exporters, logging.
   A platform gets its own commands and its own data tables, but the system
   around them stays the same.

```bash
# start / refresh a platform branch
git switch feature/naukri-apply-automation
git fetch origin && git merge dev

# after full testing, merge the finished platform into dev
git switch dev && git merge feature/naukri-apply-automation
```

## Shared vs platform-specific

**Shared (never duplicated):** `browser/driver.py`, `storage/` (SQLite +
Postgres backend), `settings.py`, `profile/`, `answering/`, `scoring/`,
`reporting/` exporters, `core/` registry, logging.

**Platform-specific:** one module under `platforms/<name>/` containing its own
selectors, source/applier, stage, CLI commands, config file, and DB tables.

Data tables are **separate per platform** (`naukri_jobs`,
`naukri_applications`, later `indeed_jobs`, …) inside the same database. One
platform's runs can never overwrite another's state. Exports and reporting use
the shared exporters, with platform datasets added by the platform module.

## Code layout

```
platforms/
├── __init__.py
├── naukri/
│   ├── __init__.py        # registers the stage + CLI commands on import
│   ├── selectors.py       # Naukri-only selectors
│   ├── source.py          # JobSource: iter_jobs()
│   ├── applier.py         # Applier: apply()
│   ├── storage.py         # Naukri-only tables / queries
│   ├── config.yaml        # Naukri-only settings (loaded by the plugin)
│   └── tests/
└── indeed/                # separate branch, later
```

Enable a platform in `config/settings.yaml`:

```yaml
plugins: [platforms.naukri]     # add platforms.indeed later, in its own branch
pipeline:
  stages: [posts, jobs, naukri, outreach]
```

The plugin loader imports each module in isolation: a broken platform plugin is
logged and skipped, so the built-in LinkedIn stages still load.

## Reuse the core ports instead of duplicating

A new job board only needs two implementations:

* `JobSource.iter_jobs(spec) -> Iterator[Job]` — from `features/jobs/ports.py`
* `Applier.apply(job, resume_path) -> ApplyResult`

Everything else is inherited: scoring, answer engine, daily quota/throttle,
deduplication, contact harvesting, reporting and the shared database.
