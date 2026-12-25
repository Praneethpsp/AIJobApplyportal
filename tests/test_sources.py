import httpx
from unittest.mock import MagicMock

from app.fetcher import fetch_full_job_description
from app.sources.ambitionbox import AmbitionBoxSource
from app.sources.base import SourceBlockedException, SourceMode
from app.sources.career_pages import CompanyCareerSource
from app.sources.freshersworld import FreshersworldSource
from app.sources.indeed import IndeedSource
from app.sources.linkedin import LinkedInSource
from app.sources.manager import SourceManager
from app.sources.naukri import NaukriSource
from app.sources.rss_json import RSSJSONFeedSource
from app.sources.search_discovery import SearchDiscoverySource
from app.sources.shine import ShineSource
from app.sources.timesjobs import TimesJobsSource


def test_sources_discovery_and_health():
    mgr = SourceManager()
    cfg = {
        "target_roles": ["Software Engineer", "Backend Engineer"],
        "target_locations": ["Remote"],
        "enabled_sources": ["linkedin", "company_careers", "feeds"],
    }
    jobs, stats = mgr.run_discovery(cfg)
    assert len(jobs) > 0
    assert "linkedin" in stats
    assert "company_careers" in stats
    assert "feeds" in stats
    assert stats["company_careers"]["status"] == "ok"


def test_independent_failure_isolation():
    class BrokenSource(NaukriSource):
        def search(self, search_config):
            raise RuntimeError("Naukri bot protection/Cloudflare challenge active")

    mgr = SourceManager()
    mgr.register_source(BrokenSource())
    cfg = {"target_roles": ["Software Engineer"], "enabled_sources": ["naukri", "feeds"]}
    jobs, stats = mgr.run_discovery(cfg)
    # The broken source should fail gracefully without crashing other sources
    assert stats["naukri"]["status"] == "error"
    assert "Cloudflare" in stats["naukri"]["error"]
    assert stats["feeds"]["status"] == "ok"


def test_shine_h2_article_parser(monkeypatch):
    sample_html = """
    <html><body>
      <article class="result-card_card__p42UB">
        <meta itemprop="url" content="https://www.shine.com/jobs/backend-engineer/acme-corp/12345">
        <span class="result-card_logo__z41BU">AC</span>
        <div class="result-card_co__QjJzU"><span class="result-card_company__V6mN_">Acme Corp</span></div>
        <h2 class="result-card_role__tUHBe"><a href="/jobs/backend-engineer/acme-corp/12345">Backend Engineer - Python</a></h2>
        <div class="result-card_meta__tTsve">
          <span class="result-card_meta-text__0KwLr">3 to 6 Yrs</span>
          <span class="result-card_meta-text__0KwLr">18.0 - 28 Lakh/Yr</span>
          <span class="result-card_meta-text__0KwLr">Bangalore</span>
        </div>
        <div class="result-card_bottom__yIomr">
          <span class="result-card_skills-item__IvoDy">python</span>
          <span class="result-card_skills-item__IvoDy">·fastapi</span>
        </div>
      </article>
    </body></html>
    """
    transport = httpx.MockTransport(lambda req: httpx.Response(200, text=sample_html))
    jobs = ShineSource(transport=transport).search({"target_roles": ["Backend Engineer"], "target_locations": ["Bangalore"], "ignore_cooldown": True})
    assert len(jobs) == 1
    assert jobs[0].title == "Backend Engineer - Python"
    assert jobs[0].company == "Acme Corp"
    assert jobs[0].location == "Bangalore"
    assert jobs[0].experience_text == "3-6 years"
    assert "18.0 - 28 Lakh/Yr" in jobs[0].salary
    assert "python" in jobs[0].skills


def test_freshersworld_parser(monkeypatch):
    sample_html = """
    <html><body>
      <div class="job-container" job_id="98765" job_display_url="https://www.freshersworld.com/jobs/java-dev-98765">
        <div class="job-new-title"><span class="wrap-title seo_title">Java Developer Opening</span></div>
        <h3 class="company-name">Beta Tech</h3>
        <span class="job-location"><a href="/jobs-in-bangalore">Bangalore</a></span>
        <span class="experience">0 to 2 Years</span>
      </div>
    </body></html>
    """
    transport = httpx.MockTransport(lambda req: httpx.Response(200, text=sample_html))
    jobs = FreshersworldSource(transport=transport).search({"target_roles": ["Java Developer"], "target_locations": ["Bangalore"], "ignore_cooldown": True})
    assert len(jobs) == 1
    assert jobs[0].title == "Java Developer Opening"
    assert jobs[0].company == "Beta Tech"
    assert jobs[0].location == "Bangalore"
    assert jobs[0].experience_text == "0-2 years"
    assert jobs[0].external_id == "freshersworld-98765"


def test_ambitionbox_and_timesjobs_report_browser_required():
    from app.ingestion_core.browser_worker import BrowserCaptureResult
    from app.telemetry import RunStatus

    class _BlockedPool:
        def capture_json_sequence(self, urls, **kw):
            return BrowserCaptureResult(
                ok=False,
                engine="patchright",
                target_url=urls[0],
                final_url="https://www.ambitionbox.com/verify?redirect_url=x",
                http_status=200,
                pages_visited=1,
                channel_used="chrome",
                headless=False,
                status=RunStatus.WAF_CHALLENGE,
                error_code="WAF_200",
                error_message="Verify - AmbitionBox",
            )

    try:
        AmbitionBoxSource(worker_pool=_BlockedPool()).search({"target_roles": ["Software Engineer"], "target_locations": ["Bangalore"]})
        assert False, "Expected SourceBlockedException"
    except SourceBlockedException as exc:
        assert "AmbitionBox" in str(exc) and exc.mode == SourceMode.BLOCKED

    tj_transport = httpx.MockTransport(
        lambda req: httpx.Response(200, json={"total": 1, "jobs": [{"jobId": "1", "title": "Software Engineer", "company": "Acme", "location": "Bangalore", "lowSalary": -1, "highSalary": -1, "jobDetailUrl": "https://www.timesjobs.com/job-detail/1"}]})
    )
    tj_jobs = TimesJobsSource(transport=tj_transport).search({"target_roles": ["Software Engineer"], "target_locations": ["Bangalore"], "ignore_cooldown": True})
    assert len(tj_jobs) == 1 and tj_jobs[0].source == "timesjobs"


def test_career_pages_filters_location_before_cap(monkeypatch):
    # First 10 jobs are USA (should be skipped before cap), 11th job is Bangalore (must still be returned!)
    gh_jobs = [
        {"id": i, "title": "Software Engineer", "location": {"name": "San Francisco, USA"}, "content": "<p>Python 3+ years</p>", "absolute_url": f"https://boards.greenhouse.io/acme/jobs/{i}"}
        for i in range(1, 11)
    ] + [
        {"id": 99, "title": "Software Engineer", "location": {"name": "Bangalore, India"}, "content": "<p>Python and AWS, 4+ years experience</p>", "absolute_url": "https://boards.greenhouse.io/acme/jobs/99"}
    ]
    gh_resp = MagicMock(status_code=200)
    gh_resp.json.return_value = {"jobs": gh_jobs}
    ashby_resp = MagicMock(status_code=404)

    def fake_get(url, *args, **kwargs):
        return gh_resp if "greenhouse.io" in url else ashby_resp

    monkeypatch.setattr("app.sources.career_pages.httpx.get", fake_get)
    jobs = CompanyCareerSource().search({
        "target_roles": ["Software Engineer"],
        "target_locations": ["Bangalore"],
        "target_country": "India",
        "target_companies": ["acme"],
    })
    assert len(jobs) == 1
    assert jobs[0].location == "Bangalore, India"
    assert jobs[0].external_id == "gh-acme-99"


def test_fetcher_needs_full_jd_and_header_spacing(monkeypatch):
    detail_html = """
    <html><body>
      <div class="job-meta"><span>Work From Home</span><span>4-7 Years</span></div>
      <div class="job-description">
        <p>We are seeking a Senior Backend Engineer proficient in Python, FastAPI, Docker, and PostgreSQL to design, build, and scale microservices and high-throughput APIs across distributed cloud infrastructure.</p>
        <p>You will collaborate closely with product, infrastructure, and platform teams to deliver reliable low-latency backend systems, automated testing pipelines, and observable production services.</p>
      </div>
    </body></html>
    """
    resp = MagicMock(status_code=200, text=detail_html, url="https://www.instahyre.com/job-123/")
    monkeypatch.setattr("app.fetcher.httpx.get", lambda *a, **kw: resp)

    enriched = fetch_full_job_description({
        "title": "Backend Engineer",
        "source": "instahyre",
        "url": "https://www.instahyre.com/job-123/",
        "jd_status": "FULL_JD_AVAILABLE",
        "description": "X" * 350,
        "raw": {"needs_full_jd": True},
    })
    assert enriched["jd_status"] == "FULL_JD_AVAILABLE"
    assert "4-7 Years" in enriched["description"]
    assert "4-7 years" in enriched["experience_text"]
    assert "python" in enriched["skills"]
