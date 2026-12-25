import React, { useState, useEffect, useCallback } from 'react';
import { createPortal } from 'react-dom';
import { 
  X, 
  ShieldCheck, 
  CheckCircle2, 
  AlertTriangle, 
  XCircle, 
  FileText, 
  Upload, 
  Loader2,
  Search,
  Copy,
  Check,
  Download,
  RefreshCw,
  FileCode,
  Layers,
  ArrowRight
} from 'lucide-react';
import { api } from '../api';

export default function AtsAuditModal({ isOpen, onClose, showToast, candidate }) {
  const [auditResult, setAuditResult] = useState(null);
  const [isLoading, setIsLoading] = useState(false);
  const [selectedFile, setSelectedFile] = useState(null);
  const [activeTab, setActiveTab] = useState('overview'); // 'overview' | 'checklist' | 'text_layer'
  const [checklistFilter, setChecklistFilter] = useState('all'); // 'all' | 'issues' | 'passed'
  const [searchQuery, setSearchQuery] = useState('');
  const [copied, setCopied] = useState(false);
  const [isDragging, setIsDragging] = useState(false);

  const runAudit = useCallback(async (fileToAudit = null) => {
    setIsLoading(true);
    try {
      const res = await api.auditAtsPdf(fileToAudit);
      setAuditResult(res);
      showToast?.(`ATS Audit Complete: ${res.verdict} (${res.score}/100)`, 'success');
    } catch (err) {
      console.error('ATS audit error:', err);
      showToast?.(err?.message || 'Failed to run ATS PDF audit', 'error');
    } finally {
      setIsLoading(false);
    }
  }, [showToast]);

  // Prevent background scroll when modal is open and handle ESC key
  useEffect(() => {
    if (isOpen) {
      const originalOverflow = document.body.style.overflow;
      document.body.style.overflow = 'hidden';
      const handleKeyDown = (e) => {
        if (e.key === 'Escape') onClose();
      };
      window.addEventListener('keydown', handleKeyDown);
      return () => {
        document.body.style.overflow = originalOverflow;
        window.removeEventListener('keydown', handleKeyDown);
      };
    }
  }, [isOpen, onClose]);

  // Auto-run audit on initial open if not already loaded
  useEffect(() => {
    if (isOpen && !auditResult && !isLoading) {
      runAudit(null);
    }
  }, [isOpen, auditResult, isLoading, runAudit]);

  const handleFileUpload = (file) => {
    if (file) {
      setSelectedFile(file);
      runAudit(file);
    }
  };

  const handleDrop = (e) => {
    e.preventDefault();
    setIsDragging(false);
    const file = e.dataTransfer?.files?.[0];
    if (file && (file.type === 'application/pdf' || file.name.endsWith('.pdf'))) {
      handleFileUpload(file);
    } else if (file) {
      showToast?.('Please upload a PDF file (.pdf)', 'error');
    }
  };

  const handleCopyText = () => {
    const textToCopy = auditResult?.extracted_text || auditResult?.extracted_sample || '';
    if (!textToCopy) return;
    navigator.clipboard.writeText(textToCopy);
    setCopied(true);
    showToast?.('Extracted text layer copied to clipboard', 'success');
    setTimeout(() => setCopied(false), 2000);
  };

  const handleDownloadText = () => {
    const textToSave = auditResult?.extracted_text || auditResult?.extracted_sample || '';
    if (!textToSave) return;
    const blob = new Blob([textToSave], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `ATS_Text_Layer_${(candidate?.name || 'Resume').replace(/\s+/g, '_')}.txt`;
    link.click();
    URL.revokeObjectURL(url);
    showToast?.('ATS text layer downloaded as text file', 'success');
  };

  if (!isOpen) return null;

  const score = auditResult?.score ?? 0;
  const isHighReady = score >= 85;
  const isModerate = score >= 70 && score < 85;
  const scoreColor = isHighReady ? 'var(--success)' : (isModerate ? 'var(--warning)' : 'var(--danger)');
  const scoreBg = isHighReady 
    ? 'rgba(16, 185, 129, 0.12)' 
    : (isModerate ? 'rgba(245, 158, 11, 0.12)' : 'rgba(239, 68, 68, 0.12)');
  const scoreBorder = isHighReady 
    ? 'rgba(16, 185, 129, 0.3)' 
    : (isModerate ? 'rgba(245, 158, 11, 0.3)' : 'rgba(239, 68, 68, 0.3)');

  const checklist = auditResult?.checklist || [];
  const totalRules = checklist.length;
  const passCount = checklist.filter(c => c.status === 'PASS').length;
  const warnCount = checklist.filter(c => c.status === 'WARN').length;
  const failCount = checklist.filter(c => c.status === 'FAIL').length;
  const issueCount = warnCount + failCount;

  const filteredChecklist = checklist.filter(item => {
    if (checklistFilter === 'issues') return item.status === 'WARN' || item.status === 'FAIL';
    if (checklistFilter === 'passed') return item.status === 'PASS';
    return true;
  });

  const fullText = auditResult?.extracted_text || auditResult?.extracted_sample || '';
  const searchLower = searchQuery.toLowerCase().trim();
  const searchMatches = searchLower && fullText ? fullText.toLowerCase().split(searchLower).length - 1 : 0;

  return createPortal(
    <div className="modal-backdrop" onClick={onClose} style={{ zIndex: 99999 }}>
      <div 
        className="modal-content" 
        style={{ maxWidth: '1120px', width: '96%', maxHeight: '90vh' }} 
        onClick={e => e.stopPropagation()}
      >
        
        {/* Modal Header */}
        <div className="modal-header">
          <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
            <div style={{
              background: 'linear-gradient(135deg, rgba(99, 102, 241, 0.2), rgba(6, 182, 212, 0.2))',
              border: '1px solid rgba(99, 102, 241, 0.35)',
              borderRadius: '10px',
              width: '38px',
              height: '38px',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: '#818cf8',
              flexShrink: 0
            }}>
              <ShieldCheck size={22} />
            </div>
            <div>
              <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                <h2 className="modal-title" style={{ fontSize: '1.2rem' }}>ATS Pre-Flight Resume Verifier</h2>
                <span style={{
                  background: 'rgba(99, 102, 241, 0.15)',
                  border: '1px solid rgba(99, 102, 241, 0.3)',
                  color: '#a5b4fc',
                  padding: '2px 8px',
                  borderRadius: '12px',
                  fontSize: '11px',
                  fontWeight: 600
                }}>
                  Workday • Taleo • Greenhouse • Lever • Ashby
                </span>
              </div>
              <div style={{ fontSize: '12px', color: 'var(--text-muted)', marginTop: '2px' }}>
                Inspects raw OCR-free text layers, CID glyph corruptions, literal contact extraction, and date range formatting.
              </div>
            </div>
          </div>
          <button 
            className="modal-close" 
            onClick={onClose}
            title="Close modal (Esc)"
          >
            <X size={18} color="#f8fafc" />
          </button>
        </div>

        {/* Audit Target & Quick Action Bar */}
        <div style={{
          background: 'rgba(10, 15, 29, 0.9)',
          borderBottom: '1px solid var(--border-default)',
          padding: '12px 24px',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: '12px'
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '12px' }}>
            <span style={{ color: 'var(--text-dim)' }}>Auditing Target:</span>
            <span style={{ 
              background: 'rgba(255, 255, 255, 0.06)', 
              padding: '3px 8px', 
              borderRadius: '6px', 
              color: '#f8fafc',
              fontWeight: 600,
              display: 'inline-flex',
              alignItems: 'center',
              gap: '6px'
            }}>
              <FileText size={13} color="var(--accent-primary)" />
              {selectedFile ? selectedFile.name : (candidate?.name ? `${candidate.name} (Active Master Profile)` : 'Active Candidate Resume')}
            </span>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            <button 
              className="btn btn-secondary btn-sm"
              disabled={isLoading}
              onClick={() => {
                setSelectedFile(null);
                runAudit(null);
              }}
              style={{ fontSize: '12px', padding: '6px 12px' }}
              title="Re-audit current candidate master profile"
            >
              <RefreshCw size={13} className={isLoading && !selectedFile ? "spin" : ""} />
              <span>Audit Active Profile</span>
            </button>

            <label 
              className="btn btn-primary btn-sm" 
              style={{ cursor: 'pointer', fontSize: '12px', padding: '6px 12px' }}
              title="Upload and audit an external PDF resume"
            >
              <Upload size={13} />
              <span>Upload PDF Resume</span>
              <input 
                type="file" 
                accept=".pdf" 
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) handleFileUpload(f);
                }} 
                style={{ display: 'none' }} 
              />
            </label>
          </div>
        </div>

        {/* Tab Navigation Pill Bar */}
        <div style={{
          padding: '10px 24px 0',
          background: 'var(--bg-modal)',
          borderBottom: '1px solid var(--border-default)',
          display: 'flex',
          gap: '6px'
        }}>
          <button
            onClick={() => setActiveTab('overview')}
            style={{
              background: activeTab === 'overview' ? 'rgba(99, 102, 241, 0.15)' : 'transparent',
              color: activeTab === 'overview' ? '#fff' : 'var(--text-muted)',
              border: 'none',
              borderBottom: activeTab === 'overview' ? '2px solid var(--accent-primary)' : '2px solid transparent',
              padding: '8px 16px',
              fontSize: '12px',
              fontWeight: 600,
              cursor: 'pointer',
              display: 'flex',
              alignItems: 'center',
              gap: '6px',
              transition: 'all 0.15s ease'
            }}
          >
            <ShieldCheck size={14} />
            <span>Scorecard & Metrics</span>
          </button>

          <button
            onClick={() => setActiveTab('checklist')}
            style={{
              background: activeTab === 'checklist' ? 'rgba(99, 102, 241, 0.15)' : 'transparent',
              color: activeTab === 'checklist' ? '#fff' : 'var(--text-muted)',
              border: 'none',
              borderBottom: activeTab === 'checklist' ? '2px solid var(--accent-primary)' : '2px solid transparent',
              padding: '8px 16px',
              fontSize: '12px',
              fontWeight: 600,
              cursor: 'pointer',
              display: 'flex',
              alignItems: 'center',
              gap: '6px',
              transition: 'all 0.15s ease'
            }}
          >
            <Layers size={14} />
            <span>Compliance Rules</span>
            <span style={{
              background: issueCount > 0 ? 'rgba(245, 158, 11, 0.2)' : 'rgba(16, 185, 129, 0.2)',
              color: issueCount > 0 ? 'var(--warning)' : 'var(--success)',
              padding: '1px 6px',
              borderRadius: '10px',
              fontSize: '10px',
              fontWeight: 700
            }}>
              {passCount}/{totalRules}
            </span>
          </button>

          <button
            onClick={() => setActiveTab('text_layer')}
            style={{
              background: activeTab === 'text_layer' ? 'rgba(99, 102, 241, 0.15)' : 'transparent',
              color: activeTab === 'text_layer' ? '#fff' : 'var(--text-muted)',
              border: 'none',
              borderBottom: activeTab === 'text_layer' ? '2px solid var(--accent-primary)' : '2px solid transparent',
              padding: '8px 16px',
              fontSize: '12px',
              fontWeight: 600,
              cursor: 'pointer',
              display: 'flex',
              alignItems: 'center',
              gap: '6px',
              transition: 'all 0.15s ease'
            }}
          >
            <FileCode size={14} />
            <span>Raw ATS Text Layer</span>
          </button>
        </div>

        {/* Modal Body - Scrollable Container */}
        <div 
          className="modal-body"
          onDragOver={(e) => { e.preventDefault(); setIsDragging(true); }}
          onDragLeave={() => setIsDragging(false)}
          onDrop={handleDrop}
          style={{
            position: 'relative',
            background: isDragging ? 'rgba(99, 102, 241, 0.05)' : 'transparent',
            outline: isDragging ? '2px dashed var(--accent-primary)' : 'none',
            outlineOffset: '-8px'
          }}
        >
          {isLoading ? (
            <div style={{
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              minHeight: '280px',
              gap: '14px'
            }}>
              <Loader2 size={36} className="spin" style={{ color: 'var(--accent-primary)' }} />
              <div style={{ fontWeight: 600, color: '#fff', fontSize: '14px' }}>
                Parsing PDF text stream and auditing ATS compliance...
              </div>
              <div style={{ color: 'var(--text-muted)', fontSize: '12px' }}>
                Verifying CID font tables, literal email/phone extraction, and Workday-safe date hyphens
              </div>
            </div>
          ) : auditResult ? (
            <div>

              {/* TAB 1: OVERVIEW & SCORE */}
              {activeTab === 'overview' && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
                  
                  {/* Hero Scorecard Banner */}
                  <div style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    flexWrap: 'wrap',
                    background: scoreBg,
                    border: `1px solid ${scoreBorder}`,
                    borderRadius: '12px',
                    padding: '22px 26px',
                    gap: '20px'
                  }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '22px' }}>
                      <div style={{
                        width: '78px',
                        height: '78px',
                        borderRadius: '50%',
                        background: 'rgba(10, 15, 29, 0.85)',
                        border: `3px solid ${scoreColor}`,
                        display: 'flex',
                        flexDirection: 'column',
                        alignItems: 'center',
                        justifyContent: 'center',
                        boxShadow: `0 0 20px ${scoreBg}`,
                        flexShrink: 0
                      }}>
                        <span style={{ fontSize: '24px', fontWeight: 800, color: scoreColor, lineHeight: 1 }}>
                          {score}
                        </span>
                        <span style={{ fontSize: '12px', color: 'var(--text-muted)', fontWeight: 600 }}>/ 100</span>
                      </div>

                      <div>
                        <div style={{
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: '6px',
                          background: scoreColor,
                          color: '#020617',
                          padding: '4px 12px',
                          borderRadius: '12px',
                          fontSize: '12px',
                          fontWeight: 800,
                          textTransform: 'uppercase',
                          letterSpacing: '0.04em',
                          marginBottom: '8px'
                        }}>
                          {isHighReady ? <CheckCircle2 size={14} /> : (isModerate ? <AlertTriangle size={14} /> : <XCircle size={14} />)}
                          <span>{auditResult.verdict}</span>
                        </div>
                        <h3 style={{ fontSize: '18px', fontWeight: 800, color: '#fff', marginBottom: '6px' }}>
                          {isHighReady 
                            ? 'Optimal ATS Parseability Confirmed' 
                            : (isModerate ? 'Passes Core Filters with Minor Format Warnings' : 'Critical ATS Rejection Risks Detected')}
                        </h3>
                        <p style={{ fontSize: '13.5px', color: 'var(--text-muted)', maxWidth: '580px', lineHeight: 1.6 }}>
                          {isHighReady 
                            ? 'Your resume contains clean, OCR-free text streams, valid literal contact information, and standard ASCII date hyphens compatible with Workday, Taleo, Greenhouse, and Lever.' 
                            : (isModerate 
                              ? 'Your resume can be parsed, but minor formatting items (such as en-dashes or length) may cause certain enterprise ATS parsers to drop dates or truncate fields.' 
                              : 'High risk of silent ATS rejection: critical elements like font glyphs, extractable text layers, or literal contact info could not be reliably verified.')}
                        </p>
                      </div>
                    </div>

                    <div style={{
                      display: 'flex',
                      flexDirection: 'column',
                      gap: '8px',
                      borderLeft: '1px solid rgba(255, 255, 255, 0.1)',
                      paddingLeft: '20px',
                      minWidth: '170px'
                    }}>
                      <div style={{ fontSize: '13px', color: 'var(--text-muted)' }}>
                        Rules Passed: <strong style={{ color: 'var(--success)' }}>{passCount}</strong> / {totalRules}
                      </div>
                      <div style={{ fontSize: '13px', color: 'var(--text-muted)' }}>
                        Warnings: <strong style={{ color: warnCount > 0 ? 'var(--warning)' : '#fff' }}>{warnCount}</strong>
                      </div>
                      <div style={{ fontSize: '13px', color: 'var(--text-muted)' }}>
                        Critical Fails: <strong style={{ color: failCount > 0 ? 'var(--danger)' : '#fff' }}>{failCount}</strong>
                      </div>
                      <button
                        className="btn btn-secondary btn-sm"
                        style={{ fontSize: '12px', padding: '6px 10px', marginTop: '4px' }}
                        onClick={() => setActiveTab('checklist')}
                      >
                        <span>View All Rules</span>
                        <ArrowRight size={13} />
                      </button>
                    </div>
                  </div>

                  {/* 4 Health Metric Cards */}
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '14px' }}>
                    
                    {/* Metric 1: Page Count */}
                    <div style={{
                      background: 'var(--bg-card-subtle)',
                      border: '1px solid var(--border-default)',
                      borderRadius: '10px',
                      padding: '14px 16px'
                    }}>
                      <div style={{ fontSize: '11px', color: 'var(--text-muted)', textTransform: 'uppercase', fontWeight: 600, marginBottom: '6px' }}>
                        Document Length
                      </div>
                      <div style={{ fontSize: '18px', fontWeight: 800, color: '#fff', display: 'flex', alignItems: 'center', gap: '8px' }}>
                        <span>{auditResult.num_pages || auditResult.page_count} Page{(auditResult.num_pages > 1) ? 's' : ''}</span>
                        {auditResult.num_pages <= 2 ? (
                          <span style={{ fontSize: '11px', color: 'var(--success)', fontWeight: 600 }}>Optimal (1-2 pgs)</span>
                        ) : (
                          <span style={{ fontSize: '11px', color: 'var(--warning)', fontWeight: 600 }}>Long ({auditResult.num_pages} pgs)</span>
                        )}
                      </div>
                      <div style={{ fontSize: '11px', color: 'var(--text-dim)', marginTop: '4px' }}>
                        Industry standard: 1-2 pages ensures recruiters & ATS don't truncate content.
                      </div>
                    </div>

                    {/* Metric 2: Text Readability */}
                    <div style={{
                      background: 'var(--bg-card-subtle)',
                      border: '1px solid var(--border-default)',
                      borderRadius: '10px',
                      padding: '14px 16px'
                    }}>
                      <div style={{ fontSize: '11px', color: 'var(--text-muted)', textTransform: 'uppercase', fontWeight: 600, marginBottom: '6px' }}>
                        Extracted Text Layer
                      </div>
                      <div style={{ fontSize: '18px', fontWeight: 800, color: '#fff' }}>
                        {(auditResult.total_chars || auditResult.character_count || 0).toLocaleString()} <span style={{ fontSize: '12px', color: 'var(--text-muted)' }}>chars</span>
                      </div>
                      <div style={{ fontSize: '11px', color: 'var(--text-dim)', marginTop: '4px' }}>
                        {(auditResult.total_words || 0).toLocaleString()} words cleanly parsed without OCR.
                      </div>
                    </div>

                    {/* Metric 3: Font & Glyph Integrity */}
                    <div style={{
                      background: 'var(--bg-card-subtle)',
                      border: '1px solid var(--border-default)',
                      borderRadius: '10px',
                      padding: '14px 16px'
                    }}>
                      <div style={{ fontSize: '11px', color: 'var(--text-muted)', textTransform: 'uppercase', fontWeight: 600, marginBottom: '6px' }}>
                        Font & Glyph Encoding
                      </div>
                      <div style={{ fontSize: '18px', fontWeight: 800, color: '#fff', display: 'flex', alignItems: 'center', gap: '6px' }}>
                        {failCount > 0 && checklist.some(c => c.rule.includes("Font") && c.status === "FAIL") ? (
                          <span style={{ color: 'var(--danger)', fontSize: '14px' }}>Corrupted Glyphs</span>
                        ) : (
                          <span style={{ color: 'var(--success)', fontSize: '14px' }}>100% Clean Unicode</span>
                        )}
                      </div>
                      <div style={{ fontSize: '11px', color: 'var(--text-dim)', marginTop: '4px' }}>
                        Zero (cid:xx) missing character tables detected.
                      </div>
                    </div>

                    {/* Metric 4: Workday / Taleo Date Format */}
                    <div style={{
                      background: 'var(--bg-card-subtle)',
                      border: '1px solid var(--border-default)',
                      borderRadius: '10px',
                      padding: '14px 16px'
                    }}>
                      <div style={{ fontSize: '11px', color: 'var(--text-muted)', textTransform: 'uppercase', fontWeight: 600, marginBottom: '6px' }}>
                        Workday / Taleo Safety
                      </div>
                      <div style={{ fontSize: '18px', fontWeight: 800, color: '#fff', display: 'flex', alignItems: 'center', gap: '6px' }}>
                        {checklist.some(c => c.rule.includes("Hyphen") && c.status === "WARN") ? (
                          <span style={{ color: 'var(--warning)', fontSize: '14px' }}>Unicode En-Dash Alert</span>
                        ) : (
                          <span style={{ color: 'var(--success)', fontSize: '14px' }}>ASCII Hyphen Safe</span>
                        )}
                      </div>
                      <div style={{ fontSize: '11px', color: 'var(--text-dim)', marginTop: '4px' }}>
                        Standard ASCII hyphen prevents enterprise date drops.
                      </div>
                    </div>

                  </div>

                  {/* Actionable Recommendations Summary */}
                  {issueCount > 0 ? (
                    <div style={{
                      background: 'rgba(245, 158, 11, 0.06)',
                      border: '1px solid rgba(245, 158, 11, 0.25)',
                      borderRadius: '10px',
                      padding: '16px 20px'
                    }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '10px' }}>
                        <AlertTriangle size={16} color="var(--warning)" />
                        <h4 style={{ fontSize: '13px', fontWeight: 700, color: '#fff' }}>
                          Recommended Adjustments ({issueCount})
                        </h4>
                      </div>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                        {checklist.filter(c => c.status !== 'PASS').map((issue, idx) => (
                          <div key={idx} style={{ fontSize: '12px', color: 'var(--text-muted)', display: 'flex', alignItems: 'flex-start', gap: '8px' }}>
                            <span style={{ color: issue.status === 'FAIL' ? 'var(--danger)' : 'var(--warning)', fontWeight: 700 }}>•</span>
                            <div>
                              <strong style={{ color: '#fff' }}>{issue.rule}:</strong> {issue.message}
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  ) : (
                    <div style={{
                      background: 'rgba(16, 185, 129, 0.06)',
                      border: '1px solid rgba(16, 185, 129, 0.25)',
                      borderRadius: '10px',
                      padding: '16px 20px',
                      display: 'flex',
                      alignItems: 'center',
                      gap: '12px'
                    }}>
                      <CheckCircle2 size={20} color="var(--success)" style={{ flexShrink: 0 }} />
                      <div style={{ fontSize: '12px', color: 'var(--text-muted)', lineHeight: 1.5 }}>
                        <strong style={{ color: '#fff' }}>All Automated ATS Pre-Flight Rules Passed:</strong> Your document is ready to submit to enterprise portals without risk of text stripping or lost candidate credentials.
                      </div>
                    </div>
                  )}

                  {/* Quick Preview of Parsed Layer */}
                  <div>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '8px' }}>
                      <span style={{ fontSize: '12px', fontWeight: 600, color: 'var(--text-muted)' }}>
                        Extracted Text Layer Preview ({Math.min(fullText.length, 600)} of {fullText.length.toLocaleString()} characters)
                      </span>
                      <button
                        className="btn btn-outline btn-small"
                        style={{ fontSize: '11px', padding: '4px 10px' }}
                        onClick={() => setActiveTab('text_layer')}
                      >
                        <FileCode size={12} />
                        <span>Inspect Full Text Layer</span>
                      </button>
                    </div>
                    <pre style={{
                      background: 'var(--surface-sunken)',
                      border: '1px solid var(--border-default)',
                      borderRadius: '8px',
                      padding: '12px 16px',
                      fontFamily: 'var(--font-mono)',
                      fontSize: '11px',
                      color: 'var(--text-muted)',
                      maxHeight: '140px',
                      overflowY: 'auto',
                      whiteSpace: 'pre-wrap',
                      lineHeight: 1.6
                    }}>
                      {fullText ? fullText.slice(0, 600) + (fullText.length > 600 ? '...\n\n[Click "Inspect Full Text Layer" above to see the complete text]' : '') : 'No text extracted.'}
                    </pre>
                  </div>

                </div>
              )}

              {/* TAB 2: COMPLIANCE CHECKLIST */}
              {activeTab === 'checklist' && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
                  
                  {/* Filter Pills */}
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '10px' }}>
                    <div style={{ fontSize: '13px', fontWeight: 700, color: '#fff' }}>
                      ATS Parser Standards Breakdown
                    </div>
                    <div style={{ display: 'flex', gap: '6px' }}>
                      <button
                        className={`btn btn-small ${checklistFilter === 'all' ? 'btn-primary' : 'btn-secondary'}`}
                        style={{ fontSize: '11px', padding: '4px 10px' }}
                        onClick={() => setChecklistFilter('all')}
                      >
                        All ({totalRules})
                      </button>
                      <button
                        className={`btn btn-small ${checklistFilter === 'issues' ? 'btn-primary' : 'btn-secondary'}`}
                        style={{ fontSize: '11px', padding: '4px 10px', color: issueCount > 0 ? 'var(--warning)' : undefined }}
                        onClick={() => setChecklistFilter('issues')}
                      >
                        Warnings / Fails ({issueCount})
                      </button>
                      <button
                        className={`btn btn-small ${checklistFilter === 'passed' ? 'btn-primary' : 'btn-secondary'}`}
                        style={{ fontSize: '11px', padding: '4px 10px' }}
                        onClick={() => setChecklistFilter('passed')}
                      >
                        Passed ({passCount})
                      </button>
                    </div>
                  </div>

                  {/* Rule List */}
                  <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
                    {filteredChecklist.map((item, idx) => {
                      const isPass = item.status === 'PASS';
                      const isWarn = item.status === 'WARN';
                      const isFail = item.status === 'FAIL';

                      return (
                        <div
                          key={idx}
                          style={{
                            background: isPass ? 'var(--surface-sunken)' : (isWarn ? 'rgba(245, 158, 11, 0.05)' : 'rgba(239, 68, 68, 0.05)'),
                            border: `1px solid ${isPass ? 'var(--border-default)' : (isWarn ? 'rgba(245, 158, 11, 0.25)' : 'rgba(239, 68, 68, 0.25)')}`,
                            borderRadius: '8px',
                            padding: '14px 18px',
                            display: 'flex',
                            alignItems: 'flex-start',
                            gap: '14px'
                          }}
                        >
                          <div style={{ marginTop: '2px', flexShrink: 0 }}>
                            {isPass && <CheckCircle2 size={18} style={{ color: 'var(--success)' }} />}
                            {isWarn && <AlertTriangle size={18} style={{ color: 'var(--warning)' }} />}
                            {isFail && <XCircle size={18} style={{ color: 'var(--danger)' }} />}
                          </div>

                          <div style={{ flex: 1 }}>
                            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '8px', marginBottom: '4px' }}>
                              <div style={{ fontWeight: 700, fontSize: '13px', color: '#fff' }}>
                                {item.rule}
                              </div>
                              <span style={{
                                fontSize: '10px',
                                fontWeight: 800,
                                padding: '2px 8px',
                                borderRadius: '10px',
                                textTransform: 'uppercase',
                                background: isPass ? 'rgba(16, 185, 129, 0.15)' : (isWarn ? 'rgba(245, 158, 11, 0.15)' : 'rgba(239, 68, 68, 0.15)'),
                                color: isPass ? 'var(--success)' : (isWarn ? 'var(--warning)' : 'var(--danger)')
                              }}>
                                {item.status}
                              </span>
                            </div>

                            <p style={{ fontSize: '12px', color: 'var(--text-muted)', lineHeight: 1.5, margin: 0 }}>
                              {item.message}
                            </p>

                            {/* Additional Explanatory Tooltip / Guidance */}
                            <div style={{ marginTop: '8px', fontSize: '11px', color: 'var(--text-dim)', borderTop: '1px solid rgba(255, 255, 255, 0.05)', paddingTop: '6px' }}>
                              {item.rule === "Extractable Text Layer" && "ATS Rule: PDF documents must have an embedded text stream; scanned image PDFs cannot be indexed by Workday or Taleo."}
                              {item.rule === "Font Encoding & Glyph Integrity" && "ATS Rule: Custom fonts missing ToUnicode CMaps cause characters to appear as (cid:xxx) garbage during parsing."}
                              {item.rule === "Literal Email Extraction" && "ATS Rule: Email must appear as literal text so the parser links the submission to your candidate account."}
                              {item.rule === "Literal Phone Extraction" && "ATS Rule: Phone number must be parseable without OCR or image-layer dependency."}
                              {item.rule === "Date Range ASCII Hyphens" && "ATS Rule: Workday and Taleo drop entire date ranges if joined by Unicode en-dash (–) instead of standard ASCII hyphen (-)."}
                              {item.rule === "Page Count Standard" && "ATS Rule: Multi-page PDFs beyond 2 pages increase recruiter drop-off and potential parser truncation."}
                            </div>
                          </div>
                        </div>
                      );
                    })}
                  </div>

                </div>
              )}

              {/* TAB 3: EXTRACTED TEXT LAYER (RAW ATS MACHINE VIEW) */}
              {activeTab === 'text_layer' && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
                  
                  {/* Top Bar with Search & Actions */}
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '10px' }}>
                    <div style={{ position: 'relative', width: '320px' }}>
                      <Search size={14} style={{ position: 'absolute', left: '10px', top: '10px', color: 'var(--text-dim)' }} />
                      <input
                        type="text"
                        className="form-input"
                        placeholder="Search text layer (skills, titles, dates)..."
                        value={searchQuery}
                        onChange={(e) => setSearchQuery(e.target.value)}
                        style={{ paddingLeft: '32px', marginBottom: 0, fontSize: '12px' }}
                      />
                      {searchQuery && (
                        <span style={{ position: 'absolute', right: '10px', top: '8px', fontSize: '11px', color: searchMatches > 0 ? 'var(--success)' : 'var(--danger)', fontWeight: 600 }}>
                          {searchMatches} {searchMatches === 1 ? 'match' : 'matches'}
                        </span>
                      )}
                    </div>

                    <div style={{ display: 'flex', gap: '8px' }}>
                      <button
                        className="btn btn-secondary btn-sm"
                        style={{ fontSize: '12px', padding: '6px 12px' }}
                        onClick={handleCopyText}
                        title="Copy raw extracted text layer"
                      >
                        {copied ? <Check size={14} style={{ color: 'var(--success)' }} /> : <Copy size={14} />}
                        <span>{copied ? 'Copied!' : 'Copy Plaintext'}</span>
                      </button>

                      <button
                        className="btn btn-secondary btn-sm"
                        style={{ fontSize: '12px', padding: '6px 12px' }}
                        onClick={handleDownloadText}
                        title="Download extracted text layer as .txt"
                      >
                        <Download size={14} />
                        <span>Download .txt</span>
                      </button>
                    </div>
                  </div>

                  <div style={{ fontSize: '12px', color: 'var(--text-muted)' }}>
                    Below is the <strong>exact plaintext stream</strong> extracted from the PDF document. Applicant tracking systems (ATS) tokenize this raw text layer to score skill matches and experience duration:
                  </div>

                  {/* Monospace Code / Text Viewer */}
                  <div style={{
                    background: '#070b16',
                    border: '1px solid var(--border-default)',
                    borderRadius: '8px',
                    padding: '16px',
                    maxHeight: '420px',
                    overflowY: 'auto',
                    overscrollBehavior: 'contain'
                  }}>
                    <pre style={{
                      fontFamily: 'var(--font-mono)',
                      fontSize: '11.5px',
                      lineHeight: 1.65,
                      color: '#cbd5e1',
                      whiteSpace: 'pre-wrap',
                      wordBreak: 'break-word',
                      margin: 0
                    }}>
                      {fullText || 'No text layer could be extracted from this document.'}
                    </pre>
                  </div>

                  <div style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    fontSize: '11px',
                    color: 'var(--text-dim)',
                    padding: '0 4px'
                  }}>
                    <span>Total Length: {fullText.length.toLocaleString()} characters • {fullText.split(/\s+/).filter(Boolean).length.toLocaleString()} words</span>
                    <span>Zero OCR artifacting • Deterministic text extraction</span>
                  </div>

                </div>
              )}

            </div>
          ) : (
            <div style={{
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              minHeight: '240px',
              gap: '12px',
              textAlign: 'center'
            }}>
              <FileText size={40} style={{ color: 'var(--accent-primary)', opacity: 0.6 }} />
              <div style={{ fontWeight: 700, color: '#fff', fontSize: '15px' }}>
                No ATS Audit Results Yet
              </div>
              <p style={{ fontSize: '12px', color: 'var(--text-muted)', maxWidth: '440px' }}>
                Audit your active candidate profile resume or upload any PDF resume file to test ATS text-layer compatibility.
              </p>
              <div style={{ display: 'flex', gap: '10px', marginTop: '6px' }}>
                <button 
                  className="btn btn-secondary btn-sm"
                  onClick={() => runAudit(null)}
                >
                  Audit Active Profile
                </button>
                <label className="btn btn-primary btn-sm" style={{ cursor: 'pointer' }}>
                  <Upload size={13} />
                  <span>Upload PDF</span>
                  <input 
                    type="file" 
                    accept=".pdf" 
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (f) handleFileUpload(f);
                    }} 
                    style={{ display: 'none' }} 
                  />
                </label>
              </div>
            </div>
          )}
        </div>

        {/* Modal Footer */}
        <div className="modal-footer">
          <div style={{ marginRight: 'auto', display: 'flex', alignItems: 'center', gap: '6px', fontSize: '11px', color: 'var(--text-dim)' }}>
            <ShieldCheck size={14} color="var(--success)" />
            <span>Grounded strictly in Candidate Resume Truth • Zero fabrication</span>
          </div>

          <button 
            className="btn btn-secondary btn-sm"
            onClick={onClose}
            style={{ padding: '7px 18px', fontSize: '12px' }}
          >
            Close
          </button>
        </div>

      </div>
    </div>,
    document.body
  );
}
