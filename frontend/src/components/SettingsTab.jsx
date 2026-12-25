import React, { useState, useEffect } from 'react';
import { 
  Settings2, 
  ShieldCheck, 
  CheckCircle, 
  AlertCircle, 
  ExternalLink,
  Power,
  RotateCcw,
  Clock,
  Play,
  Calendar,
  Sparkles,
  FileText,
  Bell,
  Check,
  Award,
  ChevronRight,
  TrendingUp,
  Cpu,
  Layers,
  Banknote,
  KeyRound,
} from 'lucide-react';
import { api } from '../api';
import SubNavBar from './SubNavBar';
import PortalIntegrationsPanel from './PortalIntegrationsPanel';

export default function SettingsTab({
  sources,
  onToggleSource,
  onRefreshSources,
  isLoading,
  onShowToast,
  onNavigateTab,
  candidate,
  searchConfig,
  setSearchConfig,
  onSaveSearchConfig,
  dashboardData,
  requestedSubTab = null,
}) {
  const [schedulerStatus, setSchedulerStatus] = useState(null);
  const [isUpdatingScheduler, setIsUpdatingScheduler] = useState(false);
  const [isTriggeringScan, setIsTriggeringScan] = useState(false);
  const [dailyDigest, setDailyDigest] = useState(null);
  const [isGeneratingDigest, setIsGeneratingDigest] = useState(false);
  const [isSavingFloor, setIsSavingFloor] = useState(false);
  const [activeSubTab, setActiveSubTab] = useState(requestedSubTab?.tab || 'profile'); // 'profile' | 'scheduler' | 'sources' | 'integrations' | 'invariants'
  const [highlightIntegrationId, setHighlightIntegrationId] = useState(requestedSubTab?.integrationId || null);

  useEffect(() => {
    if (requestedSubTab?.tab) {
      setActiveSubTab(requestedSubTab.tab);
      setHighlightIntegrationId(requestedSubTab.integrationId || null);
    }
  }, [requestedSubTab]);

  // Load scheduler status
  const loadScheduler = async () => {
    try {
      const status = await api.getSchedulerStatus();
      setSchedulerStatus(status);
    } catch (_) {}
  };

  useEffect(() => {
    loadScheduler();
  }, []);

  // Update scheduler interval or toggle
  const handleUpdateScheduler = async (newInterval, newEnabled) => {
    setIsUpdatingScheduler(true);
    try {
      const payload = {};
      if (newInterval !== undefined) payload.interval_minutes = Number(newInterval);
      if (newEnabled !== undefined) payload.enabled = Boolean(newEnabled);
      const res = await api.updateSchedulerConfig(payload);
      setSchedulerStatus(res);
      if (onShowToast) onShowToast(`Scheduler updated: ${res.interval_display}`);
    } catch (err) {
      if (onShowToast) onShowToast(`Failed to update scheduler: ${err.message}`, 'error');
    } finally {
      setIsUpdatingScheduler(false);
    }
  };

  // Run scheduled scan immediately
  const handleRunNow = async () => {
    setIsTriggeringScan(true);
    try {
      const res = await api.runSchedulerNow();
      await loadScheduler();
      if (onShowToast) onShowToast(`Scan completed! Discovered: ${res.stats?.discovered || 0}, Eligible: ${res.stats?.eligible || 0}`);
    } catch (err) {
      if (onShowToast) onShowToast(`Scan failed: ${err.message}`, 'error');
    } finally {
      setIsTriggeringScan(false);
    }
  };

  // Generate Daily Digest
  const handleGenerateDigest = async () => {
    setIsGeneratingDigest(true);
    try {
      const res = await api.generateDailyDigest();
      setDailyDigest(res);
      if (onShowToast) onShowToast('Daily Digest briefing compiled and notification generated!');
    } catch (err) {
      if (onShowToast) onShowToast(`Failed to generate digest: ${err.message}`, 'error');
    } finally {
      setIsGeneratingDigest(false);
    }
  };

  const handleApplyHideFloor = async (nextConfig) => {
    if (!onSaveSearchConfig) return;
    setIsSavingFloor(true);
    try {
      await onSaveSearchConfig(nextConfig);
    } finally {
      setIsSavingFloor(false);
    }
  };

  const hideFloorVal = searchConfig?.hide_below_lpa != null && Number(searchConfig.hide_below_lpa) > 0
    ? Number(searchConfig.hide_below_lpa)
    : null;

  const subNavTabs = [
    {
      id: 'profile',
      label: 'User Preferences',
      description: 'Per-user compensation hide floor applied to all existing records',
      icon: Banknote,
      badge: hideFloorVal ? `≥ ₹${hideFloorVal}L` : 'Off',
      badgeVariant: hideFloorVal ? 'success-badge' : '',
    },
    {
      id: 'scheduler',
      label: 'Automation Schedule',
      description: 'Configure automatic discovery runs and daily digest alerts',
      icon: Clock,
      badge: schedulerStatus?.enabled ? 'Active' : 'Paused',
      badgeVariant: schedulerStatus?.enabled ? 'success-badge' : '',
    },
    {
      id: 'sources',
      label: 'Job Sources',
      description: 'Enable or disable source adapters per user and review health status',
      icon: Layers,
      badge: sources?.length || 0,
    },
    {
      id: 'integrations',
      label: 'Integrations',
      description: 'Encrypted per-user API keys, regional settings, IMAP alerts, and ATS boards',
      icon: KeyRound,
      badge: 'Keys',
    },
    {
      id: 'invariants',
      label: 'Matching Rules',
      description: 'Review the core eligibility and privacy guarantees',
      icon: ShieldCheck,
      badge: '4 Rules',
    },
  ];

  return (
    <div className="animate-fade-in" style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>

      {/* Sub-Navigation Bar */}
      <SubNavBar
        tabs={subNavTabs}
        activeTab={activeSubTab}
        onSelectTab={setActiveSubTab}
      />

      {/* Sub-View 0: Per-User Profile Preferences (Current CTC Hide Floor) */}
      {activeSubTab === 'profile' && (
        <div className="card-box" style={{ padding: '24px' }}>
          <div className="card-box-header" style={{ marginBottom: '18px' }}>
            <div>
              <div className="card-box-title" style={{ fontSize: '18px' }}>
                <Banknote size={20} color="#fbbf24" />
                <span>Current CTC / Hide Floor (Per User)</span>
                {candidate?.name && (
                  <span className="tag-badge" style={{ marginLeft: '10px', fontSize: '11.5px', background: 'rgba(99, 102, 241, 0.2)', color: '#c7d2fe' }}>
                    {candidate.name}
                  </span>
                )}
              </div>
              <div className="card-box-subtitle" style={{ fontSize: '13.5px', marginTop: '4px' }}>
                Filters already-scanned records across the entire app for this user using the exact same max-LPA rule as the Matches/Ignored CTC filter (without re-scanning).
              </div>
            </div>
            {hideFloorVal != null && (
              <button
                type="button"
                className="btn btn-outline btn-small"
                disabled={isSavingFloor}
                onClick={() => {
                  const next = { ...searchConfig, hide_below_lpa: null };
                  setSearchConfig?.(next);
                  handleApplyHideFloor(next);
                }}
              >
                Clear Floor
              </button>
            )}
          </div>

          <div style={{ display: 'flex', gap: '12px', alignItems: 'center', flexWrap: 'wrap', padding: '16px', background: 'rgba(245, 158, 11, 0.07)', borderRadius: 'var(--radius-sm)', border: '1px solid rgba(245, 158, 11, 0.28)' }}>
            <div style={{ position: 'relative', width: '170px', flexShrink: 0 }}>
              <span style={{ position: 'absolute', left: '12px', top: '10px', color: '#fbbf24', fontWeight: 700, fontSize: '15px' }}>₹</span>
              <input
                type="number"
                min="0"
                max="150"
                step="1"
                className="form-input"
                style={{ paddingLeft: '28px', paddingRight: '46px', fontWeight: 700, fontSize: '14.5px' }}
                value={searchConfig?.hide_below_lpa ?? ''}
                onChange={(e) => {
                  const val = e.target.value === '' ? null : Math.max(0, parseFloat(e.target.value) || 0);
                  setSearchConfig?.({ ...searchConfig, hide_below_lpa: val });
                }}
                placeholder="e.g. 18"
              />
              <span style={{ position: 'absolute', right: '12px', top: '12px', color: 'var(--text-muted)', fontSize: '12px', fontWeight: 700 }}>LPA</span>
            </div>

            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px', flex: 1 }}>
              {[10, 15, 20, 25, 30, 40, 50].map((floor) => {
                const isSelected = Number(searchConfig?.hide_below_lpa) === floor;
                return (
                  <button
                    key={floor}
                    type="button"
                    className={`btn btn-small ${isSelected ? 'btn-primary' : 'btn-outline'}`}
                    style={{ padding: '4px 10px', fontSize: '12px', borderRadius: 'var(--radius-full)' }}
                    onClick={() => setSearchConfig?.({ ...searchConfig, hide_below_lpa: isSelected ? null : floor })}
                  >
                    {isSelected ? `✓ ₹${floor} LPA` : `${floor} LPA`}
                  </button>
                );
              })}
            </div>

            <button
              type="button"
              className="btn btn-primary"
              style={{ height: '38px', fontSize: '13px', padding: '0 18px' }}
              disabled={isSavingFloor}
              onClick={() => handleApplyHideFloor(searchConfig)}
            >
              <Check size={14} />
              <span>{isSavingFloor ? 'Applying...' : 'Save & Apply'}</span>
            </button>
          </div>

          <div style={{ fontSize: '12.5px', color: 'var(--text-muted)', marginTop: '12px', lineHeight: 1.5 }}>
            On save, every job entry whose stated or estimated max total LPA (including role/experience baseline) is below this value is hidden from <strong>Total Records, Matches, Ignored, Excluded, Tracker, Dashboard &amp; Alerts</strong> for this user (nothing is deleted from the database). Only jobs with no estimate at all stay visible.
          </div>

          {dashboardData && (
            <div className="grid-cols-4" style={{ marginTop: '18px', textAlign: 'center', gap: '12px' }}>
              <div style={{ background: 'var(--bg-card-subtle)', padding: '12px', borderRadius: 'var(--radius-sm)', border: '1px solid var(--border-default)' }}>
                <div style={{ fontSize: '20px', fontWeight: 800, color: '#f8fafc' }}>{dashboardData.total_jobs ?? 0}</div>
                <div style={{ fontSize: '11.5px', color: 'var(--text-muted)', marginTop: '2px' }}>Visible Total Records</div>
                {(dashboardData.hidden_low_ctc_count > 0 || dashboardData.max_display_job_age_days > 0) && (
                  <div style={{ fontSize: '10.5px', color: 'var(--text-dim)', marginTop: '3px' }}>
                    {dashboardData.max_display_job_age_days > 0 ? `≤${dashboardData.max_display_job_age_days}d window` : 'All dates'}
                    {dashboardData.hidden_low_ctc_count > 0 ? ` · ${dashboardData.hidden_low_ctc_count} hidden < ₹${hideFloorVal}L` : ''}
                  </div>
                )}
              </div>
              <div style={{ background: 'var(--bg-card-subtle)', padding: '12px', borderRadius: 'var(--radius-sm)', border: '1px solid var(--border-default)' }}>
                <div style={{ fontSize: '20px', fontWeight: 800, color: '#34d399' }}>{dashboardData.eligible_count ?? 0}</div>
                <div style={{ fontSize: '11.5px', color: 'var(--text-muted)', marginTop: '2px' }}>Visible Matches</div>
              </div>
              <div style={{ background: 'var(--bg-card-subtle)', padding: '12px', borderRadius: 'var(--radius-sm)', border: '1px solid var(--border-default)' }}>
                <div style={{ fontSize: '20px', fontWeight: 800, color: '#fbbf24' }}>{dashboardData.ignored_count ?? 0}</div>
                <div style={{ fontSize: '11.5px', color: 'var(--text-muted)', marginTop: '2px' }}>Visible Ignored</div>
              </div>
              <div style={{ background: 'var(--bg-card-subtle)', padding: '12px', borderRadius: 'var(--radius-sm)', border: '1px solid var(--border-default)' }}>
                <div style={{ fontSize: '20px', fontWeight: 800, color: '#38bdf8' }}>{dashboardData.insufficient_jd_count ?? 0}</div>
                <div style={{ fontSize: '11.5px', color: 'var(--text-muted)', marginTop: '2px' }}>Insufficient JD</div>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Sub-View 1: Automation Scheduler */}
      {activeSubTab === 'scheduler' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
          
          <div className="card-box" style={{ padding: '24px' }}>
            <div className="card-box-header" style={{ marginBottom: '18px' }}>
              <div>
                <div className="card-box-title" style={{ fontSize: '18px' }}>
                  <Clock size={20} color="var(--accent-primary)" />
                  <span>Automated Discovery Schedule</span>
                  {schedulerStatus && (
                    <span className={schedulerStatus.enabled ? "scheduler-badge-active" : "scheduler-badge-disabled"} style={{ marginLeft: '12px', fontSize: '12px' }}>
                      {schedulerStatus.enabled && <span className="pulse-dot" />}
                      <span>{schedulerStatus.enabled ? `Active · ${schedulerStatus.interval_display}` : 'Disabled'}</span>
                    </span>
                  )}
                </div>
                <div className="card-box-subtitle" style={{ fontSize: '13.5px', marginTop: '4px' }}>
                  Periodic background job retrieval, deduplication, strict matching, and strong match notification dispatch
                </div>
              </div>

              <div style={{ display: 'flex', gap: '12px', flexWrap: 'wrap' }}>
                <button 
                  className="btn btn-primary"
                  onClick={handleRunNow}
                  disabled={isTriggeringScan}
                  style={{ height: '38px', fontSize: '13px' }}
                >
                  <Play size={14} />
                  <span>{isTriggeringScan ? 'Scanning...' : 'Run Scan Now'}</span>
                </button>
                <button 
                  className="btn btn-outline"
                  onClick={handleGenerateDigest}
                  disabled={isGeneratingDigest}
                  style={{ height: '38px', fontSize: '13px' }}
                >
                  <Sparkles size={14} />
                  <span>{isGeneratingDigest ? 'Compiling...' : 'Generate Daily Digest'}</span>
                </button>
              </div>
            </div>

            {/* Scheduler Controls */}
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: '18px', paddingTop: '18px', borderTop: '1px solid var(--border-subtle)' }}>
              
              {/* Interval Selector */}
              <div style={{ background: 'var(--bg-card-subtle)', padding: '16px', borderRadius: 'var(--radius-sm)', border: '1px solid var(--border-default)' }}>
                <label style={{ fontSize: '12.5px', fontWeight: 800, color: 'var(--text-muted)', textTransform: 'uppercase', marginBottom: '8px', display: 'block', letterSpacing: '0.04em' }}>
                  Discovery Interval
                </label>
                <select
                  className="form-select"
                  style={{ width: '100%', marginBottom: '8px', fontSize: '13.5px', padding: '9px 12px' }}
                  value={schedulerStatus?.interval_minutes || 180}
                  onChange={(e) => handleUpdateScheduler(e.target.value, undefined)}
                  disabled={isUpdatingScheduler}
                >
                  <option value={30}>Every 30 minutes</option>
                  <option value={60}>Every 1 hour</option>
                  <option value={180}>Every 3 hours (Default)</option>
                  <option value={1440}>Daily (24 hours)</option>
                </select>
                <div style={{ fontSize: '12px', color: 'var(--text-dim)', lineHeight: 1.5 }}>
                  Automatically polls active sources within safe rate limits.
                </div>
              </div>

              {/* Enable / Disable Switch */}
              <div style={{ background: 'var(--bg-card-subtle)', padding: '16px', borderRadius: 'var(--radius-sm)', border: '1px solid var(--border-default)', display: 'flex', flexDirection: 'column', justifyContent: 'space-between' }}>
                <div>
                  <div style={{ fontSize: '12.5px', fontWeight: 800, color: 'var(--text-muted)', textTransform: 'uppercase', marginBottom: '6px', letterSpacing: '0.04em' }}>
                    Background Automation State
                  </div>
                  <div style={{ fontSize: '14px', color: '#f8fafc', fontWeight: 700 }}>
                    {schedulerStatus?.enabled ? 'Periodic Discovery Active' : 'Scheduler Paused'}
                  </div>
                </div>
                <button
                  className={`btn btn-small ${schedulerStatus?.enabled ? 'btn-secondary' : 'btn-primary'}`}
                  style={{ alignSelf: 'flex-start', marginTop: '14px', height: '34px', fontSize: '12.5px' }}
                  onClick={() => handleUpdateScheduler(undefined, !schedulerStatus?.enabled)}
                  disabled={isUpdatingScheduler}
                >
                  <Power size={13} />
                  <span>{schedulerStatus?.enabled ? 'Pause Scheduler' : 'Enable Scheduler'}</span>
                </button>
              </div>

              {/* Next / Last Run Telemetry */}
              <div style={{ background: 'var(--bg-card-subtle)', padding: '16px', borderRadius: 'var(--radius-sm)', border: '1px solid var(--border-default)' }}>
                <div style={{ fontSize: '12.5px', fontWeight: 800, color: 'var(--text-muted)', textTransform: 'uppercase', marginBottom: '8px', letterSpacing: '0.04em' }}>
                  Execution Telemetry
                </div>
                <div style={{ fontSize: '13px', color: 'var(--text-muted)', display: 'flex', flexDirection: 'column', gap: '6px' }}>
                  <div>
                    Last Run: <span style={{ color: '#cbd5e1', fontWeight: 700, fontFamily: 'var(--font-mono)' }}>{schedulerStatus?.last_run_at ? schedulerStatus.last_run_at.substring(0, 19).replace('T', ' ') : 'None yet'}</span>
                  </div>
                  <div>
                    Next Run: <span style={{ color: '#38bdf8', fontWeight: 700, fontFamily: 'var(--font-mono)' }}>{schedulerStatus?.next_run_at ? schedulerStatus.next_run_at.substring(0, 19).replace('T', ' ') : 'Paused'}</span>
                  </div>
                  <div>
                    Last Scan: <span style={{ color: '#34d399', fontWeight: 700 }}>{schedulerStatus?.last_run_stats?.discovered || 0} found · {schedulerStatus?.last_run_stats?.eligible || 0} eligible</span>
                  </div>
                  {onNavigateTab && (
                    <button
                      type="button"
                      className="btn btn-outline btn-small"
                      style={{ marginTop: '6px', alignSelf: 'flex-start', fontSize: '12px', padding: '4px 10px' }}
                      onClick={() => onNavigateTab('discovery', { subTab: 'history' })}
                    >
                      <span>View Scan History &amp; Logs</span>
                      <ChevronRight size={13} />
                    </button>
                  )}
                </div>
              </div>

            </div>

            {/* Daily Digest Briefing Preview */}
            {dailyDigest && (
              <div style={{ marginTop: '20px', padding: '18px 22px', background: 'linear-gradient(135deg, rgba(99, 102, 241, 0.15), rgba(168, 85, 247, 0.1))', border: '1px solid rgba(129, 140, 248, 0.35)', borderRadius: 'var(--radius-md)' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '14px' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '10px', fontWeight: 800, color: '#fff', fontSize: '15px' }}>
                    <Sparkles size={18} color="#818cf8" />
                    <span>Daily Job Search Digest — {dailyDigest.date}</span>
                  </div>
                  <span className="tag-badge" style={{ background: 'rgba(99, 102, 241, 0.25)', color: '#c7d2fe', fontSize: '11px', padding: '3px 10px' }}>
                    Generated Just Now
                  </span>
                </div>

                <div className="grid-cols-4" style={{ marginBottom: '16px', textAlign: 'center', gap: '12px' }}>
                  <div style={{ background: 'rgba(0,0,0,0.25)', padding: '12px', borderRadius: '6px' }}>
                    <div style={{ fontSize: '20px', fontWeight: 800, color: '#f8fafc' }}>{dailyDigest.total_jobs_tracked}</div>
                    <div style={{ fontSize: '11px', color: 'var(--text-muted)', marginTop: '2px' }}>Jobs Tracked</div>
                  </div>
                  <div style={{ background: 'rgba(0,0,0,0.25)', padding: '12px', borderRadius: '6px' }}>
                    <div style={{ fontSize: '20px', fontWeight: 800, color: '#38bdf8' }}>{dailyDigest.total_eligible_matches}</div>
                    <div style={{ fontSize: '11px', color: 'var(--text-muted)', marginTop: '2px' }}>Eligible Matches</div>
                  </div>
                  <div style={{ background: 'rgba(0,0,0,0.25)', padding: '12px', borderRadius: '6px' }}>
                    <div style={{ fontSize: '20px', fontWeight: 800, color: '#34d399' }}>{dailyDigest.strong_matches_count}</div>
                    <div style={{ fontSize: '11px', color: 'var(--text-muted)', marginTop: '2px' }}>Strong (80%+)</div>
                  </div>
                  <div style={{ background: 'rgba(0,0,0,0.25)', padding: '12px', borderRadius: '6px' }}>
                    <div style={{ fontSize: '20px', fontWeight: 800, color: dailyDigest.overdue_followups_count > 0 ? '#f87171' : '#cbd5e1' }}>
                      {dailyDigest.overdue_followups_count}
                    </div>
                    <div style={{ fontSize: '11px', color: 'var(--text-muted)', marginTop: '2px' }}>Follow-ups Due</div>
                  </div>
                </div>

                {dailyDigest.top_matches && dailyDigest.top_matches.length > 0 && (
                  <div>
                    <div style={{ fontSize: '12px', fontWeight: 800, color: 'var(--text-dim)', textTransform: 'uppercase', marginBottom: '8px', letterSpacing: '0.04em' }}>
                      Top High-Scoring Matches
                    </div>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                      {dailyDigest.top_matches.map(m => (
                        <div key={m.job_id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '8px 12px', background: 'rgba(0,0,0,0.2)', borderRadius: '6px', fontSize: '13px' }}>
                          <div>
                            <span style={{ fontWeight: 700, color: '#f8fafc' }}>{m.title}</span> at <span style={{ color: 'var(--text-muted)' }}>{m.company}</span>
                          </div>
                          <span className="tag-badge" style={{ background: 'rgba(16, 185, 129, 0.15)', color: '#34d399', fontWeight: 800 }}>
                            {m.score}% Match
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>

        </div>
      )}

      {/* Sub-View 2: Job Source Adapters */}
      {activeSubTab === 'sources' && (
        <div className="card-box" style={{ padding: '24px' }}>
          <div className="card-box-header" style={{ marginBottom: '18px' }}>
            <div>
              <div className="card-box-title" style={{ fontSize: '18px' }}>
                <Settings2 size={20} color="var(--accent-primary)" />
                <span>Job Source Adapters Health & Status</span>
              </div>
              <div className="card-box-subtitle" style={{ fontSize: '13.5px', marginTop: '4px' }}>
                Live adapter configurations, scraping modes, and discovery yield counts
              </div>
            </div>
            <button className="btn btn-secondary btn-small" onClick={onRefreshSources} style={{ height: '36px' }}>
              <RotateCcw size={13} />
              <span>Refresh Status</span>
            </button>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))', gap: '14px' }}>
            {(!sources || sources.length === 0) ? (
              <div style={{ color: 'var(--text-muted)', fontSize: '14px', padding: '20px' }}>Loading source adapters...</div>
            ) : (
              sources.map((s) => {
                const portalId = s.source_name || s.name;
                const isBlocked = s.last_error && (
                  s.last_error.includes('bot protection') ||
                  s.last_error.includes('Cloudflare') ||
                  s.last_error.includes('browser visit') ||
                  s.last_error.includes('browser exploration')
                );
                const needsSetup = s.granular_status === 'CONFIG_MISSING';
                const enabledSet = new Set(searchConfig?.enabled_sources || []);
                const isEnabled = s.source_name ? Boolean(s.enabled) : enabledSet.has(portalId);

                return (
                  <div 
                    key={portalId}
                    style={{ 
                      display: 'flex', 
                      justifyContent: 'space-between', 
                      alignItems: 'center',
                      padding: '16px 18px',
                      background: 'var(--bg-card-subtle)',
                      border: '1px solid var(--border-default)',
                      borderRadius: 'var(--radius-md)',
                      gap: '14px'
                    }}
                  >
                    <div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                        <span style={{ fontWeight: 800, color: '#f8fafc', fontSize: '15px' }}>{s.display_name}</span>
                        <span 
                          className={`tag-badge ${
                            needsSetup ? 'tag-skill-candidate' : (isBlocked ? 'tag-skill-missing' : (isEnabled ? 'tag-skill-match' : 'tag-skill-candidate'))
                          }`}
                          style={{ fontSize: '11px', padding: '2px 8px' }}
                        >
                          {needsSetup ? 'Setup Required' : (isBlocked ? 'Browser Required' : (isEnabled ? 'Enabled' : 'Disabled'))}
                        </span>
                      </div>
                      <div style={{ fontSize: '13px', color: 'var(--text-muted)', marginTop: '4px' }}>
                        Mode: <span style={{ fontFamily: 'var(--font-mono)', color: '#38bdf8' }}>{s.tier_label || s.mode}</span> · Found: <strong style={{ color: '#fff' }}>{s.total_jobs_found ?? s.items_found ?? 0}</strong>
                      </div>
                      {s.last_error && (
                        <div style={{ fontSize: '12px', color: '#f87171', marginTop: '6px', lineHeight: 1.4 }}>
                          {s.last_error.slice(0, 110)}...
                        </div>
                      )}
                    </div>

                    <div style={{ display: 'flex', flexDirection: 'column', gap: '6px', alignItems: 'flex-end' }}>
                      <button
                        className={`btn btn-small ${isEnabled ? 'btn-secondary' : 'btn-outline'}`}
                        onClick={() => onToggleSource(portalId, !isEnabled)}
                        style={{ height: '32px', fontSize: '12px' }}
                      >
                        <Power size={13} />
                        <span>{isEnabled ? 'Disable' : 'Enable'}</span>
                      </button>
                      {s.integration_id && (
                        <button
                          type="button"
                          className="btn btn-outline btn-small"
                          style={{ fontSize: '11px', padding: '2px 8px', height: '26px', color: '#7dd3fc' }}
                          onClick={() => {
                            setHighlightIntegrationId(s.integration_id);
                            setActiveSubTab('integrations');
                          }}
                        >
                          Configure →
                        </button>
                      )}
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>
      )}

      {/* Sub-View 3: Per-User Portal Integrations & Encrypted Credentials */}
      {activeSubTab === 'integrations' && (
        <PortalIntegrationsPanel
          highlightIntegrationId={highlightIntegrationId}
          onShowToast={onShowToast}
          candidateName={candidate?.name || ''}
        />
      )}

      {/* Sub-View 4: Engine Rules & Invariants */}
      {activeSubTab === 'invariants' && (
        <div className="card-box" style={{ padding: '24px' }}>
          <div className="card-box-header" style={{ marginBottom: '18px' }}>
            <div>
              <div className="card-box-title" style={{ fontSize: '18px' }}>
                <ShieldCheck size={20} color="var(--success)" />
                <span>Matching Rules & Quality Guarantees</span>
              </div>
              <div className="card-box-subtitle" style={{ fontSize: '13.5px', marginTop: '4px' }}>
                Core rules enforced automatically on every discovered and imported job listing
              </div>
            </div>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))', gap: '16px', fontSize: '13.5px', color: '#cbd5e1', lineHeight: '1.65' }}>
            <div style={{ padding: '18px', background: 'var(--bg-card-subtle)', borderRadius: 'var(--radius-md)', border: '1px solid var(--border-default)' }}>
              <div style={{ fontWeight: 800, color: '#38bdf8', marginBottom: '8px', display: 'flex', alignItems: 'center', gap: '8px', fontSize: '15px' }}>
                <CheckCircle size={16} />
                <span>Invariant 1 — Strict Hard Skill Gate</span>
              </div>
              At least one technical skill recognized from the candidate's verified profile must explicitly exist in the job description or requirements. Semantic guesswork or loose hallucinated overlap is completely prohibited.
            </div>

            <div style={{ padding: '18px', background: 'var(--bg-card-subtle)', borderRadius: 'var(--radius-md)', border: '1px solid var(--border-default)' }}>
              <div style={{ fontWeight: 800, color: '#c084fc', marginBottom: '8px', display: 'flex', alignItems: 'center', gap: '8px', fontSize: '15px' }}>
                <CheckCircle size={16} />
                <span>Invariant 2 — Experience Range Gate</span>
              </div>
              The candidate's verified experience must fall within the stated JD experience boundaries. Skill-specific requirements never fallback to total experience, preventing junior-for-lead mismatches.
            </div>

            <div style={{ padding: '18px', background: 'var(--bg-card-subtle)', borderRadius: 'var(--radius-md)', border: '1px solid var(--border-default)' }}>
              <div style={{ fontWeight: 800, color: '#34d399', marginBottom: '8px', display: 'flex', alignItems: 'center', gap: '8px', fontSize: '15px' }}>
                <CheckCircle size={16} />
                <span>Invariant 3 — Zero Fabrication Guarantee</span>
              </div>
              Tailoring prompts and generation routines emphasize and re-order genuine experience points. They never invent employers, fake technologies, dates, degrees, or quantitative metrics.
            </div>

            <div style={{ padding: '18px', background: 'var(--bg-card-subtle)', borderRadius: 'var(--radius-md)', border: '1px solid var(--border-default)' }}>
              <div style={{ fontWeight: 800, color: '#fbbf24', marginBottom: '8px', display: 'flex', alignItems: 'center', gap: '8px', fontSize: '15px' }}>
                <CheckCircle size={16} />
                <span>Invariant 4 — India Mandatory Location Scope</span>
              </div>
              All jobs must be based in India or explicitly offer Remote within India. Foreign on-site roles are automatically rejected before entering the evaluation pipeline.
            </div>
          </div>
        </div>
      )}

    </div>
  );
}
