# AI Job Shortlist Agent — Complete Product Requirements

## 1. PRODUCT GOAL

Build a production-quality personal AI Job Search and Shortlisting Agent.

The system must:

1. Read and understand a candidate's resume.
2. Build a structured candidate profile.
3. Discover relevant jobs automatically from multiple job sources.
4. Normalize and deduplicate jobs.
5. Apply STRICT eligibility gates before any ranking.
6. Rank only eligible jobs.
7. Explain exactly why each job passed or failed.
8. Generate application-ready resume tailoring and answers.
9. Track applications and outcomes.
10. Learn from the candidate's application/interview outcomes.
11. Never fabricate candidate skills, experience, qualifications, employers, projects, or achievements.
12. Never allow AI ranking to override hard eligibility rules.

The product is intended for a single candidate using it locally on a Mac initially, but architecture must permit future multi-user deployment.

---

# 2. NON-NEGOTIABLE MATCHING RULES

These are HARD GATES.

A job MUST NOT become eligible unless ALL hard gates pass.

## Gate A — Skill existence

At least ONE skill explicitly present in the candidate's resume must also be explicitly present in the job description.

Example:

Candidate skills:
- Java
- Spring Boot
- AWS

JD:
- Python
- Django

Result:
IGNORE.

Candidate skills:
- Java
- Spring Boot
- AWS

JD:
- Java
- Python

Result:
Skill gate PASSES because Java exists.

Minimum required matched resume skills = 1.

Do not use semantic similarity alone to satisfy the skill gate.

Do not infer:
"REST API" = "Java"
"backend" = "Java"
"programming" = "Java"

Only configured aliases / exact normalized equivalents are permitted.

---

# 3. EXPERIENCE GATE

Experience must be checked against the candidate's resume.

If JD states a numeric experience requirement, it MUST be parsed.

Examples:

Candidate total experience = 4 years.

JD:
"3-5 years experience"
=> PASS

JD:
"5-8 years experience"
=> FAIL

JD:
"2-4 years experience"
=> PASS

JD:
"6+ years experience"
=> FAIL

JD:
"4+ years experience"
=> PASS

---

# 4. EXPERIENCE RANGE RULE

The candidate MUST be inside the stated JD range.

For a range:

minimum <= candidate relevant experience <= maximum

For "X+":

candidate relevant experience >= X

If the JD contains a skill-specific requirement:

"5 years Java experience"

then compare against Java experience from the candidate profile.

DO NOT use total experience as a fallback.

Example:

Candidate:
Total = 7 years
Java = 3 years

JD:
"5 years Java experience"

Result:
IGNORE.

---

# 5. MISSING/AMBIGUOUS EXPERIENCE

Default behavior:

If an experience requirement exists but cannot be reliably parsed:
IGNORE.

Do NOT guess.

If no numeric experience requirement exists at all:
Default behavior should be configurable.

Configuration:

REQUIRE_EXPERIENCE=true

When true:
No usable numeric requirement => IGNORE.

When false:
Job may proceed only if no conflicting experience requirement exists.

UI must clearly show this setting.

---

# 6. SKILL NORMALIZATION

Implement a controlled skill alias dictionary.

Examples:

Java:
- java

Spring Boot:
- spring boot
- springboot
- spring-boot

JavaScript:
- javascript
- js

TypeScript:
- typescript
- ts

Node.js:
- node.js
- nodejs
- node

PostgreSQL:
- postgresql
- postgres

AWS:
- aws
- amazon web services

Microsoft Azure:
- azure
- microsoft azure

Kubernetes:
- kubernetes
- k8s

Docker:
- docker
- containerization should NOT automatically equal Docker

Only explicit aliases should count.

Maintain aliases in a configurable file/database table.

Never use broad semantic matching for the hard skill gate.

---

# 7. CANDIDATE PROFILE

Resume parsing must extract:

## Identity
- Name
- Email
- Phone
- LinkedIn URL
- GitHub URL
- Portfolio URL

## Experience
- Total years
- Companies
- Roles
- Start/end dates
- Skill-specific experience

## Skills
Categorize:
- Primary skills
- Secondary skills
- Tools
- Cloud
- Databases
- Frameworks
- Languages
- Certifications

## Education
- Degree
- Institution
- Graduation year

## Projects
- Project title
- Technologies
- Description

The candidate profile must always preserve source evidence from the resume.

Every extracted skill and experience figure should have a source/reference to the resume section when possible.

---

# 8. RESUME PARSING

Supported formats:

- PDF
- DOCX
- TXT
- MD

Do not silently accept unsupported formats.

Handle:
- multi-page resumes
- common formatting
- bullet points
- tables where possible
- dates
- section headings

Provide a parsed profile preview before treating the data as authoritative.

Candidate must be able to edit:
- skills
- total experience
- skill-specific experience
- target roles
- locations
- preferences

---

# 9. JOB DISCOVERY

The current manual job entry UI must NOT be the primary workflow.

Primary workflow:

RESUME
→ SEARCH CONFIGURATION
→ FIND JOBS
→ DEDUP
→ HARD FILTER
→ RANK
→ REVIEW
→ APPLY

Manual job entry should remain available only as a testing/fallback capability.

---

# 10. SEARCH CONFIGURATION

Create a dedicated Settings/Search page.

Fields:

## Target roles
Multiple values.

Examples:
- Backend Engineer
- Software Engineer
- Java Developer
- Senior Software Engineer

## Target locations
Multiple values.

Examples:
- Hyderabad
- Bangalore
- Pune
- Chennai
- Remote
- India

## Experience
Automatically derive from candidate profile, but allow override.

## Employment type
- Full-time
- Contract
- Internship
- Part-time

## Work mode
- Remote
- Hybrid
- On-site
- Any

## Job freshness
- Last 24 hours
- Last 3 days
- Last 7 days
- Any

## Company preferences
Optional:
- Target companies
- Excluded companies

## Salary
Optional minimum expected salary.

## Sources
Selectable:
- Naukri
- LinkedIn
- Indeed
- Company career pages
- Public job feeds
- Other supported sources

---

# 11. JOB SOURCES ARCHITECTURE

Create a common JobSource interface.

Each source must implement:

- source_name()
- search()
- fetch_job()
- normalize()
- health_check()

Create adapters such as:

- NaukriSource
- LinkedInSource
- IndeedSource
- CompanyCareerSource
- RSSSource
- JSONFeedSource
- SearchDiscoverySource

The system must never hard-code source-specific logic into the matching engine.

---

# 12. IMPORTANT PLATFORM RULE

Do NOT assume a public API exists.

For each source support one of:

1. Official public API
2. Authorized API/partner integration
3. Public job feed
4. Public job/career page discovery
5. User-controlled browser-assisted discovery where permitted

The system must clearly show the source mode.

Example:

Naukri
Mode: Browser-assisted / public discovery

LinkedIn
Mode: Browser-assisted / permitted public discovery

Do NOT attempt to bypass CAPTCHA, login protections, rate limits, bot detection, access controls, or other technical restrictions.

Do not implement credential theft, cookie extraction, session-token extraction, or stealth browser behavior.

---

# 13. BROWSER-ASSISTED DISCOVERY

Add optional Playwright integration.

Purpose:

- Open supported job-search pages
- Let user log in manually when required
- User controls the browser session
- Perform searches based on configured criteria
- Collect visible job cards/details
- Send normalized jobs into the local database

Important:

- Do NOT bypass CAPTCHA.
- Do NOT defeat anti-bot systems.
- Do NOT scrape inaccessible/private content.
- Do NOT automate actions prohibited by the site's terms.
- If automation cannot proceed, stop gracefully and provide the job-search URL so the user can continue manually.

Browser automation must be optional.

Core application must work without Playwright.

---

# 14. SEARCH DISCOVERY FALLBACK

Implement a public web-search discovery module.

Search queries should be generated automatically.

Example:

site:naukri.com "Java" "Spring Boot" "Hyderabad"

site:linkedin.com/jobs "Java" "Spring Boot"

site:indeed.com "Java" "Spring Boot"

Do NOT rely exclusively on search-engine snippets.

When a job page is reachable:
- retrieve page
- extract full job description
- extract title
- company
- location
- date
- URL
- application URL where visible

Do not treat search-result snippets as complete JDs if full details are unavailable.

---

# 15. JOB NORMALIZATION

Every job must become a common structure:

Job:
- id
- external_id
- source
- source_url
- application_url
- title
- company
- location
- work_mode
- employment_type
- description
- experience_text
- posted_at
- fetched_at
- salary
- skills
- raw_data

---

# 16. JOB DEDUPLICATION

Duplicate jobs are common.

Implement duplicate detection using:

1. source + external ID
2. canonical URL
3. normalized company + title + location
4. fuzzy description fingerprint as fallback

If the same job appears on Naukri and a company site:
mark as related/duplicate but preserve source URLs.

Prefer direct company application URL when available.

Do NOT show the same job multiple times in the primary result list.

---

# 17. JOB FRESHNESS

Store:
- original posting date
- first discovered timestamp
- last checked timestamp

Do not overwrite original posting date with discovery date.

Allow sorting by:
- newest
- match score
- company
- role

---

# 18. STRICT MATCH PIPELINE

Implement exactly:

JOB DISCOVERY
↓
NORMALIZATION
↓
DEDUP
↓
SKILL GATE
↓
EXPERIENCE GATE
↓
ELIGIBLE JOBS ONLY
↓
RANKING

Never:

JOB
↓
AI SCORE
↓
decide if eligible

Hard gates MUST happen first.

---

# 19. MATCH EXPLANATION

Every job must contain an explainable decision.

Example:

ELIGIBLE

Skill Gate:
PASS

Matched resume skills:
- Java
- Spring Boot

Experience Gate:
PASS

JD requirement:
3-5 years

Candidate:
4.2 years

Final:
ELIGIBLE

Ranking:
91.4

---

For ignored jobs:

IGNORED

Skill Gate:
FAIL

Reason:
No skill explicitly present in candidate resume was found in the JD.

OR

Experience Gate:
FAIL

Reason:
JD requires 5-8 years.
Candidate has 4 years.

---

# 20. RANKING

Ranking only occurs after eligibility.

Recommended ranking:

Skill coverage: 35%
Responsibility alignment: 25%
Experience fit: 15%
Location/work mode: 10%
Recency: 10%
Company preference: 5%

This score must NEVER change eligibility.

Eligible jobs only.

---

# 21. RESPONSIBILITY ALIGNMENT

Can use controlled NLP/LLM-assisted similarity.

But:

Responsibility similarity is NOT allowed to satisfy the hard skill gate.

It is only a ranking factor.

Example:
Candidate Java experience
JD says "build distributed backend systems"

This can improve ranking.

It cannot make Java skill gate pass when Java is absent.

---

# 22. LLM INTEGRATION

Support optional LLM integration.

Provider abstraction:

- OpenAI
- Gemini
- Local model
- Disabled

LLM may be used for:
- JD summarization
- responsibility similarity
- resume tailoring drafts
- recruiter message drafts
- interview preparation
- classification assistance

LLM MUST NOT:
- invent skills
- invent experience
- override eligibility gates
- create fake employment
- create fake projects
- create fake certifications
- change candidate facts

Hard eligibility logic remains deterministic.

---

# 23. RESUME TAILORING

For eligible jobs:

Generate a tailored resume draft.

Rules:
- Only use facts present in candidate master profile/resume.
- Reorder relevant bullets.
- Highlight matching skills.
- Improve wording without changing factual meaning.
- Never add unsupported technologies.
- Never increase years of experience.
- Never invent achievements.

Allow:
- Preview
- Compare original vs tailored
- Download PDF/DOCX

Keep original resume immutable.

---

# 24. APPLICATION PREPARATION

For each eligible job:

Generate:

- Application recommendation
- Tailored resume
- Cover letter when useful
- Recruiter message
- Screening-question drafts

Screening question example:

"How many years of Java experience do you have?"

Answer must come from candidate profile.

If unknown:
"Candidate information is insufficient."

Never invent.

---

# 25. APPLICATION WORKFLOW

Do not blindly auto-submit applications by default.

Each job should have:

[Open Job]
[Open Application]
[Copy/Export Application Pack]
[Mark Applied]

Optional future automation may assist with user-controlled browser interactions, but submission should require explicit user confirmation unless a clearly permitted integration exists.

---

# 26. APPLICATION TRACKER

Statuses:

- Discovered
- Eligible
- Saved
- Preparing
- Applied
- Recruiter Viewed
- Recruiter Contacted
- Screening
- Interview 1
- Interview 2
- Final Round
- Offer
- Rejected
- Withdrawn
- Closed
- No Response

Fields:
- application date
- last activity
- next follow-up date
- notes
- recruiter
- recruiter contact
- referral
- resume version
- source
- URL

---

# 27. FOLLOW-UP

Allow reminder scheduling.

Examples:

Applied:
2026-09-01

Follow up:
2026-09-05

The application dashboard should show overdue follow-ups.

---

# 28. FEEDBACK LOOP

Track funnel:

Jobs discovered
↓
Eligible
↓
Applied
↓
Responses
↓
Interviews
↓
Final rounds
↓
Offers

Calculate:

- eligibility rate
- application rate
- response rate
- interview rate
- offer rate
- source performance
- skill/role performance

Example:

Naukri:
500 jobs
80 eligible
30 applications
4 interviews

LinkedIn:
300 jobs
60 eligible
20 applications
1 interview

Company career sites:
100 jobs
35 eligible
25 applications
6 interviews

This allows future ranking optimization.

---

# 29. DASHBOARD

Main dashboard should show:

Jobs found today
Eligible
Ignored
Applications
Interviews
Offers

Top matching jobs.

Filters:
- source
- score
- location
- company
- role
- posted date
- status

---

# 30. NEW UI

Replace the current "Add one job" as the dominant workflow.

Home page:

AI JOB SHORTLIST AGENT

Candidate:
[Resume loaded]

Target roles:
[ Backend Engineer, Java Developer ]

Locations:
[ Hyderabad, Bangalore, Remote ]

Experience:
[ Automatically detected ]

Sources:
[x] Naukri
[x] LinkedIn
[x] Indeed
[x] Company Career Sites

Posted:
[Last 24 hours]

[ FIND MATCHING JOBS ]

Then:

Discovering jobs...
Found 214

Deduplicated:
157

Skill gate failed:
92

Experience gate failed:
31

Eligible:
34

Strong matches:
12

---

# 31. JOB CARD

Every job card:

Company
Role
Location
Source
Posted date

Match score:
92%

Eligibility:
PASS

Matched skills:
Java
Spring Boot
AWS

Experience:
4.2 years candidate
3-5 required

Buttons:
[View JD]
[Open Application]
[Tailor Resume]
[Save]
[Mark Applied]

---

# 32. IGNORED JOBS

Provide a separate "Ignored" view.

Show:

Job
Company
Reason

Examples:
- No resume skill in JD
- Experience below minimum
- Experience above maximum
- Skill-specific experience unavailable
- No numeric experience requirement

This transparency is mandatory.

---

# 33. SOURCE MANAGEMENT

Settings page:

Source
Status
Mode
Last successful scan
Last error
Enable/disable

Example:

Naukri
Enabled
Browser-assisted
Last scan: 5 min ago

LinkedIn
Enabled
Public discovery
Last scan: 12 min ago

Company Careers
Enabled
Direct crawling/feed
Last scan: 2 min ago

---

# 34. SCHEDULING

Add background scheduler.

Configurable:

Every 30 minutes
Every hour
Every 3 hours
Daily

Default:
Every 3 hours

Workflow:

Fetch jobs
→ normalize
→ dedup
→ strict match
→ store eligible jobs
→ notify user if strong matches exist

Do not run jobs more frequently than source limits or permitted access allows.

---

# 35. NOTIFICATIONS

Optional:

- Desktop/local notifications
- Email
- Dashboard notifications

Notify for:

Strong new match
Application follow-up
Interview status
Saved job closing soon

---

# 36. DATABASE

Continue using SQLite for local deployment.

Tables should include:

candidate_profiles
candidate_skills
candidate_experience
resumes
jobs
job_sources
job_matches
applications
application_events
search_configs
source_runs
tailored_resumes
notifications

Use migrations.

Do not destroy user data during updates.

---

# 37. SECURITY

Secrets must be stored in environment variables.

Never:
- commit API keys
- log passwords
- log access tokens
- save browser passwords
- expose secrets in UI

If browser automation needs login:
user logs in directly in browser.

---

# 38. ERROR HANDLING

Each source must fail independently.

If Naukri fails:

LinkedIn/company careers must continue.

Dashboard should show:

Naukri:
ERROR — reason

LinkedIn:
OK

Company Careers:
OK

One source must never crash the application.

---

# 39. RETRIES

Implement controlled retry:

- timeout
- retry count
- exponential backoff
- rate limiting

Do not hammer websites.

---

# 40. OBSERVABILITY

Create structured logs:

timestamp
source
operation
status
duration
jobs_found
jobs_saved
jobs_failed

Provide a source-run history page.

---

# 41. API

Maintain REST API.

Add endpoints for:

POST /api/search/run
GET /api/search/status
GET /api/sources
POST /api/sources/{source}/enable
POST /api/sources/{source}/disable

GET /api/jobs
GET /api/jobs/{id}

POST /api/match/run

GET /api/matches
GET /api/matches/{id}

POST /api/applications/{id}
PATCH /api/applications/{id}

GET /api/dashboard

POST /api/resume/tailor/{job_id}

---

# 42. CLI

Provide commands:

job-agent scan
job-agent match
job-agent sources
job-agent test
job-agent serve

Example:

job-agent scan --source all

job-agent scan --source naukri

job-agent scan --source linkedin

job-agent match

---

# 43. CONFIGURATION

Create .env.example with:

JOB_AGENT_DB=
JOB_AGENT_MAX_UPLOAD_MB=
JOB_AGENT_REQUIRE_EXPERIENCE=true
JOB_AGENT_MIN_SKILL_MATCH=1

SEARCH_INTERVAL_MINUTES=180

OPENAI_API_KEY=
GEMINI_API_KEY=

BROWSER_AUTOMATION_ENABLED=false

SOURCE_NAUKRI_ENABLED=true
SOURCE_LINKEDIN_ENABLED=true
SOURCE_INDEED_ENABLED=true

NOTIFICATIONS_ENABLED=false

Do not make API keys mandatory.

---

# 44. TESTING REQUIREMENTS

Must have automated tests for:

## Matching

1. exact skill match
2. alias skill match
3. zero skill match => ignore
4. one skill match => eligible if experience passes
5. candidate within range => eligible
6. candidate below range => ignore
7. candidate above range => ignore
8. skill-specific experience
9. no skill-specific fallback to total experience
10. missing numeric experience => ignore
11. 5+ requirement
12. exact boundary minimum
13. exact boundary maximum
14. duplicate jobs
15. ranking only after eligibility

## Parsing

- PDF
- DOCX
- TXT
- dates
- skills
- experience

## API

- upload resume
- import job
- search
- matching
- application tracking
- dashboard

## Discovery

Mock every source adapter.

Do not require live sites during tests.

---

# 45. ACCEPTANCE TEST

Create an automated end-to-end test:

Candidate:

Total = 4 years

Java = 4 years
Spring Boot = 3 years
AWS = 2 years

Jobs:

A:
Java
3-5 years
=> ELIGIBLE

B:
Python
3-5 years
=> IGNORE — no resume skill

C:
Java
5-8 years
=> IGNORE — candidate below minimum

D:
Spring Boot
2-4 years
=> ELIGIBLE

E:
Spring Boot
4-6 years
=> IGNORE — candidate has 3 years

F:
AWS
2+ years
=> ELIGIBLE

G:
Kubernetes
3-5 years
=> IGNORE

Expected:
Eligible = A, D, F
Ignored = B, C, E, G

---

# 46. PERFORMANCE

The application should be able to process thousands of stored jobs.

Use:
- indexed database fields
- bulk inserts
- batched matching
- async/network operations
- caching
- deduplication before expensive processing

Do not call an LLM once per job unless explicitly configured.

---

# 47. OFFLINE-FIRST CORE

The core matching engine must work without internet and without an LLM.

The application must still allow:

Resume
+
Manually supplied jobs
+
Matching
+
Ranking
+
Application tracking

when all external sources are disabled.

---

# 48. DEPLOYMENT

Support:

Mac local development
Docker
Docker Compose

Recommended:
Python 3.11

Document exact setup.

---

# 49. PROJECT QUALITY

The code must:

- use type hints
- use clear method names
- avoid duplicated logic
- use interfaces for source adapters
- have meaningful error messages
- have automated tests
- have no unresolved imports
- have no dead code where avoidable
- have no secrets
- have no syntax errors

---

# 50. FINAL VALIDATION

Before declaring completion, run:

python --version

python -m compileall -q app tests

pytest -q

pytest --cov

ruff check .

If mypy is configured:
mypy app

Start application:

uvicorn app.main:app

Then test:

GET /health

Then test the full workflow:
resume upload
→ job discovery/import
→ matching
→ ranking
→ application tracking

Fix ALL errors before completion.

Do not report success if tests fail.

---

# 51. ANTIGRAVITY IMPLEMENTATION RULE

Do NOT rewrite the entire project blindly.

First inspect:

- app/
- tests/
- requirements.txt
- README.md
- database.py
- matching.py
- parsing.py
- ingestion.py
- main.py
- templates/

Then produce:

IMPLEMENTATION_PLAN.md

showing:
- current capability
- missing capability
- files to modify
- new files
- dependency changes
- test changes

Only then implement.

Implement in phases:

Phase 1:
Architecture/refactor

Phase 2:
Search configuration

Phase 3:
Source adapter system

Phase 4:
Job discovery

Phase 5:
Deduplication

Phase 6:
Strict matching

Phase 7:
Ranking

Phase 8:
Dashboard/UI

Phase 9:
Resume tailoring

Phase 10:
Application tracker

Phase 11:
Scheduler

Phase 12:
Browser-assisted discovery

Phase 13:
Notifications

Phase 14:
Testing

Phase 15:
Documentation/deployment

---

# 52. FINAL RULE

Do not weaken the strict matching requirements for convenience.

The most important invariant in the entire application is:

NO MATCHING JOB CAN BECOME ELIGIBLE UNLESS:

1. At least one explicit resume skill is present in the JD.
AND
2. The relevant candidate experience satisfies the JD experience requirement.

Ranking, LLM analysis, semantic similarity, location preference, salary, company reputation, or any other factor MUST NOT override these gates.