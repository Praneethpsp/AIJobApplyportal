# Security, Privacy & Git Hygiene Rules

These rules are permanent and always apply to every task, edit, review, script, test, documentation update, and Git operation in this repository and all subdirectories.

## 1. Strictly Prohibited From Version Control

Never stage, commit, push, force-add (`git add -f`), embed in source code, or paste into tracked documentation/tests/commit messages any of the following:

1. **API keys, passwords, tokens, and encryption keys**
   - Provider or service keys (e.g., `GEMINI_API_KEY`, `JOOBLE_API_KEY`, `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `SERPER_API_KEY`, `BRAVE_SEARCH_API_KEY`, `GOOGLE_CSE_API_KEY`, `GOOGLE_CSE_CX`).
   - Application encryption and signing keys (e.g., `APP_SECRET_KEY`, Fernet keys, JWT secrets, session secrets).
   - Email/OAuth credentials (e.g., `ALERT_EMAIL_IMAP_PASS`, `GMAIL_OAUTH_CREDENTIALS_JSON`, `GMAIL_OAUTH_TOKEN_JSON`, `client_secret*.json`, `credentials.json`, `token.json`).
   - Private keys, certificates, keystores, and SSH keys (`*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.jks`, `*.keystore`, `id_rsa*`, `id_ed25519*`, `*.gpg`, `*.asc`).

2. **`.env` files**
   - `.env`, `.env.*`, and `*.env` files containing real or local configuration values.
   - Only `.env.example` may be tracked, and every secret-bearing variable in it must remain empty or use an unmistakable placeholder (never a real value).

3. **SQLite databases and backups**
   - All database files, WAL/SHM/journal sidecars, dumps, and backups (`*.db`, `*.db-wal`, `*.db-shm`, `*.db-journal`, `*.db.backup*`, `*.sqlite`, `*.sqlite3`, `*.sqlite-*`, `*.bak`, `*.backup*`, `*.dump`, `*.sql.gz`, `*.db.gz`, `*.db.zip`, `backups/`, `db_backups/`, `dumps/`).

4. **Real resumes and candidate profiles**
   - Uploaded or exported resumes, CVs, cover letters, tailored resume variants, parsed candidate profiles, skills/experience dumps, or personal PDF/DOCX/DOC/RTF/ODT/TXT/MD files containing real candidate data (`uploads/`, `uploaded_resumes/`, `resumes/`, `cvs/`, `profiles/`, `tailored_resumes/`, `cover_letters/`, `candidate_data/`).

5. **Customer and recruiter personal information (PII)**
   - Real names, email addresses, phone numbers, physical addresses, LinkedIn/GitHub/portfolio URLs, recruiter contacts, hiring-manager correspondence, outreach messages, or personal compensation/CTC details.

6. **Application history and private exports**
   - Tracked job applications, status timelines, follow-up notes, interview prep notes, offline HTML reports, CSV/TSV/XLSX/PDF/DOCX exports, and private archives (`applications/`, `application_history/`, `exports/`, `private_exports/`, `reports/`, `html_reports/`, `offline_reports/`, `interview_prep/`).

7. **Browser sessions, authentication cookies, and profiles**
   - Persistent Chrome/Chromium/Brave profiles (including `~/.ai_job_agent/browser_profile/` or any custom `BROWSER_PROFILE_DIR`), Playwright/Patchright state, `storage_state*.json`, `auth_state*.json`, cookies (`Cookies`, `Cookies-journal`, `*.cookie`, `*.cookies`, `*cookies*.json`, `*cookies*.txt`), session tokens, and HAR/trace captures (`*.har`, `*.trace`, `trace.zip`).

8. **Logs and private runtime artifacts**
   - Application and scan logs (`*.log`, `*.log.*`, `logs/`, `scan_history.log`), telemetry/run histories (`*.jsonl`, `*.jsonl.*`, `portal_runs.jsonl`), screenshots and DOM captures (`ats_modal_*.png`, `debug_*.png`, `debug_*.html`, `screenshots/`, `captures/`), coverage outputs (`.coverage*`, `htmlcov/`), and temp files (`tmp/`, `temp/`, `*.tmp`).

9. **Personal filesystem paths**
   - Machine-specific absolute paths containing usernames or home directories (such as `/Users/<username>/...`, `/home/<username>/...`, or `C:\Users\<username>\...`) in code, tests, configs, documentation, fixtures, or commit messages.
   - Always use relative paths, `PROJECT_ROOT`, `Path.home()`, environment variables, or generic placeholders (such as `/path/to/repo`).

## 2. Synthetic Fixtures and Documentation Examples Only

- Every test fixture, mock payload, seed file (including `data/sample_jobs.json`), screenshot, `.env.example` entry, and documentation example must be **100% synthetic and fictional**.
- Use reserved example domains (`example.com`, `example.org`, `.test`), clearly fictional names and employers, and non-routable placeholder phone numbers (e.g., `+1-555-0100`).
- Use empty strings or unmistakable non-secret placeholders (e.g., `YOUR_API_KEY_HERE`) for example credentials—never copy or lightly modify real keys, tokens, or key-shaped strings that trigger secret scanners.
- Never derive test fixtures by copying or partially redacting real resumes, live SQLite databases, recruiter emails, browser profiles, or production logs.

## 3. Data Directory & Ignore-Rule Handling

- Keep `data/*` ignored in `.gitignore` with only the explicit exception `!data/sample_jobs.json` for the synthetic jobs fixture.
- Do not delete or corrupt `data/sample_jobs.json`.
- Do not read, print, summarize, or copy the contents of `.env`, live databases, real resumes, or browser profile directories into chat output, logs, docs, or commits.
- Never use `git add -f` to stage ignored files unless the user has explicitly reviewed the exact file and approved tracking it.
- Never replace existing application configuration or dependencies as part of Git hygiene tasks.

## 4. Mandatory Pre-Commit Checklist

Before **every** commit, perform and verify all six checks in order:

1. **`git status` inspection**
   - Run `git status --short --branch` and confirm there are no unexpected modified, untracked, or private files.
2. **Explicit staged-file inspection**
   - Stage changes explicitly by path (never run blind `git add .` or `git add -A`).
   - Run `git diff --cached --name-status` and verify every staged file belongs in the commit.
3. **Staged-diff review**
   - Run `git diff --cached` and review every added/modified line for secrets, tokens, PII, real resumes, debug artifacts, personal filesystem paths, or unrelated edits.
4. **Ignore-rule verification**
   - Verify private/runtime paths remain ignored with `git check-ignore -v` (for example `.env`, `data/job_agent.db`, `data/portal_runs.jsonl`, `data/scan_history.log`, `data/resumes/example.pdf`, `uploads/resume.docx`, `exports/history.csv`, `browser_profile/Cookies`).
   - Confirm `data/sample_jobs.json` remains tracked (`git ls-files --error-unmatch data/sample_jobs.json`) and un-ignored (`!data/sample_jobs.json`).
5. **Gitleaks scanning**
   - Run `gitleaks git --pre-commit --staged --redact --verbose` (or `pre-commit run gitleaks-system --all-files` when validating the hook configuration).
   - If `gitleaks` or `pre-commit` is not installed or fails to run, stop and notify the user rather than silently skipping secret scanning.
6. **Final PII & credential confirmation**
   - Explicitly confirm that no personal data, real resumes, browser session data, personal filesystem paths, or credentials are included in the staged changes or commit message.

## 5. Git Workflow Safety

- Never bypass Git hooks (`git commit --no-verify` / `-n` and `git push --no-verify` are prohibited).
- Never automatically commit or push changes without explicit user approval after presenting the diff.
- Never overwrite existing uncommitted work, run destructive resets (`git reset --hard`, `git clean -fd`), or attempt to reconcile rewritten Git history automatically.
- If a credential or personal record is ever discovered in staged changes or commit history:
  - Stop immediately and do **not** print or repeat the secret value.
  - Unstage uncommitted files cleanly, inform the user which file/rule triggered, recommend rotating exposed credentials, and wait for explicit instruction before any history rewrite.
