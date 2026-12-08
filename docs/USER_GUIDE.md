# JobPilot User Guide

Complete guide to running the LinkedIn hiring-post scraper, email/contact extraction, and network outreach automation.

---

## Table of Contents

1. [What This Project Does](#what-this-project-does)
2. [Current Branch Status](#current-branch-status)
3. [Quick Start](#quick-start)
4. [Running the Scrapers](#running-the-scrapers)
5. [Running Network Outreach](#running-network-outreach)
6. [Running Email Outreach](#running-email-outreach)
7. [Exporting Data](#exporting-data)
8. [Data Integrity & Deduplication](#data-integrity--deduplication)
9. [Configuration](#configuration)
10. [File Structure](#file-structure)
11. [Troubleshooting](#troubleshooting)
12. [Daily Workflow](#daily-workflow)
13. [Exported Files](#exported-files)

---

## What This Project Does

JobPilot automates LinkedIn hiring-post discovery and contact extraction:

- **Posts Scraper**: Scrapes LinkedIn content search by hiring keywords (71 keywords: Python, Django, AI, RAG, LangChain, Node.js, FastAPI, Full Stack, React, Next.js, Java, Senior/Mid-level 3-4+ years, etc.)
- **Feed Scraper**: Scrapes LinkedIn main feed for organic hiring posts
- **Network Outreach**: Connects with HR/recruiters on LinkedIn via "Grow your network" page, with A/B message testing, deduplication, daily caps, and follow-up scheduling
- **Email Outreach**: Drafts and sends application emails via SMTP with rate limiting
- **Export**: Writes all data to CSV + Excel

All data is stored in SQLite (`data/jobpilot.db`) — nothing is ever erased. Re-running only adds new data and skips duplicates automatically.

---

## Current Branch Status

| Branch | Purpose | Status |
|---|---|---|
| `main` | Production (stable) | Do not commit directly |
| `dev` | Integration (all features merged) | **You are here** |
| `feature/linkedin-posts-hiring-scraper` | Content search scraper | Merged into dev |
| `feature/linkedin-feed-scraper` | Main feed scraper | Merged into dev |
| `feature/linkedin-network-outreach` | Connect/DM/followup/referral | Merged into dev |
| `feature/easy-apply-manual-control` | Easy Apply jobs | Existing |

**Working tree: clean** — all code committed and pushed to origin.

---

## Quick Start

### Activate Virtual Environment
```bash
cd /home/neosoft/myWork/AutomateJobApplying
source .venv/bin/activate
```

### Check Available Commands
```bash
.venv/bin/jobpilot --help
```

---

## Running the Scrapers

### Posts Scraper (Content Search)
Scrapes LinkedIn content search results for hiring keywords.

```bash
.venv/bin/jobpilot posts
```

- Scrapes **71 hiring keywords** across Python, Django, AI, RAG, LangChain, Node.js, FastAPI, Full Stack, React, Next.js, Java, Senior/Mid-level (3-4+ years), and more
- Each keyword scrolls through LinkedIn results, expands "…more" text, and extracts emails from post content
- ~826 posts/hour during active LinkedIn hours
- Deduplicates automatically (skips already-scraped posts)
- Stores in SQLite: `data/jobpilot.db`

### Feed Scraper (Main Feed)
Scrapes your LinkedIn main feed for organic hiring posts.

```bash
.venv/bin/jobpilot feed
```

- Opens `linkedin.com/feed/`
- Scrolls through feed, checks each post for hiring signals
- Skips non-hiring posts (LinkedIn News, puzzles, promotions, profile views)
- Faster but yields fewer results than keyword search

---

## Running Network Outreach

### Connect with HRs/Recruiters
```bash
.venv/bin/jobpilot network connect --limit 20
```

- Opens `linkedin.com/mynetwork/grow/` (reliable "Connect" buttons)
- Finds HR/recruiter/hiring professional posts
- Filters by job title keywords (hr, recruiter, talent, hiring, people ops, etc.)
- Clicks "Connect" buttons with randomized delays (30-90s)
- A/B tests 3 message variants per person
- Daily cap: 20 connections/day

### Send Direct Messages
```bash
.venv/bin/jobpilot network dm --limit 10
```

### Send Follow-ups (Auto-scheduled)
```bash
.venv/bin/jobpilot network followup --limit 10
```
- Sends follow-ups 3, 7, and 14 days after initial contact
- Stops after 5 messages per person

### Send Referral Requests
```bash
.venv/bin/jobpilot network referral --limit 10
```

### View Statistics
```bash
.venv/bin/jobpilot network stats
```

---

## Running Email Outreach

### Draft Emails from Extracted Contacts
```bash
.venv/bin/jobpilot mail draft
```
- Creates mail drafts from extracted email contacts
- Only drafts for hiring-related posts/jobs
- Deduplicates by email address

### Review Pending Drafts
```bash
.venv/bin/jobpilot mail list
```

### Approve Drafts
```bash
.venv/bin/jobpilot mail approve
```

### Send Approved Emails
```bash
.venv/bin/jobpilot mail send --limit 10
```
- Requires `mail.enabled: true` and SMTP credentials in `.env`
- Daily cap: 40 emails/day
- Per-domain cap: 2 emails/day
- Randomized delays between sends

---

## Exporting Data

### Export All Data to CSV + Excel
```bash
.venv/bin/jobpilot export
```

Creates:
| File | Description |
|---|---|
| `data/exports/jobpilot_YYYY-MM-DD.xlsx` | Full Excel with all datasets |
| `data/exports/csv/hiring_contacts.csv` | All contacts: email, company, requirements, author, source_url, search_keyword, context |
| `data/exports/csv/contacts.csv` | All extracted contacts (emails, phones, links) |
| `data/exports/csv/hiring_posts.csv` | All scraped hiring posts |
| `data/exports/csv/all_jobs.csv` | All job applications |
| `data/exports/csv/mail_queue.csv` | Mail queue status |

### Fresh Contacts Export (Recent Only)
The system also generates date-filtered exports:
- `data/exports/csv/hiring_contacts_fresh_nov24_26.csv` — 520 unique emails from Nov 24-26
- `data/exports/csv/hiring_contacts_fresh_nov25_26.csv` — Fresh emails Nov 25-26

---

## Data Integrity & Deduplication

### SQLite Database (`data/jobpilot.db`)

| Table | Purpose |
|---|---|
| `posts` | Scraped posts (post_id, url, author, text, query, is_hiring, hiring_score, company, requirements, first_seen) |
| `contacts` | Extracted emails/phones/links (kind, value, source_type, source_id, context, first_seen) |
| `outreach_contacts` | Outreach tracking with UNIQUE(kind, value) dedup |
| `outreach_messages` | Sent messages with A/B variant tracking |
| `outreach_campaigns` | Campaign management |
| `mail_queue` | Email draft queue |

### Safety Rules
- **Nothing is ever erased** — `INSERT OR IGNORE` on all tables
- **Duplicates are auto-skipped** — same email/person never processed twice
- **Re-running only adds new data** — safe to run repeatedly
- **Backup recommended** — `data/jobpilot.db` is a single file; copy it regularly

---

## Configuration (`config/settings.yaml`)

```yaml
posts:
  enabled: true
  date_filter: past-24h          # LinkedIn content-search filter
  max_scrolls: 15                # Scrolls per keyword
  max_posts_per_keyword: 60      # Max posts per keyword
  min_hiring_score: 3            # Minimum score to count as hiring
  ai_extract: false              # LLM refinement (needs API key)
  analyze_each_page: false       # Open each post page (slower, more emails)
  keywords:                      # 71 hiring keywords
    - "hiring python developer"
    - "hiring django developer"
    - "hiring AI engineer"
    - "hiring RAG engineer"
    - "hiring LangChain developer"
    - "hiring node js developer"
    - "hiring FastAPI developer"
    - "hiring full stack developer"
    - "hiring react developer"
    - "hiring Next.js developer"
    - "hiring java developer"
    - "hiring senior software engineer"
    - ... (and 60 more)

feed:
  enabled: true
  max_scrolls: 12
  max_posts: 60
  min_hiring_score: 3

outreach:
  enabled: true
  daily_cap_connection: 20       # Max connections/day
  daily_cap_dm: 15               # Max DMs/day
  daily_cap_followup: 15
  daily_cap_referral: 10
  delay_min_s: 30                # Min delay between messages (anti-spam)
  delay_max_s: 90
  delay_per_domain_min_s: 60
  delay_per_domain_max_s: 180
  followup_1_days: 3
  followup_2_days: 7
  followup_3_days: 14
  ai_extract: false
  max_messages_per_person: 5     # Stop contacting after 5 messages
  dry_run: true                  # Prepare drafts, review before sending

browser:
  headless: false                # Set true for headless mode
  user_data_dir: data/chrome-profile  # Persistent LinkedIn login
  window_size: 1366,900
  page_load_timeout_s: 40

# Storage backend: local SQLite (default) or a central PostgreSQL server.
database:
  backend: sqlite                # sqlite | postgres
  # postgres_dsn: "postgresql://user:pass@host:5432/jobpilot"
  postgres_dsn_env: DATABASE_URL # used when postgres_dsn is empty

mail_export:
  export_dir: ../mailing/data    # mail-ready CSV destination
  sent_via: smtp
  default_name: HR
```

---

## Central Database (multiple machines, PostgreSQL)

By default everything lives in the local `data/jobpilot.db` (SQLite). If you
run the same code on several machines and want one shared dataset instead of
several drifting copies, switch to a central PostgreSQL server:

```bash
# optional extra, once per machine
.venv/bin/pip install "jobpilot[postgres]"
```

Put the connection string in `.env` (never in settings.yaml):

```dotenv
DATABASE_URL=postgresql://user:password@your-host:5432/jobpilot
```

And switch the backend in `config/settings.yaml`:

```yaml
database:
  backend: postgres
  postgres_dsn_env: DATABASE_URL
```

All commands then use the shared database. If two machines scrape the same
post/contact, the existing deduplication (`UNIQUE(kind, value)`, case-insensitive
value index, `INSERT ... ON CONFLICT`) prevents duplicate rows. No data is
copied from the local SQLite file — point each machine at the same DSN and
start fresh, or import once.

To go back to local storage, set `database.backend: sqlite` again. The local
`data/jobpilot.db` is never modified by the Postgres backend.

---

## File Structure

```
src/jobpilot/
├── browser/
│   ├── linkedin/
│   │   ├── posts.py          # Content search scraper
│   │   ├── feed.py           # Main feed scraper
│   │   ├── selectors.py      # All LinkedIn CSS/XPath selectors
│   │   └── session.py        # Login/session handling
├── features/
│   ├── posts/
│   │   ├── runner.py         # Posts pipeline logic
│   │   └── stage.py          # CLI command: jobpilot posts
│   ├── feed/
│   │   ├── runner.py         # Feed pipeline logic
│   │   └── stage.py          # CLI command: jobpilot feed
│   ├── outreach/
│   │   ├── runner.py         # Email outreach logic
│   │   ├── stage.py          # CLI command: jobpilot mail
│   │   ├── network.py        # LinkedIn network automation
│   │   ├── network_stage.py  # CLI command: jobpilot network
│   │   ├── contacts.py       # Email extraction from post text
│   │   ├── mailer.py         # SMTP sender with rate limiting
│   │   └── templates.py      # Email templates
├── storage/
│   └── db.py                 # SQLite repository (migration v3)
├── settings.py               # All settings dataclasses
└── core/
    ├── plugins.py            # Module discovery
    └── registry.py           # Stage/command registry

data/
├── chrome-profile/           # Persistent LinkedIn login
├── jobpilot.db               # SQLite database
└── exports/
    ├── csv/
    │   ├── hiring_contacts.csv          # All contacts
    │   ├── hiring_contacts_fresh_nov24_26.csv  # Fresh contacts Nov 24-26
    │   ├── hiring_contacts_fresh_nov25_26.csv  # Fresh contacts Nov 25-26
    │   └── jobpilot_YYYY-MM-DD.xlsx     # Full Excel export
```

---

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `0 containers in DOM` | LinkedIn rotated CSS classes | Update `POST_CONTAINERS` in `selectors.py` with current class names (inspect LinkedIn DOM) |
| Chrome opens but no content loads | Login/checkpoint wall | Manually log in via the Chrome window, then re-run |
| `0 posts scanned` | No matching posts found | Try different keywords, increase `max_scrolls`, or use `jobpilot feed` |
| Emails not sending | `mail.enabled: false` or missing SMTP credentials | Set `mail.enabled: true`, configure `SMTP_USER`/`SMTP_APP_PASSWORD` in `.env` |
| Daily cap reached | Daily limit hit | Wait until tomorrow or increase `daily_cap_*` in settings |
| Chrome closes immediately | Profile/login issue | Run with `headless: false` first to manually log in |

### LinkedIn hash rotations (self-healing)
Post cards are found by **structure**, stable attributes (URN / `componentkey`),
and semantic classes before any hash class is tried. If LinkedIn rotates its
hashes, the scraper normally keeps working without a code change.

If a keyword falls all the way through to the CSS fallbacks, the detector's
last strategy (`discovered`) reads the live DOM, finds the hash-like class that
repeats on post-shaped blocks, and uses it **in that same run**. The log line
looks like:

```
WARNING posts: auto-discovered new hash classes ['newxyz'] (10 containers) — no selectors.py edit needed
```

So there is nothing to update manually after a rotation. `scripts/inspect_post_dom.py`
is still available if you want to see the current classes/keys for debugging:

```bash
.venv/bin/python scripts/inspect_post_dom.py --keyword "hiring python developer"
```

If you ever want the discovered class added permanently to the CSS fallback
list, copy it from the log into the bottom of `POST_CONTAINERS` in
`browser/linkedin/selectors.py` (optional — not required for scraping).

---

## Daily Workflow

```bash
# 1. Scrape new hiring posts
.venv/bin/jobpilot posts

# 2. Scrape feed (optional supplement)
.venv/bin/jobpilot feed

# 3. Connect with HR/recruiters (daily cap: 20)
.venv/bin/jobpilot network connect --limit 20

# 4. Send due follow-ups
.venv/bin/jobpilot network followup --limit 10

# 5. Export everything
.venv/bin/jobpilot export

# 6. Review email drafts
.venv/bin/jobpilot mail list

# 7. Approve drafts
.venv/bin/jobpilot mail approve

# 8. Send approved emails (daily cap: 40)
.venv/bin/jobpilot mail send
```

---

## Mail-Ready CSV Export (for the bulk mail sender)

The external mailer (`/home/neosoft/myWork/mailing/application_mail_sender_new3yr.py`)
reads a CSV with this header:

```
Email,Name,Pronounce,Requirement,Company,Index,Last_Status,Notes,CC,Date_YYYY-MM-DD,Last_Sent_At,Sent_Via
```

`jobpilot export-mail` writes that format **uniquely** — every email is recorded
in `mail_exported_contacts`, and any email already present in an existing
`mailing/data/*.csv` is skipped too. A second run in the morning or evening
therefore never exports or re-sends the same contact twice. Each run creates a
**new** file (`dec_04_2026.csv`, then `dec_04_2026_B.csv`, `dec_04_2026_C.csv`,
...) and never overwrites an earlier one. The exact path is printed after the
run. Existing `jobpilot export csv/xlsx` is unchanged.

```bash
# dry run: see how many contacts would be exported, write nothing
.venv/bin/jobpilot export-mail --dry-run

# real export into ../mailing/data/ (default)
.venv/bin/jobpilot export-mail

# only contacts sent after a given time
.venv/bin/jobpilot export-mail --since "2026-12-04 09:00"

# only contacts with a SENT row in JobPilot's own mail_queue
# (note: currently empty because sending is done by the external mailer)
.venv/bin/jobpilot export-mail --only-sent

# cap the batch, override the output directory, or re-export old contacts
.venv/bin/jobpilot export-mail --limit 60 --dir /some/other/dir
.venv/bin/jobpilot export-mail --include-exported
```

Then feed the **printed** file path to the mailer directly (its `.env`
`CSV_PATH` still points at the old file, so use `--csv`):

```bash
cd /home/neosoft/myWork/mailing
python3 application_mail_sender_new3yr.py --csv ./data/dec_04_2026.csv --dry-run --start 1 --count 10
# when happy, replace --dry-run with the real send:
python3 application_mail_sender_new3yr.py --csv ./data/dec_04_2026.csv --start 1 --count 60
```

### Exporting every contact type (phone, links, ATS, LinkedIn jobs, etc.)
`export-mail` is deliberately email-only because that is all the bulk sender
can use. For everything else — phones, profile/job links, short links, ATS
links, LinkedIn jobs — use `export-contacts`. It writes all v6 metadata
(display name, company, role, requirements, first/last seen, sighting count,
source URL) to a fresh file in `data/exports/`, and never overwrites an older
one (`contacts_2026-12-04.csv`, then `_B.csv`, `_C.csv`, ...):

```bash
# all contacts, all kinds
.venv/bin/jobpilot export-contacts

# only contacts last seen after a given time
.venv/bin/jobpilot export-contacts --since "2026-12-03 20:00:00"

# ONLY brand-new contacts first seen today (no re-sightings of older ones),
# deduplicated by kind+value. `--since` overrides the default (today).
.venv/bin/jobpilot export-contacts --fresh-only --dry-run
.venv/bin/jobpilot export-contacts --fresh-only                 # today
.venv/bin/jobpilot export-contacts --fresh-only --since "2026-12-05 07:00"

# only phones and links
.venv/bin/jobpilot export-contacts --kinds phone,link

# preview / cap / override destination
.venv/bin/jobpilot export-contacts --dry-run --limit 500 --dir /other/dir
```

---

## Naukri platform (separate from LinkedIn)

Naukri is a separate platform module: `browser/naukri/`, `features/naukri/`,
`naukri/`. It reuses the shared Chrome driver, DB connection, scoring and
exports, but has **its own commands and its own tables**
(`naukri_jobs`, `naukri_profile_updates`) — it never writes to LinkedIn's
`jobs` table. See `docs/PLATFORM_BRANCHES.md` for the branch rules.

Enable it in `config/settings.yaml` (off by default):

```yaml
naukri:
  enabled: true
  keywords: ["software engineer", "full stack developer", "ai engineer", "llm engineer"]
  locations: ["India", "Remote"]
  target_titles: ["software engineer", "full stack", "ai engineer", "llm engineer"]
  freshness_days: 2          # only jobs posted in the last 2 days
  experience_max: 8
  min_score: 30
  salary_floor: 1000000      # 10 LPA (parses "17-30 Lacs PA" on cards)
  daily_cap: 20
  max_per_company: 2         # at most 2 applied/queued jobs per company per day
  dry_run: true
```

Optional login credentials in `.env`: `NAUKRI_EMAIL`, `NAUKRI_PASSWORD`.
Leave them empty to use the persistent Chrome profile; the command pauses for
you to finish any OTP/captcha in the visible browser. To keep a dedicated
Naukri login, set `naukri.use_separate_profile: true` — it then uses
`data/naukri-profile` instead of the LinkedIn profile.

The results tab is kept open: each job is opened in its own tab and closed in a
`finally` block, so the next card is always read from the live results page.
Before opening a job, cards already in the DB, avoid-list matches, duplicate
listings and the 2-per-company cap are skipped. External company-site jobs are
recorded with their final URL and their description is passed through the
shared contact harvester.

```bash
# check the session
.venv/bin/jobpilot naukri-login

# search only (never applies)
.venv/bin/jobpilot naukri-search --limit 20 --dry-run

# full search -> score -> apply cycle (dry run first!)
.venv/bin/jobpilot naukri-apply --limit 5 --dry-run
.venv/bin/jobpilot naukri-apply --limit 5 --live     # only when ready

# one daily cycle: login -> profile refresh (if due) -> search + apply
.venv/bin/jobpilot naukri-run-daily --dry-run

# profile refresh only (re-upload resume + rotate headline)
.venv/bin/jobpilot naukri-profile-refresh --dry-run

# counts from the Naukri table
.venv/bin/jobpilot naukri-report
```

**How applying works:** clicking Apply opens a right-hand **chatbot drawer**
(not a dialog). Recruiter questions appear in chat bubbles; the bot reads the
latest question, types an answer into the contenteditable input and clicks
"Save" to send it, uploads the configured resume when the drawer offers it,
and repeats until the application is submitted. Education, notice period,
location, name, experience and self-rating come from your profile; everything
else must be in `config/naukri_answers.json`.

Copy `config/naukri_answers.example.json` to `config/naukri_answers.json` and
edit it — that is the preset question bank for the bot (it is gitignored). The
bot also answers education, notice period, location, name, experience and
rating from your profile, then falls back to the shared answer engine (and
therefore the Coarena LLM) for anything not in the bank. If Naukri shows a captcha/OTP wall, the run pauses up
to `verification_timeout_s` (default 180s) for you to solve it in the browser,
then stops cleanly rather than continuing blindly.

**Safety:** dry run never clicks Apply. Jobs that redirect to a company site
are recorded as `external` and are never automated. An unanswered question
makes the job `needs_review` — the bot never guesses. Add answers as
`{"What is your notice period?": "15 days"}`.

Naukri results are included in the normal export as `data/exports/csv/naukri_jobs.csv`.

---

## Exported Files (Latest)

| File | Description |
|---|---|
| `data/exports/jobpilot_2026-11-26.xlsx` | Full Excel with all datasets |
| `data/exports/csv/hiring_contacts.csv` | All contacts (5,887 total) |
| `data/exports/csv/hiring_contacts_fresh_nov24_26.csv` | Fresh emails Nov 24-26 (520 unique) |
| `data/exports/csv/hiring_contacts_fresh_nov25_26.csv` | Fresh emails Nov 25-26 (2 unique) |

---

## Safety Rules

1. **Never commit to `main`** — always merge from `dev`
2. **Never modify existing feature branches** — create new ones for changes
3. **Never delete feature branches** — they serve as history
4. **Test before merging** — run `pytest`, `jobpilot posts`, `jobpilot feed`, `jobpilot export`
5. **One feature per branch** — don't mix unrelated changes
6. **Update `config/settings.yaml` carefully** — it's gitignored (user-specific)

---

## Support

- Check `logs/jobpilot.log` for detailed logs
- Check `logs/screenshots/` for browser screenshots on errors
- Run `.venv/bin/jobpilot doctor` for system diagnostics
- All data in `data/jobpilot.db` — SQLite, single file, easy to backup