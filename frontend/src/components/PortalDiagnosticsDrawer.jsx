import React, { useState, useEffect, useRef, useCallback } from 'react';
import {
  X,
  Play,
  RefreshCw,
  Terminal,
  Mail,
  Upload,
  ExternalLink,
  AlertTriangle,
  CheckCircle2,
  Info,
  Clock,
} from 'lucide-react';
import { api } from '../api';
import { formatJobTimestamp } from '../utils/dateUtils';

function formatDuration(ms) {
  const val = Math.max(0, Number(ms || 0));
  if (val < 1000) return `${Math.round(val)}ms`;
  if (val < 60000) return `${(val / 1000).toFixed(1)}s`;
  const mins = Math.floor(val / 60000);
  const secs = Math.round((val % 60000) / 1000);
  return `${mins}m ${secs}s`;
}

export const GRANULAR_STATUS_META = {
  HEALTHY: { label: 'Healthy', color: '#34d399', bg: 'rgba(16, 185, 129, 0.14)', border: 'rgba(16, 185, 129, 0.35)' },
  OK_ALL_FILTERED: { label: 'All Filtered', color: '#fbbf24', bg: 'rgba(245, 158, 11, 0.14)', border: 'rgba(245, 158, 11, 0.35)' },
  OK_EMPTY_SOURCE: { label: 'Empty Source', color: '#fcd34d', bg: 'rgba(245, 158, 11, 0.1)', border: 'rgba(245, 158, 11, 0.26)' },
  RATE_LIMITED_COOLDOWN: { label: '429 Cooldown', color: '#fb923c', bg: 'rgba(249, 115, 22, 0.15)', border: 'rgba(249, 115, 22, 0.38)' },
  WAF_CHALLENGE: { label: 'WAF Challenge', color: '#fb7185', bg: 'rgba(244, 63, 94, 0.14)', border: 'rgba(244, 63, 94, 0.38)' },
  CSR_EMPTY_SHELL: { label: 'CSR Empty Shell', color: '#fb923c', bg: 'rgba(249, 115, 22, 0.13)', border: 'rgba(249, 115, 22, 0.34)' },
  AUTH_REQUIRED: { label: 'Auth Required', color: '#fdba74', bg: 'rgba(251, 146, 60, 0.14)', border: 'rgba(251, 146, 60, 0.35)' },
  PARSE_SCHEMA_DRIFT: { label: 'Schema Drift', color: '#f87171', bg: 'rgba(239, 68, 68, 0.16)', border: 'rgba(239, 68, 68, 0.42)' },
  CONFIG_MISSING: { label: 'Setup Required', color: '#cbd5e1', bg: 'rgba(148, 163, 184, 0.14)', border: 'rgba(148, 163, 184, 0.34)' },
  DISABLED: { label: 'Disabled', color: '#94a3b8', bg: 'rgba(148, 163, 184, 0.1)', border: 'rgba(148, 163, 184, 0.26)' },
  ERROR: { label: 'Error', color: '#f87171', bg: 'rgba(239, 68, 68, 0.16)', border: 'rgba(239, 68, 68, 0.42)' },
  NEVER_RUN: { label: 'Never Run', color: '#94a3b8', bg: 'rgba(148, 163, 184, 0.08)', border: 'rgba(148, 163, 184, 0.22)' },
};

export const TIER_META = {
  tier1_api: { label: 'API', color: '#38bdf8', bg: 'rgba(56, 189, 248, 0.12)', border: 'rgba(56, 189, 248, 0.3)' },
  tier2_browser: { label: 'Browser', color: '#c084fc', bg: 'rgba(192, 132, 252, 0.12)', border: 'rgba(192, 132, 252, 0.3)' },
  tier3_email: { label: 'Email', color: '#2dd4bf', bg: 'rgba(45, 212, 191, 0.12)', border: 'rgba(45, 212, 191, 0.3)' },
};

export function GranularStatusPill({ status, suffix = '' }) {
  const key = String(status || 'NEVER_RUN').toUpperCase();
  const meta = GRANULAR_STATUS_META[key] || GRANULAR_STATUS_META.ERROR;
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: '5px',
        padding: '2px 8px',
        borderRadius: '999px',
        fontSize: '11px',
        fontWeight: 700,
        color: meta.color,
        background: meta.bg,
        border: `1px solid ${meta.border}`,
        whiteSpace: 'nowrap',
      }}
      title={key}
    >
      {meta.label}{suffix ? ` · ${suffix}` : ''}
    </span>
  );
}

export function TierBadge({ tier }) {
  const meta = TIER_META[tier] || TIER_META.tier1_api;
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        padding: '1px 6px',
        borderRadius: '5px',
        fontSize: '10px',
        fontWeight: 700,
        letterSpacing: '0.03em',
        textTransform: 'uppercase',
        color: meta.color,
        background: meta.bg,
        border: `1px solid ${meta.border}`,
        whiteSpace: 'nowrap',
      }}
    >
      {meta.label}
    </span>
  );
}

export default function PortalDiagnosticsDrawer({
  portal,
  autoRunTest = false,
  onClose,
  onAfterTest,
  onNavigateTab,
}) {
  const [runs, setRuns] = useState([]);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [historyError, setHistoryError] = useState('');

  // Live SSE Test Console state
  const [isTesting, setIsTesting] = useState(false);
  const [streamLogs, setStreamLogs] = useState([]);
  const [liveTelemetry, setLiveTelemetry] = useState(null);
  const [sampleJobs, setSampleJobs] = useState([]);
  const eventSourceRef = useRef(null);
  const logEndRef = useRef(null);

  // Tier 3 Quick Import state
  const [quickImportText, setQuickImportText] = useState('');
  const [quickImportBusy, setQuickImportBusy] = useState(false);
  const [quickImportResult, setQuickImportResult] = useState(null);
  const autoRunTriggeredRef = useRef(false);

  const siteId = portal?.source_name || '';

  const loadHistory = useCallback(async () => {
    if (!siteId) return;
    setHistoryLoading(true);
    setHistoryError('');
    try {
      const res = await api.getPortalHistory(siteId, 10);
      setRuns(res?.runs || []);
    } catch (err) {
      setHistoryError(err.message || 'Failed to load portal run history');
    } finally {
      setHistoryLoading(false);
    }
  }, [siteId]);

  const stopStream = useCallback(() => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
      eventSourceRef.current = null;
    }
    setIsTesting(false);
  }, []);

  const startLiveTest = useCallback(() => {
    if (!siteId) return;
    stopStream();
    setStreamLogs([{
      ts: new Date().toISOString(),
      stage: 'connect',
      message: `Connecting live stream for ${siteId}...`,
    }]);
    setLiveTelemetry(null);
    setSampleJobs([]);
    setIsTesting(true);

    const es = new EventSource(api.getPortalTestStreamUrl(siteId, true));
    eventSourceRef.current = es;

    es.onmessage = (evt) => {
      try {
        const payload = JSON.parse(evt.data);
        setStreamLogs((prev) => [...prev, payload]);
        if (payload?.data?.telemetry) {
          setLiveTelemetry(payload.data.telemetry);
        }
        if (Array.isArray(payload?.data?.sample_jobs)) {
          setSampleJobs(payload.data.sample_jobs);
        }
      } catch {
        // Ignore malformed SSE comment/chunk
      }
    };

    es.addEventListener('end', () => {
      stopStream();
      loadHistory();
      if (onAfterTest) onAfterTest();
    });

    es.onerror = () => {
      setStreamLogs((prev) => [...prev, {
        ts: new Date().toISOString(),
        stage: 'error',
        message: 'Stream connection closed or encountered a network error.',
      }]);
      stopStream();
      loadHistory();
      if (onAfterTest) onAfterTest();
    };
  }, [siteId, stopStream, loadHistory, onAfterTest]);

  useEffect(() => {
    setLiveTelemetry(null);
    setSampleJobs([]);
    setStreamLogs([]);
    setQuickImportResult(null);
    autoRunTriggeredRef.current = false;
    loadHistory();
    return () => stopStream();
  }, [siteId, loadHistory, stopStream]);

  useEffect(() => {
    if (autoRunTest && siteId && !autoRunTriggeredRef.current) {
      autoRunTriggeredRef.current = true;
      startLiveTest();
    }
  }, [autoRunTest, siteId, startLiveTest]);

  useEffect(() => {
    if (logEndRef.current) {
      logEndRef.current.scrollIntoView({ behavior: 'smooth', block: 'end' });
    }
  }, [streamLogs]);

  useEffect(() => {
    const onKeyDown = (e) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [onClose]);

  const handleQuickImport = async (e) => {
    e.preventDefault();
    if (!quickImportText.trim()) return;
    setQuickImportBusy(true);
    setQuickImportResult(null);
    try {
      const res = await api.quickImportAlert(siteId, quickImportText, '', true);
      setQuickImportResult(res);
      if (res.kept_count > 0 && onAfterTest) onAfterTest();
    } catch (err) {
      setQuickImportResult({ status: 'error', error: err.message || 'Quick import failed' });
    } finally {
      setQuickImportBusy(false);
    }
  };

  if (!portal) return null;

  const activeStatus = liveTelemetry?.status || portal.granular_status;
  const activeHint = liveTelemetry?.remediation_hint || portal.remediation_hint;
  const activeDroppedReasons = liveTelemetry?.dropped_reasons || portal.last_dropped_reasons || {};
  const activePreview = liveTelemetry?.response_preview || portal.last_response_preview || '';
  const activeUrl = liveTelemetry?.target_endpoint_or_url || portal.last_url || portal.manual_url || '';
  const activeHttp = liveTelemetry?.http_status ?? portal.last_http_status;
  const activeErrorCode = liveTelemetry?.error_code || portal.last_error_code || '';
  const activeErrorMsg = liveTelemetry?.error_message || portal.last_error || '';
  const droppedEntries = Object.entries(activeDroppedReasons).sort((a, b) => Number(b[1]) - Number(a[1]));
  const guide = portal.email_alert_guide;

  return (
    <div
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 1000,
        background: 'rgba(2, 6, 23, 0.72)',
        backdropFilter: 'blur(4px)',
        display: 'flex',
        justifyContent: 'flex-end',
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-label={`${portal.display_name} diagnostics`}
        style={{
          width: 'min(760px, 100vw)',
          height: '100vh',
          background: 'var(--bg-modal)',
          borderLeft: '1px solid var(--border-default)',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
          boxShadow: 'var(--shadow-lg)',
        }}
      >
        {/* Header */}
        <div
          style={{
            padding: '18px 22px',
            borderBottom: '1px solid var(--border-default)',
            display: 'flex',
            alignItems: 'flex-start',
            justifyContent: 'space-between',
            gap: '14px',
            background: 'var(--bg-card)',
          }}
        >
          <div style={{ minWidth: 0 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
              <h3 style={{ fontSize: '18px', fontWeight: 800, color: '#f8fafc' }}>{portal.display_name}</h3>
              <TierBadge tier={portal.tier} />
              <GranularStatusPill status={activeStatus} />
            </div>
            <div style={{ fontSize: '12px', color: 'var(--text-dim)', fontFamily: 'var(--font-mono)', marginTop: '4px' }}>
              {portal.source_name} · priority: {portal.priority || 'medium'}
              {portal.use_remote_ctc_filter ? ' · remote CTC filter ON' : ' · local CTC filter only'}
            </div>
          </div>

          <div style={{ display: 'flex', gap: '8px', flexShrink: 0 }}>
            <button
              type="button"
              className="btn btn-primary btn-small"
              onClick={startLiveTest}
              disabled={isTesting}
              style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}
            >
              {isTesting ? <RefreshCw size={13} className="spin" /> : <Play size={13} />}
              <span>{isTesting ? 'Running...' : 'Test Now'}</span>
            </button>
            <button
              type="button"
              className="btn btn-outline btn-small"
              onClick={onClose}
              aria-label="Close diagnostics"
              style={{ padding: '6px 8px' }}
            >
              <X size={16} />
            </button>
          </div>
        </div>

        {/* Body */}
        <div style={{ flex: 1, overflowY: 'auto', padding: '18px 22px', display: 'flex', flexDirection: 'column', gap: '16px' }}>
          {/* Remediation Hint */}
          {activeHint && (
            <div
              style={{
                padding: '12px 14px',
                borderRadius: 'var(--radius-sm)',
                background: activeStatus === 'HEALTHY' ? 'rgba(16, 185, 129, 0.08)' : 'rgba(56, 189, 248, 0.08)',
                border: `1px solid ${activeStatus === 'HEALTHY' ? 'rgba(16, 185, 129, 0.28)' : 'rgba(56, 189, 248, 0.28)'}`,
                display: 'flex',
                gap: '10px',
                alignItems: 'flex-start',
                fontSize: '12.5px',
                color: '#e2e8f0',
                lineHeight: 1.5,
              }}
            >
              {activeStatus === 'HEALTHY' ? (
                <CheckCircle2 size={16} color="#34d399" style={{ flexShrink: 0, marginTop: '2px' }} />
              ) : (
                <Info size={16} color="#38bdf8" style={{ flexShrink: 0, marginTop: '2px' }} />
              )}
              <div>
                <div style={{ fontWeight: 700, color: '#f8fafc', marginBottom: '2px' }}>Remediation / Action Hint</div>
                <div>{activeHint}</div>
                {(portal.missing_fields?.length > 0 || portal.missing_env_vars?.length > 0) && (
                  <div style={{ marginTop: '6px', fontFamily: 'var(--font-mono)', fontSize: '11.5px', color: '#7dd3fc' }}>
                    Missing: {(portal.missing_fields || portal.missing_env_vars).join(', ')}
                  </div>
                )}
                {activeStatus === 'CONFIG_MISSING' && portal.integration_id && onNavigateTab && (
                  <button
                    type="button"
                    className="btn btn-primary btn-small"
                    style={{ marginTop: '8px', fontSize: '11.5px', padding: '4px 10px' }}
                    onClick={() => {
                      onClose();
                      onNavigateTab('settings', { subTab: 'integrations', integrationId: portal.integration_id });
                    }}
                  >
                    Configure in Settings →
                  </button>
                )}
              </div>
            </div>
          )}

          {/* Live Streaming Console */}
          {streamLogs.length > 0 && (
            <div
              style={{
                border: '1px solid var(--border-default)',
                borderRadius: 'var(--radius-sm)',
                overflow: 'hidden',
                background: '#05080f',
              }}
            >
              <div
                style={{
                  padding: '8px 12px',
                  background: 'rgba(15, 23, 42, 0.85)',
                  borderBottom: '1px solid var(--border-subtle)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  fontSize: '12px',
                  fontWeight: 700,
                  color: '#cbd5e1',
                }}
              >
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}>
                  <Terminal size={14} color={isTesting ? '#34d399' : '#818cf8'} />
                  Live Single-Portal Stream {isTesting ? '(running...)' : '(complete)'}
                </span>
                <span style={{ fontFamily: 'var(--font-mono)', fontSize: '11px', color: 'var(--text-dim)' }}>
                  {streamLogs.length} events
                </span>
              </div>
              <div
                style={{
                  padding: '10px 12px',
                  fontFamily: 'var(--font-mono)',
                  fontSize: '11.5px',
                  lineHeight: 1.55,
                  maxHeight: '210px',
                  overflowY: 'auto',
                  color: '#cbd5e1',
                }}
              >
                {streamLogs.map((ev, i) => (
                  <div key={`${ev.ts}-${i}`} style={{ marginBottom: '4px', wordBreak: 'break-word' }}>
                    <span style={{ color: 'var(--text-dim)' }}>[{String(ev.stage || 'log').toUpperCase()}]</span>{' '}
                    <span style={{ color: ev.stage === 'error' ? '#f87171' : (ev.stage === 'done' ? '#34d399' : '#e2e8f0') }}>
                      {ev.message}
                    </span>
                  </div>
                ))}
                <div ref={logEndRef} />
              </div>
            </div>
          )}

          {/* Latest Diagnostic Snapshot */}
          <div className="card-box" style={{ padding: '14px 16px' }}>
            <div style={{ fontWeight: 700, fontSize: '13.5px', color: '#f8fafc', marginBottom: '10px' }}>
              Latest Request Diagnostics
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: '10px', marginBottom: '12px' }}>
              <div style={{ padding: '8px 10px', background: 'var(--bg-card-subtle)', borderRadius: '6px', border: '1px solid var(--border-subtle)' }}>
                <div style={{ fontSize: '11px', color: 'var(--text-dim)' }}>HTTP Status</div>
                <div style={{ fontWeight: 800, color: activeHttp === 200 ? '#34d399' : (activeHttp ? '#fb923c' : '#94a3b8'), fontFamily: 'var(--font-mono)' }}>
                  {activeHttp ?? '-'}
                </div>
              </div>
              <div style={{ padding: '8px 10px', background: 'var(--bg-card-subtle)', borderRadius: '6px', border: '1px solid var(--border-subtle)' }}>
                <div style={{ fontSize: '11px', color: 'var(--text-dim)' }}>Error Code</div>
                <div style={{ fontWeight: 700, color: activeErrorCode ? '#fca5a5' : '#94a3b8', fontFamily: 'var(--font-mono)', fontSize: '12px' }}>
                  {activeErrorCode || 'none'}
                </div>
              </div>
              <div style={{ padding: '8px 10px', background: 'var(--bg-card-subtle)', borderRadius: '6px', border: '1px solid var(--border-subtle)' }}>
                <div style={{ fontSize: '11px', color: 'var(--text-dim)' }}>Raw → Kept</div>
                <div style={{ fontWeight: 800, color: '#e2e8f0', fontSize: '13px' }}>
                  {(liveTelemetry?.raw_found ?? portal.last_raw_found ?? '-')} → {(liveTelemetry?.post_filter_kept ?? portal.last_kept_count ?? '-')}
                </div>
              </div>
              <div style={{ padding: '8px 10px', background: 'var(--bg-card-subtle)', borderRadius: '6px', border: '1px solid var(--border-subtle)' }}>
                <div style={{ fontSize: '11px', color: 'var(--text-dim)' }}>Confirmed / High-Prob</div>
                <div style={{ fontWeight: 700, color: '#cbd5e1', fontSize: '12.5px' }}>
                  <span style={{ color: '#34d399' }}>{liveTelemetry?.kept_confirmed_ctc ?? portal.last_kept_confirmed_ctc ?? 0}</span>
                  {' / '}
                  <span style={{ color: '#38bdf8' }}>{liveTelemetry?.kept_undisclosed_high_prob ?? portal.last_kept_undisclosed_high_prob ?? 0}</span>
                </div>
              </div>
            </div>

            {activeUrl && (
              <div style={{ marginBottom: '10px', fontSize: '12px', display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                <span style={{ color: 'var(--text-dim)', fontWeight: 600 }}>Endpoint:</span>
                <a
                  href={activeUrl}
                  target="_blank"
                  rel="noreferrer"
                  style={{ color: '#818cf8', fontFamily: 'var(--font-mono)', fontSize: '11.5px', wordBreak: 'break-all', display: 'inline-flex', alignItems: 'center', gap: '4px' }}
                >
                  <span>{activeUrl}</span>
                  <ExternalLink size={11} />
                </a>
              </div>
            )}

            {/* Dropped Reasons Pills */}
            <div style={{ marginBottom: activePreview || activeErrorMsg ? '10px' : 0 }}>
              <div style={{ fontSize: '11.5px', color: 'var(--text-dim)', fontWeight: 600, marginBottom: '6px' }}>
                Filter Drop Breakdown
              </div>
              {droppedEntries.length === 0 ? (
                <div style={{ fontSize: '12px', color: 'var(--text-muted)' }}>No filter drops recorded on the latest run.</div>
              ) : (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px' }}>
                  {droppedEntries.map(([reason, count]) => (
                    <span
                      key={reason}
                      style={{
                        padding: '3px 9px',
                        borderRadius: '999px',
                        fontSize: '11.5px',
                        fontFamily: 'var(--font-mono)',
                        background: 'rgba(245, 158, 11, 0.12)',
                        border: '1px solid rgba(245, 158, 11, 0.3)',
                        color: '#fde68a',
                      }}
                    >
                      {reason}: <strong>{count}</strong>
                    </span>
                  ))}
                </div>
              )}
            </div>

            {activeErrorMsg && (
              <div style={{ marginTop: '10px', padding: '9px 11px', borderRadius: '6px', background: 'rgba(239, 68, 68, 0.09)', border: '1px solid rgba(239, 68, 68, 0.25)', fontSize: '12px', color: '#fca5a5', wordBreak: 'break-word', lineHeight: 1.45 }}>
                <AlertTriangle size={13} style={{ verticalAlign: 'middle', marginRight: '6px' }} />
                {activeErrorMsg}
              </div>
            )}

            {activePreview && (
              <div style={{ marginTop: '10px' }}>
                <div style={{ fontSize: '11px', color: 'var(--text-dim)', marginBottom: '4px' }}>
                  Sanitized Response Preview (first 500 chars)
                </div>
                <pre
                  style={{
                    margin: 0,
                    padding: '9px 11px',
                    background: 'rgba(2, 6, 23, 0.8)',
                    border: '1px solid var(--border-subtle)',
                    borderRadius: '6px',
                    fontFamily: 'var(--font-mono)',
                    fontSize: '11px',
                    color: '#cbd5e1',
                    whiteSpace: 'pre-wrap',
                    wordBreak: 'break-word',
                    maxHeight: '130px',
                    overflowY: 'auto',
                  }}
                >
                  {activePreview}
                </pre>
              </div>
            )}
          </div>

          {/* Sample Normalized Jobs from Live Test */}
          {sampleJobs.length > 0 && (
            <div className="card-box" style={{ padding: '14px 16px' }}>
              <div style={{ fontWeight: 700, fontSize: '13.5px', color: '#f8fafc', marginBottom: '8px' }}>
                Sample Normalized Jobs ({sampleJobs.length})
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                {sampleJobs.map((job, idx) => (
                  <div
                    key={job.external_job_id || idx}
                    style={{
                      padding: '10px 12px',
                      background: 'var(--bg-card-subtle)',
                      border: '1px solid var(--border-subtle)',
                      borderRadius: '6px',
                      fontSize: '12px',
                    }}
                  >
                    <div style={{ fontWeight: 700, color: '#f1f5f9' }}>{job.title}</div>
                    <div style={{ color: 'var(--text-muted)', marginTop: '2px' }}>
                      {job.company || 'Unknown'} · {job.location_raw || 'Remote'} · bucket: <strong style={{ color: '#34d399' }}>{job.ctc_bucket}</strong> · score: {job.relevance_score}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Tier 3 Email Alert Setup Guide & Quick Import Fallback */}
          {(portal.tier === 'tier3_email' || guide) && (
            <div className="card-box" style={{ padding: '14px 16px', borderColor: 'rgba(45, 212, 191, 0.28)' }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '8px', flexWrap: 'wrap', marginBottom: '8px' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px', fontWeight: 700, fontSize: '13.5px', color: '#2dd4bf' }}>
                  <Mail size={16} />
                  <span>Email Alert Setup Guide &amp; Quick Import</span>
                </div>
                <span style={{ fontSize: '11px', fontFamily: 'var(--font-mono)', color: guide?.last_email_synced_at ? '#5eead4' : 'var(--text-dim)' }}>
                  Last Email Synced: {guide?.last_email_synced_at ? (formatJobTimestamp(guide.last_email_synced_at, { includeTime: true })?.label || guide.last_email_synced_at) : (guide?.imap_configured ? 'Not synced yet' : 'IMAP not configured')}
                </span>
              </div>
              {guide && (
                <div style={{ fontSize: '12px', color: '#cbd5e1', lineHeight: 1.55, marginBottom: '12px' }}>
                  {guide.saved_search_filter && (
                    <div style={{ marginBottom: '6px' }}>
                      <strong style={{ color: '#f8fafc' }}>Recommended saved search:</strong> {guide.saved_search_filter}
                    </div>
                  )}
                  {guide.forward_label && (
                    <div style={{ marginBottom: '6px' }}>
                      <strong style={{ color: '#f8fafc' }}>Target inbox / label:</strong>{' '}
                      <code style={{ fontFamily: 'var(--font-mono)', color: '#5eead4' }}>{guide.forward_label}</code>
                    </div>
                  )}
                  {Array.isArray(guide.steps) && guide.steps.length > 0 && (
                    <ol style={{ margin: '6px 0 0 18px', padding: 0, color: 'var(--text-muted)' }}>
                      {guide.steps.map((step, i) => <li key={i} style={{ marginBottom: '3px' }}>{step}</li>)}
                    </ol>
                  )}
                </div>
              )}

              <form onSubmit={handleQuickImport} style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                <label style={{ fontSize: '11.5px', fontWeight: 600, color: 'var(--text-muted)' }}>
                  Quick Import (Paste alert email HTML or job URLs)
                </label>
                <textarea
                  className="form-input"
                  rows={4}
                  value={quickImportText}
                  onChange={(e) => setQuickImportText(e.target.value)}
                  placeholder="Paste HTML from a Wellfound / Cutshort alert email, or one job URL per line..."
                  style={{ fontFamily: 'var(--font-mono)', fontSize: '11.5px', resize: 'vertical' }}
                />
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '10px' }}>
                  <span style={{ fontSize: '11.5px', color: 'var(--text-dim)' }}>
                    Runs the same 3-bucket classifier &amp; deduplicator locally.
                  </span>
                  <button
                    type="submit"
                    className="btn btn-primary btn-small"
                    disabled={quickImportBusy || !quickImportText.trim()}
                    style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}
                  >
                    <Upload size={13} />
                    <span>{quickImportBusy ? 'Importing...' : 'Quick Import'}</span>
                  </button>
                </div>
                {quickImportResult && (
                  <div
                    style={{
                      padding: '8px 10px',
                      borderRadius: '6px',
                      fontSize: '12px',
                      background: quickImportResult.status === 'ok' ? 'rgba(16, 185, 129, 0.12)' : 'rgba(245, 158, 11, 0.12)',
                      border: `1px solid ${quickImportResult.status === 'ok' ? 'rgba(16, 185, 129, 0.3)' : 'rgba(245, 158, 11, 0.3)'}`,
                      color: '#e2e8f0',
                    }}
                  >
                    {quickImportResult.error
                      ? quickImportResult.error
                      : `Parsed ${quickImportResult.raw_found} link(s) → Kept ${quickImportResult.kept_count} (${quickImportResult.saved_ids?.length || 0} saved, ${quickImportResult.dropped_count || 0} dropped).`}
                  </div>
                )}
              </form>
            </div>
          )}

          {/* Last 10 Run History */}
          <div className="card-box" style={{ padding: '14px 16px' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '10px' }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', fontWeight: 700, fontSize: '13.5px', color: '#f8fafc' }}>
                <Clock size={15} color="var(--accent-primary)" />
                Last 10 Run History
              </span>
              <button type="button" className="btn btn-outline btn-small" onClick={loadHistory} disabled={historyLoading}>
                <RefreshCw size={12} className={historyLoading ? 'spin' : ''} />
              </button>
            </div>
            {historyError && (
              <div style={{ fontSize: '12px', color: '#f87171', marginBottom: '8px' }}>{historyError}</div>
            )}
            {historyLoading && runs.length === 0 ? (
              <div style={{ fontSize: '12.5px', color: 'var(--text-muted)', padding: '12px 0' }}>Loading runs...</div>
            ) : runs.length === 0 ? (
              <div style={{ fontSize: '12.5px', color: 'var(--text-muted)', padding: '12px 0' }}>No runs recorded for this portal yet.</div>
            ) : (
              <div style={{ overflowX: 'auto' }}>
                <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '12px' }}>
                  <thead>
                    <tr style={{ borderBottom: '1px solid var(--border-default)', color: 'var(--text-muted)', textAlign: 'left' }}>
                      <th style={{ padding: '6px' }}>Timestamp</th>
                      <th style={{ padding: '6px' }}>Status</th>
                      <th style={{ padding: '6px', textAlign: 'right' }}>HTTP</th>
                      <th style={{ padding: '6px', textAlign: 'right' }}>Raw → Kept</th>
                      <th style={{ padding: '6px', textAlign: 'right' }}>Time</th>
                    </tr>
                  </thead>
                  <tbody>
                    {runs.map((r) => {
                      const ts = formatJobTimestamp(r.started_at, { includeTime: true });
                      return (
                        <tr key={r.id} style={{ borderBottom: '1px solid var(--border-subtle)' }}>
                          <td style={{ padding: '6px', fontFamily: 'var(--font-mono)', fontSize: '11px', color: '#cbd5e1', whiteSpace: 'nowrap' }}>
                            {ts ? ts.label : r.started_at}
                          </td>
                          <td style={{ padding: '6px' }}>
                            <GranularStatusPill status={r.granular_status} />
                          </td>
                          <td style={{ padding: '6px', textAlign: 'right', fontFamily: 'var(--font-mono)', color: 'var(--text-muted)' }}>
                            {r.http_status ?? '-'}
                          </td>
                          <td style={{ padding: '6px', textAlign: 'right', color: '#e2e8f0', whiteSpace: 'nowrap' }}>
                            {r.raw_found ?? 0} → <strong style={{ color: (r.post_filter_kept || 0) > 0 ? '#34d399' : 'var(--text-dim)' }}>{r.post_filter_kept ?? 0}</strong>
                          </td>
                          <td style={{ padding: '6px', textAlign: 'right', fontFamily: 'var(--font-mono)', fontSize: '11px', color: 'var(--text-dim)', whiteSpace: 'nowrap' }}>
                            {formatDuration(r.duration_ms)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
