from __future__ import annotations

import html
from datetime import datetime
from typing import Any


def _escape(val: Any) -> str:
    """HTML-escape helper."""
    if val is None:
        return ""
    return html.escape(str(val))


def generate_offline_html_dashboard(
    candidate: dict[str, Any] | None = None,
    jobs: list[dict[str, Any]] | None = None,
    applications: list[dict[str, Any]] | None = None,
    matches: list[dict[str, Any]] | None = None,
    **kwargs: Any,
) -> str:
    """
    Generates a single self-contained, offline-first HTML dashboard file
    featuring inline SVG charts, metric cards, and a filterable application table.
    Zero external dependencies, renders cleanly without internet access.
    Supports flexible keyword arguments including dashboard_data.
    """
    # Flexible argument support
    dash_data = kwargs.get("dashboard_data") or {}
    if isinstance(candidate, dict) and "total_jobs" in candidate and jobs is not None and isinstance(jobs, dict) and "skills" in jobs:
        # User passed (dashboard_data, candidate, matches, applications)
        dash_data = candidate
        candidate = jobs
        matches = applications
        applications = kwargs.get("applications") or []

    jobs = jobs or []
    applications = applications or []
    matches = matches or []

    cand_name = candidate.get("name", "Candidate") if candidate else "Candidate"
    cand_role = (candidate.get("target_roles") or ["Software Engineer"])[0] if candidate else "Software Engineer"
    cand_exp = candidate.get("total_experience") if candidate and candidate.get("total_experience") is not None else (candidate.get("total_experience_years", 0) if candidate else 0)
    cand_exp_text = f"{cand_exp} Years Verified Experience"
    gen_date = datetime.now().strftime("%Y-%m-%d %H:%M")

    total_jobs = dash_data.get("total_jobs") if dash_data.get("total_jobs") is not None else len(jobs)
    total_apps = dash_data.get("applications_count") if dash_data.get("applications_count") is not None else len(applications)
    eligible_count = dash_data.get("eligible_count") if dash_data.get("eligible_count") is not None else (sum(1 for m in (matches or []) if m.get("eligible")) or len([j for j in jobs if j.get("match_score", 0) >= 50]))
    insufficient_count = dash_data.get("insufficient_jd_count") if dash_data.get("insufficient_jd_count") is not None else 0
    ignored_count = dash_data.get("ignored_count") if dash_data.get("ignored_count") is not None else max(0, total_jobs - eligible_count - insufficient_count)

    # Status counts
    status_counts = {
        "Applied": sum(1 for a in applications if a.get("status") in ["applied", "preparing", "discovered"]),
        "Screening": sum(1 for a in applications if a.get("status") in ["screening", "recruiter_viewed", "recruiter_contacted"]),
        "Interview": sum(1 for a in applications if a.get("status") in ["interview_1", "interview_2", "technical", "final_round", "interview"]),
        "Offer": sum(1 for a in applications if a.get("status") in ["offer", "hired"]),
        "Rejected": sum(1 for a in applications if a.get("status") in ["rejected", "no_response", "closed", "withdrawn"]),
    }

    # Funnel counts
    discovered_count = total_jobs
    eligible_count = dash_data.get("eligible_count") if dash_data.get("eligible_count") is not None else (sum(1 for m in (matches or []) if m.get("eligible")) or len([j for j in jobs if j.get("match_score", 0) >= 50]))
    applied_count = total_apps
    interview_count = dash_data.get("interviews_count") if dash_data.get("interviews_count") is not None else (status_counts["Interview"] + status_counts["Offer"])
    offer_count = dash_data.get("offers_count") if dash_data.get("offers_count") is not None else status_counts["Offer"]

    # Table rows
    table_rows_html = []
    for app in applications:
        status_raw = (app.get("status") or "applied").lower()
        badge_class = "badge-blue"
        if "interview" in status_raw or "technical" in status_raw or "screening" in status_raw:
            badge_class = "badge-amber"
        elif "offer" in status_raw or "hired" in status_raw:
            badge_class = "badge-green"
        elif "reject" in status_raw or "no_response" in status_raw:
            badge_class = "badge-red"

        app_url = app.get("url") or app.get("application_url") or ""
        link_html = f'<a href="{_escape(app_url)}" target="_blank" class="link">View Listing ↗</a>' if app_url else "—"

        table_rows_html.append(f"""
        <tr data-status="{_escape(status_raw)}" data-company="{_escape(app.get('company', '').lower())}" data-title="{_escape(app.get('title', '').lower())}">
            <td class="font-medium">{_escape(app.get('company', '—'))}</td>
            <td>{_escape(app.get('title') or app.get('role', '—'))}</td>
            <td><span class="badge {badge_class}">{_escape(status_raw.replace('_', ' ').title())}</span></td>
            <td class="text-subtle">{_escape((app.get('applied_at') or '—')[:10])}</td>
            <td>{_escape(app.get('source', 'Direct'))}</td>
            <td class="text-subtle">{_escape(app.get('notes') or '—')}</td>
            <td>{link_html}</td>
        </tr>
        """)

    table_body = "\n".join(table_rows_html) if table_rows_html else '<tr><td colspan="7" class="text-center py-8 text-subtle">No applications tracked yet.</td></tr>'

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>AI Job Search Pipeline Dashboard — {_escape(cand_name)}</title>
    <style>
        :root {{
            --bg: #0f172a;
            --surface: #1e293b;
            --surface-hover: #334155;
            --border: #334155;
            --text-main: #f8fafc;
            --text-muted: #94a3b8;
            --accent: #38bdf8;
            --blue: #3b82f6;
            --amber: #f59e0b;
            --green: #22c55e;
            --purple: #a855f7;
            --red: #ef4444;
        }}
        * {{ margin: 0; padding: 0; box-sizing: border-box; }}
        body {{
            background-color: var(--bg);
            color: var(--text-main);
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
            line-height: 1.5;
            padding: 2rem;
        }}
        .container {{ max-width: 1200px; margin: 0 auto; }}
        header {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            padding-bottom: 1.5rem;
            border-bottom: 1px solid var(--border);
            margin-bottom: 2rem;
        }}
        h1 {{ font-size: 1.75rem; font-weight: 700; color: #fff; }}
        .meta {{ color: var(--text-muted); font-size: 0.875rem; }}
        .grid-stats {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
            gap: 1rem;
            margin-bottom: 2rem;
        }}
        .stat-card {{
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 0.75rem;
            padding: 1.25rem;
        }}
        .stat-label {{ font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.05em; color: var(--text-muted); }}
        .stat-val {{ font-size: 2rem; font-weight: 800; margin-top: 0.25rem; color: #fff; }}
        .grid-charts {{
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 1.5rem;
            margin-bottom: 2rem;
        }}
        @media (max-width: 768px) {{ .grid-charts {{ grid-template-columns: 1fr; }} }}
        .chart-card {{
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 0.75rem;
            padding: 1.5rem;
        }}
        .chart-title {{ font-size: 1rem; font-weight: 600; margin-bottom: 1rem; color: #fff; }}
        .funnel-bar {{
            display: flex;
            align-items: center;
            margin-bottom: 0.75rem;
        }}
        .funnel-label {{ width: 100px; font-size: 0.85rem; color: var(--text-muted); }}
        .funnel-track {{ flex: 1; background: #0f172a; height: 24px; border-radius: 4px; overflow: hidden; position: relative; }}
        .funnel-fill {{ height: 100%; border-radius: 4px; transition: width 0.3s ease; }}
        .funnel-val {{ margin-left: 10px; width: 40px; font-weight: 600; font-size: 0.85rem; }}
        
        .table-card {{
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 0.75rem;
            overflow: hidden;
        }}
        .table-controls {{
            padding: 1rem 1.5rem;
            display: flex;
            gap: 1rem;
            border-bottom: 1px solid var(--border);
        }}
        .search-box {{
            flex: 1;
            background: var(--bg);
            border: 1px solid var(--border);
            color: #fff;
            padding: 0.5rem 0.75rem;
            border-radius: 0.375rem;
            font-size: 0.875rem;
        }}
        .filter-select {{
            background: var(--bg);
            border: 1px solid var(--border);
            color: #fff;
            padding: 0.5rem 0.75rem;
            border-radius: 0.375rem;
            font-size: 0.875rem;
        }}
        table {{ width: 100%; border-collapse: collapse; text-align: left; font-size: 0.875rem; }}
        th {{ background: #162032; padding: 0.75rem 1rem; color: var(--text-muted); font-weight: 600; border-bottom: 1px solid var(--border); }}
        td {{ padding: 0.85rem 1rem; border-bottom: 1px solid rgba(255,255,255,0.05); }}
        tr:hover td {{ background: var(--surface-hover); }}
        .font-medium {{ font-weight: 600; color: #fff; }}
        .text-subtle {{ color: var(--text-muted); }}
        .link {{ color: var(--accent); text-decoration: none; }}
        .link:hover {{ text-decoration: underline; }}
        .badge {{
            display: inline-block;
            padding: 0.2rem 0.5rem;
            border-radius: 9999px;
            font-size: 0.75rem;
            font-weight: 600;
        }}
        .badge-blue {{ background: rgba(59, 130, 246, 0.2); color: #60a5fa; }}
        .badge-amber {{ background: rgba(245, 158, 11, 0.2); color: #fcd34d; }}
        .badge-green {{ background: rgba(34, 197, 94, 0.2); color: #86efac; }}
        .badge-red {{ background: rgba(239, 68, 68, 0.2); color: #fca5a5; }}
        footer {{ margin-top: 3rem; text-align: center; color: var(--text-muted); font-size: 0.8rem; }}
    </style>
</head>
<body>
    <div class="container">
        <header>
            <div>
                <h1>AI Job Search Pipeline Dashboard</h1>
                <p class="meta">Candidate: <strong>{_escape(cand_name)}</strong> &bull; {cand_exp_text} &bull; Target: {_escape(cand_role)}</p>
            </div>
            <div class="text-subtle" style="text-align: right;">
                <p>Generated: {gen_date}</p>
                <p>Status: Offline-Ready</p>
            </div>
        </header>

        <section class="grid-stats">
            <div class="stat-card" style="border-left: 4px solid var(--accent);">
                <div class="stat-label">Discovered Jobs</div>
                <div class="stat-val">{total_jobs}</div>
            </div>
            <div class="stat-card" style="border-left: 4px solid var(--green);">
                <div class="stat-label">Eligible Matches</div>
                <div class="stat-val">{eligible_count}</div>
            </div>
            <div class="stat-card" style="border-left: 4px solid var(--amber);">
                <div class="stat-label">Insufficient JDs</div>
                <div class="stat-val">{insufficient_count}</div>
            </div>
            <div class="stat-card" style="border-left: 4px solid var(--red);">
                <div class="stat-label">Ignored Jobs</div>
                <div class="stat-val">{ignored_count}</div>
            </div>
            <div class="stat-card" style="border-left: 4px solid var(--blue);">
                <div class="stat-label">Total Applied</div>
                <div class="stat-val">{total_apps}</div>
            </div>
            <div class="stat-card" style="border-left: 4px solid var(--amber);">
                <div class="stat-label">In Interview</div>
                <div class="stat-val">{status_counts['Interview']}</div>
            </div>
            <div class="stat-card" style="border-left: 4px solid var(--green);">
                <div class="stat-label">Offers Received</div>
                <div class="stat-val">{status_counts['Offer']}</div>
            </div>
        </section>

        <section class="grid-charts">
            <!-- Funnel Progression -->
            <div class="chart-card">
                <div class="chart-title">Conversion Funnel</div>
                <div class="funnel-bar">
                    <span class="funnel-label">Discovered</span>
                    <div class="funnel-track"><div class="funnel-fill" style="width: 100%; background: var(--accent);"></div></div>
                    <span class="funnel-val">{discovered_count}</span>
                </div>
                <div class="funnel-bar">
                    <span class="funnel-label">Eligible</span>
                    <div class="funnel-track"><div class="funnel-fill" style="width: {int(eligible_count / max(1, discovered_count) * 100)}%; background: #0284c7;"></div></div>
                    <span class="funnel-val">{eligible_count}</span>
                </div>
                <div class="funnel-bar">
                    <span class="funnel-label">Applied</span>
                    <div class="funnel-track"><div class="funnel-fill" style="width: {int(applied_count / max(1, discovered_count) * 100)}%; background: var(--blue);"></div></div>
                    <span class="funnel-val">{applied_count}</span>
                </div>
                <div class="funnel-bar">
                    <span class="funnel-label">Interview</span>
                    <div class="funnel-track"><div class="funnel-fill" style="width: {int(interview_count / max(1, discovered_count) * 100)}%; background: var(--amber);"></div></div>
                    <span class="funnel-val">{interview_count}</span>
                </div>
                <div class="funnel-bar">
                    <span class="funnel-label">Offer</span>
                    <div class="funnel-track"><div class="funnel-fill" style="width: {int(offer_count / max(1, discovered_count) * 100)}%; background: var(--green);"></div></div>
                    <span class="funnel-val">{offer_count}</span>
                </div>
            </div>

            <!-- Pipeline Breakdown -->
            <div class="chart-card">
                <div class="chart-title">Status Breakdown</div>
                <div style="display: flex; gap: 2rem; align-items: center; justify-content: center; height: 180px;">
                    <svg width="150" height="150" viewBox="0 0 42 42">
                        <circle cx="21" cy="21" r="15.91549430918954" fill="transparent" stroke="#1e293b" stroke-width="5"></circle>
                        <circle cx="21" cy="21" r="15.91549430918954" fill="transparent" stroke="var(--blue)" stroke-width="5"
                            stroke-dasharray="{int(status_counts['Applied']/max(1, total_apps)*100)} {100-int(status_counts['Applied']/max(1, total_apps)*100)}" stroke-dashoffset="25"></circle>
                        <circle cx="21" cy="21" r="15.91549430918954" fill="transparent" stroke="var(--amber)" stroke-width="5"
                            stroke-dasharray="{int(status_counts['Interview']/max(1, total_apps)*100)} {100-int(status_counts['Interview']/max(1, total_apps)*100)}" stroke-dashoffset="{25 - int(status_counts['Applied']/max(1, total_apps)*100)}"></circle>
                        <circle cx="21" cy="21" r="15.91549430918954" fill="transparent" stroke="var(--green)" stroke-width="5"
                            stroke-dasharray="{int(status_counts['Offer']/max(1, total_apps)*100)} {100-int(status_counts['Offer']/max(1, total_apps)*100)}" stroke-dashoffset="{25 - int((status_counts['Applied']+status_counts['Interview'])/max(1, total_apps)*100)}"></circle>
                    </svg>
                    <div style="font-size: 0.85rem; line-height: 1.8;">
                        <p><span style="display:inline-block;width:10px;height:10px;background:var(--blue);margin-right:8px;border-radius:2px;"></span>Applied ({status_counts['Applied']})</p>
                        <p><span style="display:inline-block;width:10px;height:10px;background:var(--amber);margin-right:8px;border-radius:2px;"></span>Interview ({status_counts['Interview']})</p>
                        <p><span style="display:inline-block;width:10px;height:10px;background:var(--green);margin-right:8px;border-radius:2px;"></span>Offer ({status_counts['Offer']})</p>
                        <p><span style="display:inline-block;width:10px;height:10px;background:var(--red);margin-right:8px;border-radius:2px;"></span>Closed ({status_counts['Rejected']})</p>
                    </div>
                </div>
            </div>
        </section>

        <section class="table-card">
            <div class="table-controls">
                <input type="text" id="searchInput" class="search-box" placeholder="Filter by company or role...">
                <select id="statusFilter" class="filter-select">
                    <option value="">All Statuses</option>
                    <option value="applied">Applied</option>
                    <option value="interview">Interview</option>
                    <option value="offer">Offer</option>
                    <option value="rejected">Rejected / Closed</option>
                </select>
            </div>
            <table>
                <thead>
                    <tr>
                        <th>Company</th>
                        <th>Role</th>
                        <th>Status</th>
                        <th>Applied On</th>
                        <th>Source</th>
                        <th>Notes</th>
                        <th>Link</th>
                    </tr>
                </thead>
                <tbody id="tableBody">
                    {table_body}
                </tbody>
            </table>
        </section>

        <footer>
            <p>Generated by AI Job Shortlist Agent &bull; 100% Local, Offline &amp; Privacy-Preserving</p>
        </footer>
    </div>

    <script>
        const searchInput = document.getElementById('searchInput');
        const statusFilter = document.getElementById('statusFilter');
        const rows = document.querySelectorAll('#tableBody tr');

        function filterRows() {{
            const query = searchInput.value.toLowerCase().trim();
            const status = statusFilter.value.toLowerCase().trim();

            rows.forEach(row => {{
                const comp = row.getAttribute('data-company') || '';
                const title = row.getAttribute('data-title') || '';
                const rowStatus = row.getAttribute('data-status') || '';

                const matchesQuery = !query || comp.includes(query) || title.includes(query);
                const matchesStatus = !status || rowStatus.includes(status);

                row.style.display = (matchesQuery && matchesStatus) ? '' : 'none';
            }});
        }}

        searchInput.addEventListener('input', filterRows);
        statusFilter.addEventListener('change', filterRows);
    </script>
</body>
</html>
"""
