# Implementation Plan: Complete AI Job Shortlist Agent

This document details the comprehensive implementation plan to transform the existing AI Job Shortlist Agent prototype into the complete production-grade personal AI Job Search and Shortlisting application as required by `PRODUCT_REQUIREMENTS.md`.

---

## 1. Analysis of Current Capabilities vs. Missing Capabilities

### Current Capabilities:
- Basic resume parsing from PDF, DOCX, TXT, MD (name, email, total experience, skills, basic skill-specific experience).
- Basic database schema (candidate_profiles, jobs, matches, applications).
- Strict matching engine checking minimum 1 matched skill and experience requirement range/plus.
- Simple job ingestion (manual single job, JSON/CSV text, JSON/RSS URL).
- Basic deterministic resume variant and outreach message generation.
- Minimal prototype UI (sidebar for uploading resume & adding jobs, simple matches list).
- Minimal REST API endpoints and basic pytest suite (11 passing tests).

### Missing Capabilities (Identified from `PRODUCT_REQUIREMENTS.md`):
1. **Database Schema & Migrations (Req #15, #16, #26, #33, #36)**:
   - Missing tables: `job_sources`, `search_configs`, `source_runs`, `candidate_skills`, `candidate_experience`, `candidate_education`, `candidate_projects`, `tailored_resumes`, `notifications`, `application_events`.
   - Missing fields in `jobs`: `work_mode`, `employment_type`, `application_url`, `salary`, `skills_json`, `dedup_key`, `first_discovered_at`, `last_checked_at`.
   - Missing fields in `applications`: `company_contact`, `recruiter_name`, `recruiter_email`, `next_followup_date`, `referral`, `notes`, `salary_offered`, `interview_dates_json`, etc.
   - Database schema migration mechanism to preserve user data cleanly across versions.

2. **Search Configuration & Preferences (Req #10, #30)**:
   - Target roles, target locations, experience override, employment types (Full-time, Contract, etc.), work modes (Remote, Hybrid, On-site), job freshness (24h, 3d, 7d, any), target/excluded companies, min expected salary, source selection.
   - Dedicated Search Configuration storage & API (`GET/POST /api/search/config`).

3. **Job Source Adapters Architecture (Req #11, #12, #13, #14, #33, #38, #39)**:
   - Abstract `JobSource` interface: `source_name()`, `search()`, `fetch_job()`, `normalize()`, `health_check()`.
   - Concrete adapters:
     - `NaukriSource` (public discovery / search query / public listing adapter + browser-assisted hook)
     - `LinkedInSource` (public job discovery / RSS / public search query parser)
     - `IndeedSource` (public feed / search discovery)
     - `CompanyCareerSource` (configurable company career feeds / Greenhouse / Lever / direct public listings)
     - `RSSSource` / `JSONFeedSource` (configurable public job feeds)
     - `SearchDiscoverySource` (query generator e.g. `site:naukri.com "Java" "Spring Boot" "Hyderabad"`, fallback discovery)
   - Source Management API & UI: enable/disable, mode display (public discovery / feed / browser-assisted), health check, last scan, error recording, independent failure handling (one source failing does not crash others).
   - Retries, backoff, timeouts, and rate limiting.

4. **Browser-Assisted Discovery (Optional Playwright) (Req #12, #13)**:
   - User-controlled optional Playwright browser automation (no stealth bypass, no CAPTCHA defeating, user can log in manually or control session).
   - Graceful fallback: if Playwright is not installed/enabled or blocked, display direct search URLs for manual user search.

5. **Advanced Job Deduplication & Canonicalization (Req #16)**:
   - Multi-tier deduplication:
     1. Source + external ID
     2. Canonical URL normalization
     3. Normalized company + title + location key
     4. Content/description similarity fingerprinting
   - Cross-source linking (e.g., job found on Naukri and Company site marks duplicate while keeping direct application URL).

6. **Comprehensive Candidate Profile Extraction & Source Evidence (Req #7, #8)**:
   - Education extraction (degree, institution, graduation year).
   - Projects extraction (title, tech, description).
   - Structured skill categorization (Primary, Secondary, Tools, Cloud, Databases, Frameworks, Languages, Certifications).
   - Candidate profile edit/preview API (`PUT /api/candidate`) allowing candidates to adjust extracted skills, total experience, skill experience, target roles, locations, and preferences before matching.

7. **Configurable Skill Normalization Dictionary & Database (Req #6)**:
   - Extensive curated skill alias mapping (including cloud, db, backend, frontend, DevOps, AI/ML tools).
   - API to inspect and add custom skill aliases dynamically.

8. **Enhanced Ranking & Explainability Engine (Req #18, #19, #20, #21, #45)**:
   - Strict matching invariant preserved (deterministic hard skill gate + hard experience gate).
   - 6-factor weighted ranking for eligible jobs: Skill coverage (35%), Responsibility alignment (25%), Experience fit (15%), Location/work mode fit (10%), Recency (10%), Company preference (5%).
   - Match explanation generated for both eligible (breakdown, matched skills, experience check, rank) and ignored jobs (detailed gate failure reason).
   - Full implementation and automated test for the exact Section 45 Acceptance Test.

9. **Optional LLM Integration & Application Pack Preparation (Req #22, #23, #24)**:
   - LLM provider abstraction: OpenAI, Gemini, Local (Ollama/custom), or Disabled (offline deterministic default).
   - Structured resume tailoring drafts (immutable original resume, reorder bullets, highlight matching skills, zero fabrication).
   - Full application pack generation: cover letter, recruiter message, screening question Q&A drafts grounded purely on candidate facts (with fallback "Candidate information is insufficient" when unknown).
   - PDF/DOCX and Markdown export for tailored resumes.

10. **Application Tracker & Analytics Funnel (Req #25, #26, #27, #28)**:
    - 16 application statuses (Discovered, Eligible, Saved, Preparing, Applied, Recruiter Viewed, Recruiter Contacted, Screening, Interview 1, Interview 2, Final Round, Offer, Rejected, Withdrawn, Closed, No Response).
    - Application history & event timeline tracking.
    - Follow-up date reminder tracking with overdue alerts.
    - Analytics funnel metrics calculation: eligibility rate, application rate, response rate, interview rate, offer rate, source performance breakdown, role/skill conversion rates.

11. **Background Job Scheduler & Notifications (Req #34, #35)**:
    - Configurable background scan scheduler (30 min, 1 hr, 3 hr, daily).
    - Event-based notification system (desktop/local notification, email alerts, in-app dashboard notification) for strong matches, overdue follow-ups, interview reminders.

12. **Modern, Responsive, Premium Web UI & Dashboard (Req #29, #30, #31, #32, #33)**:
    - Complete revamp of UI into a modern, multi-tab single page application:
      - **Dashboard**: Funnel metrics, daily stats, quick actions, overdue follow-up alerts, strong match highlights.
      - **Find Jobs / Discovery**: Resume summary, live search config, source toggles, "Find Matching Jobs" interactive discovery flow with live progress & gate stats (Found -> Deduped -> Skill Failed -> Exp Failed -> Eligible -> Strong Matches).
      - **Matches (Eligible)**: Rich Job Cards with match score gauge, eligibility breakdown, matched skills pills, experience fit, action buttons ([View JD], [Open Application], [Tailor Pack], [Save], [Mark Applied]).
      - **Ignored Jobs**: Transparent view of all rejected jobs with exact failure reasons (Skill gate / Exp gate).
      - **Application Tracker**: Kanban/table tracker across all 16 statuses, note taking, follow-up date picker, application event log.
      - **Resume & Tailoring Studio**: Candidate profile editor, side-by-side original vs tailored resume comparison, application pack builder, DOCX/PDF export.
      - **Sources & Settings**: Source management, health check statuses, scheduler settings, LLM config, experience gate rules toggle.
    - Premium design system (clean typography, glassmorphism cards, responsive dark/light accent theme, micro-animations, accessible tags).

13. **CLI Interface (`job-agent`) (Req #42)**:
    - CLI commands implemented with `argparse`/`click`: `scan`, `match`, `sources`, `test`, `serve`.

14. **Testing, Packaging, Configuration & Observability (Req #40, #41, #43, #44, #45, #48, #50)**:
    - Comprehensive test suite covering all 15 matching scenarios, parsing, all API endpoints, discovery adapters (mocked), E2E Section 45 acceptance test, export, tracking, and analytics.
    - Structured logging with source run history table and logs.
    - Updated `.env.example`, `requirements.txt`, `README.md`, `Dockerfile`, and `docker-compose.yml`.

---

## 2. Implementation Phases

### Phase 1: Architecture, Database Schema, Migrations & Config
- **Files**:
  - `app/config.py`: Add all settings (`SEARCH_INTERVAL_MINUTES`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `LLM_PROVIDER`, `BROWSER_AUTOMATION_ENABLED`, `SOURCE_*_ENABLED`, `NOTIFICATIONS_ENABLED`, etc.).
  - `app/database.py`: Expand database schema (tables: `candidate_profiles`, `candidate_skills`, `candidate_experience`, `candidate_education`, `candidate_projects`, `jobs`, `job_sources`, `search_configs`, `matches`, `applications`, `application_events`, `source_runs`, `tailored_resumes`, `notifications`). Implement migration logic that automatically upgrades existing SQLite schemas without data loss. Add rich CRUD helpers.
  - `tests/test_database.py`: Unit tests for database migrations and CRUD operations.

### Phase 2: Enhanced Resume Parsing & Candidate Profile Management
- **Files**:
  - `app/parsing.py`: Support PDF, DOCX, TXT, MD; extract contact info, structured skill categories, projects, education, multi-pattern date ranges, skill-specific experience sentences; calculate confidence and source references.
  - `app/skills_dictionary.py`: Rich built-in alias dictionary covering backend, frontend, devops, data/ML, cloud, databases, frameworks, languages, certifications.
  - `tests/test_parsing.py`: Extended tests for parsing PDF/DOCX/TXT, complex experience expressions, project/education extraction.

### Phase 3: Job Sources Architecture & Discovery Adapters
- **Files**:
  - `app/sources/base.py`: Abstract `JobSource` base class and `NormalizedJob` dataclass.
  - `app/sources/naukri.py`: Naukri discovery adapter (public search & query builder).
  - `app/sources/linkedin.py`: LinkedIn discovery adapter (public guest search/feed parsing).
  - `app/sources/indeed.py`: Indeed discovery adapter (public feed/search discovery).
  - `app/sources/career_pages.py`: Career pages & ATS adapters (Greenhouse, Lever, public feeds).
  - `app/sources/rss_json.py`: RSS/Atom/JSON generic feed adapters.
  - `app/sources/search_discovery.py`: Fallback search discovery engine with query generation (`site:naukri.com ...`).
  - `app/sources/manager.py`: Source registry, executor with independent error handling, retries, rate limiting, and run logging.
  - `tests/test_sources.py`: Mocked tests for all source adapters and failure independence.

### Phase 4: Job Deduplication, Normalization & Freshness
- **Files**:
  - `app/deduplication.py`: Multi-factor deduplication (canonical URL, source ID, normalized company/title/location, fuzzy content hashing) and cross-source URL preservation.
  - `tests/test_deduplication.py`: Test duplicate detection and canonical resolution.

### Phase 5: Strict Matching Engine & Explainability & Ranking
- **Files**:
  - `app/matching.py`: Strict deterministic matching pipeline:
    1. Skill Gate (minimum 1 explicit resume skill, no semantic fallback).
    2. Experience Gate (range min <= candidate <= max, X+ min, skill-specific check without total fallback, strict missing experience policy).
    3. Multi-factor Weighted Ranking (35% skill coverage, 25% responsibility alignment, 15% experience fit, 10% location/work mode, 10% recency, 5% company preference).
    4. Granular structured match explanation for both eligible and ignored jobs.
  - `tests/test_matching.py`: Complete suite for all 15 matching rules + Section 45 Acceptance Test.

### Phase 6: Resume Tailoring & Application Pack Generation (Offline + Optional LLM)
- **Files**:
  - `app/llm.py`: Provider abstraction (OpenAI, Gemini, Local, Disabled) with fallback to deterministic drafting.
  - `app/tailoring.py`: Deterministic and LLM-assisted resume tailoring (reordering bullets, highlighting matched skills, zero fabrication guarantee), cover letters, outreach messages, and screening answers.
  - `app/export.py`: Export tailored resume to DOCX, PDF (via python-docx / reportlab or HTML-to-PDF / formatted Markdown), and plain text.
  - `tests/test_tailoring.py`: Test tailoring integrity, zero-hallucination constraints, and exports.

### Phase 7: Application Tracker, Follow-Ups & Analytics Funnel
- **Files**:
  - `app/tracker.py`: Application state machine with 16 statuses, event log, notes, follow-up scheduling, overdue detection.
  - `app/analytics.py`: Funnel calculation (discovered -> eligible -> applied -> responses -> interviews -> offers), source performance metrics, conversion rates.
  - `tests/test_tracker.py` & `tests/test_analytics.py`: Tests for tracking, event logging, and analytics calculations.

### Phase 8: Scheduler, Background Tasks & Notifications
- **Files**:
  - `app/scheduler.py`: Background task runner for periodic scans (configurable intervals: 30m, 1h, 3h, daily) with graceful shutdown.
  - `app/notifications.py`: In-app notifications table and optional desktop/log notifications.
  - `tests/test_scheduler.py`: Tests for background scheduler and notification triggers.

### Phase 9: Optional Browser-Assisted Discovery (Playwright Hook)
- **Files**:
  - `app/sources/browser_assisted.py`: Optional Playwright automation helper that opens browser sessions when enabled, handles user-controlled manual login, extracts visible job listings without bypassing anti-bot systems, and provides graceful fallback to manual search URLs if Playwright is unavailable.

### Phase 10: Complete REST API & CLI Interface
- **Files**:
  - `app/main.py`: Complete REST API endpoints for all operations:
    - `/api/candidate/resume`, `/api/candidate` (GET/PUT)
    - `/api/search/config` (GET/POST), `/api/search/run`, `/api/search/status`
    - `/api/sources` (GET), `/api/sources/{source}/enable` (POST), `/api/sources/{source}/disable` (POST)
    - `/api/jobs` (GET/POST), `/api/jobs/{id}` (GET), `/api/jobs/import` (POST), `/api/jobs/import-url` (POST)
    - `/api/match/run` (POST), `/api/matches` (GET), `/api/matches/{id}` (GET), `/api/matches/ignored` (GET)
    - `/api/applications` (GET), `/api/applications/{job_id}` (POST/PATCH), `/api/applications/funnel` (GET)
    - `/api/tailor/{job_id}` (POST), `/api/tailor/{job_id}/download` (GET)
    - `/api/notifications` (GET), `/api/history` (GET)
    - `/api/dashboard` (GET)
  - `app/cli.py` & `bin/job-agent`: CLI tool with commands: `scan`, `match`, `sources`, `test`, `serve`.

### Phase 11: Premium Modern Web UI
- **Files**:
  - `app/templates/index.html` & `app/static/`:
    - Full-featured, responsive single-page application with modern design aesthetics (CSS custom properties, glassmorphism cards, sleek dark/light navigation, smooth tabs).
    - Tabs:
      1. **Dashboard**: KPI summary cards, funnel graph, recent activity, overdue follow-ups, top matches.
      2. **Job Discovery**: Search config inputs (roles, locations, work modes, freshness, sources), one-click "Discover & Match" workflow with live pipeline progress tracker.
      3. **Matches (Eligible)**: Filterable & sortable rich job cards with match score breakdown, matched skills, experience analysis, action buttons.
      4. **Ignored Jobs**: Transparent table/cards showing exact hard-gate failure reasons.
      5. **Application Tracker**: Kanban and list view for 16 stages, follow-up date management, event log.
      6. **Tailoring Studio**: Candidate profile editor, side-by-side resume comparison, application pack generator (cover letter, recruiter message, screening answers), download buttons.
      7. **Sources & Settings**: Source toggles, health metrics, scheduler config, LLM key setup, matching rules toggle.

### Phase 12: Deployment, Documentation & Final Validation
- **Files**:
  - `requirements.txt`: Add required dependencies (`python-docx`, `pypdf`, `fastapi`, `uvicorn`, `httpx`, `pytest`, `pytest-cov`, `ruff`, `click`/`typer`, `jinja2`).
  - `.env.example`: Comprehensive environment configuration.
  - `README.md`: Detailed setup instructions, architecture diagram, CLI usage, API documentation, and testing guidelines.
  - `Dockerfile` & `docker-compose.yml`: Multi-stage Docker setup supporting Python 3.11.
  - `tests/test_e2e_acceptance.py`: End-to-end acceptance test validating Section 45 rules.

---

## 3. Invariants & Guardrails
- **Deterministic Hard Gates**: A job is eligible ONLY if (1) at least one explicit resume skill is present in the JD, and (2) candidate experience satisfies the JD experience requirement.
- **No Semantic Bypass**: Semantic similarity / NLP cannot satisfy the hard skill gate or experience gate.
- **No Fallback for Skill-Specific Experience**: "5 years Java" requires 5+ years of Java from candidate profile, never falling back to total experience.
- **Zero Candidate Fabrication**: Tailored resumes, outreach messages, and screening answers strictly use facts from candidate profile.
- **Offline First**: LLM is 100% optional; system functions completely with SQLite and deterministic logic.
- **Graceful Failure**: Each job source fails independently without crashing other sources or the app.
- **Ethical Discovery**: No CAPTCHA bypass, no credential theft, no anti-bot evasion.

---

## 4. Verification Plan

### Automated Testing
- Run full pytest test suite: `.venv/bin/pytest -v`
- Run pytest test coverage: `.venv/bin/pytest --cov=app tests/`
- Compile check: `python -m compileall -q app tests`
- Run AST syntax check: `./validate.sh`
- Specific test suites:
  - `tests/test_matching.py` (15 matching rules + strict invariant tests)
  - `tests/test_e2e_acceptance.py` (Section 45 exact test with Jobs A-G)
  - `tests/test_parsing.py` (PDF, DOCX, TXT, dates, skill categories, experience)
  - `tests/test_sources.py` (All source adapters, independent failure, rate limits)
  - `tests/test_deduplication.py` (Multi-factor deduplication)
  - `tests/test_tailoring.py` (Zero-hallucination tailoring & application packs)
  - `tests/test_tracker.py` (16-stage tracker, follow-ups, event log)
  - `tests/test_analytics.py` (Funnel metrics & performance calculation)
  - `tests/test_api.py` (All REST endpoints)
  - `tests/test_cli.py` (CLI commands)

### Manual Verification
- Test resume upload with sample resumes.
- Test job discovery, multi-source ingestion, and automated matching.
- Verify dashboard KPIs, funnel calculation, and overdue follow-up alerts.
- Verify side-by-side resume tailoring and download.
- Verify CLI commands (`job-agent --help`, `job-agent scan`, `job-agent match`).
- Verify web UI responsiveness and browser interactions.
