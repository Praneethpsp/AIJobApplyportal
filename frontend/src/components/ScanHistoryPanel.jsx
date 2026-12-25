import React, { useState, useEffect, useMemo, useCallback, useRef } from 'react';
import {
  History,
  RefreshCw,
  FileText,
  Copy,
  Check,
  ChevronDown,
  ChevronRight,
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
  Clock,
  ShieldAlert,
  XCircle,
  MinusCircle,
  Play,
  Activity,
} from 'lucide-react';
import { api } from '../api';
import { formatJobTimestamp } from '../utils/dateUtils';
import PortalDiagnosticsDrawer, {
  GranularStatusPill,
  TierBadge,
} from './PortalDiagnosticsDrawer';

function formatCooldownCountdown(nextEligibleIso, nowMs) {
  if (!nextEligibleIso) return '';
  const targetMs = Date.parse(nextEligibleIso);
  if (Number.isNaN(targetMs)) return '';
  const diffSecs = Math.max(0, Math.floor((targetMs - nowMs) / 1000));
  if (diffSecs <= 0) return '';
  const mins = Math.floor(diffSecs / 60);
  const secs = diffSecs % 60;
  return mins > 0 ? `${mins}m ${String(secs).padStart(2, '0')}s` : `${secs}s`;
}

function formatDuration(ms) {
  const val = Math.max(0, Number(ms || 0));
  if (val < 1000) return `${Math.round(val)}ms`;
  if (val < 60000) return `${(val / 1000).toFixed(1)}s`;
  const mins = Math.floor(val / 60000);
  const secs = Math.round((val % 60000) / 1000);
  return `${mins}m ${secs}s`;
}

const OUTCOME_META = {
  ok: { label: 'OK', color: '#34d399', bg: 'rgba(16, 185, 129, 0.14)', border: 'rgba(16, 185, 129, 0.35)' },
  empty: { label: '0 Found', color: '#fbbf24', bg: 'rgba(245, 158, 11, 0.14)', border: 'rgba(245, 158, 11, 0.35)' },
  blocked: { label: 'Blocked / Login', color: '#fb923c', bg: 'rgba(249, 115, 22, 0.14)', border: 'rgba(249, 115, 22, 0.35)' },
  failed: { label: 'Error', color: '#f87171', bg: 'rgba(239, 68, 68, 0.15)', border: 'rgba(239, 68, 68, 0.38)' },
  disabled: { label: 'Disabled', color: '#94a3b8', bg: 'rgba(148, 163, 184, 0.12)', border: 'rgba(148, 163, 184, 0.28)' },
  no_runs: { label: 'Never Run', color: '#94a3b8', bg: 'rgba(148, 163, 184, 0.1)', border: 'rgba(148, 163, 184, 0.22)' },
};

const TRIGGER_LABELS = {
  manual: 'Manual',
  scheduler: 'Auto',
  cli: 'CLI',
  browser_assisted: 'Browser',
  legacy: 'Legacy',
};

const OUTCOME_ORDER = { ok: 0, empty: 1, blocked: 2, failed: 3, disabled: 4, no_runs: 5 };

function OutcomePill({ outcome, text }) {
  const meta = OUTCOME_META[outcome] || OUTCOME_META.no_runs;
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: '4px',
        padding: '2px 8px',
        borderRadius: '999px',
        fontSize: '11px',
        fontWeight: 700,
        color: meta.color,
        background: meta.bg,
        border: `1px solid ${meta.border}`,
        whiteSpace: 'nowrap',
      }}
    >
      {text || meta.label}
    </span>
  );
}

function getRunKey(run, idx) {
  return run.id != null ? `scan-${run.id}` : (run.legacy_key || `legacy-${idx}`);
}

export default function ScanHistoryPanel({ refreshKey = 0, onCountChange, onNavigateTab }) {
  const [runs, setRuns] = useState([]);
  const [sourceSummary, setSourceSummary] = useState([]);
  const [logFilePath, setLogFilePath] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  // Filters & view toggles
  const [siteFilter, setSiteFilter] = useState('all'); // 'all' | 'attention' | 'healthy' | 'filtered' | 'waf_auth' | 'cooldown' | 'config_missing' | 'disabled'
  const [runFilter, setRunFilter] = useState('all'); // 'all' | 'manual' | 'scheduler' | 'cli' | 'browser_assisted' | 'errors'
  const [expandedKeys, setExpandedKeys] = useState(() => new Set());
  const hasAutoExpandedRef = useRef(false);

  // Diagnostics drawer, toggle busy state, and live cooldown clock
  const [selectedPortal, setSelectedPortal] = useState(null);
  const [autoRunDrawerTest, setAutoRunDrawerTest] = useState(false);
  const [togglingSiteId, setTogglingSiteId] = useState('');
  const [nowMs, setNowMs] = useState(() => Date.now());

  useEffect(() => {
    const timer = setInterval(() => setNowMs(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  // Raw log file viewer state
  const [showLogViewer, setShowLogViewer] = useState(false);
  const [logContent, setLogContent] = useState('');
  const [logMeta, setLogMeta] = useState({ exists: false, total_lines: 0, truncated: false });
  const [logLoading, setLogLoading] = useState(false);
  const [copiedLog, setCopiedLog] = useState(false);

  const loadHistory = useCallback(async ({ silent = false } = {}) => {
    if (!silent) setLoading(true);
    setError('');
    try {
      const data = await api.getScanHistory(40, true);
      const nextRuns = data?.runs || [];
      setRuns(nextRuns);
      setSourceSummary(data?.source_summary || []);
      setLogFilePath(data?.log_file || '');
      if (onCountChange) onCountChange(nextRuns.length);
      if (nextRuns.length > 0 && !hasAutoExpandedRef.current) {
        setExpandedKeys(new Set([getRunKey(nextRuns[0], 0)]));
        hasAutoExpandedRef.current = true;
      }
    } catch (err) {
      setError(err.message || 'Failed to load scan history');
    } finally {
      setLoading(false);
    }
  }, [onCountChange]);

  useEffect(() => {
    let active = true;
    api.getScanHistory(40, true)
      .then((data) => {
        if (!active) return;
        const nextRuns = data?.runs || [];
        setRuns(nextRuns);
        setSourceSummary(data?.source_summary || []);
        setLogFilePath(data?.log_file || '');
        if (onCountChange) onCountChange(nextRuns.length);
        if (nextRuns.length > 0 && !hasAutoExpandedRef.current) {
          setExpandedKeys(new Set([getRunKey(nextRuns[0], 0)]));
          hasAutoExpandedRef.current = true;
        }
        setError('');
      })
      .catch((err) => {
        if (!active) return;
        setError(err.message || 'Failed to load scan history');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [refreshKey, onCountChange]);

  const loadLogTail = useCallback(async () => {
    setLogLoading(true);
    try {
      const res = await api.getScanLogFile(250);
      setLogContent(res?.content || '');
      setLogMeta({
        exists: Boolean(res?.exists),
        total_lines: res?.total_lines || 0,
        truncated: Boolean(res?.truncated),
      });
      if (res?.path) setLogFilePath(res.path);
    } catch (err) {
      setLogContent(`Failed to load log file: ${err.message}`);
    } finally {
      setLogLoading(false);
    }
  }, []);

  const handleToggleLogViewer = () => {
    const next = !showLogViewer;
    setShowLogViewer(next);
    if (next) loadLogTail();
  };

  const handleCopyLog = async () => {
    if (!logContent) return;
    try {
      await navigator.clipboard.writeText(logContent);
      setCopiedLog(true);
      setTimeout(() => setCopiedLog(false), 1800);
    } catch {
      // Clipboard API may be unavailable in restricted contexts
    }
  };

  const toggleExpanded = (key) => {
    setExpandedKeys((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  const handleTogglePortal = async (portal) => {
    const siteId = portal.source_name;
    setTogglingSiteId(siteId);
    try {
      await api.togglePortal(siteId, !portal.enabled);
      await loadHistory({ silent: true });
    } catch (err) {
      setError(err.message || `Failed to toggle ${siteId}`);
    } finally {
      setTogglingSiteId('');
    }
  };

  const openDiagnostics = (portal, runTest = false) => {
    setSelectedPortal(portal);
    setAutoRunDrawerTest(runTest);
  };

  const filteredSources = useMemo(() => {
    if (siteFilter === 'all') return sourceSummary;
    if (siteFilter === 'attention') return sourceSummary.filter((s) => s.needs_attention);
    if (siteFilter === 'healthy') return sourceSummary.filter((s) => s.granular_status === 'HEALTHY');
    if (siteFilter === 'filtered') return sourceSummary.filter((s) => s.granular_status === 'OK_ALL_FILTERED' || s.granular_status === 'OK_EMPTY_SOURCE');
    if (siteFilter === 'waf_auth') return sourceSummary.filter((s) => ['WAF_CHALLENGE', 'CSR_EMPTY_SHELL', 'AUTH_REQUIRED'].includes(s.granular_status));
    if (siteFilter === 'cooldown') return sourceSummary.filter((s) => s.granular_status === 'RATE_LIMITED_COOLDOWN');
    if (siteFilter === 'config_missing') return sourceSummary.filter((s) => s.granular_status === 'CONFIG_MISSING' || (s.missing_env_vars || []).length > 0);
    if (siteFilter === 'disabled') return sourceSummary.filter((s) => !s.enabled || s.granular_status === 'DISABLED');
    return sourceSummary;
  }, [sourceSummary, siteFilter]);

  const filteredRuns = useMemo(() => {
    if (runFilter === 'all') return runs;
    if (runFilter === 'errors') return runs.filter((r) => (r.sources_failed || 0) > 0 || r.status === 'failed');
    return runs.filter((r) => r.trigger_type === runFilter);
  }, [runs, runFilter]);

  const attentionCount = useMemo(() => sourceSummary.filter((s) => s.needs_attention).length, [sourceSummary]);
  const failedRunCount = useMemo(() => runs.filter((r) => (r.sources_failed || 0) > 0 || r.status === 'failed').length, [runs]);
  const latestRun = runs[0] || null;
  const latestTs = latestRun ? formatJobTimestamp(latestRun.started_at, { includeTime: true }) : null;
  const shortLogName = logFilePath ? logFilePath.split(/[\\/]/).slice(-2).join('/') : 'data/scan_history.log';

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>

      {/* Top KPI Summary Strip */}
      <div className="stream-stats-ribbon">
        <div className="stream-stat-item">
          <div className="stream-stat-icon" style={{ background: 'rgba(99, 102, 241, 0.15)', color: '#818cf8' }}>
            <History size={20} />
          </div>
          <div>
            <div className="stream-stat-val">{runs.length}</div>
            <div className="stream-stat-label">
              Recent Scans {failedRunCount > 0 ? `(${failedRunCount} w/ errors)` : ''}
            </div>
          </div>
        </div>

        <div className="stream-stat-item">
          <div className="stream-stat-icon" style={{ background: 'rgba(56, 189, 248, 0.15)', color: '#38bdf8' }}>
            <Clock size={20} />
          </div>
          <div>
            <div className="stream-stat-val" style={{ fontSize: '15px', lineHeight: 1.3 }}>
              {latestTs ? latestTs.label : 'None yet'}
            </div>
            <div className="stream-stat-label">
              Latest Scan {latestRun ? `· ${TRIGGER_LABELS[latestRun.trigger_type] || latestRun.trigger_type}` : ''}
            </div>
          </div>
        </div>

        <div
          className="stream-stat-item"
          style={{ cursor: 'pointer' }}
          onClick={() => setSiteFilter(siteFilter === 'attention' ? 'all' : 'attention')}
          title="Click to filter Site Health to sites needing attention"
        >
          <div className="stream-stat-icon" style={{ background: attentionCount > 0 ? 'rgba(249, 115, 22, 0.15)' : 'rgba(16, 185, 129, 0.15)', color: attentionCount > 0 ? '#fb923c' : '#34d399' }}>
            {attentionCount > 0 ? <AlertTriangle size={20} /> : <CheckCircle2 size={20} />}
          </div>
          <div>
            <div className="stream-stat-val" style={{ color: attentionCount > 0 ? '#fb923c' : 'var(--success)' }}>
              {attentionCount}
            </div>
            <div className="stream-stat-label">Sites Needing Attention</div>
          </div>
        </div>

        <div
          className="stream-stat-item"
          style={{ cursor: 'pointer' }}
          onClick={handleToggleLogViewer}
          title={logFilePath || 'data/scan_history.log'}
        >
          <div className="stream-stat-icon" style={{ background: 'rgba(16, 185, 129, 0.12)', color: '#34d399' }}>
            <FileText size={20} />
          </div>
          <div>
            <div className="stream-stat-val" style={{ fontSize: '13.5px', fontFamily: 'var(--font-mono)', lineHeight: 1.35 }}>
              {shortLogName}
            </div>
            <div className="stream-stat-label">
              {showLogViewer ? 'Hide Raw Log File' : 'Click to View Raw Log'}
            </div>
          </div>
        </div>
      </div>

      {/* Collapsible Raw Log File Viewer */}
      {showLogViewer && (
        <div className="card-box">
          <div className="card-box-header" style={{ marginBottom: '12px' }}>
            <div>
              <div className="card-box-title" style={{ fontSize: '16px' }}>
                <FileText size={17} color="#34d399" />
                <span>Raw Scan Log File</span>
              </div>
              <div className="card-box-subtitle" style={{ fontFamily: 'var(--font-mono)', fontSize: '12px' }}>
                {logFilePath || 'data/scan_history.log'}
                {logMeta.exists ? ` · ${logMeta.total_lines} lines${logMeta.truncated ? ' (showing last 250)' : ''}` : ' · File will be created on the next scan'}
              </div>
            </div>
            <div style={{ display: 'flex', gap: '8px' }}>
              <button className="btn btn-outline btn-small" onClick={loadLogTail} disabled={logLoading}>
                <RefreshCw size={13} className={logLoading ? 'spin' : ''} />
                <span>Refresh</span>
              </button>
              <button className="btn btn-outline btn-small" onClick={handleCopyLog} disabled={!logContent}>
                {copiedLog ? <Check size={13} color="#34d399" /> : <Copy size={13} />}
                <span>{copiedLog ? 'Copied' : 'Copy'}</span>
              </button>
            </div>
          </div>
          <pre
            style={{
              margin: 0,
              padding: '14px 16px',
              background: 'rgba(2, 6, 23, 0.78)',
              border: '1px solid var(--border-default)',
              borderRadius: 'var(--radius-sm)',
              color: '#cbd5e1',
              fontFamily: 'var(--font-mono)',
              fontSize: '11.5px',
              lineHeight: 1.55,
              maxHeight: '340px',
              overflow: 'auto',
              whiteSpace: 'pre',
            }}
          >
            {logLoading
              ? 'Loading log file...'
              : (logContent || 'No scan entries written to scan_history.log yet. Run a scan to append the first formatted summary block.')}
          </pre>
        </div>
      )}

      {/* Site Health Overview ("Where to Focus") */}
      <div className="card-box">
        <div className="card-box-header" style={{ marginBottom: '14px' }}>
          <div>
            <div className="card-box-title">
              <ShieldAlert size={19} color="#fb923c" />
              <span>Site Health Overview (Where to Focus Config)</span>
            </div>
            <div className="card-box-subtitle">
              Aggregated outcomes across recent runs so you can spot broken, blocked, or empty sites fast
            </div>
          </div>
          <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
            {[
              { id: 'all', label: `All (${sourceSummary.length})` },
              { id: 'attention', label: `Needs Attention (${attentionCount})` },
              { id: 'healthy', label: 'Healthy' },
              { id: 'filtered', label: 'All Filtered / Empty' },
              { id: 'waf_auth', label: 'WAF / CSR / Auth' },
              { id: 'cooldown', label: 'Cooldown' },
              { id: 'config_missing', label: 'Setup Required' },
              { id: 'disabled', label: 'Disabled' },
            ].map((chip) => (
              <button
                key={chip.id}
                type="button"
                className={`stream-pill-btn ${siteFilter === chip.id ? 'active' : ''}`}
                style={{ padding: '4px 10px', fontSize: '12px' }}
                onClick={() => setSiteFilter(chip.id)}
              >
                {chip.label}
              </button>
            ))}
          </div>
        </div>

        {loading && sourceSummary.length === 0 ? (
          <div style={{ padding: '24px', textAlign: 'center', color: 'var(--text-muted)', fontSize: '13.5px' }}>
            Loading site health stats...
          </div>
        ) : filteredSources.length === 0 ? (
          <div style={{ padding: '24px', textAlign: 'center', color: 'var(--text-muted)', fontSize: '13.5px' }}>
            No sites match this filter.
          </div>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '13px' }}>
              <thead>
                <tr style={{ borderBottom: '1px solid var(--border-default)', color: 'var(--text-muted)', textAlign: 'left' }}>
                  <th style={{ padding: '10px 8px' }}>Site / Tier</th>
                  <th style={{ padding: '10px 8px' }}>Status</th>
                  <th style={{ padding: '10px 8px' }}>Raw → Kept</th>
                  <th style={{ padding: '10px 8px', textAlign: 'center' }}>OK / 0 / Blk / Err</th>
                  <th style={{ padding: '10px 8px', textAlign: 'right' }}>Avg Time</th>
                  <th style={{ padding: '10px 8px' }}>Hint / Diagnostic</th>
                  <th style={{ padding: '10px 8px', textAlign: 'center' }}>Enabled</th>
                  <th style={{ padding: '10px 8px', textAlign: 'right' }}>Actions</th>
                </tr>
              </thead>
              <tbody>
                {filteredSources.map((s) => {
                  const cooldownText = s.granular_status === 'RATE_LIMITED_COOLDOWN'
                    ? formatCooldownCountdown(s.next_eligible_run_at, nowMs)
                    : '';
                  const rawCnt = s.last_raw_found ?? s.last_jobs_found;
                  const keptCnt = s.last_kept_count;
                  const dupesCnt = s.last_dupes_merged ?? 0;
                  const filtCnt = s.last_filtered_count ?? 0;
                  return (
                    <tr
                      key={s.source_name}
                      style={{
                        borderBottom: '1px solid var(--border-subtle)',
                        opacity: s.enabled ? 1 : 0.72,
                        cursor: 'pointer',
                      }}
                      onClick={() => openDiagnostics(s, false)}
                    >
                      <td style={{ padding: '10px 8px' }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '6px', flexWrap: 'wrap' }}>
                          <span style={{ fontWeight: 700, color: '#f1f5f9' }}>{s.display_name}</span>
                          <TierBadge tier={s.tier} />
                        </div>
                        <div style={{ fontSize: '11px', color: 'var(--text-dim)', fontFamily: 'var(--font-mono)' }}>
                          {s.source_name}
                          {s.last_http_status ? ` · HTTP ${s.last_http_status}` : ''}
                        </div>
                      </td>
                      <td style={{ padding: '10px 8px' }}>
                        <GranularStatusPill status={s.granular_status} suffix={cooldownText} />
                      </td>
                      <td style={{ padding: '10px 8px', whiteSpace: 'nowrap' }}>
                        {rawCnt != null ? (
                          <div>
                            <div style={{ fontSize: '12px', fontWeight: 700, color: '#e2e8f0' }}>
                              Raw: {rawCnt} <span style={{ color: 'var(--text-dim)' }}>|</span>{' '}
                              Kept: <span style={{ color: (keptCnt || 0) > 0 ? '#34d399' : '#fbbf24' }}>{keptCnt ?? 0}</span>
                            </div>
                            <div style={{ fontSize: '11px', color: 'var(--text-dim)', fontFamily: 'var(--font-mono)' }}>
                              Dupes: {dupesCnt} | Filtered: {filtCnt}
                            </div>
                          </div>
                        ) : (
                          <span style={{ color: 'var(--text-dim)', fontSize: '12px' }}>—</span>
                        )}
                      </td>
                      <td style={{ padding: '10px 8px', textAlign: 'center', fontFamily: 'var(--font-mono)', fontSize: '12px', whiteSpace: 'nowrap' }}>
                        <span style={{ color: '#34d399' }}>{s.ok_runs}</span>
                        <span style={{ color: 'var(--text-dim)' }}> / </span>
                        <span style={{ color: '#fbbf24' }}>{s.empty_runs}</span>
                        <span style={{ color: 'var(--text-dim)' }}> / </span>
                        <span style={{ color: '#fb923c' }}>{s.blocked_runs}</span>
                        <span style={{ color: 'var(--text-dim)' }}> / </span>
                        <span style={{ color: s.failed_runs > 0 ? '#f87171' : 'var(--text-dim)', fontWeight: s.failed_runs > 0 ? 700 : 400 }}>{s.failed_runs}</span>
                      </td>
                      <td style={{ padding: '10px 8px', textAlign: 'right', color: 'var(--text-muted)', whiteSpace: 'nowrap', fontFamily: 'var(--font-mono)', fontSize: '12px' }}>
                        {s.total_runs > 0 ? formatDuration(s.avg_duration_ms) : '-'}
                      </td>
                      <td
                        style={{
                          padding: '10px 8px',
                          minWidth: '220px',
                          maxWidth: '420px',
                          whiteSpace: 'pre-wrap',
                          wordBreak: 'break-word',
                          overflowWrap: 'anywhere',
                          lineHeight: 1.4,
                          color: s.granular_status === 'ERROR' ? '#f87171' : (s.granular_status === 'CONFIG_MISSING' ? '#cbd5e1' : 'var(--text-muted)'),
                          fontSize: '11.5px',
                        }}
                      >
                        <div>{s.remediation_hint || s.last_error || (s.total_runs === 0 ? 'No runs yet' : 'Operating normally')}</div>
                        {s.granular_status === 'CONFIG_MISSING' && s.integration_id && onNavigateTab && (
                          <button
                            type="button"
                            className="btn btn-outline btn-small"
                            style={{ marginTop: '6px', padding: '2px 8px', fontSize: '11px', color: '#7dd3fc', borderColor: 'rgba(56, 189, 248, 0.35)' }}
                            onClick={(e) => {
                              e.stopPropagation();
                              onNavigateTab('settings', { subTab: 'integrations', integrationId: s.integration_id });
                            }}
                          >
                            Configure in Settings →
                          </button>
                        )}
                      </td>
                      <td
                        style={{ padding: '10px 8px', textAlign: 'center' }}
                        onClick={(e) => e.stopPropagation()}
                      >
                        <label
                          style={{ display: 'inline-flex', alignItems: 'center', cursor: togglingSiteId === s.source_name ? 'wait' : 'pointer' }}
                          title={s.enabled ? 'Disable portal in config & DB' : 'Enable portal in config & DB'}
                        >
                          <input
                            type="checkbox"
                            checked={Boolean(s.enabled)}
                            disabled={togglingSiteId === s.source_name}
                            onChange={() => handleTogglePortal(s)}
                            style={{ width: '15px', height: '15px', cursor: 'pointer', accentColor: '#6366f1' }}
                          />
                        </label>
                      </td>
                      <td
                        style={{ padding: '10px 8px', textAlign: 'right', whiteSpace: 'nowrap' }}
                        onClick={(e) => e.stopPropagation()}
                      >
                        <div style={{ display: 'inline-flex', gap: '5px', alignItems: 'center' }}>
                          <button
                            type="button"
                            className="btn btn-primary btn-small"
                            style={{ padding: '3px 8px', fontSize: '11px', display: 'inline-flex', alignItems: 'center', gap: '4px' }}
                            title="Run isolated live test and stream logs"
                            onClick={() => openDiagnostics(s, true)}
                          >
                            <Play size={11} />
                            <span>Test</span>
                          </button>
                          <button
                            type="button"
                            className="btn btn-outline btn-small"
                            style={{ padding: '3px 7px', fontSize: '11px' }}
                            title="Open Diagnostics Drawer"
                            onClick={() => openDiagnostics(s, false)}
                          >
                            <Activity size={12} />
                          </button>
                          {s.last_url && (
                            <a href={s.last_url} target="_blank" rel="noreferrer" title="Open site/manual URL">
                              <button type="button" className="btn btn-outline btn-small" style={{ padding: '3px 7px', fontSize: '11px' }}>
                                <ExternalLink size={11} />
                              </button>
                            </a>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Chronological Scan Runs History */}
      <div className="card-box">
        <div className="card-box-header" style={{ marginBottom: '14px' }}>
          <div>
            <div className="card-box-title">
              <History size={19} color="var(--accent-primary)" />
              <span>Scan Run History</span>
            </div>
            <div className="card-box-subtitle">
              Expand any timestamped run to see exact job counts, failures, and errors per site
            </div>
          </div>

          <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap', alignItems: 'center' }}>
            {[
              { id: 'all', label: 'All' },
              { id: 'manual', label: 'Manual' },
              { id: 'scheduler', label: 'Auto' },
              { id: 'cli', label: 'CLI' },
              { id: 'browser_assisted', label: 'Browser' },
              { id: 'errors', label: 'Has Errors' },
            ].map((chip) => (
              <button
                key={chip.id}
                type="button"
                className={`stream-pill-btn ${runFilter === chip.id ? 'active' : ''}`}
                style={{ padding: '4px 10px', fontSize: '12px' }}
                onClick={() => setRunFilter(chip.id)}
              >
                {chip.label}
              </button>
            ))}
            <button type="button" className="btn btn-outline btn-small" onClick={loadHistory} disabled={loading}>
              <RefreshCw size={13} className={loading ? 'spin' : ''} />
              <span>Refresh</span>
            </button>
          </div>
        </div>

        {error && (
          <div style={{ padding: '12px 14px', marginBottom: '12px', borderRadius: 'var(--radius-sm)', background: 'rgba(239, 68, 68, 0.12)', border: '1px solid rgba(239, 68, 68, 0.3)', color: '#f87171', fontSize: '13px' }}>
            {error}
          </div>
        )}

        {loading && runs.length === 0 ? (
          <div style={{ padding: '32px', textAlign: 'center', color: 'var(--text-muted)', fontSize: '13.5px' }}>
            Loading scan history...
          </div>
        ) : filteredRuns.length === 0 ? (
          <div style={{ padding: '36px 20px', textAlign: 'center', color: 'var(--text-muted)', fontSize: '13.5px' }}>
            {runs.length === 0
              ? 'No scans recorded yet. Run a discovery scan to start logging stats here and in data/scan_history.log.'
              : 'No scan runs match this filter.'}
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
            {filteredRuns.map((run, idx) => {
              const key = getRunKey(run, idx);
              const isOpen = expandedKeys.has(key);
              const ts = formatJobTimestamp(run.started_at, { includeTime: true });
              const triggerLabel = TRIGGER_LABELS[run.trigger_type] || run.trigger_type;
              const disabledSources = Array.isArray(run.disabled_sources) ? run.disabled_sources : [];
              const sourceRows = [...(run.sources || [])];
              const seenNames = new Set(sourceRows.map((s) => s.source_name));
              disabledSources.forEach((dName) => {
                if (!seenNames.has(dName)) {
                  sourceRows.push({
                    source_name: dName,
                    display_name: dName.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()),
                    outcome: 'disabled',
                    status: 'DISABLED',
                    raw_found: null,
                    jobs_saved: null,
                    eligible: null,
                    duration_ms: null,
                    error_message: 'Disabled in settings',
                  });
                }
              });
              sourceRows.sort((a, b) => {
                const oa = OUTCOME_ORDER[a.outcome] ?? 9;
                const ob = OUTCOME_ORDER[b.outcome] ?? 9;
                if (oa !== ob) return oa - ob;
                return (b.raw_found || 0) - (a.raw_found || 0);
              });

              return (
                <div
                  key={key}
                  style={{
                    background: 'var(--bg-card-subtle)',
                    border: `1px solid ${run.status === 'failed' ? 'rgba(239, 68, 68, 0.35)' : 'var(--border-default)'}`,
                    borderRadius: 'var(--radius-md)',
                    overflow: 'hidden',
                  }}
                >
                  {/* Accordion Header */}
                  <button
                    type="button"
                    onClick={() => toggleExpanded(key)}
                    style={{
                      width: '100%',
                      background: 'transparent',
                      border: 'none',
                      padding: '12px 16px',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: '12px',
                      cursor: 'pointer',
                      color: 'inherit',
                      textAlign: 'left',
                      flexWrap: 'wrap',
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
                      {isOpen ? <ChevronDown size={16} color="var(--text-muted)" /> : <ChevronRight size={16} color="var(--text-muted)" />}
                      <span style={{ fontWeight: 800, color: '#f8fafc', fontSize: '13.5px' }}>
                        {run.id != null ? `Scan #${run.id}` : 'Past Scan'}
                      </span>
                      <span style={{ fontSize: '13px', color: '#cbd5e1', fontFamily: 'var(--font-mono)' }} title={ts?.title || run.started_at}>
                        {ts ? ts.label : run.started_at}
                      </span>
                      {ts?.relative && (
                        <span style={{ fontSize: '11.5px', color: 'var(--text-dim)' }}>({ts.relative})</span>
                      )}
                      <span
                        className="tag-badge tag-skill-candidate"
                        style={{ fontSize: '10.5px', padding: '2px 7px' }}
                        title={run.is_legacy ? 'Grouped from pre-upgrade source_runs rows (funnel counts were not recorded on older runs)' : `Triggered via ${triggerLabel}`}
                      >
                        {triggerLabel}
                      </span>
                      {run.source_filter && run.source_filter !== 'all' && (
                        <span style={{ fontSize: '11px', color: 'var(--text-dim)' }}>
                          filter: {run.source_filter}
                        </span>
                      )}
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                      {run.sources_ok > 0 && <OutcomePill outcome="ok" text={`${run.sources_ok} OK`} />}
                      {run.sources_empty > 0 && <OutcomePill outcome="empty" text={`${run.sources_empty} Empty`} />}
                      {run.sources_blocked > 0 && <OutcomePill outcome="blocked" text={`${run.sources_blocked} Blocked`} />}
                      {run.sources_failed > 0 && <OutcomePill outcome="failed" text={`${run.sources_failed} Error`} />}
                      {run.sources_disabled > 0 && <OutcomePill outcome="disabled" text={`${run.sources_disabled} Off`} />}
                      <span style={{ fontSize: '12.5px', color: '#e2e8f0', fontWeight: 700, marginLeft: '4px' }}>
                        {run.raw_found ?? 0} found
                        {!run.is_legacy && run.eligible != null ? ` · ${run.eligible} eligible` : ''}
                      </span>
                      <span style={{ fontSize: '12px', color: 'var(--text-dim)', fontFamily: 'var(--font-mono)' }}>
                        {formatDuration(run.duration_ms)}
                      </span>
                    </div>
                  </button>

                  {/* Expanded Details */}
                  {isOpen && (
                    <div style={{ padding: '0 16px 16px', borderTop: '1px solid var(--border-subtle)' }}>
                      {/* Query & Funnel Summary for full scan_runs */}
                      {!run.is_legacy && (
                        <div style={{ paddingTop: '12px', marginBottom: '12px', display: 'flex', flexDirection: 'column', gap: '8px' }}>
                          {(run.target_roles?.length > 0 || run.target_locations?.length > 0) && (
                            <div style={{ fontSize: '12px', color: 'var(--text-muted)' }}>
                              {run.target_roles?.length > 0 && (
                                <span><strong style={{ color: '#cbd5e1' }}>Roles:</strong> {run.target_roles.join(', ')}</span>
                              )}
                              {run.target_roles?.length > 0 && run.target_locations?.length > 0 && <span> &nbsp;·&nbsp; </span>}
                              {run.target_locations?.length > 0 && (
                                <span><strong style={{ color: '#cbd5e1' }}>Locations:</strong> {run.target_locations.join(', ')}</span>
                              )}
                            </div>
                          )}

                          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px', fontSize: '12px' }}>
                            {[
                              { label: 'Raw', val: run.raw_found ?? 0, color: '#e2e8f0' },
                              { label: 'Loc Passed', val: run.location_passed ?? 0, color: '#38bdf8' },
                              { label: 'Loc Rej', val: run.location_rejected ?? 0, color: '#f87171' },
                              { label: 'Saved', val: run.deduplicated ?? 0, color: '#e2e8f0' },
                              { label: 'Dups Skipped', val: run.duplicates_skipped ?? 0, color: 'var(--text-dim)' },
                              { label: 'CTC Rej', val: run.ctc_rejected ?? 0, color: '#f87171' },
                              { label: 'Skill Rej', val: run.skill_rejected ?? 0, color: '#fbbf24' },
                              { label: 'Exp Rej', val: run.experience_rejected ?? 0, color: '#fb923c' },
                              { label: 'Insuff JD', val: run.insufficient_jd ?? 0, color: '#fbbf24' },
                              { label: 'Eligible', val: run.eligible ?? 0, color: '#34d399' },
                              { label: 'Strong (80%+)', val: run.strong_matches ?? 0, color: '#818cf8' },
                            ].map((pill) => (
                              <span
                                key={pill.label}
                                style={{
                                  padding: '3px 9px',
                                  borderRadius: '6px',
                                  background: 'rgba(15, 23, 42, 0.55)',
                                  border: '1px solid var(--border-subtle)',
                                  color: 'var(--text-muted)',
                                }}
                              >
                                {pill.label}: <strong style={{ color: pill.color }}>{pill.val}</strong>
                              </span>
                            ))}
                          </div>
                        </div>
                      )}

                      {run.error_message && (
                        <div style={{ marginTop: '10px', marginBottom: '12px', padding: '8px 12px', borderRadius: '6px', background: 'rgba(239, 68, 68, 0.14)', border: '1px solid rgba(239, 68, 68, 0.35)', color: '#fca5a5', fontSize: '12.5px', display: 'flex', alignItems: 'center', gap: '8px' }}>
                          <XCircle size={15} />
                          <span>Scan failed: {run.error_message}</span>
                        </div>
                      )}

                      {run.is_legacy && (
                        <div style={{ paddingTop: '10px', marginBottom: '8px', fontSize: '11.5px', color: 'var(--text-dim)', display: 'flex', alignItems: 'center', gap: '6px' }}>
                          <MinusCircle size={13} />
                          <span>Older run grouped from source_runs history. New scans record trigger, roles, saved/eligible counts, and write to scan_history.log.</span>
                        </div>
                      )}

                      <div style={{ overflowX: 'auto', marginTop: '6px' }}>
                        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '12.5px' }}>
                          <thead>
                            <tr style={{ borderBottom: '1px solid var(--border-default)', color: 'var(--text-muted)', textAlign: 'left' }}>
                              <th style={{ padding: '8px 6px' }}>Site</th>
                              <th style={{ padding: '8px 6px' }}>Result</th>
                              <th style={{ padding: '8px 6px', textAlign: 'right' }}>Found</th>
                              <th style={{ padding: '8px 6px', textAlign: 'right' }}>Saved</th>
                              {!run.is_legacy && <th style={{ padding: '8px 6px', textAlign: 'right' }}>Eligible</th>}
                              <th style={{ padding: '8px 6px', textAlign: 'right' }}>Time</th>
                              <th style={{ padding: '8px 6px' }}>Error / Note</th>
                              <th style={{ padding: '8px 6px', textAlign: 'center' }}>Link</th>
                            </tr>
                          </thead>
                          <tbody>
                            {sourceRows.map((sr, sIdx) => (
                              <tr key={`${sr.source_name}-${sIdx}`} style={{ borderBottom: '1px solid var(--border-subtle)', opacity: sr.outcome === 'disabled' ? 0.65 : 1 }}>
                                <td style={{ padding: '8px 6px', fontWeight: 700, color: '#f1f5f9', whiteSpace: 'nowrap' }}>
                                  {sr.display_name}
                                </td>
                                <td style={{ padding: '8px 6px' }}>
                                  <OutcomePill outcome={sr.outcome} />
                                </td>
                                <td style={{ padding: '8px 6px', textAlign: 'right', fontWeight: 700, color: (sr.raw_found || 0) > 0 ? '#34d399' : 'var(--text-dim)' }}>
                                  {sr.outcome === 'disabled' ? '-' : (sr.raw_found ?? 0)}
                                </td>
                                <td style={{ padding: '8px 6px', textAlign: 'right', color: '#cbd5e1' }}>
                                  {sr.outcome === 'disabled' ? '-' : (sr.jobs_saved ?? 0)}
                                </td>
                                {!run.is_legacy && (
                                  <td style={{ padding: '8px 6px', textAlign: 'right', fontWeight: 700, color: (sr.eligible || 0) > 0 ? '#34d399' : 'var(--text-dim)' }}>
                                    {sr.outcome === 'disabled' ? '-' : (sr.eligible ?? 0)}
                                  </td>
                                )}
                                <td style={{ padding: '8px 6px', textAlign: 'right', color: 'var(--text-muted)', whiteSpace: 'nowrap', fontFamily: 'var(--font-mono)', fontSize: '11.5px' }}>
                                  {sr.outcome === 'disabled' ? '-' : formatDuration(sr.duration_ms)}
                                </td>
                                <td
                                  style={{
                                    padding: '8px 6px',
                                    minWidth: '260px',
                                    maxWidth: '560px',
                                    whiteSpace: 'pre-wrap',
                                    wordBreak: 'break-word',
                                    overflowWrap: 'anywhere',
                                    lineHeight: 1.45,
                                    color: sr.outcome === 'failed' ? '#f87171' : (sr.outcome === 'blocked' ? '#fdba74' : 'var(--text-muted)'),
                                    fontSize: '12px',
                                  }}
                                >
                                  {sr.error_message || (sr.outcome === 'ok' ? `Returned ${sr.raw_found ?? 0} roles` : (sr.outcome === 'empty' ? 'Completed with 0 roles' : ''))}
                                </td>
                                <td style={{ padding: '8px 6px', textAlign: 'center' }}>
                                  {sr.url && (
                                    <a href={sr.url} target="_blank" rel="noreferrer" title="Open URL">
                                      <button type="button" className="btn btn-outline btn-small" style={{ padding: '2px 7px', fontSize: '11px' }}>
                                        <ExternalLink size={11} />
                                      </button>
                                    </a>
                                  )}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {selectedPortal && (
        <PortalDiagnosticsDrawer
          portal={sourceSummary.find((p) => p.source_name === selectedPortal.source_name) || selectedPortal}
          autoRunTest={autoRunDrawerTest}
          onClose={() => {
            setSelectedPortal(null);
            setAutoRunDrawerTest(false);
          }}
          onAfterTest={() => loadHistory({ silent: true })}
          onNavigateTab={onNavigateTab}
        />
      )}
    </div>
  );
}
