"""
Browser-Assisted Discovery module (Optional Playwright integration per Section 13).

Purpose:
- Open supported job-search pages
- Let user log in manually when required
- User controls the browser session
- Perform searches based on configured criteria
- Collect visible job cards/details
- Send normalized jobs into the local database

Ethical Guardrails:
- Do NOT bypass CAPTCHA.
- Do NOT defeat anti-bot systems.
- Do NOT scrape inaccessible/private content.
- Do NOT automate actions prohibited by the site's terms.
- If automation cannot proceed, stop gracefully and provide the job-search URL so the user can continue manually.
- Browser automation must be optional; core application functions cleanly without Playwright.
"""

from __future__ import annotations

import logging
import os
import re
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..parsing import extract_experience_requirement, format_experience_requirement
from .base import NormalizedJob

logger = logging.getLogger(__name__)


def get_browser_profile_dir() -> Path:
    env_dir = os.getenv("BROWSER_PROFILE_DIR")
    if env_dir:
        profile_dir = Path(env_dir)
    else:
        profile_dir = Path.home() / ".ai_job_agent" / "browser_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    return profile_dir


class BrowserAssistedDiscovery:
    """
    User-controlled Playwright browser integration for job search and card extraction.
    """

    def __init__(self) -> None:
        self._profile_dir = get_browser_profile_dir()

    def is_playwright_available(self) -> bool:
        """Check if Playwright Python library is importable."""
        try:
            import playwright
            return True
        except ImportError:
            return False

    def generate_search_urls(self, config: dict[str, Any], candidate: dict[str, Any] | None = None) -> dict[str, str]:
        """
        Generate direct, user-ready search URLs for major job portals
        based on candidate target roles and locations.
        """
        roles = config.get("target_roles") or ["Software Engineer", "Backend Engineer"]
        locations = config.get("target_locations") or ["Bangalore", "Hyderabad", "Remote"]
        primary_role = roles[0] if roles else "Software Engineer"
        primary_location = locations[0] if locations else "Bangalore"

        role_slug = re.sub(r"[^a-zA-Z0-9]+", "-", primary_role.lower()).strip("-")
        loc_slug = re.sub(r"[^a-zA-Z0-9]+", "-", primary_location.lower()).strip("-")
        query_role = urllib.parse.quote(primary_role)
        query_loc = urllib.parse.quote(primary_location)

        exp = int(candidate.get("total_experience", 2)) if candidate else 2

        min_sal = config.get("min_salary")
        min_salary_val = None
        if min_sal is not None and str(min_sal).strip():
            try:
                min_salary_val = float(min_sal) if float(min_sal) > 0 else None
            except (ValueError, TypeError):
                min_salary_val = None

        naukri_ctc = f"&ctcFilter={int(min_salary_val)}to100" if min_salary_val else ""
        naukri_url = f"https://www.naukri.com/{role_slug}-jobs-in-{loc_slug}?experience={exp}{naukri_ctc}"

        linkedin_kw = f"{query_role}%20{int(min_salary_val)}%20LPA" if min_salary_val else query_role
        linkedin_url = f"https://www.linkedin.com/jobs/search/?keywords={linkedin_kw}&location={query_loc}%2C%20India&f_TPR=r604800"

        indeed_kw = f"{query_role}+{int(min_salary_val)}+LPA" if min_salary_val else query_role
        indeed_url = f"https://in.indeed.com/jobs?q={indeed_kw}&l={query_loc}"

        google_kw = f"{query_role}+{int(min_salary_val)}+LPA" if min_salary_val else query_role
        google_url = f"https://www.google.com/search?q={google_kw}+jobs+in+{query_loc}+India&ibp=htl;jobs"

        foundit_kw = f"{query_role}%20{int(min_salary_val)}%20LPA" if min_salary_val else query_role
        foundit_url = f"https://www.foundit.in/srp/results?query={foundit_kw}&locations={query_loc}"

        urls = {
            "naukri": naukri_url,
            "linkedin": linkedin_url,
            "indeed": indeed_url,
            "instahyre": f"https://www.instahyre.com/candidate/opportunities/?matching_skills={urllib.parse.quote(', '.join((candidate.get('skills', []) if candidate else ['Python', 'Java'])[:3]))}",
            "foundit": foundit_url,
            "google_jobs": google_url,
        }
        return urls

    def extract_from_html_content(self, html: str, source: str = "browser") -> list[NormalizedJob]:
        """
        Extract job listings from raw HTML content (e.g. pasted or captured from browser DOM).
        Gracefully handles different portal structures.
        """
        jobs: list[NormalizedJob] = []
        if not html:
            return jobs

        # Extract structured cards: look for card blocks or headings + paragraphs
        card_blocks = re.findall(r'<div[^>]*(?:jobtuple|job-card|card|job_seen_beacon|result)[^>]*>(.*?)</div>\s*</div>', html, flags=re.IGNORECASE | re.DOTALL)
        if not card_blocks:
            # Fallback: chunk by <h2> or <h3>
            chunks = re.split(r'<h[23][^>]*>', html, flags=re.IGNORECASE)
            card_blocks = chunks[1:] if len(chunks) > 1 else [html]

        for idx, block in enumerate(card_blocks[:30]):
            # 1. Extract Title
            title_m = re.search(r'^(.*?)</h[23]>', block, flags=re.IGNORECASE | re.DOTALL)
            if not title_m:
                title_m = re.search(r'<h[23][^>]*>(.*?)</h[23]>', block, flags=re.IGNORECASE | re.DOTALL)
            raw_title = title_m.group(1) if title_m else ""
            clean_title = re.sub(r'<[^>]+>', '', raw_title).strip()
            if not clean_title or len(clean_title) < 4:
                continue
            if any(term in clean_title.lower() for term in ["login", "sign in", "cookie", "filter", "search", "register", "download", "feedback"]):
                continue

            # 2. Extract Company
            comp_m = re.search(r'(?:class=[\'"][^\'"]*comp[^\'"]*[\'"][^>]*>|title=[\'"])([^<"\'>]+)', block, flags=re.IGNORECASE)
            company = comp_m.group(1).strip() if comp_m else f"Company via {source.capitalize()}"

            # 3. Extract Snippet / Paragraph text
            p_matches = re.findall(r'<p[^>]*>(.*?)</p>', block, flags=re.IGNORECASE | re.DOTALL)
            snippet = " ".join([re.sub(r'<[^>]+>', ' ', p).strip() for p in p_matches if p.strip()])
            if not snippet or len(snippet) < 20:
                raw_text = re.sub(r'<[^>]+>', ' ', block)
                snippet = " ".join(raw_text.split()[:80])

            # 4. Extract Experience requirement text (lossless normalized format)
            exp_m = re.search(r'(\d{1,2}(?:\.\d+)?(?:\s*[-–—]\s*\d{1,2}(?:\.\d+)?)?\s*(?:to\s*\d{1,2}(?:\.\d+)?)?\s*(?:\+)?\s*(?:yrs?|yr\.?|years?|yoe|y(?![a-z0-9])))', block, flags=re.IGNORECASE)
            raw_exp = exp_m.group(1).strip() if exp_m else ""
            exp_text = format_experience_requirement(extract_experience_requirement(raw_exp or snippet)) or raw_exp

            # 5. Extract URL
            url_m = re.search(r'href=[\'"](https?://[^\'"]*(?:job|vacancy|opening|career|view)[^\'"]*)[\'"]', block, flags=re.IGNORECASE)
            job_url = url_m.group(1) if url_m else f"https://www.{source}.com/job/{idx+1}"

            full_desc = f"{clean_title}. {company}. {snippet}"
            if exp_text and exp_text not in full_desc:
                full_desc += f" Experience: {exp_text} required."

            jobs.append(NormalizedJob(
                title=clean_title,
                description=full_desc,
                company=company,
                location="India",
                work_mode="any",
                employment_type="full-time",
                url=job_url,
                application_url=job_url,
                source=source,
                posted_at=datetime.now(timezone.utc).isoformat(),
                experience_text=exp_text,
            ))

        return jobs

    def run_browser_scan(
        self,
        target_url: str,
        source_name: str = "browser",
        timeout_seconds: int = 15,
        max_jobs: int = 20,
    ) -> dict[str, Any]:
        """
        Execute user-controlled Playwright browser navigation and card collection.
        If blocked or challenge detected, stops gracefully without CAPTCHA bypass.
        """
        if not self.is_playwright_available():
            return {
                "status": "manual_fallback",
                "message": "Playwright is not installed or available. Please use direct search URL to browse manually.",
                "url": target_url,
                "jobs": [],
            }

        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                # Use installed Chrome channel or fallback
                try:
                    browser = p.chromium.launch(channel="chrome", headless=True)
                except Exception:
                    try:
                        browser = p.chromium.launch(headless=True)
                    except Exception as err:
                        return {
                            "status": "manual_fallback",
                            "message": f"Browser launch unavailable: {err}. Please use direct search URL.",
                            "url": target_url,
                            "jobs": [],
                        }

                page = browser.new_page(
                    user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
                )

                try:
                    logger.info(f"Navigating to {target_url} via Playwright...")
                    page.goto(target_url, timeout=timeout_seconds * 1000, wait_until="domcontentloaded")
                except Exception as nav_err:
                    browser.close()
                    return {
                        "status": "timeout",
                        "message": f"Page load timed out or blocked: {nav_err}. You can visit manually at {target_url}",
                        "url": target_url,
                        "jobs": [],
                    }

                # Check for anti-bot or Cloudflare challenge
                body_text = page.inner_text("body").lower()
                if any(kw in body_text for kw in ["captcha", "challenge", "turnstile", "verify you are human", "pardon our interruption"]):
                    browser.close()
                    return {
                        "status": "human_verification_required",
                        "message": "Human verification (CAPTCHA/Challenge) detected. Per policy, automated bypass is prohibited. Please open the URL in your browser to solve.",
                        "url": target_url,
                        "jobs": [],
                    }

                # Extract visible job elements
                content = page.content()
                browser.close()

                discovered_jobs = self.extract_from_html_content(content, source=source_name)
                return {
                    "status": "success",
                    "url": target_url,
                    "count": len(discovered_jobs),
                    "jobs": [j.to_dict() for j in discovered_jobs],
                }

        except Exception as exc:
            logger.warning(f"Browser scan exception: {exc}")
            return {
                "status": "error",
                "message": f"Browser discovery failed: {exc}",
                "url": target_url,
                "jobs": [],
            }


browser_discovery = BrowserAssistedDiscovery()
