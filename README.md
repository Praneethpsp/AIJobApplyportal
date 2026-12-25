# AI Job Shortlist Agent — Daily Use Guide

A local-first, privacy-respecting personal AI Job Search and Application Tracking Agent.

---

## 1. First-Time Setup

### Prerequisites
- Python 3.11 (`python3 --version`)
- Node.js 18+ and npm (`node -v && npm -v`)
- Google Chrome installed

### Installation
```bash
# 1. Enter project directory
cd /path/to/AIJobApplyportal

# 2. Virtual environment setup
python3.11 -m venv .venv
source .venv/bin/activate

# 3. Install Python dependencies
pip install -r requirements.txt
pip install -e .

# 4. Install Playwright browser support
playwright install chromium

# 5. Install React frontend dependencies
cd frontend && npm install && npm run build && cd ..

# 6. Initialize environment configuration
cp .env.example .env
```

---

## 2. Daily Startup

### Option A: One-Click Development Mode (Recommended)
```bash
./run_dev.sh
```
- **React UI (Vite HMR)**: `http://localhost:5173`
- **Backend API & Production UI**: `http://127.0.0.1:8000`
- Both services start concurrently with hot reload and automatic port cleanup.

### Option B: Antigravity / VS Code Play Button
Press the **Run / Debug** button and select:
`AI Job Agent (Full Stack: Backend + Vite HMR)`

### Option C: Production Standalone CLI
```bash
source .venv/bin/activate
./bin/job-agent serve --port 8000
```

---

## 3. Browser Login Setup

Aggregators with anti-bot or login gates (Naukri, Indeed, Cutshort, LinkedIn, Wellfound) require an authentic user session. The agent never bypasses CAPTCHA, Cloudflare, or MFA.

### One-Time Browser Session Login
1. Start the application (`./run_dev.sh`).
2. Open the web UI (`http://localhost:5173` or `http://127.0.0.1:8000`).
3. Navigate to **Discovery** or **Sources** tab.
4. Click **Launch Chrome Profile** or open target source (e.g. Naukri / Indeed).
5. In the opened Chrome window:
   - Log into your account (Naukri / Indeed / LinkedIn).
   - Complete any CAPTCHA or OTP challenge.
6. Close or minimize the browser window.
7. The session persists in a local browser profile on your machine. Treat that profile as sensitive because it contains authentication cookies and tokens; never commit or share it.

---

## 4. Source Configuration

Configure sources in the UI (**Settings** tab) or via `.env`:

| Source | Default | Type | Access Mechanism |
| :--- | :---: | :---: | :--- |
| **LinkedIn** | Enabled | Direct Web | Public guest search index |
| **Instahyre** | Enabled | Direct Web | Tech portal public index |
| **Shine** | Enabled | Direct Web | Public India jobs API |
| **Company ATS** | Enabled | Direct API | Greenhouse, Lever, and career endpoints |
| **Feeds** | Enabled | Direct Feed | Public tech RSS / JSON feeds |
| **TimesJobs** | Enabled | Direct Web | Public search |
| **FreshersWorld**| Enabled | Direct Web | Public search |
| **AmbitionBox**| Enabled | Direct Web | Public search |
| **Naukri** | Enabled | Browser | Persistent Chrome profile session |
| **Indeed** | Enabled | Browser | Cloudflare assisted session / import |
| **Foundit** | Enabled | Browser | Client-side React rendering |
| **Cutshort** | Enabled | Browser | GraphQL user session |
| **Wellfound** | Enabled | Browser | Startup board assisted session |

---

## 5. How Scheduled Discovery Works

1. **Background Discovery**: Runs inside the server lifecycle automatically every **3 hours** (180 minutes).
2. **Frequency Configuration**: Can be changed to 30 min, 1 hr, 3 hr, or daily in **Settings** or `.env` (`SEARCH_INTERVAL_MINUTES=180`).
3. **Execution Pipeline**:
   - Searches all enabled sources for candidate roles & locations.
   - Filters strictly by target country (`India`) and locations (`Bangalore`, `Hyderabad`, `Remote`).
   - Deduplicates jobs across companies, titles, and locations.
   - Enforces the **Hard Skill Gate** (>= 1 resume skill in full JD).
   - Enforces the **Hard Experience Gate** (candidate experience >= JD required).
   - Computes transparent weighted match scores (0–100%).
   - Generates follow-up reminders and desktop notifications.
4. **Standalone Scheduler Daemon** (Optional):
   ```bash
   source .venv/bin/activate
   ./bin/job-agent schedule --interval 180
   ```

---

## 6. Where Data Is Stored

All data remains 100% local on your machine:
- **SQLite Database**: `data/job_agent.db` (candidate profile, jobs, matches, applications, audit history)
- **Application Logs**: `data/job_agent.log` (rotating 5 MB log file)
- **Browser Profile**: Stored in a local user-specific directory outside the repository (contains persistent Chrome cookies and session data).
- **Exported Packs**: Downloaded via browser or stored locally during tailoring.

---

## 7. How to Stop / Restart

### Stop Services
- In terminal: Press `Ctrl + C`. The script automatically terminates both the backend and Vite dev server processes.
- To kill orphaned background processes manually:
  ```bash
  lsof -ti:8000 -ti:5173 | xargs kill -9 2>/dev/null || true
  ```

### Restart Services
```bash
./run_dev.sh
```
Existing database, candidate profile, and tracked applications are preserved.

---

## 8. How to Troubleshoot Source Failures

- **Source Shows "BLOCKED" or "LOGIN_REQUIRED"**:
  - The job board activated Cloudflare Turnstile or session timeout.
  - Launch Chrome via the UI, solve the CAPTCHA or log back in. The scan continues using the session.
- **Source Shows "ERROR"**:
  - Check `data/job_agent.log` for exact traceback and network status.
  - Temporary network glitch; other sources continue uninterrupted.
- **Zero Discovered Jobs**:
  - Verify your **Candidate Profile** and **Search Config** locations.
  - Ensure target country is set to `India` and target roles are non-empty.
- **Port Conflict (8000 or 5173 in use)**:
  - Run `./run_dev.sh` (it automatically clears orphaned instances) or execute:
    ```bash
    kill -9 $(lsof -t -i:8000 -i:5173) 2>/dev/null || true
    ```
