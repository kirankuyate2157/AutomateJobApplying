# Platform automation: branches and code layout

This repository has one **stable core** and one **branch per job platform**.
That keeps a half-finished Naukri or Indeed scraper from breaking LinkedIn
scraping, and lets each platform move at its own pace.

## Branches

| Branch | Purpose |
|---|---|
| `dev` | Stable core only: LinkedIn scrapers, exports, DB, answer engine, CLI. Always green, always the merge base. |
| `feature/naukri-apply-automation` | Naukri-only work. |
| `feature/indeed-apply-automation` | Indeed-only work (when started). |
| `feature/<platform>-automation` | Any future platform. |

Rules:
1. **Always start a platform branch from the latest `dev`**, and pull `dev` into
   it regularly (`git switch feature/<platform>-... && git merge dev`). That is
   how core fixes reach every platform without mixing platform code together.
2. **Never merge one platform branch into another.** They share code only
   through `dev`.
3. **Never put platform-specific code in `dev`.** A platform is merged into
   `dev` only after it has its own tests and a stable run.
4. Core files (`src/jobpilot/browser/linkedin/**`, `features/jobs`, `features/posts`,
   `features/feed`, storage, reporting, CLI) are off-limits to platform work
   unless a change is genuinely reusable — then it goes into `dev` first.

```bash
# start a new platform
git switch dev && git pull origin dev
git switch -c feature/<platform>-automation

# keep it current with stable core
git switch feature/<platform>-automation
git fetch origin && git merge dev
```

## Code layout

Platform code lives **outside** the core package, in a top-level `platforms/`
directory. The project root is automatically added to `sys.path`, so these are
normal importable plugins:

```
platforms/
├── __init__.py
├── naukri/
│   ├── __init__.py        # registers the stage + CLI on import
│   ├── source.py          # JobSource: iter_jobs()
│   ├── applier.py         # Applier: apply()
│   ├── selectors.py       # Naukri-only selectors (never touch LinkedIn ones)
│   └── tests/
└── indeed/
    └── ...                # separate branch
```

Enable only what you want in `config/settings.yaml`:

```yaml
plugins: [platforms.naukri]        # add platforms.indeed later, in its own branch
pipeline:
  stages: [posts, jobs, naukri, outreach]
```

The plugin loader imports each module in isolation: if one platform plugin is
broken, it is logged and skipped — the built-in stages still load.

## Reuse instead of duplicating

A new job board only needs to implement two ports from
`src/jobpilot/features/jobs/ports.py`:

* `JobSource.iter_jobs(spec) -> Iterator[Job]`
* `Applier.apply(job, resume_path) -> ApplyResult`

Everything else is inherited from the core: scoring, answer engine, daily
quota/throttle, deduplication, contact harvesting, reporting and the shared
database (SQLite locally or central PostgreSQL via `database.backend`).

For platforms that have no classic "job cards" (e.g. hiring posts), reuse the
same pattern as the LinkedIn post/feed scrapers and feed contacts into
`Repository.add_contact()` — the export commands already handle every contact
kind.
