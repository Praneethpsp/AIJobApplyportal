import React, { useEffect } from 'react';
import { createPortal } from 'react-dom';
import { X, Building2, MapPin, ExternalLink, Ban, ShieldCheck, AlertTriangle, HelpCircle, CheckCircle2, Calendar, Clock, Banknote, TrendingUp } from 'lucide-react';
import { formatJobTimestamp, getJobFoundRaw, getJobCheckedRaw } from '../utils/dateUtils';

export default function JobModal({ job, onClose, onTailor, onExclude, onConfirmEmployer }) {
  useEffect(() => {
    if (!job) return undefined;
    const handleKey = (e) => {
      if (e.key === 'Escape') onClose?.();
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [job, onClose]);

  if (!job) return null;

  const intel = job.intelligence || {};
  const ca = job.compensation_analysis || {};
  const isStated = Boolean(
    ca.is_stated && ca.stated_package && !String(ca.stated_package).toLowerCase().startsWith('not')
  );
  const statedDisplay = isStated
    ? ca.stated_package
    : (job.salary && !String(job.salary).toLowerCase().startsWith('not') ? job.salary : null);
  const bestProbCtc =
    !ca.is_unsure && (
      (ca.max_possibility_package && !String(ca.max_possibility_package).toLowerCase().startsWith('not'))
        ? ca.max_possibility_package
        : (ca.max_possibility_lakhs ? `₹${Math.round(ca.max_possibility_lakhs)} LPA` : null)
    );
  const hasBaselineRange = Boolean(ca.market_baseline_range);
  const hasBaselineLanding = typeof ca.market_baseline_landing === 'number' && ca.market_baseline_landing > 0;
  const compSources = Array.isArray(ca.source_sites)
    ? ca.source_sites.join(', ')
    : (ca.source_sites || '');
  const twoPass = intel.two_pass_requirements || [];
  const clarifyingQuestions = intel.clarifying_questions || [];
  const legFlags = intel.legitimacy_flags || [];
  const postedInfo = formatJobTimestamp(job.posted_at);
  const foundInfo = formatJobTimestamp(getJobFoundRaw(job, { allowCreatedAt: true }), { includeTime: true });
  const checkedInfo = formatJobTimestamp(getJobCheckedRaw(job), { includeTime: true });
  const showLastChecked = Boolean(
    checkedInfo && foundInfo && checkedInfo.timestamp - foundInfo.timestamp > 3600000
  );

  const legColor =
    intel.legitimacy_tier === 'High Confidence'
      ? { bg: 'rgba(16, 185, 129, 0.14)', border: 'rgba(16, 185, 129, 0.35)', text: '#34d399' }
      : intel.legitimacy_tier === 'Suspicious'
      ? { bg: 'rgba(239, 68, 68, 0.14)', border: 'rgba(239, 68, 68, 0.35)', text: '#f87171' }
      : { bg: 'rgba(245, 158, 11, 0.14)', border: 'rgba(245, 158, 11, 0.35)', text: '#fbbf24' };

  return createPortal(
    <div className="modal-backdrop" onClick={onClose} style={{ zIndex: 99999 }}>
      <div className="modal-content-card" onClick={(e) => e.stopPropagation()} style={{ maxWidth: '980px', width: '95%', maxHeight: '90vh', overflowY: 'auto' }}>

        {/* Header */}
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '16px', marginBottom: '16px' }}>
          <div>
            <div style={{ fontSize: '20px', fontWeight: 800, color: '#f8fafc', display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
              <span>{job.title}</span>
              {intel.score_5 != null && (
                <span className="tag-badge" style={{ background: 'rgba(99, 102, 241, 0.2)', border: '1px solid rgba(99, 102, 241, 0.4)', color: '#c7d2fe', fontSize: '12px' }}>
                  {intel.score_5}★ · {intel.apply_verdict_label || intel.apply_verdict}
                </span>
              )}
            </div>
            <div style={{ fontSize: '13px', color: 'var(--text-muted)', display: 'flex', alignItems: 'center', gap: '10px', marginTop: '6px', flexWrap: 'wrap' }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', color: '#fff', fontWeight: 600 }}>
                <Building2 size={13} />
                {job.company}
              </span>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                <MapPin size={13} />
                {job.location}
              </span>
              <span style={{ textTransform: 'uppercase', fontSize: '11px', color: 'var(--text-dim)' }}>
                {job.source || 'manual'} {intel.ats_vendor ? `(${intel.ats_vendor})` : ''}
              </span>
              {intel.via_channel && (
                <span className="tag-badge tag-skill-candidate" style={{ fontSize: '11px' }}>
                  Via: {intel.via_channel}
                </span>
              )}
            </div>
          </div>

          <button className="modal-close" onClick={onClose} title="Close modal (Esc)">
            <X size={18} color="#f8fafc" />
          </button>
        </div>

        {/* Metadata Badges */}
        <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', marginBottom: '18px', paddingBottom: '14px', borderBottom: '1px solid var(--border-subtle)' }}>
          {job.work_mode && (
            <span className="tag-badge tag-skill-candidate">
              Mode: {job.work_mode.toUpperCase()}
            </span>
          )}
          {job.employment_type && (
            <span className="tag-badge tag-skill-candidate">
              Type: {job.employment_type.toUpperCase()}
            </span>
          )}
          {intel.legitimacy_tier && (
            <span className="tag-badge" style={{ background: legColor.bg, border: `1px solid ${legColor.border}`, color: legColor.text }}>
              {intel.legitimacy_tier} (Trust {intel.trust_score}/100)
            </span>
          )}
          {intel.clarity_score != null && (
            <span className="tag-badge tag-skill-candidate">
              Clarity: {intel.clarity_score}/{intel.clarity_max || 6}
            </span>
          )}
          {intel.comp_reliability && (
            <span className="tag-badge tag-skill-candidate">
              Comp Reliability: {intel.comp_reliability} ({intel.company_type})
            </span>
          )}
          <span
            className="tag-badge tag-skill-candidate"
            style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}
            title={postedInfo ? `Posted on job board: ${postedInfo.title}` : 'Posting date not provided by source'}
          >
            <Calendar size={12} />
            <span>
              Posted: {postedInfo ? postedInfo.label : 'Not listed'}
              {postedInfo?.relative ? ` (${postedInfo.relative})` : (intel.age_days != null ? ` (${intel.age_days}d ago)` : '')}
            </span>
          </span>
          {foundInfo && (
            <span
              className="tag-badge tag-skill-match"
              style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}
              title={`First discovered by job scan: ${foundInfo.title}`}
            >
              <Clock size={12} />
              <span>
                Found: {foundInfo.label}
                {foundInfo.relative ? ` (${foundInfo.relative})` : ''}
              </span>
            </span>
          )}
          {showLastChecked && (
            <span
              className="tag-badge tag-skill-candidate"
              style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}
              title={`Last re-checked by scan: ${checkedInfo.title}`}
            >
              Last checked: {checkedInfo.shortDate}{checkedInfo.relative ? ` (${checkedInfo.relative})` : ''}
            </span>
          )}
        </div>

        {/* Salary & Compensation Estimates */}
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))',
            gap: '12px',
            marginBottom: '18px',
          }}
        >
          <div className="salary-box salary-box-stated">
            <div className="salary-box-label">
              <Banknote size={14} color={statedDisplay ? '#34d399' : '#94a3b8'} />
              <span>Stated Salary in JD</span>
              {statedDisplay && <span className="salary-badge-tier" style={{ color: '#34d399', borderColor: 'rgba(16, 185, 129, 0.35)' }}>Verified</span>}
            </div>
            <div className="salary-box-val">
              {statedDisplay ? (
                <span style={{ color: '#34d399' }}>
                  {/^[₹$]/.test(statedDisplay.trim()) ? statedDisplay : `₹ ${statedDisplay}`}
                </span>
              ) : (
                <span className="text-not-stated">Not disclosed in JD</span>
              )}
            </div>
            <div className="salary-box-sub">
              {statedDisplay
                ? 'Extracted directly from the job posting'
                : 'No explicit package listed; confirm band with the recruiter'}
            </div>
          </div>

          <div
            className="salary-box salary-box-expected"
            style={ca.is_unsure ? { borderLeftColor: '#f59e0b' } : undefined}
          >
            <div className="salary-box-label" style={{ flexWrap: 'wrap' }}>
              <TrendingUp size={14} className="salary-icon-trend" />
              <span>Estimated CTC &amp; Benchmark</span>
              {ca.company_tier && <span className="salary-badge-tier">{ca.company_tier}</span>}
              {ca.confidence && (
                <span className="salary-badge-tier" style={{ color: ca.is_unsure ? '#fbbf24' : '#93c5fd' }}>
                  {ca.confidence}
                </span>
              )}
            </div>
            <div className="salary-box-val" style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
              {ca.is_unsure ? (
                <>
                  <span className="salary-range-text" style={{ color: '#fbbf24', fontWeight: 700 }}>
                    {ca.expected_range || 'Not Sure (Undisclosed)'}
                  </span>
                  {(hasBaselineRange || hasBaselineLanding) && (
                    <span
                      className="max-possibility-chip"
                      style={{
                        background: 'rgba(245, 158, 11, 0.12)',
                        borderColor: 'rgba(245, 158, 11, 0.35)',
                        color: '#fbbf24',
                      }}
                      title="Unverified sector baseline for this role and experience in India"
                    >
                      <span className="max-chip-prefix" style={{ color: '#f59e0b' }}>Market Baseline:</span>
                      <span className="max-chip-val" style={{ color: '#fef08a' }}>
                        {hasBaselineRange ? ca.market_baseline_range : ''}
                        {hasBaselineRange && hasBaselineLanding ? ' ' : ''}
                        {hasBaselineLanding ? `(~₹${Math.round(ca.market_baseline_landing)} LPA)` : ''}
                      </span>
                    </span>
                  )}
                </>
              ) : ca.expected_range ? (
                <>
                  <span className="salary-range-text">{ca.expected_range}</span>
                  {bestProbCtc && (
                    <span className="max-possibility-chip">
                      <span className="max-chip-prefix">Best Probability:</span>
                      <span className="max-chip-val">{bestProbCtc}</span>
                    </span>
                  )}
                </>
              ) : (
                <span className="text-not-stated">Estimate unavailable</span>
              )}
              {typeof ca.probability_meets_target === 'number' && (
                <span
                  className="tag-badge"
                  style={{
                    fontSize: '11px',
                    padding: '2px 8px',
                    background: ca.probability_meets_target >= 60 ? 'rgba(16, 185, 129, 0.14)' : 'rgba(245, 158, 11, 0.14)',
                    border: `1px solid ${ca.probability_meets_target >= 60 ? 'rgba(16, 185, 129, 0.35)' : 'rgba(245, 158, 11, 0.35)'}`,
                    color: ca.probability_meets_target >= 60 ? '#34d399' : '#fbbf24',
                  }}
                >
                  Target Odds: {Math.round(ca.probability_meets_target)}%
                </span>
              )}
            </div>
            <div className="salary-box-sub">
              {ca.analysis_basis || (ca.llm_estimate?.reasoning) || 'Market estimate could not be computed for this posting.'}
              {compSources ? ` · Sources: ${compSources}` : ''}
              {ca.role_level ? ` · Level: ${ca.role_level}` : ''}
            </div>
          </div>
        </div>

        {/* Career-Ops Risk, Clarity & Geo Warnings */}
        {(legFlags.length > 0 || intel.geo_mismatch || intel.ask_before_you_commit || intel.comp_note) && (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: '12px', marginBottom: '18px' }}>
            {legFlags.length > 0 && (
              <div style={{ padding: '12px 14px', background: 'rgba(245, 158, 11, 0.08)', border: '1px solid rgba(245, 158, 11, 0.25)', borderRadius: 'var(--radius-sm)' }}>
                <div style={{ fontSize: '12px', fontWeight: 700, color: '#fbbf24', display: 'flex', alignItems: 'center', gap: '6px', marginBottom: '6px' }}>
                  <AlertTriangle size={14} />
                  <span>Posting Risk &amp; Legitimacy Signals</span>
                </div>
                {legFlags.map((f, idx) => (
                  <div key={idx} style={{ fontSize: '12.5px', color: '#e2e8f0', lineHeight: 1.45 }}>&bull; {f}</div>
                ))}
              </div>
            )}
            {(intel.geo_mismatch || intel.comp_note) && (
              <div style={{ padding: '12px 14px', background: 'rgba(59, 130, 246, 0.08)', border: '1px solid rgba(59, 130, 246, 0.25)', borderRadius: 'var(--radius-sm)' }}>
                <div style={{ fontSize: '12px', fontWeight: 700, color: '#93c5fd', display: 'flex', alignItems: 'center', gap: '6px', marginBottom: '6px' }}>
                  <ShieldCheck size={14} />
                  <span>Geo / Auth &amp; Compensation Audit</span>
                </div>
                {intel.geo_mismatch && (
                  <div style={{ fontSize: '12.5px', color: '#fca5a5', marginBottom: '4px' }}>
                    <strong>Geo/Auth Alert ({intel.work_auth_status}):</strong> {intel.geo_auth_evidence}
                  </div>
                )}
                {intel.comp_note && (
                  <div style={{ fontSize: '12.5px', color: '#cbd5e1' }}>
                    <strong>Comp Audit:</strong> {intel.comp_note}
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {/* Two-Pass JD Requirement Matrix */}
        {twoPass.length > 0 && (
          <div style={{ marginBottom: '18px' }}>
            <div style={{ fontSize: '12px', fontWeight: 700, color: 'var(--text-dim)', textTransform: 'uppercase', marginBottom: '8px', letterSpacing: '0.04em' }}>
              Two-Pass Requirement Audit (Importance vs Candidate Evidence)
            </div>
            <div style={{ overflowX: 'auto', border: '1px solid var(--border-subtle)', borderRadius: 'var(--radius-sm)' }}>
              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '12.5px' }}>
                <thead>
                  <tr style={{ background: 'rgba(255,255,255,0.03)', color: 'var(--text-muted)', textAlign: 'left' }}>
                    <th style={{ padding: '8px 10px' }}>JD Requirement</th>
                    <th style={{ padding: '8px 10px' }}>Pass 1 Importance</th>
                    <th style={{ padding: '8px 10px' }}>Pass 2 Match</th>
                    <th style={{ padding: '8px 10px' }}>Evidence Tier</th>
                    <th style={{ padding: '8px 10px' }}>Proof</th>
                  </tr>
                </thead>
                <tbody>
                  {twoPass.map((row, idx) => (
                    <tr key={idx} style={{ borderTop: '1px solid var(--border-subtle)' }}>
                      <td style={{ padding: '7px 10px', fontWeight: 600, color: '#f8fafc', textTransform: 'capitalize' }}>{row.requirement}</td>
                      <td style={{ padding: '7px 10px', textTransform: 'uppercase', fontSize: '11px', color: row.importance === 'critical' ? '#f87171' : '#93c5fd', fontWeight: 700 }}>{row.importance}</td>
                      <td style={{ padding: '7px 10px', color: row.status === 'met' ? '#34d399' : '#fbbf24', fontWeight: 700 }}>{row.status === 'met' ? '✓ MET' : '⚠ GAP'}</td>
                      <td style={{ padding: '7px 10px', color: 'var(--text-muted)' }}>{row.evidence_tier}</td>
                      <td style={{ padding: '7px 10px', color: 'var(--text-dim)' }}>{row.evidence}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {/* Recruiter Clarifying Questions when Role Clarity < 4/6 */}
        {clarifyingQuestions.length > 0 && (
          <div style={{ marginBottom: '18px', padding: '12px 14px', background: 'rgba(139, 92, 246, 0.08)', border: '1px solid rgba(139, 92, 246, 0.25)', borderRadius: 'var(--radius-sm)' }}>
            <div style={{ fontSize: '12px', fontWeight: 700, color: '#c4b5fd', display: 'flex', alignItems: 'center', gap: '6px', marginBottom: '6px' }}>
              <HelpCircle size={14} />
              <span>Clarifying Questions to Ask Recruiter (Role Clarity Gaps)</span>
            </div>
            {clarifyingQuestions.map((q, idx) => (
              <div key={idx} style={{ fontSize: '12.5px', color: '#e2e8f0', lineHeight: 1.5 }}>&bull; {q}</div>
            ))}
          </div>
        )}

        {/* Full JD Content */}
        <div style={{ marginBottom: '20px' }}>
          <div style={{ fontSize: '12px', fontWeight: 700, color: 'var(--text-dim)', textTransform: 'uppercase', marginBottom: '8px', letterSpacing: '0.04em' }}>
            Job Description &amp; Requirements
          </div>
          <pre className="code-preview-box" style={{ maxHeight: '340px', fontSize: '13px' }}>
            {job.description || 'No detailed description available.'}
          </pre>
        </div>

        {/* Action Footer */}
        <div style={{ display: 'flex', justifyContent: 'flex-end', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
          {onExclude && (
            <button
              className="btn btn-outline"
              style={{
                borderColor: 'rgba(239, 68, 68, 0.35)',
                color: '#f87171',
                background: 'rgba(239, 68, 68, 0.06)',
                marginRight: 'auto',
                display: 'inline-flex',
                alignItems: 'center',
                gap: '6px'
              }}
              onClick={() => {
                onClose();
                onExclude(job.id || job.job_id, job.title);
              }}
              title="Exclude from matches (No longer exists / Not relevant)"
            >
              <Ban size={13} color="#f87171" />
              <span>No longer exist / Not relevant</span>
            </button>
          )}
          {onConfirmEmployer && intel.via_channel !== 'Direct Employer ATS' && (
            <button
              className="btn btn-outline"
              onClick={() => onConfirmEmployer(job.id || job.job_id)}
              title="Probe employer's direct Greenhouse / Lever / Ashby board without tokens"
            >
              <CheckCircle2 size={14} />
              <span>Confirm Direct Employer ATS</span>
            </button>
          )}
          {(job.application_url || job.url) && (
            <a href={job.application_url || job.url} target="_blank" rel="noreferrer">
              <button className="btn btn-outline">
                <span>View Original Post</span>
                <ExternalLink size={13} />
              </button>
            </a>
          )}
          {onTailor && (
            <button
              className="btn btn-primary"
              onClick={() => {
                onClose();
                onTailor(job.id || job.job_id);
              }}
            >
              <span>Tailor Application Pack</span>
            </button>
          )}
          <button className="btn btn-secondary" onClick={onClose}>
            Close
          </button>
        </div>

      </div>
    </div>,
    document.body
  );
}
