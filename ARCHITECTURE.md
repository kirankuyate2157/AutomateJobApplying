# JobPilot System Architecture

## Overview

**JobPilot** is a targeted, auditable job application and hiring-post outreach automation system. It orchestrates automated LinkedIn/Naukri job applications and enterprise hiring-post discovery while maintaining transparency, control, and testability through layered architecture.

The system is built around **immutable data models**, **pluggable components**, and **lazy initialization** to keep the core light while supporting optional browser automation, LLM integration, and multiple storage backends.

---

## System Architecture Diagram

```
┌─────────────────────────────────────────────────────────────────────┐
│                         CLI Layer (cli.py)                           │
│           Argument parsing, command dispatch, error handling         │
└─────────────────────────────────────────────────┬───────────────────┘
                                                  │
                    ┌─────────────────────────────▼──────────────────────┐
                    │      Core Bootstrap (core/bootstrap.py)             │
                    │  • Load settings from YAML + env vars               │
                    │  • Build AppContext (lazy dependency injection)    │
                    │  • Load plugins dynamically                        │
                    └─────────────────────┬──────────────────────────────┘
                                          │
        ┌─────────────────────────────────▼──────────────────────────────┐
        │          AppContext (core/context.py)                          │
        │  Lazy singleton for the entire runtime session:                │
        │  • Settings                                                    │
        │  • Profile (user data: roles, skills, resume paths)           │
        │  • Repository (storage backend: SQLite/Postgres)              │
        │  • LLM Client (created only if configured)                    │
        │  • Answer Engine (Q&A logic with caching)                     │
        │  • WebDriver (Selenium, shared browser session)               │
        └─────────────┬────────────────────────────────────────────────┘
                      │
        ┌─────────────▼────────────────────────────────────────────────────┐
        │          Feature Runners & Stages (features/*/runner.py)         │
        │  Idempotent, re-runnable pipeline units:                         │
        │                                                                  │
        │  ┌─────────────────┐  ┌─────────────────┐  ┌──────────────────┐ │
        │  │  Jobs Runner    │  │  Posts Runner   │  │  Naukri Runner   │ │
        │  │  (Apply daily   │  │  (Scrape hiring │  │  (Apply to       │ │
        │  │   quota)        │  │   posts from    │  │   naukri.com)    │ │
        │  │                 │  │   feed)         │  │                  │ │
        │  └────────┬────────┘  └────────┬────────┘  └────────┬─────────┘ │
        │           │                    │                    │           │
        │  ┌────────▼────────────────────▼────────────────────▼────────┐  │
        │  │      Repository (Storage: SQLite/Postgres)               │  │
        │  │  Tables:                                                 │  │
        │  │  • jobs (ID, title, company, score, status, resume)     │  │
        │  │  • questions (key, answer, source, confidence)          │  │
        │  │  • posts (post_id, author, text, hiring_score)          │  │
        │  │  • contacts (email, phone, context)                     │  │
        │  │  • mail_queue (outreach messages)                       │  │
        │  │  • outreach_contacts (LinkedIn/email network)           │  │
        │  │  • runs (audit trail: when, what, how many)             │  │
        │  └────────────────────────────────────────────────────────┘  │
        └────────────────────────────────────────────────────────────────┘
                                      │
        ┌─────────────────────────────▼──────────────────────────────────┐
        │       Domain Models (domain/models.py)                         │
        │  Immutable dataclasses shared across all layers:               │
        │  • Job (title, company, score, status)                         │
        │  • JobScore (total, reasons, matched_skills)                   │
        │  • FormField (label, type, options)                            │
        │  • Answer (value, source, confidence)                          │
        │  • Post (post_id, text, author, hiring_score)                 │
        │  • Contact (kind, value, context)                              │
        │  • ApplyResult (status, reason, resume)                        │
        └────────────────────────────────────────────────────────────────┘
```

---

## Core Components

### 1. **CLI & Command System** (`cli.py`, `core/command.py`)

- **Entry point**: `jobpilot` CLI with subcommands (e.g., `jobpilot apply`, `jobpilot answers list`)
- **Dynamic registration**: Commands live in feature modules and auto-register via `core.registry`
- **Lazy parsing**: Pre-parses `--config` to load settings and plugins before the full parser is built
- **Error handling**: Catches `JobPilotError` and exits cleanly; `KeyboardInterrupt` = exit 130

```python
# Example: registering a new command
@dataclass
class Command:
    name: str
    help: str
    run: Callable[[AppContext, Namespace], int]
    configure: Callable[[ArgumentParser], None] = lambda p: None
    needs_context: bool = True

# In a feature module:
cmd = Command(
    name="apply",
    help="Run daily job applications",
    run=cmd_apply,
    configure=configure_apply,
    needs_context=True
)
registry.register(cmd)
```

### 2. **Settings System** (`settings.py`)

- **YAML + environment variables**: Settings are loaded from `config/settings.yaml` and `.env`
- **Type-safe dataclasses**: Unknown keys raise errors; typos caught at startup
- **Sections** (all optional with sane defaults):
  - `ApplySettings`: daily target, dry_run, min_score, delays, max_per_hour
  - `SearchSettings`: keywords, locations, freshness, easy_apply_only, work types
  - `LLMSettings`: provider (gemini, openai, none), model, API key, timeout
  - `AnswerSettings`: confidence thresholds, LLM answer caching
  - `MailSettings`: SMTP config, daily/domain caps, delays
  - `PostSettings`: hiring-post keywords, scrolling limits, AI extraction
  - `NaukriSettings`: separate platform (never mixed with LinkedIn)
  - `DatabaseSettings`: sqlite | postgres backend
  - `MailExportSettings`: bulk mailer integration
  - `FeedSettings`: LinkedIn feed discovery limits

```yaml
# Example config/settings.yaml
apply:
  daily_target: 30
  dry_run: false
  min_score: 50
  delay_min_s: 3
  delay_max_s: 9

llm:
  provider: gemini
  model: gemini-flash-latest
  api_key_env: GEMINI_API_KEY

search:
  locations: ["India"]
  freshness_seconds: 86400
  easy_apply_only: true
```

### 3. **AppContext: Lazy Dependency Injection** (`core/context.py`)

One singleton passed through all stages. Created once, closed once.

```python
@dataclass
class AppContext:
    settings: Settings
    profile: Profile
    repo: Repository
    dry_run: bool = True
    _llm: Any = None
    _driver: Any = None
    
    @property
    def llm(self) -> LLMClient | None:
        if not self._llm_built:
            self._llm = make_llm(self.settings.llm)
        return self._llm
    
    @property
    def driver(self):
        if self._driver is None:
            from ..browser.driver import make_driver
            self._driver = make_driver(self.settings)
        return self._driver
    
    def close(self) -> None:
        if self._driver:
            self._driver.quit()
        self.repo.close()
```

**Why lazy?**
- `jobpilot answers list` must not start Chrome or fetch API keys
- `jobpilot apply` only builds LLM client if configured
- Each heavy dependency is created on first access

### 4. **Domain Models** (`domain/models.py`)

Immutable dataclasses shared by **every layer** (browser, scoring, storage, pipeline):

```python
@dataclass
class Job:
    job_id: str
    title: str
    company: str
    location: str = ""
    work_style: str = ""
    description: str = ""
    url: str = ""
    posted_at: datetime | None = None
    easy_apply: bool = True
    hr_name: str = ""
    hr_link: str = ""
    query: str = ""

@dataclass
class JobScore:
    total: float
    reasons: list[str]
    reject_reason: str | None = None
    matched_skills: list[str]
    required_skills: list[str]

@dataclass
class FormField:
    label: str
    kind: str  # text | number | textarea | select | radio | checkbox
    options: list[str] = field(default_factory=list)
    required: bool = False
    current: str = ""
    handle: Any = None  # Selenium element(s)

@dataclass
class Answer:
    value: str
    source: str  # user | canned | rule:<name> | llm | cache
    confidence: float = 1.0

@dataclass
class Post:
    post_id: str
    url: str = ""
    author: str = ""
    text: str = ""
    posted_text: str = ""  # e.g., "3h"
    query: str = ""
    hrefs: list[str] = field(default_factory=list)

@dataclass
class Contact:
    kind: str  # email | phone | form | ats | link
    value: str
    context: str = ""

@dataclass
class ApplyResult:
    status: str  # applied | dry_run_ok | needs_review | external | failed
    reason: str = ""
    resume: str = ""
    external_url: str = ""
    pending: list[str] = field(default_factory=list)
```

**Key benefit**: No layer imports another layer's internals. Each piece is swappable and testable.

### 5. **Storage Layer** (`storage/db.py`, `storage/db_adapters.py`, `storage/db_factory.py`)

**Single source of truth** for everything JobPilot learns (atomic writes, deduplication, audit trail).

**Tables:**

| Table | Purpose |
|-------|---------|
| `jobs` | Job postings (title, company, score, status, applied_at, resume_used) |
| `questions` | FAQ cache (key, answer, source, confidence) |
| `posts` | Hiring posts from feed (author, text, hiring_score, company) |
| `contacts` | Harvested emails/phones (kind, value, source_id, context) |
| `mail_queue` | Outreach messages pending send |
| `outreach_contacts` | Network contacts (email, LinkedIn URL, status, variant) |
| `runs` | Audit trail (when, dry_run?, counts) |

**Why SQLite by default?**
- Atomic writes (no silent data loss like legacy CSV)
- UNIQUE constraints for deduplication
- Queryable ("applied today?", "yield per search")
- Exportable to CSV/Excel anytime
- Optional Postgres backend for enterprise

**Migrations:**
- **v1**: Core tables (jobs, questions, posts, contacts, mail_queue, runs, search_stats)
- **v2**: Added company + requirements to posts
- **v3**: Outreach automation (outreach_contacts, outreach_messages)

---

## Feature Modules

### A. **Jobs: Daily Application Orchestration** (`features/jobs/`)

**Flow:**
```
for each search spec (best-yield first):
  for each job found:
    dedupe (exists in DB?)
    harvest contacts (HR names from description)
    score (profile match: 0-100)
    filter (min_score, reject reasons)
    pick resume (via ResumeSeisnator)
    throttle (max_per_hour)
    apply (LinkedIn Easy Apply)
    record (status, resume, reason)
    pace (delays between submissions)
until daily quota filled
```

**Runner:**
- `DailyRunner.run()`: Orchestrates the loop, respects `daily_target`, `max_per_hour`
- Calls `QueryPlanner` to generate search specs
- For each job, calls `JobSource.fetch()` and `Applier.apply()`
- Returns `RunSummary` (seen, applied, skipped, failed counts)

**Components:**
- `ports.py`: Abstract interfaces (`JobSource`, `Applier`) — pluggable
- `runner.py`: Pure logic (no browser)
- `stage.py`: Registration & entry point
- `throttle.py`: Sliding-window rate limiter (`max_per_hour`)

**Deduplication:** UNIQUE constraints on job_id prevent double-applying.

### B. **Posts: Hiring-Post Discovery** (`features/posts/`)

Scrapes "hiring Python developer" posts from LinkedIn feed, extracts company/HR names, builds contact database.

**Flow:**
```
for each keyword (past-24h):
  scroll LinkedIn feed
  find posts with hiring signals (keywords: "hiring", "resume", etc.)
  score each post (how likely to hire?)
  if score >= min_hiring_score:
    extract company name (AI-assisted if enabled)
    extract job requirements (optional LLM)
    harvest HR emails/names
    record post + contacts
```

**Components:**
- `runner.py`: Orchestrates scrolling + extraction
- `stage.py`: Entry point
- `LinkedInPostScraper` (in `browser/linkedin/posts.py`): Selenium automation

**Data extraction:**
- Post text parsed for email patterns, LinkedIn links
- Company name from post author's headline (or LLM-assisted)
- Hiring signals: keywords, links to careers pages, HR email domains

### C. **Naukri: Separate Job Board** (`features/naukri/`)

Standalone platform automation (never mixed with LinkedIn).

**Flow:**
```
for each keyword:
  search naukri.com
  apply to matching jobs
  record results
```

**Why separate?**
- Different DOM, selectors, rate limits
- Different scoring (Naukri profiles ≠ LinkedIn)
- Independent refresh schedule (48+ hours between updates)

**Components:**
- `runner.py`: Apply orchestrator
- `stage.py`: Entry point
- `browser/naukri/`: Selenium automation (session, selectors, apply flow)

### D. **Outreach: Email & LinkedIn Networking** (`features/outreach/`)

Builds and executes outreach campaigns to contacts harvested from posts/jobs.

**Tables:**
- `outreach_contacts`: Emails, LinkedIn profiles, status (pending/sent/responded)
- `outreach_messages`: Draft/sent messages, templates, variants

**Flow:**
```
1. Identify contacts (from posts, jobs, feed)
2. Draft messages (template + LLM personalization)
3. Send via SMTP or LinkedIn DM
4. Track responses
5. Schedule follow-ups
```

**Features:**
- A/B testing (variants)
- Daily caps + domain-per-day limits
- Template system (Jinja2)
- SMTP + LinkedIn integration
- Automatic follow-up scheduling

### E. **Feed: LinkedIn Feed Discovery** (`features/feed/`)

Lightweight alternative to posting scraping. Scrolls your home feed for hiring signals.

**vs Posts feature:**
- Posts: Targeted keyword search + deep analysis
- Feed: Passive discovery from your network

---

## Supporting Subsystems

### **Answering Engine** (`answering/`)

Auto-fills form questions during Easy Apply.

**Hierarchy:**
1. **Cache**: Skip LLM if same question answered before
2. **Rules**: Try rules (e.g., "years_experience > 3" → "Yes")
3. **Canned**: Predefined answer (user provided)
4. **LLM**: Ask model (if provider configured + confidence threshold met)

**Components:**
- `engine.py`: Main loop
- `llm.py`: LLM client factory (Gemini, OpenAI, OpenAI-compatible)
- `rules.py`: Simple rule engine
- `normalize.py`: Question text canonicalization
- `options.py`: Form option extraction + matching

**Question caching:**
- Tracks `(label, type, options_tuple)` → answer
- Skips LLM for 100% identical questions
- Fallback to `options.match()` if cache misses but options unchanged

### **Scoring** (`scoring/job_scorer.py`)

Matches job requirements against profile (skills, experience, keywords).

**Algorithm:**
1. Extract skills from job description + required_skills
2. Compare against profile.skills
3. Calculate skill overlap %
4. Apply hard-reject rules (bad keywords: "sales", "bpo", "support")
5. Return `JobScore(total: 0-100, reasons, matched_skills, reject_reason)`

**Naukri-specific scoring** (`naukri/scoring.py`):
- Accounts for Naukri's salary, experience, location fields
- Applies Naukri hard-reject rules

### **Extraction** (`extraction/`)

Harvests structured data from unstructured text.

- `harvest.py`: Email, LinkedIn URLs, HR names from job description
- `contacts.py`: Contact extraction + deduplication
- `skills.py`: Skill extraction from job description
- `timeparse.py`: Parse "posted 3h ago" → datetime

### **Answering: Question Processing** (`answering/options.py`)

Extracts + matches form options intelligently.

```python
# Input: form <select> with options ["Microsoft", "Amazon", "Apple"]
# Logic: User profile has company="Amazon" → match to "Amazon"
# Output: answer = "Amazon", confidence = 1.0
```

### **Resume Selector** (`resumes/selector.py`)

Chooses which resume to upload based on job keywords.

**Heuristics:**
- Exact match (if job mentions "Python", use `resume_python.pdf`)
- Partial match
- Fallback to default resume

### **Search Strategy** (`search/strategy.py`)

Generates search queries from profile + settings.

```python
QueryPlanner.plan() → [
  SearchSpec(query="python developer", location="India", ...),
  SearchSpec(query="backend engineer", location="India", ...),
  ...
]
```

**Two-pass:**
- Pass 1: Recent (< 24h) → hits daily target?
- Pass 2: Older (< 7d) → fill remaining quota

### **Browser Layer** (`browser/`)

Selenium automation abstraction.

**Structure:**
```
browser/
  driver.py              # make_driver() factory
  helpers.py             # common Selenium patterns
  linkedin/
    session.py           # login, maintain session
    selectors.py         # CSS/XPath selectors
    jobs.py              # job search + pagination
    easy_apply.py        # Easy Apply flow
    forms.py             # form parsing
    posts.py             # post scraping
    scrolling.py         # scroll helper
    feed.py              # feed navigation
  naukri/
    session.py
    selectors.py
    jobs.py
    apply.py
```

**Key patterns:**
- One WebDriver instance per session (shared across all stages)
- Lazy start: driver created when first accessed
- Explicit delays between actions (simulate human)
- DOM parsing → domain model (Job, Post, FormField)

### **Reporting & Exports** (`reporting/`)

Converts database into exportable formats.

- `report.py`: JSON summary (applied today, yield by search, etc.)
- `mail_export.py`: CSV for external bulk mailer
- `contact_export.py`: Contact list for CRM
- `exporters.py`: to_csv, to_excel, to_json

### **Profile** (`profile/profile.py`)

User metadata: target roles, skills, resume paths.

```python
@dataclass
class Profile:
    target_roles: list[str]       # "Python Developer", "Backend Engineer"
    skills: list[str]             # "Python", "Django", "PostgreSQL"
    experience_years: int
    resumes: dict[str, Path]      # {slug -> file path}
    answers: dict[str, str]       # canned answers to common questions
    email: str
    phone: str
    linkedin_profile: str
```

**Loaded from:**
- `config/profile.yaml`
- Environment variables
- Lazily refined from job descriptions

---

## Data Flow: A Complete Application

### 1. User runs `jobpilot apply --live`

```
cli.main()
  → pre-parse --config → load settings + plugins
  → build full parser
  → parse args (command="apply", live=True)
  → build_context(args) → AppContext(dry_run=False)
  → cmd.run(ctx, args)
```

### 2. `cmd_apply()` calls `JobsStage.run(ctx)`

```
JobsStage.run(ctx)
  → DailyRunner(ctx.repo, ctx.profile, ctx.settings, ...)
  → DailyRunner.run()
    → remaining = ctx.repo.count_applied_today()
    → for spec in planner.plan():
      → for job in source.fetch(spec):
        → repo.already_applied(job.job_id)?  [skip if yes]
        → score = scorer.score(job)
        → score.total < min_score?  [skip if below]
        → resume = choose_resume(job)
        → throttle.wait()  [respect max_per_hour]
        → result = applier.apply(job, resume)
        → repo.record_apply(job, result)
  → repo.finish_run(counts)
  → return RunSummary
```

### 3. `applier.apply()` = LinkedIn Easy Apply flow

```
LinkedInApplier.apply(job, resume)
  → driver.get(job.url)
  → find "Easy Apply" button
  → click it → modal opens
  → while forms remain:
    → for field in FormField:
      → answer = engine.answer_question(field.label, field.options, ...)
      → fill field with answer
    → click Next / Submit
  → record ApplyResult(status, reason, resume)
```

### 4. Database records the outcome

```
repo.record_apply()
  → INSERT INTO jobs VALUES (
      job_id=job.job_id, 
      title=job.title,
      status='applied' | 'dry_run_ok' | 'needs_review',
      resume=resume_name,
      applied_at=now()
    )
  → dedupe via UNIQUE(job_id)
```

---

## Plugin System

**Goal:** Allow third parties to add commands, stages, features.

**Mechanism:**
1. User lists plugin paths in `settings.yaml`
2. `load_plugins()` imports each module
3. Module registers `Command` or `Stage` via `registry`
4. CLI/runner auto-discovers them

**Example:**
```yaml
# config/settings.yaml
plugins:
  - path: /home/user/my_plugin.py
    enabled: true
```

```python
# my_plugin.py
from jobpilot.core.registry import register_stage

class MyCustomStage:
    name = "custom"
    description = "My feature"
    def run(self, ctx):
        # ... custom logic
        return StageResult(stage="custom", ok=True, counts={...})

register_stage(MyCustomStage)
```

---

## Configuration & Secrets

**Three-layer loading:**
1. **Code defaults**: Defined in `settings.py` dataclasses
2. **config/settings.yaml**: User overrides
3. **Environment variables**: Secrets (API keys, DB credentials)

**Secret variables:**
- `GEMINI_API_KEY`: LLM provider key
- `SMTP_USER`, `SMTP_APP_PASSWORD`: Email credentials
- `DATABASE_URL`: Postgres DSN (if not in YAML)
- `BROWSER_DEBUG`: Enable Selenium logging

**Why not hardcode secrets?**
- Safe to commit `settings.yaml`
- Secrets stored in `.env` / GitHub Secrets
- Different values per environment (dev/staging/prod)

---

## Testing Strategy

**Unit tests** (`tests/`):
- Domain logic (scoring, extraction): no browser, no DB
- Answering rules: mock LLM
- Database: in-memory SQLite for speed

**Example:**
```python
# test_core.py
def test_job_scorer_matches_skills():
    profile = Profile(skills=["Python", "Django"])
    job = Job(title="...", description="needs Python and PostgreSQL")
    scorer = JobScorer(profile)
    score = scorer.score(job)
    assert "Python" in score.matched_skills
    assert "Django" not in score.matched_skills

# test_answering.py
def test_rule_engine_years_experience():
    rules = Rules(profile_years=5)
    answer = rules.answer("How many years experience?")
    assert answer.value == "5" and answer.source == "rule:years_experience"
```

**No browser tests:**
- Selenium tests are slow, fragile, environment-dependent
- Instead: mock `JobSource` returning test jobs
- Test the runner logic in isolation

**Continuous integration:**
```bash
pytest tests/ --cov --tb=short
ruff check src tests
mypy src
```

---

## Deployment: Local vs. Cloud

### Local (default)
```
~/.jobpilot/
  ├── config/
  │   └── settings.yaml
  ├── resumes/
  │   ├── resume_default.pdf
  │   └── resume_python.pdf
  ├── data/
  │   └── jobs.db (SQLite)
  └── logs/
      └── jobpilot.log
```

**Run:**
```bash
jobpilot apply --live
jobpilot answers list
jobpilot report
```

### Cloud (future)
- Postgres backend (`--database-url postgresql://...`)
- Shared state across machines
- Scheduled runs via cron / GitHub Actions

**Example GitHub Actions workflow:**
```yaml
name: Daily Applications
on:
  schedule:
    - cron: "0 8 * * *"  # 8 AM daily
jobs:
  apply:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v3
      - run: pip install -e .
      - run: jobpilot apply --live
        env:
          GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}
          DATABASE_URL: ${{ secrets.DATABASE_URL }}
```

---

## Error Handling & Observability

### Exceptions
```
JobPilotError (base)
  ├── ConfigError         (invalid settings)
  ├── ProfileError        (missing profile data)
  ├── DailyLimitReached   (quota hit)
  ├── ManualInterventionRequired  (security checkpoint)
  └── StorageError        (DB corruption)
```

### Logging
- **INFO**: Job applied, LinkedIn Easy Apply step X/Y, mail sent
- **DEBUG**: FormField matched, regex extraction, cache hit/miss
- **WARNING**: Low score, external redirect, retry attempt
- **ERROR**: DB error, LLM timeout, Chrome crash

### Audit Trail
```sql
SELECT * FROM runs ORDER BY started_at DESC
  → started_at, finished_at, dry_run, applied, skipped, failed, notes

SELECT * FROM jobs WHERE applied_at > CURRENT_DATE
  → applied today: resume, reason, score
```

---

## Design Decisions

| Decision | Why |
|----------|-----|
| **Lazy dependencies** | `jobpilot answers list` must not need Chrome or API keys |
| **One WebDriver** | Maintains session state; parallel browsers = rate-limit risk |
| **Immutable domain models** | No hidden state; testable, predictable |
| **Pluggable applicators** | Swap LinkedIn/Naukri/Indeed without changing runner logic |
| **SQLite default** | No server setup required; Postgres for enterprise |
| **YAML + env vars** | Secrets never in repo; config is code review-able |
| **Dry-run default** | Safe; users opt-in to live submissions |
| **Answer caching** | Avoids repeated LLM calls for identical questions |
| **Two-pass search** | Recent jobs first → hits quota faster |
| **Explicit deduplication** | UNIQUE constraints prevent race conditions |
| **Audit trail tables** | "What did the bot do today?" answerable at any time |

---

## Limitations & Trade-offs

| Issue | Current | Future |
|-------|---------|--------|
| **Rate limiting** | Sliding window (12/hour) | Adaptive based on LinkedIn feedback |
| **Captcha handling** | Manual only | ML-based solving (not recommended) |
| **Account security** | Requires monitoring | 2FA-aware session manager |
| **Parallel browsing** | Single session only | Multi-session with separate profiles |
| **LLM accuracy** | High-confidence threshold (0.7) | Fine-tuning on job descriptions |

---

## Quick Start for Developers

**Clone & setup:**
```bash
git clone https://github.com/neosoft/.../AutomateJobApplying
cd AutomateJobApplying
python -m venv .venv && source .venv/bin/activate
pip install -e .[browser]
```

**Configure:**
```bash
cp config/settings.example.yaml config/settings.yaml
# Edit: add locations, target roles, API keys
```

**Test:**
```bash
pytest tests/ -v
```

**Run (dry):**
```bash
jobpilot apply --dry-run
```

**Run (live):**
```bash
jobpilot apply --live  # Only if you're confident
```

**Check results:**
```bash
jobpilot report
jobpilot answers list
```

---

## Module Dependency Graph

```
cli.py
  ├─ core/bootstrap.py
  │   ├─ core/context.py
  │   │   ├─ answering/engine.py
  │   │   │   ├─ answering/llm.py
  │   │   │   ├─ answering/rules.py
  │   │   │   └─ answering/normalize.py
  │   │   ├─ profile/profile.py
  │   │   ├─ storage/db.py
  │   │   └─ browser/driver.py (lazy)
  │   └─ core/plugins.py
  │
  ├─ features/jobs/stage.py
  │   └─ features/jobs/runner.py
  │       ├─ scoring/job_scorer.py
  │       ├─ search/strategy.py
  │       ├─ resumes/selector.py
  │       ├─ extraction/harvest.py
  │       └─ browser/linkedin/easy_apply.py
  │
  ├─ features/posts/stage.py
  │   └─ features/posts/runner.py
  │       ├─ extraction/contacts.py
  │       └─ browser/linkedin/posts.py
  │
  ├─ features/naukri/stage.py
  │   └─ features/naukri/runner.py
  │       └─ browser/naukri/apply.py
  │
  ├─ features/outreach/stage.py
  │   ├─ features/outreach/mailer.py
  │   └─ features/outreach/templates.py
  │
  ├─ features/feed/stage.py
  │   └─ browser/linkedin/feed.py
  │
  └─ reporting/report.py
      └─ reporting/exporters.py
```

---

## Summary

JobPilot is a **layered, pluggable, auditable automation system** designed for transparency and control. The architecture enables:

- **Testability**: Pure logic layers separated from browser/API layers
- **Extensibility**: Add commands, stages, or platforms without core changes
- **Safety**: Lazy initialization, dry-run defaults, explicit audit trail
- **Maintainability**: Immutable data models, clear contracts, type hints
- **Scalability**: SQLite → Postgres, single browser → multi-platform

The system balances **automation** (batch job applications, outreach) with **human control** (dry-run, manual intervention flags, transparency logs).
