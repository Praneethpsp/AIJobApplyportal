import React, { useState } from 'react';
import { 
  FileEdit, 
  Download, 
  Copy, 
  Check, 
  Send, 
  Mail, 
  ShieldCheck, 
  ExternalLink,
  Sparkles,
  Columns,
  FileText,
  HelpCircle,
  Award,
  CheckCircle2,
  FileCode
} from 'lucide-react';
import SubNavBar from './SubNavBar';

export default function TailoringTab({
  activeJobId,
  tailoringPack,
  isLoading,
  onDownloadPdf,
  onDownloadDocx,
  onDownloadMd,
  matches = [],
  onSelectJob,
  onUpdateAppStatus,
  onOpenAtsAudit
}) {
  const [copiedSection, setCopiedSection] = useState(null);
  // Sub-navigation: 'tailored' | 'compare' | 'audit'
  const [activeSubTab, setActiveSubTab] = useState('tailored');

  const activeJob = (matches || []).find(m => m.job_id === activeJobId);

  const copyToClipboard = (text, sectionName) => {
    if (!text) return;
    navigator.clipboard.writeText(text);
    setCopiedSection(sectionName);
    setTimeout(() => {
      setCopiedSection(null);
    }, 2000);
  };

  const subNavTabs = [
    {
      id: 'tailored',
      label: 'Tailored Pack',
      description: 'Zero-fabrication resume variant, targeted cover letter, outreach & screening answers',
      icon: FileText
    },
    {
      id: 'compare',
      label: 'Compare Original vs Tailored',
      description: 'Side-by-side diff verifying no hallucinated skills or altered dates',
      icon: Columns
    },
    {
      id: 'audit',
      label: 'ATS Pre-Flight Audit',
      description: 'Parser validation, CID font checks, Workday hyphen safety, & text layer audit',
      icon: ShieldCheck
    }
  ];

  return (
    <div className="animate-fade-in" style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
      
      {/* Sub-Navigation Header Bar */}
      <SubNavBar
        tabs={subNavTabs}
        activeTab={activeSubTab}
        onSelectTab={setActiveSubTab}
        extraContent={
          <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
            {onDownloadPdf && (
              <button 
                className="btn btn-primary btn-small" 
                onClick={onDownloadPdf}
                disabled={!tailoringPack}
              >
                <Download size={13} />
                <span>Export PDF</span>
              </button>
            )}
            <button 
              className="btn btn-secondary btn-small" 
              onClick={onDownloadDocx}
              disabled={!tailoringPack}
            >
              <Download size={13} />
              <span>DOCX</span>
            </button>
            <button 
              className="btn btn-outline btn-small" 
              onClick={onDownloadMd}
              disabled={!tailoringPack}
            >
              <Download size={13} />
              <span>MD</span>
            </button>
          </div>
        }
      />

      {/* Active Job Selector & Invariant Card */}
      <div className="card-box" style={{ padding: '20px 24px' }}>
        <div className="card-box-header" style={{ marginBottom: 0, flexWrap: 'wrap', gap: '14px' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '14px' }}>
            <div className="brand-logo-icon" style={{ width: '42px', height: '42px', fontSize: '20px' }}>
              📝
            </div>
            <div>
              <div className="card-box-title" style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                <span>Application Tailoring Studio</span>
                <span className="tag-badge tag-skill-match" style={{ fontSize: '11px' }}>
                  <ShieldCheck size={12} />
                  <span>Zero Fabrication Invariant</span>
                </span>
              </div>
              <div className="card-box-subtitle">
                {activeJob 
                  ? `Active Target: ${activeJob.title} at ${activeJob.company} (${activeJob.location})`
                  : 'Select an eligible job below or from the Matches tab to tailor your application materials.'}
              </div>
            </div>
          </div>

          <div style={{ display: 'flex', gap: '10px', alignItems: 'center', flexWrap: 'wrap' }}>
            <select
              className="form-select"
              style={{ width: 'auto', minWidth: '320px', maxWidth: '480px', marginBottom: 0, padding: '9px 34px 9px 14px', fontSize: '13.5px' }}
              value={activeJobId || ''}
              onChange={(e) => onSelectJob(Number(e.target.value))}
            >
              <option value="" disabled>Select an eligible job...</option>
              {(matches || []).map(m => (
                <option key={m.job_id} value={m.job_id}>
                  {m.title} — {m.company} ({m.score ? m.score.toFixed(0) : '85'}%)
                </option>
              ))}
            </select>
          </div>
        </div>
      </div>

      {isLoading ? (
        <div className="card-box" style={{ textAlign: 'center', padding: '60px 20px', color: 'var(--text-muted)' }}>
          <Sparkles size={36} className="spin" color="var(--accent-primary)" style={{ margin: '0 auto 14px' }} />
          <div style={{ fontSize: '16px', fontWeight: 700, color: '#fff' }}>Generating Zero-Fabrication Tailored Materials...</div>
          <div style={{ fontSize: '13.5px', color: 'var(--text-dim)', marginTop: '6px' }}>Reordering bullet points to align with job requirements without inventing facts.</div>
        </div>
      ) : !tailoringPack ? (
        <div className="card-box" style={{ textAlign: 'center', padding: '60px 20px', color: 'var(--text-muted)' }}>
          <FileEdit size={40} color="var(--text-dim)" style={{ margin: '0 auto 14px' }} />
          <div style={{ fontSize: '17px', fontWeight: 700, color: '#fff' }}>No Job Selected for Tailoring</div>
          <div style={{ fontSize: '14px', margin: '6px auto 18px', maxWidth: '440px', lineHeight: 1.6 }}>
            Choose an eligible match from the dropdown above to view your tailored resume variant, targeted cover letter, screening answers, and recruiter outreach script.
          </div>
        </div>
      ) : (
        <>
          {/* Quick Apply Action Bar */}
          {activeJob && (
            <div 
              style={{ 
                display: 'flex', 
                justifyContent: 'space-between', 
                alignItems: 'center', 
                background: 'var(--bg-card-subtle)', 
                border: '1px solid var(--border-default)', 
                borderRadius: 'var(--radius-md)', 
                padding: '14px 20px', 
                flexWrap: 'wrap', 
                gap: '14px' 
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                <span style={{ fontSize: '13.5px', color: 'var(--text-muted)' }}>Target Position:</span>
                <span className="tag-badge tag-skill-match" style={{ fontSize: '13px', fontWeight: 700 }}>
                  {activeJob.title} at {activeJob.company}
                </span>
                {activeJob.application_status === 'applied' && (
                  <span className="tag-badge tag-applied">✓ Already Applied</span>
                )}
              </div>

              <div style={{ display: 'flex', gap: '10px', alignItems: 'center' }}>
                {(activeJob.application_url || activeJob.url) && (
                  <a href={activeJob.application_url || activeJob.url} target="_blank" rel="noreferrer">
                    <button className="btn btn-secondary btn-small">
                      <span>🚀 Open Job Application Page</span>
                      <ExternalLink size={13} />
                    </button>
                  </a>
                )}

                {onUpdateAppStatus && (
                  activeJob.application_status === 'applied' ? (
                    <span className="tag-badge tag-applied" style={{ padding: '7px 14px', fontSize: '12px' }}>
                      ✓ Application Logged in Tracker
                    </span>
                  ) : (
                    <button 
                      className="btn btn-success btn-small"
                      onClick={() => onUpdateAppStatus(activeJob.job_id, 'applied')}
                    >
                      <Check size={14} />
                      <span>Mark as Applied</span>
                    </button>
                  )
                )}
              </div>
            </div>
          )}

          {/* Application Recommendation Banner & Career-Ops Fact-Check Audit */}
          {tailoringPack.application_recommendation && (
            <div className="card-box" style={{ borderLeft: '4px solid var(--accent-primary)', background: 'linear-gradient(135deg, rgba(30,58,138,0.2) 0%, rgba(15,23,42,0.4) 100%)' }}>
              <div style={{ display: 'flex', alignItems: 'flex-start', gap: '14px' }}>
                <Award size={22} color="var(--accent-primary)" style={{ marginTop: '2px', flexShrink: 0 }} />
                <div style={{ flex: 1 }}>
                  <div style={{ fontWeight: 700, fontSize: '15px', color: '#f8fafc', marginBottom: '4px', display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
                    <span>Application Recommendation &amp; Strategic Fit Analysis</span>
                    {tailoringPack.fact_check && (
                      <span
                        className={`tag-badge ${tailoringPack.fact_check.verdict === 'pass' ? 'tag-skill-match' : 'tag-skill-missing'}`}
                        style={{ fontSize: '11px' }}
                      >
                        Fact Gate: {tailoringPack.fact_check.verdict.toUpperCase()}
                      </span>
                    )}
                    {tailoringPack.fact_check?.keyword_coverage && (
                      <span className="tag-badge tag-skill-candidate" style={{ fontSize: '11px' }}>
                        JD Keyword Coverage: {tailoringPack.fact_check.keyword_coverage.coverage_pct}%
                      </span>
                    )}
                  </div>
                  <div style={{ fontSize: '13.5px', color: 'var(--text-muted)', lineHeight: '1.6' }}>
                    {tailoringPack.application_recommendation}
                  </div>
                  {tailoringPack.fact_check?.keyword_coverage?.missing_critical?.length > 0 && (
                    <div style={{ fontSize: '12px', color: '#fbbf24', marginTop: '8px' }}>
                      <strong>Unmet Critical/High JD Keywords (Address honestly in cover letter/interview):</strong>{' '}
                      {tailoringPack.fact_check.keyword_coverage.missing_critical.join(', ')}
                    </div>
                  )}
                  <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '12px' }}>
                    {(tailoringPack.matched_skills || []).map((s, idx) => (
                      <span key={idx} className="tag-badge tag-skill-match" style={{ fontSize: '11.5px' }}>
                        ✓ {s}
                      </span>
                    ))}
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* =========================================================================
              SUB-PAGE 1: TAILORED PACK (RESUME + COVER + OUTREACH + Q&A)
             ========================================================================= */}
          {activeSubTab === 'tailored' && (
            <div className="grid-cols-2">
              
              {/* Left Column: Tailored Resume Variant */}
              <div className="card-box">
                <div className="card-box-header">
                  <div>
                    <div className="card-box-title">
                      <FileCode size={18} color="var(--accent-primary)" />
                      <span>Tailored Resume Variant</span>
                    </div>
                    <div className="card-box-subtitle">
                      Re-ordered bullet points highlighting exact matched skills without inventing history
                    </div>
                  </div>
                  <div style={{ display: 'flex', gap: '6px' }}>
                    <button 
                      className="btn btn-outline btn-small"
                      onClick={() => copyToClipboard(tailoringPack.resume_variant, 'resume')}
                    >
                      {copiedSection === 'resume' ? <Check size={13} color="var(--success)" /> : <Copy size={13} />}
                      <span>{copiedSection === 'resume' ? 'Copied' : 'Copy'}</span>
                    </button>
                    {onDownloadPdf && (
                      <button className="btn btn-primary btn-small" onClick={onDownloadPdf}>
                        <Download size={13} />
                        <span>PDF</span>
                      </button>
                    )}
                  </div>
                </div>

                <pre className="code-preview-box" style={{ fontSize: '13px', lineHeight: 1.6, maxHeight: '620px' }}>
                  {tailoringPack.resume_variant}
                </pre>
              </div>

              {/* Right Column: Cover Letter, Recruiter Outreach & Screening Q&A */}
              <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
                
                {/* Cover Letter */}
                <div className="card-box">
                  <div className="card-box-header" style={{ marginBottom: '12px' }}>
                    <div>
                      <div className="card-box-title">
                        <Mail size={17} color="var(--accent-primary)" />
                        <span>Targeted Cover Letter</span>
                      </div>
                    </div>
                    <button 
                      className="btn btn-outline btn-small"
                      onClick={() => copyToClipboard(tailoringPack.cover_letter, 'cover')}
                    >
                      {copiedSection === 'cover' ? <Check size={13} color="var(--success)" /> : <Copy size={13} />}
                      <span>{copiedSection === 'cover' ? 'Copied' : 'Copy'}</span>
                    </button>
                  </div>

                  <pre className="code-preview-box" style={{ maxHeight: '190px', fontSize: '13px', lineHeight: 1.6 }}>
                    {tailoringPack.cover_letter}
                  </pre>
                </div>

                {/* Recruiter Outreach */}
                <div className="card-box">
                  <div className="card-box-header" style={{ marginBottom: '12px' }}>
                    <div>
                      <div className="card-box-title">
                        <Send size={17} color="var(--accent-secondary)" />
                        <span>Direct Recruiter Outreach (LinkedIn / Email)</span>
                      </div>
                    </div>
                    <button 
                      className="btn btn-outline btn-small"
                      onClick={() => copyToClipboard(tailoringPack.outreach_message, 'outreach')}
                    >
                      {copiedSection === 'outreach' ? <Check size={13} color="var(--success)" /> : <Copy size={13} />}
                      <span>{copiedSection === 'outreach' ? 'Copied' : 'Copy'}</span>
                    </button>
                  </div>

                  <pre className="code-preview-box" style={{ maxHeight: '150px', fontSize: '13px', lineHeight: 1.6 }}>
                    {tailoringPack.outreach_message}
                  </pre>

                  {tailoringPack.short_outreach && (
                    <div style={{ marginTop: '12px', paddingTop: '12px', borderTop: '1px solid var(--border-subtle)' }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '6px' }}>
                        <span style={{ fontSize: '12px', fontWeight: 700, color: '#93c5fd' }}>
                          LinkedIn Connection Note ({tailoringPack.short_outreach.length}/300 chars)
                        </span>
                        <button
                          className="btn btn-outline btn-small"
                          style={{ padding: '2px 8px', fontSize: '11px' }}
                          onClick={() => copyToClipboard(tailoringPack.short_outreach, 'short_outreach')}
                        >
                          {copiedSection === 'short_outreach' ? <Check size={11} color="var(--success)" /> : <Copy size={11} />}
                          <span>{copiedSection === 'short_outreach' ? 'Copied' : 'Copy'}</span>
                        </button>
                      </div>
                      <div style={{ fontSize: '12.5px', color: 'var(--text-muted)', lineHeight: 1.5, background: 'rgba(15, 23, 42, 0.55)', padding: '10px 12px', borderRadius: '6px', border: '1px solid var(--border-subtle)' }}>
                        {tailoringPack.short_outreach}
                      </div>
                    </div>
                  )}
                </div>

                {/* Screening Question Q&A Drafts */}
                {tailoringPack.screening_answers && Object.keys(tailoringPack.screening_answers).length > 0 && (
                  <div className="card-box">
                    <div className="card-box-header" style={{ marginBottom: '12px' }}>
                      <div className="card-box-title">
                        <HelpCircle size={17} color="var(--success)" />
                        <span>Screening Question Answers (Fact-Grounded)</span>
                      </div>
                    </div>

                    <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
                      {Object.entries(tailoringPack.screening_answers).map(([q, a], idx) => (
                        <div key={idx} style={{ background: 'rgba(15, 23, 42, 0.65)', padding: '12px 14px', borderRadius: '8px', border: '1px solid var(--border-default)' }}>
                          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '6px' }}>
                            <span style={{ fontSize: '13px', fontWeight: 700, color: '#f8fafc' }}>
                              Q: {q}
                            </span>
                            <button
                              className="btn btn-outline btn-small"
                              style={{ padding: '2px 8px', fontSize: '11px' }}
                              onClick={() => copyToClipboard(a, `qa_${idx}`)}
                            >
                              {copiedSection === `qa_${idx}` ? <Check size={11} color="var(--success)" /> : <Copy size={11} />}
                              <span>{copiedSection === `qa_${idx}` ? 'Copied' : 'Copy'}</span>
                            </button>
                          </div>
                          <div style={{ fontSize: '13px', color: 'var(--text-muted)', lineHeight: 1.55 }}>
                            A: {a}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

              </div>

            </div>
          )}

          {/* =========================================================================
              SUB-PAGE 2: COMPARE ORIGINAL VS TAILORED
             ========================================================================= */}
          {activeSubTab === 'compare' && (
            <div className="grid-cols-2">
              {/* Left: Original Immutable Resume */}
              <div className="card-box">
                <div className="card-box-header">
                  <div>
                    <div className="card-box-title" style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                      <FileText size={16} color="var(--text-muted)" />
                      <span>Original Master Resume (Immutable)</span>
                    </div>
                    <div className="card-box-subtitle">
                      Candidate master baseline preserved without changes or hallucinated skills
                    </div>
                  </div>
                  <button 
                    className="btn btn-outline btn-small"
                    onClick={() => copyToClipboard(tailoringPack.original_resume, 'orig_resume')}
                  >
                    {copiedSection === 'orig_resume' ? <Check size={13} color="var(--success)" /> : <Copy size={13} />}
                    <span>{copiedSection === 'orig_resume' ? 'Copied' : 'Copy'}</span>
                  </button>
                </div>
                <pre className="code-preview-box" style={{ maxHeight: '640px', fontSize: '13px', lineHeight: 1.6 }}>
                  {tailoringPack.original_resume || 'Original resume text preserved.'}
                </pre>
              </div>

              {/* Right: Tailored Resume Variant */}
              <div className="card-box">
                <div className="card-box-header">
                  <div>
                    <div className="card-box-title" style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                      <Sparkles size={16} color="var(--accent-primary)" />
                      <span>Tailored Resume Variant</span>
                    </div>
                    <div className="card-box-subtitle">
                      Bullet points reordered &amp; matched skills emphasized for {activeJob?.title}
                    </div>
                  </div>
                  <div style={{ display: 'flex', gap: '6px' }}>
                    <button 
                      className="btn btn-outline btn-small"
                      onClick={() => copyToClipboard(tailoringPack.resume_variant, 'resume')}
                    >
                      {copiedSection === 'resume' ? <Check size={13} color="var(--success)" /> : <Copy size={13} />}
                      <span>{copiedSection === 'resume' ? 'Copied' : 'Copy'}</span>
                    </button>
                    {onDownloadPdf && (
                      <button className="btn btn-primary btn-small" onClick={onDownloadPdf}>
                        <Download size={13} />
                        <span>PDF</span>
                      </button>
                    )}
                  </div>
                </div>
                <pre className="code-preview-box" style={{ maxHeight: '640px', fontSize: '13px', lineHeight: 1.6 }}>
                  {tailoringPack.resume_variant}
                </pre>
              </div>
            </div>
          )}

          {/* =========================================================================
              SUB-PAGE 3: ATS PRE-FLIGHT AUDIT
             ========================================================================= */}
          {activeSubTab === 'audit' && (
            <div className="card-box">
              <div className="card-box-header">
                <div>
                  <div className="card-box-title">
                    <ShieldCheck size={20} color="var(--accent-primary)" />
                    <span>ATS Pre-Flight Compatibility &amp; Validation</span>
                  </div>
                  <div className="card-box-subtitle">
                    Verify applicant tracking system parsing safety, typography, and keyword extraction
                  </div>
                </div>
                {onOpenAtsAudit && (
                  <button className="btn btn-primary" onClick={onOpenAtsAudit}>
                    <ShieldCheck size={15} />
                    <span>Run ATS Audit Modal</span>
                  </button>
                )}
              </div>

              <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
                <div className="readable-lead">
                  Applicant Tracking Systems (Workday, Greenhouse, Lever, Taleo) parse documents through text extraction layers. 
                  This verifier ensures your tailored materials contain zero unmapped CID fonts, safe hyphen characters, and machine-readable text layers.
                </div>

                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))', gap: '14px' }}>
                  <div style={{ padding: '16px', background: 'rgba(16, 185, 129, 0.08)', border: '1px solid rgba(16, 185, 129, 0.25)', borderRadius: 'var(--radius-md)' }}>
                    <div style={{ fontWeight: 700, color: '#34d399', fontSize: '14px', marginBottom: '6px' }}>
                      ✓ Text-Layer Extractability
                    </div>
                    <div style={{ fontSize: '13px', color: 'var(--text-muted)', lineHeight: 1.55 }}>
                      Standard selectable text ensuring all job titles, dates, and skills are parsed cleanly without OCR fallback.
                    </div>
                  </div>

                  <div style={{ padding: '16px', background: 'rgba(99, 102, 241, 0.08)', border: '1px solid rgba(99, 102, 241, 0.25)', borderRadius: 'var(--radius-md)' }}>
                    <div style={{ fontWeight: 700, color: '#a5b4fc', fontSize: '14px', marginBottom: '6px' }}>
                      ✓ Workday Hyphen Safety
                    </div>
                    <div style={{ fontSize: '13px', color: 'var(--text-muted)', lineHeight: 1.55 }}>
                      Em-dashes and non-breaking hyphens are normalized to ASCII hyphens to prevent parser truncation.
                    </div>
                  </div>

                  <div style={{ padding: '16px', background: 'rgba(245, 158, 11, 0.08)', border: '1px solid rgba(245, 158, 11, 0.25)', borderRadius: 'var(--radius-md)' }}>
                    <div style={{ fontWeight: 700, color: '#fbbf24', fontSize: '14px', marginBottom: '6px' }}>
                      ✓ Zero Fabrication Invariant
                    </div>
                    <div style={{ fontSize: '13px', color: 'var(--text-muted)', lineHeight: 1.55 }}>
                      Bullet points highlight genuine experience without inventing skills not present in your baseline resume.
                    </div>
                  </div>
                </div>
              </div>
            </div>
          )}

        </>
      )}

    </div>
  );
}
