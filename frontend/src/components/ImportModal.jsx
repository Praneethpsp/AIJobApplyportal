import React, { useState, useEffect } from 'react';
import { createPortal } from 'react-dom';
import {
  X,
  Layers,
  FileText,
  Sparkles,
  CheckCircle2,
  AlertCircle,
  Link2,
  ExternalLink,
  Calendar,
  Clock,
  BookmarkPlus,
  ShieldCheck,
  AlertTriangle,
  RotateCcw,
} from 'lucide-react';
import { api } from '../api';
import { formatJobTimestamp, getJobFoundRaw } from '../utils/dateUtils';

const FETCH_METHOD_LABELS = {
  greenhouse_api: 'Greenhouse API',
  lever_api: 'Lever API',
  linkedin_guest_api: 'LinkedIn API',
  json_ld: 'JSON-LD Schema',
  html: 'Web Page HTML',
  manual_jd: 'Pasted JD',
  validation: 'URL Check',
};

function parseUrlsInput(raw) {
  return Array.from(
    new Set(
      String(raw || '')
        .split(/[\n,\s]+/)
        .map((s) => s.trim())
        .filter(Boolean)
    )
  ).slice(0, 10);
}

export default function ImportModal({
  isOpen,
  onClose,
  onSubmitBulk,
  onSubmitSingle,
  isImporting,
  onNavigateTab,
  onJobSaved,
  onViewJobDetail,
  showToast,
}) {
  const [tab, setTab] = useState('links'); // 'links' | 'bulk' | 'single'

  // Link analyzer state
  const [linksInput, setLinksInput] = useState('');
  const [isAnalyzingLinks, setIsAnalyzingLinks] = useState(false);
  const [linkResults, setLinkResults] = useState([]);
  const [linkMeta, setLinkMeta] = useState(null);
  const [linkError, setLinkError] = useState(null);
  const [manualFallback, setManualFallback] = useState({}); // { [url]: { jd, title, company, location } }
  const [reanalyzingUrl, setReanalyzingUrl] = useState(null);
  const [savingUrl, setSavingUrl] = useState(null);
  const [isSavingAll, setIsSavingAll] = useState(false);

  // Bulk state
  const [bulkContent, setBulkContent] = useState('');
  const [bulkSource, setBulkSource] = useState('naukri');
  const [bulkResult, setBulkResult] = useState(null);
  const [bulkError, setBulkError] = useState(null);

  // Single state
  const [title, setTitle] = useState('');
  const [company, setCompany] = useState('');
  const [location, setLocation] = useState('Bangalore, India');
  const [source, setSource] = useState('naukri');
  const [url, setUrl] = useState('');
  const [description, setDescription] = useState('');

  useEffect(() => {
    if (!isOpen) return undefined;
    const handleKey = (e) => {
      if (e.key === 'Escape') onClose?.();
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  const handleAnalyzeLinks = async (e) => {
    e.preventDefault();
    const urls = parseUrlsInput(linksInput);
    if (!urls.length) {
      setLinkError('Please paste at least one job link (http:// or https://).');
      return;
    }
    setLinkError(null);
    setIsAnalyzingLinks(true);
    try {
      const data = await api.analyzeJobLinks({ urls });
      setLinkResults(data.results || []);
      setLinkMeta({
        llm_configured: Boolean(data.llm_configured),
        llm_provider: data.llm_provider || 'disabled',
      });
    } catch (err) {
      setLinkError(err.message || 'Failed to analyze job link(s).');
    } finally {
      setIsAnalyzingLinks(false);
    }
  };

  const handleReanalyzeWithManualJd = async (targetUrl) => {
    const fb = manualFallback[targetUrl] || {};
    if (!(fb.jd || '').trim()) {
      showToast?.('Paste the job description text first.', 'error');
      return;
    }
    setReanalyzingUrl(targetUrl);
    try {
      const data = await api.analyzeJobLinks({
        urls: [targetUrl],
        manual_jd: fb.jd.trim(),
        title: (fb.title || '').trim(),
        company: (fb.company || '').trim(),
        location: (fb.location || '').trim(),
      });
      const updated = (data.results || [])[0];
      if (updated) {
        setLinkResults((prev) => prev.map((r) => (r.url === targetUrl ? updated : r)));
        setLinkMeta({
          llm_configured: Boolean(data.llm_configured),
          llm_provider: data.llm_provider || 'disabled',
        });
      }
    } catch (err) {
      showToast?.(`Re-analysis failed: ${err.message}`, 'error');
    } finally {
      setReanalyzingUrl(null);
    }
  };

  const handleSaveOne = async (result) => {
    if (!result?.job) return;
    setSavingUrl(result.url);
    try {
      const saved = await api.saveAnalyzedJob(result.job);
      setLinkResults((prev) =>
        prev.map((r) =>
          r.url === result.url
            ? {
                ...r,
                saved: true,
                job_id: saved.job_id,
                match: saved.match || r.match,
                compensation_analysis: saved.compensation_analysis || r.compensation_analysis,
                intelligence: saved.intelligence || r.intelligence,
              }
            : r
        )
      );
      if (onJobSaved) await onJobSaved();
      showToast?.(
        saved.eligible
          ? `Saved "${result.job.title}" to Eligible Matches!`
          : `Saved "${result.job.title}" (logged under Ignored with gate reasons).`,
        saved.eligible ? 'success' : 'info'
      );
    } catch (err) {
      showToast?.(`Save failed: ${err.message}`, 'error');
    } finally {
      setSavingUrl(null);
    }
  };

  const handleSaveAllEligible = async () => {
    const targets = linkResults.filter((r) => r.fetch_status === 'ok' && r.match?.eligible && !r.saved);
    if (!targets.length) return;
    setIsSavingAll(true);
    try {
      let savedCount = 0;
      for (const r of targets) {
        const saved = await api.saveAnalyzedJob(r.job);
        savedCount += 1;
        setLinkResults((prev) =>
          prev.map((item) =>
            item.url === r.url ? { ...item, saved: true, job_id: saved.job_id } : item
          )
        );
      }
      if (onJobSaved) await onJobSaved();
      showToast?.(`Saved ${savedCount} eligible job${savedCount === 1 ? '' : 's'} to Matches!`);
    } catch (err) {
      showToast?.(`Failed saving eligible jobs: ${err.message}`, 'error');
    } finally {
      setIsSavingAll(false);
    }
  };

  const handleBulkSubmit = async (e) => {
    e.preventDefault();
    if (!bulkContent.trim()) return;
    setBulkError(null);
    setBulkResult(null);
    try {
      const res = await onSubmitBulk(bulkContent, bulkSource);
      setBulkResult(res);
      setBulkContent('');
    } catch (err) {
      setBulkError(err.message);
    }
  };

  const handleSingleSubmit = async (e) => {
    e.preventDefault();
    if (!title.trim() || !description.trim()) {
      alert('Please fill in at least Job Title and Description.');
      return;
    }
    await onSubmitSingle({
      title,
      company: company || 'Company',
      location: location || 'Bangalore, India',
      source,
      url,
      application_url: url,
      description,
    });
    setTitle('');
    setCompany('');
    setUrl('');
    setDescription('');
    onClose();
  };

  const unsavedEligibleCount = linkResults.filter(
    (r) => r.fetch_status === 'ok' && r.match?.eligible && !r.saved
  ).length;

  return createPortal(
    <div className="modal-backdrop" onClick={onClose} style={{ zIndex: 99999 }}>
      <div
        className="modal-content-card"
        onClick={(e) => e.stopPropagation()}
        style={{ maxWidth: '920px', width: '95%', maxHeight: '90vh', overflowY: 'auto' }}
      >
        {/* Header */}
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '16px' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            <div className="brand-logo-icon" style={{ width: '32px', height: '32px', fontSize: '15px' }}>
              📥
            </div>
            <div>
              <div style={{ fontSize: '18px', fontWeight: 800, color: '#fff' }}>
                Job Link Analyzer &amp; Ingestion
              </div>
              <div style={{ fontSize: '12px', color: 'var(--text-muted)' }}>
                Paste job links to scrape &amp; evaluate fit against your resume, or bulk import results
              </div>
            </div>
          </div>
          <button className="modal-close" onClick={onClose} title="Close modal (Esc)">
            <X size={18} color="#f8fafc" />
          </button>
        </div>

        {/* Tab Switcher */}
        <div
          style={{
            display: 'flex',
            gap: '6px',
            background: 'var(--bg-input)',
            padding: '4px',
            borderRadius: 'var(--radius-sm)',
            border: '1px solid var(--border-default)',
            marginBottom: '16px',
            flexWrap: 'wrap',
          }}
        >
          <button
            type="button"
            className={`btn btn-small ${tab === 'links' ? 'btn-primary' : 'btn-outline'}`}
            style={{ flex: 1 }}
            onClick={() => setTab('links')}
          >
            <Link2 size={13} />
            <span>🔗 Analyze Job Link(s)</span>
          </button>
          <button
            type="button"
            className={`btn btn-small ${tab === 'bulk' ? 'btn-primary' : 'btn-outline'}`}
            style={{ flex: 1 }}
            onClick={() => setTab('bulk')}
          >
            <Layers size={13} />
            <span>📦 Bulk Results Paste</span>
          </button>
          <button
            type="button"
            className={`btn btn-small ${tab === 'single' ? 'btn-primary' : 'btn-outline'}`}
            style={{ flex: 1 }}
            onClick={() => setTab('single')}
          >
            <FileText size={13} />
            <span>📄 Single Job Ingest</span>
          </button>
        </div>

        {/* ANALYZE LINKS TAB */}
        {tab === 'links' && (
          <div>
            <div
              style={{
                background: 'rgba(99, 102, 241, 0.08)',
                border: '1px solid rgba(99, 102, 241, 0.25)',
                borderRadius: 'var(--radius-sm)',
                padding: '12px 14px',
                marginBottom: '14px',
              }}
            >
              <div style={{ fontWeight: 700, color: '#a5b4fc', marginBottom: '4px', display: 'flex', alignItems: 'center', gap: '6px', fontSize: '13px' }}>
                <Sparkles size={15} />
                <span>Instant Link Scraping, Processing &amp; Eligibility Verdict</span>
              </div>
              <div style={{ fontSize: '12px', color: 'var(--text-secondary)', lineHeight: 1.5 }}>
                Paste up to <b>10 job posting URLs</b> (Greenhouse, Lever, LinkedIn, company career pages, etc.). Each link goes through the exact same skills, experience, CTC, role clarity, and legitimacy pipeline as normal scans — preview results first before saving to your shortlist. If a portal blocks automated access or requires login, you can paste the JD text inline.
              </div>
            </div>

            <form onSubmit={handleAnalyzeLinks}>
              <div className="form-group">
                <label className="form-label">Job Posting URL(s) — one per line or comma-separated</label>
                <textarea
                  className="form-textarea"
                  style={{ height: '96px', fontFamily: 'monospace', fontSize: '12.5px' }}
                  value={linksInput}
                  onChange={(e) => setLinksInput(e.target.value)}
                  placeholder={'https://boards.greenhouse.io/company/jobs/123456\nhttps://jobs.lever.co/company/abc-def-123\nhttps://www.linkedin.com/jobs/view/1234567890'}
                  required
                />
              </div>

              {linkError && (
                <div
                  style={{
                    marginBottom: '12px',
                    padding: '10px 12px',
                    borderRadius: 'var(--radius-sm)',
                    background: 'rgba(239, 68, 68, 0.1)',
                    border: '1px solid rgba(239, 68, 68, 0.3)',
                    color: 'var(--danger)',
                    fontSize: '13px',
                  }}
                >
                  ⚠️ {linkError}
                </div>
              )}

              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
                <div style={{ fontSize: '11.5px', color: 'var(--text-dim)' }}>
                  {linkMeta && (
                    <span className="tag-badge tag-skill-candidate" style={{ fontSize: '11px' }}>
                      {linkMeta.llm_configured
                        ? `✨ AI Enrichment Active (${linkMeta.llm_provider}) + Deterministic Gates`
                        : '⚙️ Deterministic Pipeline (LLM disabled — zero token cost)'}
                    </span>
                  )}
                </div>
                <div style={{ display: 'flex', gap: '8px' }}>
                  {unsavedEligibleCount > 0 && (
                    <button
                      type="button"
                      className="btn btn-success btn-small"
                      disabled={isSavingAll}
                      onClick={handleSaveAllEligible}
                    >
                      <BookmarkPlus size={14} />
                      <span>{isSavingAll ? 'Saving...' : `Save All Eligible (${unsavedEligibleCount})`}</span>
                    </button>
                  )}
                  <button
                    type="submit"
                    className="btn btn-primary"
                    disabled={isAnalyzingLinks || !linksInput.trim()}
                  >
                    {isAnalyzingLinks ? (
                      <>
                        <RotateCcw size={14} className="spin" />
                        <span>Scraping &amp; Analyzing...</span>
                      </>
                    ) : (
                      <>
                        <Link2 size={14} />
                        <span>🔍 Fetch &amp; Analyze Link(s)</span>
                      </>
                    )}
                  </button>
                </div>
              </div>
            </form>

            {/* Results */}
            {linkResults.length > 0 && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '14px', marginTop: '18px' }}>
                {linkResults.map((res) => {
                  const job = res.job || {};
                  const match = res.match;
                  const ca = res.compensation_analysis || {};
                  const intel = res.intelligence || {};
                  const eligible = Boolean(match?.eligible);
                  const postedInfo = formatJobTimestamp(job.posted_at);
                  const foundInfo = formatJobTimestamp(getJobFoundRaw(job, { allowCreatedAt: true }), { includeTime: true });
                  const fb = manualFallback[res.url] || { jd: '', title: job.title || '', company: job.company || '', location: job.location || '' };

                  if (res.fetch_status !== 'ok' || !match) {
                    return (
                      <div
                        key={res.url}
                        style={{
                          padding: '14px 16px',
                          borderRadius: 'var(--radius-md)',
                          background: 'rgba(245, 158, 11, 0.07)',
                          border: '1px solid rgba(245, 158, 11, 0.35)',
                        }}
                      >
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', color: '#fbbf24', fontWeight: 700, fontSize: '13.5px' }}>
                            <AlertTriangle size={16} />
                            <span>
                              {res.fetch_status === 'blocked'
                                ? 'Blocked / Login-Gated'
                                : res.fetch_status === 'insufficient_content'
                                ? 'Sparse JD Content (Likely JS-Rendered)'
                                : 'Could Not Fetch Link'}
                            </span>
                          </div>
                          <a href={res.url} target="_blank" rel="noreferrer" style={{ fontSize: '12px', color: '#93c5fd', display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                            <span>Open Link</span>
                            <ExternalLink size={12} />
                          </a>
                        </div>
                        <div style={{ fontSize: '11.5px', color: 'var(--text-dim)', marginTop: '4px', wordBreak: 'break-all' }}>{res.url}</div>
                        <div style={{ fontSize: '12.5px', color: '#e2e8f0', marginTop: '6px' }}>{res.error}</div>

                        {/* Inline Manual JD Fallback */}
                        <div style={{ marginTop: '12px', paddingTop: '12px', borderTop: '1px solid rgba(245, 158, 11, 0.2)' }}>
                          <div className="grid-cols-3" style={{ gap: '8px', marginBottom: '8px' }}>
                            <input
                              className="form-input"
                              style={{ marginBottom: 0, fontSize: '12.5px' }}
                              placeholder="Job Title (optional)"
                              value={fb.title}
                              onChange={(e) => setManualFallback((p) => ({ ...p, [res.url]: { ...fb, title: e.target.value } }))}
                            />
                            <input
                              className="form-input"
                              style={{ marginBottom: 0, fontSize: '12.5px' }}
                              placeholder="Company (optional)"
                              value={fb.company}
                              onChange={(e) => setManualFallback((p) => ({ ...p, [res.url]: { ...fb, company: e.target.value } }))}
                            />
                            <input
                              className="form-input"
                              style={{ marginBottom: 0, fontSize: '12.5px' }}
                              placeholder="Location (optional)"
                              value={fb.location}
                              onChange={(e) => setManualFallback((p) => ({ ...p, [res.url]: { ...fb, location: e.target.value } }))}
                            />
                          </div>
                          <textarea
                            className="form-textarea"
                            style={{ height: '90px', fontSize: '12.5px', marginBottom: '8px' }}
                            placeholder="Open the link in your browser, copy the JD text, and paste it here to run full eligibility analysis..."
                            value={fb.jd}
                            onChange={(e) => setManualFallback((p) => ({ ...p, [res.url]: { ...fb, jd: e.target.value } }))}
                          />
                          <button
                            type="button"
                            className="btn btn-primary btn-small"
                            disabled={reanalyzingUrl === res.url || !(fb.jd || '').trim()}
                            onClick={() => handleReanalyzeWithManualJd(res.url)}
                          >
                            {reanalyzingUrl === res.url ? 'Analyzing...' : '✓ Re-Analyze with Pasted JD'}
                          </button>
                        </div>
                      </div>
                    );
                  }

                  const scoreVal = Math.round(Number(match.score || 0));
                  const score5 = intel.score_5 != null ? Number(intel.score_5).toFixed(1) : (scoreVal / 20).toFixed(1);
                  const borderColor = eligible ? 'rgba(16, 185, 129, 0.35)' : 'rgba(239, 68, 68, 0.3)';
                  const bgColor = eligible ? 'rgba(16, 185, 129, 0.06)' : 'rgba(239, 68, 68, 0.05)';

                  return (
                    <div
                      key={res.url}
                      style={{
                        padding: '16px',
                        borderRadius: 'var(--radius-md)',
                        background: bgColor,
                        border: `1px solid ${borderColor}`,
                      }}
                    >
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '12px', flexWrap: 'wrap' }}>
                        <div style={{ flex: 1, minWidth: '240px' }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                            <span
                              className={`tag-badge ${eligible ? 'tag-skill-match' : 'tag-skill-missing'}`}
                              style={{ fontWeight: 800, fontSize: '11px' }}
                            >
                              {eligible ? '✓ ELIGIBLE' : '✕ NOT ELIGIBLE'}
                            </span>
                            {intel.apply_verdict && (
                              <span className="tag-badge tag-skill-candidate" style={{ fontSize: '10.5px', fontWeight: 700, textTransform: 'uppercase' }}>
                                {intel.apply_verdict.replace('_', ' ')}
                              </span>
                            )}
                            <span className="tag-badge" style={{ fontSize: '10.5px', background: 'rgba(255,255,255,0.06)', color: 'var(--text-muted)' }}>
                              {FETCH_METHOD_LABELS[res.fetch_method] || res.fetch_method}
                            </span>
                            {res.ai_used && (
                              <span className="tag-badge" style={{ fontSize: '10.5px', background: 'rgba(139,92,246,0.2)', color: '#c4b5fd' }}>
                                ✨ AI-Extracted ({res.ai_provider})
                              </span>
                            )}
                          </div>
                          <div style={{ fontSize: '16px', fontWeight: 800, color: '#fff', marginTop: '6px' }}>
                            {job.title}
                          </div>
                          <div style={{ fontSize: '12.5px', color: 'var(--text-muted)', marginTop: '2px' }}>
                            <strong style={{ color: '#e2e8f0' }}>{job.company}</strong> &bull; {job.location}
                            {job.experience_text ? ` • ${job.experience_text}` : ''}
                            {job.source ? ` • ${String(job.source).toUpperCase()}` : ''}
                          </div>
                          <div style={{ display: 'flex', gap: '12px', flexWrap: 'wrap', marginTop: '6px', fontSize: '11.5px', color: 'var(--text-dim)' }}>
                            <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                              <Calendar size={12} color={postedInfo ? '#93c5fd' : 'var(--text-dim)'} />
                              Posted: {postedInfo ? `${postedInfo.label}${postedInfo.relative ? ` (${postedInfo.relative})` : ''}` : 'Not listed'}
                            </span>
                            {foundInfo && (
                              <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                                <Clock size={12} color="#34d399" />
                                Analyzed: {foundInfo.label}
                              </span>
                            )}
                          </div>
                        </div>

                        <div className="match-score-pill" style={{ minWidth: '82px' }}>
                          <span className="match-score-number">{scoreVal}%</span>
                          <span className="match-score-label">{score5} ★</span>
                        </div>
                      </div>

                      {res.ai_summary && (
                        <div style={{ marginTop: '10px', padding: '8px 10px', borderRadius: '6px', background: 'rgba(139,92,246,0.1)', border: '1px solid rgba(139,92,246,0.25)', fontSize: '12px', color: '#e2e8f0', lineHeight: 1.5 }}>
                          <strong>AI Summary:</strong> {res.ai_summary}
                          {res.semantic_match?.analysis?.domain_alignment && (
                            <div style={{ marginTop: '4px', color: '#cbd5e1' }}>
                              <strong>Domain Alignment:</strong> {res.semantic_match.analysis.domain_alignment}
                            </div>
                          )}
                          {(res.semantic_match?.analysis?.evidence_points || []).length > 0 && (
                            <div style={{ display: 'flex', flexDirection: 'column', gap: '4px', marginTop: '6px' }}>
                              {res.semantic_match.analysis.evidence_points.map((pt, pIdx) => (
                                <div key={pIdx} style={{ fontSize: '11.5px', color: '#cbd5e1', background: 'rgba(15,23,42,0.45)', padding: '5px 8px', borderRadius: '4px' }}>
                                  <strong style={{ color: pt.verified ? '#34d399' : '#fbbf24' }}>
                                    {pt.verified ? '✓' : '⚠'} {pt.skill_or_requirement}:
                                  </strong>{' '}
                                  Resume: &ldquo;{pt.resume_evidence}&rdquo; | JD: &ldquo;{pt.jd_evidence}&rdquo;
                                </div>
                              ))}
                            </div>
                          )}
                          {(res.semantic_match?.analysis?.gaps_and_risks || []).length > 0 && (
                            <div style={{ marginTop: '4px', fontSize: '11.5px', color: '#fca5a5' }}>
                              <strong>Gaps / Risks:</strong> {res.semantic_match.analysis.gaps_and_risks.join(' • ')}
                            </div>
                          )}
                        </div>
                      )}

                      {/* CTC & Intelligence Row */}
                      <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap', marginTop: '10px', fontSize: '12px' }}>
                        <span className="tag-badge tag-skill-candidate">
                          CTC: {ca.is_stated ? ca.stated_package : (ca.expected_range || 'Undisclosed')}
                          {ca.max_possibility_package && !ca.is_unsure ? ` (Best ~${ca.max_possibility_package})` : ''}
                        </span>
                        {intel.legitimacy_tier && (
                          <span className="tag-badge tag-skill-candidate">
                            {intel.legitimacy_tier} (Trust {intel.trust_score}/100)
                          </span>
                        )}
                        {intel.clarity_score != null && (
                          <span className="tag-badge tag-skill-candidate">
                            Clarity {intel.clarity_score}/6
                          </span>
                        )}
                        {intel.geo_mismatch && (
                          <span className="tag-badge tag-skill-missing">
                            ⚠ Geo / Work-Auth Mismatch
                          </span>
                        )}
                      </div>

                      {/* Skills */}
                      <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '10px' }}>
                        {(match.matched_skills || []).map((s, idx) => (
                          <span key={`m-${idx}`} className="tag-badge tag-skill-match" style={{ fontSize: '11px' }}>✓ {s}</span>
                        ))}
                        {(match.missing_skills || []).map((s, idx) => (
                          <span key={`x-${idx}`} className="tag-badge tag-skill-missing" style={{ fontSize: '11px' }}>⚠ Missing: {s}</span>
                        ))}
                      </div>

                      {/* Gate Reasons */}
                      {(match.reasons || []).length > 0 && (
                        <div style={{ marginTop: '10px', padding: '10px 12px', borderRadius: '6px', background: 'rgba(15,23,42,0.55)', border: '1px solid var(--border-subtle)' }}>
                          <div style={{ fontSize: '11px', fontWeight: 700, color: eligible ? 'var(--success)' : '#f87171', display: 'flex', alignItems: 'center', gap: '5px', marginBottom: '4px', textTransform: 'uppercase' }}>
                            <ShieldCheck size={13} />
                            <span>Eligibility Gate Breakdown</span>
                          </div>
                          {match.reasons.map((reason, idx) => (
                            <div key={idx} style={{ fontSize: '12px', color: '#cbd5e1', lineHeight: 1.45 }}>&bull; {reason}</div>
                          ))}
                        </div>
                      )}

                      {/* Footer Actions */}
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '8px', flexWrap: 'wrap', marginTop: '12px', paddingTop: '10px', borderTop: '1px solid var(--border-subtle)' }}>
                        <a href={job.application_url || res.url} target="_blank" rel="noreferrer" style={{ textDecoration: 'none' }}>
                          <button type="button" className="btn btn-outline btn-small">
                            <span>Open Post</span>
                            <ExternalLink size={12} />
                          </button>
                        </a>

                        <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
                          {res.saved ? (
                            <>
                              <span className="tag-badge tag-skill-match" style={{ fontSize: '11.5px' }}>
                                ✓ Saved to {eligible ? 'Matches' : 'Ignored'} (#{res.job_id})
                              </span>
                              <button
                                type="button"
                                className="btn btn-outline btn-small"
                                onClick={() => {
                                  onClose();
                                  if (onNavigateTab) onNavigateTab(eligible ? 'matches' : 'ignored');
                                }}
                              >
                                View in {eligible ? 'Matches' : 'Ignored'} →
                              </button>
                            </>
                          ) : (
                            <button
                              type="button"
                              className={`btn btn-small ${eligible ? 'btn-success' : 'btn-secondary'}`}
                              disabled={savingUrl === res.url}
                              onClick={() => handleSaveOne(res)}
                            >
                              <BookmarkPlus size={13} />
                              <span>{savingUrl === res.url ? 'Saving...' : 'Save to Shortlist'}</span>
                            </button>
                          )}
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {/* BULK TAB */}
        {tab === 'bulk' && (
          <form onSubmit={handleBulkSubmit}>
            <div
              style={{
                background: 'rgba(59, 130, 246, 0.08)',
                border: '1px solid rgba(59, 130, 246, 0.25)',
                borderRadius: 'var(--radius-sm)',
                padding: '12px 14px',
                marginBottom: '14px',
              }}
            >
              <div style={{ fontWeight: 700, color: '#60a5fa', marginBottom: '4px', display: 'flex', alignItems: 'center', gap: '6px', fontSize: '13px' }}>
                <Sparkles size={15} />
                <span>Smart Multi-Listing Parser &amp; De-duplicator</span>
              </div>
              <div style={{ fontSize: '12px', color: 'var(--text-secondary)', lineHeight: 1.5 }}>
                Directly copy search result cards from <b>Naukri</b>, <b>Indeed</b>, or <b>LinkedIn</b> (press <b>Cmd+A</b> / <b>Ctrl+A</b> and Copy). Clumsy text, missing spaces, and page sidebar fluff are automatically normalized. Existing listings are detected and never duplicated.
              </div>
            </div>

            <div className="form-group" style={{ marginBottom: '14px' }}>
              <label className="form-label" style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '4px' }}>
                <span>Source Platform</span>
                <span style={{ fontSize: '11px', color: 'var(--text-muted)' }}>Sets portal attribution</span>
              </label>
              <select
                className="form-select"
                value={bulkSource}
                onChange={(e) => setBulkSource(e.target.value)}
              >
                <option value="naukri">Naukri.com (India)</option>
                <option value="indeed">Indeed India</option>
                <option value="linkedin">LinkedIn</option>
                <option value="instahyre">Instahyre</option>
                <option value="web">General Web Discovery</option>
              </select>
            </div>

            <div className="form-group">
              <label className="form-label">Search Results Content / Page HTML *</label>
              <textarea
                className="form-textarea"
                style={{ height: '160px' }}
                value={bulkContent}
                onChange={(e) => setBulkContent(e.target.value)}
                placeholder="Paste copied search result cards or HTML text here... Multiple jobs will be automatically parsed, location-filtered, deduplicated, and strictly evaluated against your candidate resume."
                required
              />
            </div>

            {bulkResult && bulkResult.is_all_duplicates && !(bulkResult.status === 'partial' || (bulkResult.failed_count || 0) > 0) && (
              <div
                style={{
                  margin: '14px 0',
                  padding: '14px 16px',
                  borderRadius: 'var(--radius-sm)',
                  background: 'rgba(245, 158, 11, 0.12)',
                  border: '1px solid rgba(245, 158, 11, 0.35)',
                }}
              >
                <div style={{ fontWeight: 700, color: 'var(--warning)', display: 'flex', alignItems: 'center', gap: '8px', fontSize: '14px' }}>
                  <AlertCircle size={18} />
                  <span>All {bulkResult.raw_imported} Listings Already Exist in Your Shortlist</span>
                </div>
                <p style={{ margin: '8px 0 12px', fontSize: '12px', color: 'var(--text-secondary)', lineHeight: 1.5 }}>
                  No new jobs were added because all pasted listings match roles already present in your database. Canonical deduplication safely skipped them to prevent duplicate clutter.
                </p>
                <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap' }}>
                  <button
                    type="button"
                    className="btn btn-outline btn-small"
                    onClick={() => {
                      onClose();
                      if (onNavigateTab) onNavigateTab('matches', { sourceFilter: 'imported' });
                    }}
                  >
                    🎯 View in Eligible Matches →
                  </button>
                  <button
                    type="button"
                    className="btn btn-outline btn-small"
                    onClick={() => {
                      onClose();
                      if (onNavigateTab) onNavigateTab('ignored', { sourceFilter: 'imported' });
                    }}
                  >
                    📋 View in Ignored Jobs →
                  </button>
                </div>
              </div>
            )}

            {bulkResult && (!bulkResult.is_all_duplicates || bulkResult.status === 'partial' || (bulkResult.failed_count || 0) > 0) && (() => {
              const importedCnt = bulkResult.imported_count ?? bulkResult.newly_saved ?? 0;
              const dupCnt = bulkResult.exact_duplicate_count ?? bulkResult.duplicates_skipped ?? 0;
              const conflictCnt = bulkResult.conflict_count ?? 0;
              const failedCnt = bulkResult.failed_count ?? 0;
              const isPartial = bulkResult.status === 'partial' || failedCnt > 0;
              const savedCount = (bulkResult.saved_job_ids || []).length || importedCnt;
              const conflictItems = bulkResult.conflict_details || bulkResult.conflicts || [];
              const skippedCnt = bulkResult.skipped_count ?? (dupCnt + (bulkResult.location_rejected || 0));
              const hasConflicts = conflictCnt > 0;
              const isWarning = hasConflicts || isPartial;
              return (
              <div
                style={{
                  margin: '14px 0',
                  padding: '14px 16px',
                  borderRadius: 'var(--radius-sm)',
                  background: isWarning ? 'rgba(245, 158, 11, 0.08)' : 'rgba(16, 185, 129, 0.1)',
                  border: `1px solid ${isWarning ? 'rgba(245, 158, 11, 0.35)' : 'rgba(16, 185, 129, 0.3)'}`,
                }}
              >
                <div style={{ fontWeight: 700, color: isWarning ? 'var(--warning)' : 'var(--success)', display: 'flex', alignItems: 'center', gap: '8px', fontSize: '14px' }}>
                  {isWarning ? <AlertTriangle size={18} /> : <CheckCircle2 size={18} />}
                  <span>
                    {isPartial
                      ? `Partial Import: ${savedCount} Saved · ${failedCnt} Failed${hasConflicts ? ` · ${conflictCnt} ${conflictCnt === 1 ? 'Conflict' : 'Conflicts'}` : ''}`
                      : hasConflicts
                      ? `Imported ${importedCnt} New ${importedCnt === 1 ? 'Job' : 'Jobs'} · ${conflictCnt} ${conflictCnt === 1 ? 'Conflict' : 'Conflicts'} Saved Separately`
                      : `Successfully Imported ${importedCnt} New ${importedCnt === 1 ? 'Job' : 'Jobs'}`}
                  </span>
                </div>
                {isPartial && (
                  <div
                    role="alert"
                    style={{
                      marginTop: '10px',
                      padding: '10px 12px',
                      borderRadius: '6px',
                      background: 'rgba(239, 68, 68, 0.1)',
                      border: '1px solid rgba(239, 68, 68, 0.35)',
                      color: '#fca5a5',
                      fontSize: '12px',
                      lineHeight: 1.45,
                    }}
                  >
                    <strong>Partial Failure:</strong> {savedCount} {savedCount === 1 ? 'job was' : 'jobs were'} saved, while {failedCnt} {failedCnt === 1 ? 'job' : 'jobs'} failed to persist and {failedCnt === 1 ? 'was' : 'were'} omitted from evaluation.
                  </div>
                )}
                <div className="grid-cols-4" style={{ textAlign: 'center', margin: '12px 0 8px', gap: '8px' }}>
                  <div style={{ background: 'var(--bg-input)', padding: '8px', borderRadius: '4px' }}>
                    <b style={{ fontSize: '16px', color: 'var(--success)' }}>{importedCnt}</b>
                    <div style={{ fontSize: '11px', color: 'var(--text-muted)' }}>Imported</div>
                  </div>
                  <div style={{ background: 'var(--bg-input)', padding: '8px', borderRadius: '4px' }}>
                    <b style={{ fontSize: '16px', color: 'var(--warning)' }}>{dupCnt}</b>
                    <div style={{ fontSize: '11px', color: 'var(--text-muted)' }}>Exact Duplicates</div>
                  </div>
                  <div style={{ background: 'var(--bg-input)', padding: '8px', borderRadius: '4px' }}>
                    <b style={{ fontSize: '16px', color: conflictCnt > 0 ? '#fbbf24' : 'var(--text-muted)' }}>{conflictCnt}</b>
                    <div style={{ fontSize: '11px', color: 'var(--text-muted)' }}>Conflicts</div>
                  </div>
                  <div style={{ background: 'var(--bg-input)', padding: '8px', borderRadius: '4px' }}>
                    <b style={{ fontSize: '16px' }}>{skippedCnt}</b>
                    <div style={{ fontSize: '11px', color: 'var(--text-muted)' }}>Skipped</div>
                  </div>
                </div>
                <div style={{ fontSize: '11px', color: 'var(--text-muted)', marginBottom: '12px' }}>
                  Passed Gates: {bulkResult.passed_hard_gates}
                  {' · '}Ignored / Gated: {bulkResult.ignored_count ?? (
                    (bulkResult.skill_rejected || 0)
                    + (bulkResult.experience_rejected || 0)
                    + (bulkResult.freshness_rejected || 0)
                    + (bulkResult.ctc_rejected || 0)
                    + (bulkResult.insufficient_jd || 0)
                    + (bulkResult.other_rejected || 0)
                  )}
                  {' · '}Location Filtered: {bulkResult.location_rejected}
                  {' · '}Skill Rejected: {bulkResult.skill_rejected}
                  {' · '}Exp Rejected: {bulkResult.experience_rejected}
                  {bulkResult.freshness_rejected > 0 ? ` · Freshness Rejected: ${bulkResult.freshness_rejected}` : ''}
                  {bulkResult.ctc_rejected > 0 ? ` · CTC Rejected: ${bulkResult.ctc_rejected}` : ''}
                  {' · '}Insufficient JD: {bulkResult.insufficient_jd}
                  {bulkResult.other_rejected > 0 ? ` · Other Gated: ${bulkResult.other_rejected}` : ''}
                </div>
                {conflictItems.length > 0 && (
                  <div
                    role="alert"
                    style={{
                      marginBottom: '12px',
                      padding: '10px 12px',
                      borderRadius: '6px',
                      background: 'rgba(15, 23, 42, 0.55)',
                      border: '1px solid rgba(245, 158, 11, 0.35)',
                    }}
                  >
                    <div style={{ fontSize: '12.5px', fontWeight: 700, color: '#fbbf24', marginBottom: '4px' }}>
                      Identity Conflicts (Not Merged — Existing Jobs Untouched)
                    </div>
                    <div style={{ fontSize: '11.5px', color: 'var(--text-secondary)', marginBottom: '8px', lineHeight: 1.45 }}>
                      These listings reused an identifier that already belongs to a different job. They were saved separately under a provisional ID rather than merged or treated as duplicates.
                    </div>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                      {conflictItems.map((cf, idx) => (
                        <div
                          key={`${cf.provisional_external_id || cf.supplied_external_id || 'cf'}-${idx}`}
                          style={{
                            fontSize: '12px',
                            padding: '8px 10px',
                            borderRadius: '6px',
                            background: 'var(--bg-input)',
                            border: '1px solid rgba(245, 158, 11, 0.25)',
                            display: 'flex',
                            justifyContent: 'space-between',
                            alignItems: 'center',
                            gap: '8px',
                            flexWrap: 'wrap',
                          }}
                        >
                          <div>
                            <strong style={{ color: '#f8fafc' }}>{cf.title || 'Untitled role'}</strong>
                            <span style={{ color: 'var(--text-muted)' }}>
                              {' '}· {cf.company || 'Unknown'}
                              {cf.row_index ? ` · Row #${cf.row_index}` : ''}
                              {cf.supplied_external_id ? ` · ID: ${cf.supplied_external_id}` : ''}
                            </span>
                            <div style={{ fontSize: '11px', color: '#fde68a', marginTop: '3px' }}>
                              Saved separately (provisional record)
                              {cf.existing_job_id ? ` · Existing Job #${cf.existing_job_id} left untouched` : ''}
                              {cf.reason ? ` · Reason: ${cf.reason}` : ''}
                              {(cf.mismatched_fields || []).length > 0 ? ` (${cf.mismatched_fields.join(', ')})` : ''}
                            </div>
                          </div>
                          {onViewJobDetail && (cf.existing_job_id || cf.saved_job_id) && (
                            <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
                              {cf.existing_job_id && (
                                <button
                                  type="button"
                                  className="btn btn-outline btn-small"
                                  onClick={() => onViewJobDetail(cf.existing_job_id)}
                                >
                                  Inspect Existing #{cf.existing_job_id}
                                </button>
                              )}
                              {cf.saved_job_id && (
                                <button
                                  type="button"
                                  className="btn btn-outline btn-small"
                                  onClick={() => onViewJobDetail(cf.saved_job_id)}
                                >
                                  Inspect Saved #{cf.saved_job_id}
                                </button>
                              )}
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                )}
                {(bulkResult.parsed_jobs || []).length > 0 && (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: '6px', marginBottom: '12px' }}>
                    {bulkResult.parsed_jobs.map((pj) => (
                      <div
                        key={pj.job_id}
                        style={{
                          fontSize: '12px',
                          padding: '8px 10px',
                          borderRadius: '6px',
                          background: 'var(--bg-input)',
                          border: `1px solid ${pj.eligible ? 'rgba(16, 185, 129, 0.3)' : 'rgba(239, 68, 68, 0.25)'}`,
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                          gap: '8px',
                          flexWrap: 'wrap',
                        }}
                      >
                        <div>
                          <strong style={{ color: '#f8fafc' }}>{pj.title}</strong>
                          <span style={{ color: 'var(--text-muted)' }}>
                            {' '}· {pj.company}{pj.location ? ` · ${pj.location}` : ''}{pj.experience_text ? ` · ${pj.experience_text}` : ''}{pj.posted_at ? ` · Posted ${pj.posted_at}` : ''}
                          </span>
                          {!pj.eligible && pj.reasons?.[0] && (
                            <div style={{ fontSize: '11px', color: '#fca5a5', marginTop: '3px' }}>
                              {pj.reasons[0]}
                            </div>
                          )}
                        </div>
                        <span className={`tag-badge ${pj.eligible ? 'tag-skill-match' : 'tag-skill-missing'}`} style={{ fontSize: '10.5px' }}>
                          {pj.eligible ? `✓ Eligible (${Math.round(pj.score || 0)}%)` : pj.decision}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
                <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap' }}>
                  {bulkResult.passed_hard_gates > 0 && (
                    <button
                      type="button"
                      className="btn btn-primary btn-small"
                      onClick={() => {
                        onClose();
                        if (onNavigateTab) onNavigateTab('matches', { filter: 'all', sourceFilter: 'imported' });
                      }}
                    >
                      🎯 View {bulkResult.passed_hard_gates} in Eligible Matches →
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn btn-outline btn-small"
                    onClick={() => {
                      onClose();
                      if (onNavigateTab) onNavigateTab('ignored', { filter: 'all', sourceFilter: 'imported' });
                    }}
                  >
                    📋 View in Ignored Jobs →
                  </button>
                </div>
              </div>
              );
            })()}

            {bulkError && (
              <div
                role="alert"
                style={{
                  margin: '14px 0',
                  padding: '12px',
                  borderRadius: 'var(--radius-sm)',
                  background: 'rgba(239, 68, 68, 0.1)',
                  border: '1px solid rgba(239, 68, 68, 0.3)',
                  color: 'var(--danger)',
                  fontSize: '13px',
                }}
              >
                ⚠️ Import failed: {bulkError}
              </div>
            )}

            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '10px', marginTop: '16px' }}>
              <button type="button" className="btn btn-secondary" onClick={onClose}>
                Cancel
              </button>
              <button
                type="submit"
                className="btn btn-primary"
                disabled={isImporting || !bulkContent.trim()}
              >
                {isImporting ? 'Ingesting & Gating...' : '🚀 Import Multiple Jobs & Evaluate'}
              </button>
            </div>
          </form>
        )}

        {/* SINGLE TAB */}
        {tab === 'single' && (
          <form onSubmit={handleSingleSubmit}>
            <div className="form-group">
              <label className="form-label">Job Title *</label>
              <input
                className="form-input"
                placeholder="e.g. Senior Backend Engineer"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                required
              />
            </div>

            <div className="grid-cols-2" style={{ gap: '14px' }}>
              <div className="form-group">
                <label className="form-label">Company</label>
                <input
                  className="form-input"
                  placeholder="e.g. Acme Labs"
                  value={company}
                  onChange={(e) => setCompany(e.target.value)}
                />
              </div>
              <div className="form-group">
                <label className="form-label">Location</label>
                <input
                  className="form-input"
                  placeholder="e.g. Bangalore, India"
                  value={location}
                  onChange={(e) => setLocation(e.target.value)}
                />
              </div>
            </div>

            <div className="grid-cols-2" style={{ gap: '14px' }}>
              <div className="form-group">
                <label className="form-label">Source Platform</label>
                <select
                  className="form-select"
                  value={source}
                  onChange={(e) => setSource(e.target.value)}
                >
                  <option value="naukri">Naukri</option>
                  <option value="indeed">Indeed</option>
                  <option value="linkedin">LinkedIn</option>
                  <option value="manual">Company Career Page</option>
                </select>
              </div>
              <div className="form-group">
                <label className="form-label">Job URL / Apply Link</label>
                <input
                  className="form-input"
                  placeholder="https://..."
                  value={url}
                  onChange={(e) => setUrl(e.target.value)}
                />
              </div>
            </div>

            <div className="form-group">
              <label className="form-label">Job Description / Requirements *</label>
              <textarea
                className="form-textarea"
                style={{ height: '130px' }}
                placeholder="Paste full JD text including required skills, years of experience, and role responsibilities..."
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                required
              />
            </div>

            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '10px', marginTop: '16px' }}>
              <button type="button" className="btn btn-secondary" onClick={onClose}>
                Cancel
              </button>
              <button
                type="submit"
                className="btn btn-primary"
                disabled={isImporting || !title.trim() || !description.trim()}
              >
                {isImporting ? 'Ingesting...' : '✓ Ingest & Evaluate Match'}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>,
    document.body
  );
}
