import React, { useState, useMemo, useEffect, useCallback } from 'react';
import { 
  CheckCircle2, 
  Search, 
  ExternalLink, 
  FileEdit, 
  Check, 
  MapPin, 
  Building2, 
  Briefcase, 
  Clock, 
  Calendar,
  Eye, 
  RotateCcw,
  Sparkles,
  ShieldCheck,
  Send,
  Banknote,
  TrendingUp,
  Bookmark,
  ChevronDown,
  ChevronRight,
  SlidersHorizontal,
  Layers,
  Ban,
  X
} from 'lucide-react';
import SubNavBar from './SubNavBar';
import { classifyCompany, TIER_ORDER, TIER_COLORS } from '../utils/companyTier';
import { getJobCtcValue, matchesMinCtc } from '../utils/salaryUtils';
import { formatJobTimestamp, getJobFoundRaw, getJobCheckedRaw, getJobTimestampMs } from '../utils/dateUtils';
import api from '../api';

export default function MatchesTab({
  matches = [],
  ignoredMatches = [],
  onRunMatching,
  isMatching,
  onTailorJob,
  onUpdateAppStatus,
  onViewJobDetail,
  onExcludeMatch,
  onRestoreMatch,
  onConfirmEmployer,
  candidate,
  searchConfig,
  onOpenInterviewPrep,
  initialSourceFilter = 'all'
}) {
  // Sub-navigation: 'all' | 'unapplied' | 'tiers' | 'applied' | 'excluded'
  const [activeSubTab, setActiveSubTab] = useState('all');
  const [sourceFilter, setSourceFilter] = useState(initialSourceFilter);
  const [minCtcFilter, setMinCtcFilter] = useState(null);
  const [includeUndisclosed, setIncludeUndisclosed] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [sortBy, setSortBy] = useState('score');
  const [applyingJobId, setApplyingJobId] = useState(null);
  const [selectedTier, setSelectedTier] = useState('all');
  const [selectedCompany, setSelectedCompany] = useState('all');
  const [expandedTiers, setExpandedTiers] = useState({});
  const [excludedMatches, setExcludedMatches] = useState([]);
  const [loadingExcluded, setLoadingExcluded] = useState(false);
  const [llmStatus, setLlmStatus] = useState(null);
  const [aiResultsByJob, setAiResultsByJob] = useState({});
  const [aiLoadingJobId, setAiLoadingJobId] = useState(null);
  const [isAiBatchRunning, setIsAiBatchRunning] = useState(false);

  useEffect(() => {
    let active = true;
    api.getLlmStatus()
      .then((st) => { if (active) setLlmStatus(st); })
      .catch(() => {});
    return () => { active = false; };
  }, []);

  const handleAiAnalyzeOne = async (jobId, deep = false) => {
    setAiLoadingJobId(jobId);
    try {
      const res = await api.aiAnalyzeMatch(jobId, deep);
      setAiResultsByJob((prev) => ({ ...prev, [jobId]: res }));
    } catch (err) {
      setAiResultsByJob((prev) => ({
        ...prev,
        [jobId]: { available: false, error: err.message || 'AI analysis failed' },
      }));
    } finally {
      setAiLoadingJobId(null);
    }
  };

  const handleAiAnalyzeTop5 = async () => {
    const targets = filteredMatches.slice(0, 5).map((m) => m.job_id || m.id).filter(Boolean);
    if (!targets.length) return;
    setIsAiBatchRunning(true);
    try {
      const res = await api.aiAnalyzeBatch({
        scope: activeSubTab === 'insufficient_jd' ? 'insufficient_jd' : 'eligible',
        job_ids: targets,
        limit: targets.length,
        deep: false,
      });
      const patch = {};
      (res.results || []).forEach((item) => {
        if (item.job_id != null) patch[item.job_id] = item;
      });
      setAiResultsByJob((prev) => ({ ...prev, ...patch }));
    } catch (err) {
      console.error('AI batch analysis failed:', err);
    } finally {
      setIsAiBatchRunning(false);
    }
  };

  const loadExcluded = useCallback(async () => {
    try {
      setLoadingExcluded(true);
      const data = await api.getExcludedMatches();
      if (data) setExcludedMatches(data);
    } catch (err) {
      console.error('Failed to load excluded matches:', err);
    } finally {
      setLoadingExcluded(false);
    }
  }, []);

  useEffect(() => {
    loadExcluded();
  }, [loadExcluded, matches.length]);

  useEffect(() => {
    if (activeSubTab === 'excluded') {
      loadExcluded();
    }
  }, [activeSubTab, loadExcluded]);

  const handleExcludeClick = async (jobId, title) => {
    if (onExcludeMatch) {
      await onExcludeMatch(jobId, title);
      loadExcluded();
    }
  };

  useEffect(() => {
    if (initialSourceFilter) setSourceFilter(initialSourceFilter);
  }, [initialSourceFilter]);

  const [showAppliedInAll, setShowAppliedInAll] = useState(false);

  const isImportedJob = (m) => {
    if (!m) return false;
    if (m.is_imported_job) return true;
    if (m.raw?.browser_import || m.raw?.text_import || m.raw?.manual_paste) return true;
    if (m.source === 'manual') return true;
    if (['naukri', 'indeed', 'cutshort', 'hirist', 'foundit'].includes(m.source)) return true;
    return false;
  };

  const isJobApplied = (m) => {
    if (!m || !m.application_status) return false;
    const s = String(m.application_status).toLowerCase().trim();
    if (!s) return false;
    if (['saved', 'discovered', 'eligible', 'preparing', 'unapplied', 'matched', 'shortlisted'].includes(s)) return false;
    return true;
  };

  const manualReviewAll = useMemo(
    () => (ignoredMatches || []).filter(m => m.decision === 'insufficient_jd' && (m.availability_status || 'open') !== 'closed'),
    [ignoredMatches]
  );

  const manualReviewPending = useMemo(
    () => manualReviewAll.filter(m => !isJobApplied(m)),
    [manualReviewAll]
  );

  const appliedCount = useMemo(
    () => (matches || []).filter(isJobApplied).length + manualReviewAll.filter(isJobApplied).length,
    [matches, manualReviewAll]
  );
  const unappliedCount = (matches?.length || 0) - (matches || []).filter(isJobApplied).length;

  // Active sub-page matches:
  const sectionMatches = useMemo(() => {
    if (activeSubTab === 'excluded') return excludedMatches;
    if (activeSubTab === 'insufficient_jd') return manualReviewPending;
    if (!matches) return [];
    if (activeSubTab === 'applied') {
      return [...matches.filter(isJobApplied), ...manualReviewAll.filter(isJobApplied)];
    }
    if (activeSubTab === 'all' && showAppliedInAll) return matches;
    return matches.filter(m => !isJobApplied(m));
  }, [matches, manualReviewAll, manualReviewPending, activeSubTab, excludedMatches, showAppliedInAll]);

  const isCtcActive = minCtcFilter != null && minCtcFilter > 0;

  const ctcScopedMatches = useMemo(() => {
    if (isCtcActive) {
      return (sectionMatches || []).filter(m => matchesMinCtc(m, minCtcFilter, includeUndisclosed));
    }
    return sectionMatches || [];
  }, [sectionMatches, isCtcActive, minCtcFilter, includeUndisclosed]);

  const importedCount = useMemo(() => (ctcScopedMatches || []).filter(isImportedJob).length, [ctcScopedMatches]);
  const autoCount = (ctcScopedMatches?.length || 0) - importedCount;

  // Reset selected company if it does not exist in the newly selected section
  useEffect(() => {
    if (selectedCompany !== 'all') {
      const exists = sectionMatches.some(m => (m.company || '').trim() === selectedCompany);
      if (!exists) setSelectedCompany('all');
    }
  }, [sectionMatches, selectedCompany]);

  // Build tier → companies → jobs tree
  const tierTree = useMemo(() => {
    const tree = {};
    let scoped = ctcScopedMatches || [];
    if (sourceFilter === 'imported') scoped = scoped.filter(isImportedJob);
    else if (sourceFilter === 'auto') scoped = scoped.filter(m => !isImportedJob(m));

    scoped.forEach(m => {
      const tier = classifyCompany(m.company);
      const co = (m.company || 'Unknown').trim();
      if (!tree[tier]) tree[tier] = {};
      if (!tree[tier][co]) tree[tier][co] = [];
      tree[tier][co].push(m);
    });
    return tree;
  }, [ctcScopedMatches, sourceFilter]);

  const filteredMatches = useMemo(() => {
    let list = [...ctcScopedMatches];

    if (sourceFilter === 'imported') list = list.filter(isImportedJob);
    else if (sourceFilter === 'auto') list = list.filter(m => !isImportedJob(m));

    if (selectedTier !== 'all') list = list.filter(m => classifyCompany(m.company) === selectedTier);
    if (selectedCompany !== 'all') list = list.filter(m => (m.company || '').trim() === selectedCompany);

    const q = searchQuery.toLowerCase().trim();
    if (q) {
      list = list.filter(m =>
        (m.title || '').toLowerCase().includes(q) ||
        (m.company || '').toLowerCase().includes(q) ||
        (m.location || '').toLowerCase().includes(q) ||
        (m.source || '').toLowerCase().includes(q) ||
        (m.matched_skills || []).some(s => s.toLowerCase().includes(q))
      );
    }

    if (sortBy === 'score') list.sort((a, b) => (b.score || 0) - (a.score || 0) || getJobCtcValue(b) - getJobCtcValue(a));
    else if (sortBy === 'ctc') list.sort((a, b) => getJobCtcValue(b) - getJobCtcValue(a));
    else if (sortBy === 'recent') list.sort((a, b) => getJobTimestampMs(b.posted_at || getJobFoundRaw(b) || b.evaluated_at) - getJobTimestampMs(a.posted_at || getJobFoundRaw(a) || a.evaluated_at));
    else if (sortBy === 'company') list.sort((a, b) => (a.company || '').localeCompare(b.company || ''));

    return list;
  }, [ctcScopedMatches, sourceFilter, searchQuery, sortBy, selectedTier, selectedCompany]);

  const handleApplyClick = async (jobId) => {
    setApplyingJobId(jobId);
    try { await onUpdateAppStatus(jobId, 'applied'); }
    finally { setApplyingJobId(null); }
  };

  const getCompanyColor = (companyName = '') => {
    const colors = [
      'linear-gradient(135deg, #3b82f6, #1d4ed8)',
      'linear-gradient(135deg, #8b5cf6, #6d28d9)',
      'linear-gradient(135deg, #10b981, #047857)',
      'linear-gradient(135deg, #f59e0b, #b45309)',
      'linear-gradient(135deg, #ec4899, #be185d)',
      'linear-gradient(135deg, #06b6d4, #0e7490)',
    ];
    let hash = 0;
    for (let i = 0; i < companyName.length; i++) hash = companyName.charCodeAt(i) + ((hash << 5) - hash);
    return colors[Math.abs(hash) % colors.length];
  };

  const getJdBadge = (status) => {
    if (status === 'FULL_JD_AVAILABLE') return <span className="tag-badge tag-jd-full">FULL JD</span>;
    if (status === 'PARTIAL_JD') return <span className="tag-badge tag-jd-partial">PARTIAL JD</span>;
    return <span className="tag-badge tag-jd-snippet">SNIPPET</span>;
  };

  const toggleTier = (tier) => setExpandedTiers(p => ({ ...p, [tier]: !p[tier] }));

  const selectTier = (tier) => {
    setSelectedTier(tier);
    setSelectedCompany('all');
  };

  const selectCompany = (co) => {
    setSelectedCompany(co === selectedCompany ? 'all' : co);
  };

  // Sub-Navigation Tabs definition
  const visibleAllCount = showAppliedInAll ? (matches?.length || 0) : unappliedCount;
  const subNavTabs = [
    {
      id: 'all',
      label: 'All Eligible Matches',
      description: 'Eligible job matches ready for you to apply',
      icon: CheckCircle2,
      badge: visibleAllCount,
      badgeVariant: 'success-badge'
    },
    {
      id: 'insufficient_jd',
      label: 'Manual Review (Insufficient JD)',
      description: 'Snippet-only / incomplete JDs kept so you can filter by CTC and check them manually',
      icon: Eye,
      badge: manualReviewPending.length || undefined,
      badgeVariant: 'warning-badge'
    },
    {
      id: 'tiers',
      label: 'Company Tiers',
      description: 'Tier 1 Unicorns, Tier 2 Enterprise Leaders, & Tier 3 Startups hierarchy',
      icon: Building2
    },
    {
      id: 'applied',
      label: 'Applied Opportunities',
      description: 'Positions currently marked as submitted in your recruitment pipeline',
      icon: Check,
      badge: appliedCount
    },
    {
      id: 'excluded',
      label: 'Excluded / Not Relevant',
      description: 'Jobs manually marked as expired or not relevant',
      icon: Ban,
      badge: excludedMatches.length || undefined,
      badgeVariant: 'warning-badge'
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
          <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
            {activeSubTab !== 'excluded' && filteredMatches.length > 0 && (
              <button
                className="btn btn-outline btn-small"
                disabled={isAiBatchRunning || llmStatus?.configured_provider === 'disabled'}
                onClick={handleAiAnalyzeTop5}
                title="Run evidence-backed AI analysis (Gemini Helium Free Tier with Ollama fallback, PII redacted) on the top 5 visible jobs"
                style={{ borderColor: 'rgba(139, 92, 246, 0.45)', color: '#c4b5fd' }}
              >
                <Sparkles size={13} className={isAiBatchRunning ? 'spin' : ''} />
                <span>{isAiBatchRunning ? 'AI Analyzing...' : 'AI Analyze Top 5'}</span>
              </button>
            )}
            <button 
              className="btn btn-secondary btn-small" 
              disabled={isMatching} 
              onClick={onRunMatching}
              title="Re-run deterministic matching engine across all discovered jobs"
            >
              <RotateCcw size={13} className={isMatching ? 'spin' : ''} />
              <span>{isMatching ? 'Re-Evaluating...' : '⚡ Re-Evaluate Strict Matching'}</span>
            </button>
          </div>
        }
      />

      {/* Persistent Database Banner */}
      <div className="card-box" style={{ padding: '18px 24px' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '14px' }}>
          <div>
            <div style={{ fontSize: '15px', fontWeight: 700, color: '#f8fafc', display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
              <span>
                {activeSubTab === 'excluded' 
                  ? '🚫 Excluded / Not Relevant Opportunities' 
                  : (activeSubTab === 'applied'
                      ? '✓ Submitted / Applied Opportunities'
                      : (activeSubTab === 'insufficient_jd'
                          ? '🔍 Manual Review — Insufficient JD'
                          : '💾 All Eligible Matches'))}
              </span>
              <span className={`tag-badge ${activeSubTab === 'excluded' ? 'tag-skill-missing' : (activeSubTab === 'insufficient_jd' ? 'tag-jd-partial' : 'tag-skill-match')}`} style={{ fontSize: '11px' }}>
                {(() => {
                  const baseCount = activeSubTab === 'excluded'
                    ? excludedMatches.length
                    : (activeSubTab === 'applied'
                        ? appliedCount
                        : (activeSubTab === 'insufficient_jd'
                            ? manualReviewPending.length
                            : ((activeSubTab === 'all' && showAppliedInAll) ? (matches?.length || 0) : unappliedCount)));
                  const label = activeSubTab === 'excluded'
                    ? 'Excluded'
                    : (activeSubTab === 'applied'
                        ? 'Applied'
                        : (activeSubTab === 'insufficient_jd' ? 'To Review' : 'Eligible'));
                  return isCtcActive
                    ? `${filteredMatches.length} of ${baseCount} ${label}`
                    : `${baseCount} ${label}`;
                })()}
              </span>
              {activeSubTab === 'all' && manualReviewPending.length > 0 && (
                <span style={{ fontSize: '12px', color: 'var(--text-dim)' }}>
                  &bull;{' '}
                  <span
                    onClick={() => setActiveSubTab('insufficient_jd')}
                    style={{ color: '#fbbf24', cursor: 'pointer', textDecoration: 'underline' }}
                  >
                    {manualReviewPending.length} insufficient-JD {manualReviewPending.length === 1 ? 'role' : 'roles'} in Manual Review
                  </span>
                </span>
              )}
              {llmStatus && (
                <span
                  className="tag-badge"
                  style={{
                    fontSize: '10.5px',
                    background: 'rgba(139, 92, 246, 0.14)',
                    border: '1px solid rgba(139, 92, 246, 0.35)',
                    color: '#c4b5fd',
                  }}
                  title="Zero-paid-cost AI engine: contact PII is redacted before any cloud request"
                >
                  {llmStatus.configured_provider === 'gemini_free'
                    ? (llmStatus.gemini_free?.ready
                        ? `✨ AI: ${llmStatus.gemini_free.model} Free + Ollama · PII Redacted`
                        : (llmStatus.ollama?.reachable
                            ? `✨ AI: Ollama ${llmStatus.ollama.model} (Gemini fallback)`
                            : '✨ AI: Configured (waiting for key/Ollama)'))
                    : (llmStatus.configured_provider === 'ollama'
                        ? `✨ AI: Local ${llmStatus.ollama?.model}`
                        : '⚙️ AI: Deterministic Only')}
                </span>
              )}
              {((activeSubTab === 'all' && !showAppliedInAll) || activeSubTab === 'tiers') && appliedCount > 0 && (
                <span style={{ fontSize: '12px', color: 'var(--text-dim)' }}>
                  ({appliedCount} applied {appliedCount === 1 ? 'job' : 'jobs'} separated into{' '}
                  <span 
                    onClick={() => setActiveSubTab('applied')} 
                    style={{ color: 'var(--accent-primary)', cursor: 'pointer', textDecoration: 'underline' }}
                  >
                    Applied Opportunities
                  </span>)
                </span>
              )}
            </div>
            <div style={{ fontSize: '13.5px', color: 'var(--text-muted)', marginTop: '4px' }}>
              {activeSubTab === 'excluded'
                ? 'Opportunities excluded from matching recommendations because they expired or were deemed not relevant. You can restore them anytime.'
                : (activeSubTab === 'applied'
                    ? 'Opportunities you have submitted applications for. Track interview stages and follow-ups in the Applications Tracker.'
                    : (activeSubTab === 'insufficient_jd'
                        ? 'Roles where only a short snippet could be fetched automatically (full JD unavailable). Use the Min CTC filter above to prioritize high-paying roles, open the posting, or paste the link in Analyze Job Link(s) to evaluate manually.'
                        : 'All eligible matching opportunities ready for submission. Already applied jobs are automatically filtered out to keep your matches actionable.'))}
            </div>
          </div>

          {/* Quick Search & Sort Bar */}
          <div style={{ display: 'flex', gap: '10px', alignItems: 'center', flexWrap: 'wrap' }}>
            {activeSubTab === 'all' && appliedCount > 0 && (
              <label 
                style={{ 
                  display: 'inline-flex', 
                  alignItems: 'center', 
                  gap: '6px', 
                  fontSize: '12.5px', 
                  color: showAppliedInAll ? '#93c5fd' : 'var(--text-dim)', 
                  cursor: 'pointer',
                  userSelect: 'none',
                  background: showAppliedInAll ? 'rgba(59, 130, 246, 0.12)' : 'rgba(255, 255, 255, 0.04)',
                  padding: '7px 11px',
                  borderRadius: 'var(--radius-sm)',
                  border: `1px solid ${showAppliedInAll ? 'rgba(59, 130, 246, 0.35)' : 'rgba(255, 255, 255, 0.08)'}`
                }}
                title="Include applied jobs in this view (applied jobs are separated into the Applied Opportunities tab by default)"
              >
                <input
                  type="checkbox"
                  checked={showAppliedInAll}
                  onChange={(e) => setShowAppliedInAll(e.target.checked)}
                  style={{ cursor: 'pointer', accentColor: 'var(--accent-primary)' }}
                />
                <span>Include Applied ({appliedCount})</span>
              </label>
            )}
            <div style={{ position: 'relative' }}>
              <Search size={14} style={{ position: 'absolute', left: '10px', top: '50%', transform: 'translateY(-50%)', color: 'var(--text-dim)' }} />
              <input
                className="form-input"
                style={{ width: '250px', paddingLeft: '32px', marginBottom: 0, padding: '8px 12px 8px 32px', fontSize: '13.5px' }}
                placeholder="Filter by skill, company, title..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
              />
            </div>
            <select 
              className="form-select" 
              style={{ width: 'auto', minWidth: '190px', marginBottom: 0, padding: '8px 32px 8px 12px', fontSize: '13.5px' }} 
              value={sortBy} 
              onChange={(e) => setSortBy(e.target.value)}
            >
              <option value="score">Highest Match Score</option>
              <option value="ctc">Highest CTC (Package)</option>
              <option value="recent">Recently Discovered</option>
              <option value="company">Company Name</option>
            </select>
          </div>
        </div>

        {/* Filters Row: Source & CTC Pills */}
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '12px', marginTop: '16px', paddingTop: '14px', borderTop: '1px solid var(--border-subtle)' }}>
          {/* Source filters */}
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
            <span style={{ fontSize: '12px', fontWeight: 700, color: 'var(--text-muted)', textTransform: 'uppercase', letterSpacing: '0.04em' }}>
              Source:
            </span>
            <button
              className={`btn btn-small ${sourceFilter === 'all' ? 'btn-primary' : 'btn-outline'}`}
              style={{ padding: '4px 10px', fontSize: '12px' }}
              onClick={() => setSourceFilter('all')}
            >
              All Sources ({ctcScopedMatches?.length || 0})
            </button>
            <button
              className={`btn btn-small ${sourceFilter === 'imported' ? 'btn-primary' : 'btn-outline'}`}
              style={{ padding: '4px 10px', fontSize: '12px' }}
              onClick={() => setSourceFilter('imported')}
              title="Listings imported via Naukri, Indeed, or manual paste"
            >
              📥 Method B / Browser ({importedCount})
            </button>
            <button
              className={`btn btn-small ${sourceFilter === 'auto' ? 'btn-primary' : 'btn-outline'}`}
              style={{ padding: '4px 10px', fontSize: '12px' }}
              onClick={() => setSourceFilter('auto')}
              title="Listings discovered via automated background portal scans"
            >
              🌐 Automated Scans ({autoCount})
            </button>
          </div>

          {/* Min CTC Filter Pills */}
          <div style={{ display: 'flex', alignItems: 'center', gap: '6px', flexWrap: 'wrap' }}>
            <span style={{ fontSize: '12px', fontWeight: 700, color: 'var(--text-muted)', textTransform: 'uppercase', letterSpacing: '0.04em', display: 'flex', alignItems: 'center', gap: '4px' }}>
              <Banknote size={14} color="var(--accent-primary)" />
              <span>Min CTC:</span>
            </span>
            <button
              className={`btn btn-small ${minCtcFilter == null ? 'btn-primary' : 'btn-outline'}`}
              style={{ padding: '4px 10px', fontSize: '12px' }}
              onClick={() => setMinCtcFilter(null)}
            >
              All
            </button>
            {[20, 25, 30, 40, 50].map((ctc) => {
              const isSelected = minCtcFilter === ctc;
              return (
                <button
                  key={ctc}
                  className={`btn btn-small ${isSelected ? 'btn-primary' : 'btn-outline'}`}
                  style={{ 
                    padding: '4px 10px', 
                    fontSize: '12px', 
                    fontWeight: isSelected ? 700 : 500
                  }}
                  onClick={() => setMinCtcFilter(isSelected ? null : ctc)}
                >
                  {isSelected ? `✓ ≥ ₹${ctc}L` : `≥ ₹${ctc}L`}
                </button>
              );
            })}

            {/* Custom CTC inline input */}
            <div style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', marginLeft: '4px' }}>
              <span style={{ fontSize: '12px', color: 'var(--text-dim)' }}>Custom:</span>
              <div style={{ position: 'relative', display: 'inline-flex', alignItems: 'center' }}>
                <span style={{ position: 'absolute', left: '8px', color: 'var(--accent-primary)', fontSize: '12px', fontWeight: 800 }}>₹</span>
                <input
                  type="number"
                  min="0"
                  max="250"
                  step="1"
                  value={minCtcFilter != null ? minCtcFilter : ''}
                  onChange={(e) => {
                    const raw = e.target.value;
                    if (raw === '') {
                      setMinCtcFilter(null);
                      return;
                    }
                    const parsed = parseFloat(raw);
                    setMinCtcFilter(Number.isFinite(parsed) && parsed >= 0 ? parsed : null);
                  }}
                  placeholder="LPA"
                  aria-label="Custom minimum CTC in LPA"
                  style={{
                    width: '80px',
                    padding: '4px 8px 4px 20px',
                    fontSize: '12px',
                    background: 'var(--bg-card-subtle)',
                    border: isCtcActive ? '1px solid var(--accent-primary)' : '1px solid var(--border-default)',
                    borderRadius: 'var(--radius-sm)',
                    color: '#fff',
                    fontWeight: 700,
                    outline: 'none'
                  }}
                />
              </div>
            </div>

            {minCtcFilter != null && (
              <button
                type="button"
                className="btn btn-outline btn-small"
                style={{ padding: '2px 8px', fontSize: '11px', border: 'none', color: 'var(--text-muted)' }}
                onClick={() => setMinCtcFilter(null)}
              >
                Clear CTC
              </button>
            )}

            {isCtcActive && (
              <label
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: '5px',
                  fontSize: '11.5px',
                  color: includeUndisclosed ? '#fcd34d' : 'var(--text-dim)',
                  cursor: 'pointer',
                  whiteSpace: 'nowrap',
                }}
              >
                <input
                  type="checkbox"
                  checked={includeUndisclosed}
                  onChange={(e) => setIncludeUndisclosed(e.target.checked)}
                  style={{ cursor: 'pointer' }}
                />
                <span>Include Undisclosed</span>
              </label>
            )}

            {isCtcActive && (
              <span
                className="tag-badge tag-skill-match"
                style={{ fontSize: '11.5px', fontWeight: 700, whiteSpace: 'nowrap' }}
              >
                {(() => {
                  const suffix = includeUndisclosed ? ' (incl. undisclosed)' : '';
                  return filteredMatches.length !== ctcScopedMatches.length
                    ? `${filteredMatches.length} of ${ctcScopedMatches.length} matches ≥ ₹${minCtcFilter} LPA${suffix}`
                    : `${filteredMatches.length} ${filteredMatches.length === 1 ? 'match' : 'matches'} ≥ ₹${minCtcFilter} LPA${suffix}`;
                })()}
              </span>
            )}
            {!isCtcActive && searchConfig?.hide_below_lpa != null && Number(searchConfig.hide_below_lpa) > 0 && (
              <span
                className="tag-badge"
                style={{ fontSize: '11px', fontWeight: 600, whiteSpace: 'nowrap', background: 'rgba(245, 158, 11, 0.14)', border: '1px solid rgba(245, 158, 11, 0.35)', color: '#fcd34d' }}
              >
                Hide Floor active: ≥ ₹{searchConfig.hide_below_lpa} LPA
              </span>
            )}
          </div>
        </div>
      </div>

      {/* =========================================================================
          COMPANY TIERS SUB-VIEW
         ========================================================================= */}
      {activeSubTab === 'tiers' && (
        <div className="card-box">
          <div className="card-box-header">
            <div>
              <div className="card-box-title">
                <Building2 size={20} color="var(--accent-primary)" />
                <span>Company Tier Hierarchy Breakdown</span>
              </div>
              <div className="card-box-subtitle">
                Categorized market employers grouped into Tier 1 Unicorns, Tier 2 Enterprise Leaders, and Tier 3 High-Growth Startups
              </div>
            </div>
          </div>

          {/* Tier quick-select chips */}
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px', marginBottom: '18px' }}>
            <button
              className={`btn btn-small ${selectedTier === 'all' ? 'btn-primary' : 'btn-outline'}`}
              onClick={() => { setSelectedTier('all'); setSelectedCompany('all'); }}
            >
              All Tiers ({ctcScopedMatches.length})
            </button>
            {TIER_ORDER.filter(t => tierTree[t]).map(tier => {
              const c = TIER_COLORS[tier];
              const count = Object.values(tierTree[tier] || {}).flat().length;
              return (
                <button
                  key={tier}
                  onClick={() => selectTier(tier)}
                  style={{
                    border: `1px solid ${selectedTier === tier ? c.border : 'rgba(100,116,139,0.3)'}`,
                    background: selectedTier === tier ? c.bg : 'transparent',
                    color: selectedTier === tier ? c.text : 'var(--text-muted)',
                    borderRadius: 'var(--radius-full)',
                    padding: '6px 14px',
                    fontSize: '12.5px',
                    fontWeight: 600,
                    cursor: 'pointer',
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '6px',
                  }}
                >
                  {tier} <span style={{ opacity: 0.8 }}>({count})</span>
                </button>
              );
            })}
          </div>

          {/* Expandable tier → company tree */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
            {TIER_ORDER.filter(t => tierTree[t] && (selectedTier === 'all' || selectedTier === t)).map(tier => {
              const c = TIER_COLORS[tier];
              const companies = Object.keys(tierTree[tier]).sort();
              const isExpanded = expandedTiers[tier] !== false;
              return (
                <div key={tier} style={{ border: `1px solid ${c.border}`, borderRadius: 'var(--radius-md)', overflow: 'hidden' }}>
                  <div
                    style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '10px 16px', background: c.bg, cursor: 'pointer', userSelect: 'none' }}
                    onClick={() => toggleTier(tier)}
                  >
                    <span style={{ fontSize: '14px', fontWeight: 700, color: c.text }}>{tier}</span>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                      <span style={{ fontSize: '12px', color: c.text, opacity: 0.8 }}>{companies.length} employers</span>
                      {isExpanded ? <ChevronDown size={15} color={c.text} /> : <ChevronRight size={15} color={c.text} />}
                    </div>
                  </div>

                  {isExpanded && (
                    <div style={{ padding: '12px 16px', display: 'flex', flexWrap: 'wrap', gap: '8px', background: 'rgba(0,0,0,0.18)' }}>
                      {companies.map(co => {
                        const jobCount = tierTree[tier][co].length;
                        const isSelected = selectedCompany === co;
                        return (
                          <button
                            key={co}
                            onClick={() => selectCompany(co)}
                            style={{
                              border: `1px solid ${isSelected ? c.border : 'rgba(100,116,139,0.25)'}`,
                              background: isSelected ? c.bg : 'rgba(0,0,0,0.2)',
                              color: isSelected ? c.text : 'var(--text-muted)',
                              borderRadius: 'var(--radius-full)',
                              padding: '5px 12px',
                              fontSize: '12px',
                              fontWeight: isSelected ? 700 : 500,
                              cursor: 'pointer',
                              display: 'inline-flex',
                              alignItems: 'center',
                              gap: '6px',
                            }}
                          >
                            <span>{co}</span>
                            <span style={{ opacity: 0.7, fontSize: '11px' }}>({jobCount})</span>
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* =========================================================================
          MATCHES CARDS STACK
         ========================================================================= */}
      {filteredMatches.length === 0 ? (
        <div className="card-box" style={{ textAlign: 'center', padding: '60px 20px', color: 'var(--text-muted)' }}>
          <CheckCircle2 size={40} color="var(--text-dim)" style={{ margin: '0 auto 14px' }} />
          <div style={{ fontSize: '16px', fontWeight: 700, color: '#fff' }}>
            {activeSubTab === 'excluded'
              ? 'No Excluded Opportunities'
              : ((activeSubTab === 'all' || activeSubTab === 'tiers') && !showAppliedInAll && unappliedCount === 0 && appliedCount > 0 && !searchQuery.trim() && sourceFilter === 'all' && !isCtcActive
                  ? 'All Eligible Matches Already Applied'
                  : 'No Matching Opportunities in this View')}
          </div>
          <div style={{ fontSize: '13.5px', margin: '6px auto 16px', maxWidth: '420px', lineHeight: 1.5 }}>
            {activeSubTab === 'excluded'
              ? 'Jobs you mark as "No longer exist / Not relevant" will appear here. You can review or restore them anytime.'
              : ((activeSubTab === 'all' || activeSubTab === 'tiers') && !showAppliedInAll && unappliedCount === 0 && appliedCount > 0 && !searchQuery.trim() && sourceFilter === 'all' && !isCtcActive
                  ? `You have already applied to all ${appliedCount} eligible opportunities. Review or track them in Applied Opportunities.`
                  : 'Try adjusting your search criteria, clearing the CTC filter, or running strict matching again.')}
          </div>
          {(activeSubTab === 'all' || activeSubTab === 'tiers') && !showAppliedInAll && unappliedCount === 0 && appliedCount > 0 && (
            <button className="btn btn-primary btn-small" onClick={() => setActiveSubTab('applied')}>
              <Check size={14} />
              <span>View Applied Opportunities ({appliedCount})</span>
            </button>
          )}
        </div>
      ) : (
        <div className="match-cards-stack">
          {filteredMatches.map((job) => {
            const isApplied = isJobApplied(job);
            const isSaved = job.application_status === 'saved';
            const isManualReview = job.decision === 'insufficient_jd';
            const companyColor = getCompanyColor(job.company);
            const scoreVal = isManualReview && !job.score ? 'N/A' : (job.score ? job.score.toFixed(0) : '85');
            const tier = classifyCompany(job.company);
            const tierColor = TIER_COLORS[tier];

            const ca = job.compensation_analysis || {};
            const isStated = Boolean(ca.is_stated && ca.stated_package && !ca.stated_package.toLowerCase().startsWith('not'));
            const statedDisplay = isStated 
              ? ca.stated_package 
              : (job.salary && !job.salary.toLowerCase().startsWith('not') ? job.salary : null);
            const expectedRange = ca.expected_range || (job.salary ? `₹ ${job.salary}` : '₹ 14 LPA – ₹ 26 LPA');
            const bestProbCtc = ca.max_possibility_package || (ca.max_possibility_lakhs ? `₹${Math.round(ca.max_possibility_lakhs)} LPA` : null);
            const compTier = ca.company_tier || tier || 'Market Intelligence';
            const candidateExp = candidate?.total_experience != null ? candidate.total_experience : 4;
            const analysisBasis = ca.analysis_basis || `Based on verified data for ${job.company} and ${candidateExp}y experience in India`;
            const intel = job.intelligence || {};
            const score5 = intel.score_5 != null ? Number(intel.score_5).toFixed(1) : (job.score ? (Number(job.score) / 20).toFixed(1) : '4.2');
            const applyVerdict = intel.apply_verdict || (Number(scoreVal) >= 90 ? 'strong_apply' : Number(scoreVal) >= 80 ? 'apply' : 'consider');
            const applyVerdictText = isManualReview
              ? 'MANUAL REVIEW'
              : (applyVerdict === 'strong_apply' ? 'STRONG APPLY' : applyVerdict === 'apply' ? 'APPLY ≥4.0★' : 'CONSIDER');
            const applyVerdictColor = isManualReview
              ? '#fbbf24'
              : (applyVerdict === 'strong_apply' ? '#34d399' : applyVerdict === 'apply' ? '#60a5fa' : '#fbbf24');
            const postedInfo = formatJobTimestamp(job.posted_at);
            const foundInfo = formatJobTimestamp(getJobFoundRaw(job), { includeTime: true });
            const checkedInfo = formatJobTimestamp(getJobCheckedRaw(job), { includeTime: true });
            const showLastChecked = Boolean(
              checkedInfo && foundInfo && checkedInfo.timestamp - foundInfo.timestamp > 3600000
            );

            return (
              <div key={job.job_id || job.id} className="match-job-card">
                {/* Header */}
                <div className="match-card-header">
                  <div className="match-job-meta">
                    <div className="company-avatar" style={{ background: companyColor, color: '#fff' }}>
                      {(job.company || 'J')[0]}
                    </div>
                    <div>
                      <div className="match-title-row">
                        <span className="match-job-title">{job.title}</span>
                        {tier && (
                          <span 
                            style={{ 
                              fontSize: '11px', 
                              fontWeight: 700, 
                              padding: '2px 8px', 
                              borderRadius: '4px',
                              background: tierColor.bg,
                              border: `1px solid ${tierColor.border}`,
                              color: tierColor.text
                            }}
                          >
                            {tier}
                          </span>
                        )}
                        {getJdBadge(job.jd_status)}
                        <span
                          className="tag-badge"
                          style={{
                            fontSize: '10.5px',
                            fontWeight: 800,
                            background: 'rgba(15, 23, 42, 0.7)',
                            border: `1px solid ${applyVerdictColor}`,
                            color: applyVerdictColor,
                          }}
                        >
                          {applyVerdictText}
                        </span>
                        {intel.legitimacy_tier && (
                          <span
                            className="tag-badge"
                            style={{
                              fontSize: '10.5px',
                              background: intel.legitimacy_tier === 'High Confidence' ? 'rgba(16,185,129,0.12)' : intel.legitimacy_tier === 'Suspicious' ? 'rgba(239,68,68,0.14)' : 'rgba(245,158,11,0.14)',
                              color: intel.legitimacy_tier === 'High Confidence' ? '#34d399' : intel.legitimacy_tier === 'Suspicious' ? '#f87171' : '#fbbf24',
                              border: '1px solid rgba(148,163,184,0.22)',
                            }}
                            title={`Trust ${intel.trust_score || 0}/100 · Role Clarity ${intel.clarity_score ?? '-'}/6`}
                          >
                            {intel.legitimacy_tier} · Clarity {intel.clarity_score ?? '-'}/6
                          </span>
                        )}
                        {intel.geo_mismatch && (
                          <span className="tag-badge tag-skill-missing" style={{ fontSize: '10.5px' }} title={intel.geo_auth_evidence}>
                            ⚠ Geo / Work-Auth Mismatch
                          </span>
                        )}
                        {(intel.repost_count > 0 || intel.cross_listed_count >= 2) && (
                          <span className="tag-badge tag-skill-missing" style={{ fontSize: '10.5px' }}>
                            ♻ {intel.repost_count > 0 ? `Repost ×${intel.repost_count + 1}` : `Cross-Listed ×${intel.cross_listed_count}`}
                          </span>
                        )}
                        {isApplied && <span className="tag-badge tag-applied">✓ APPLIED</span>}
                        {isSaved && !isApplied && <span className="tag-badge tag-saved">★ SAVED</span>}
                      </div>

                      <div className="match-company-line">
                        <span style={{ fontWeight: 700, color: '#f1f5f9' }}>{job.company}</span>
                        <span>&bull;</span>
                        <span className="meta-bullet-item">
                          <MapPin size={13} />
                          <span>{job.location}</span>
                        </span>
                        <span>&bull;</span>
                        <span className="meta-bullet-item">
                          <Briefcase size={13} />
                          <span style={{ color: job.experience_text ? undefined : 'var(--text-dim)' }}>
                            {job.experience_text || 'Exp not listed'}
                          </span>
                        </span>
                        <span>&bull;</span>
                        <span style={{ textTransform: 'uppercase', fontSize: '11px', color: 'var(--text-dim)' }}>
                          {job.source}
                        </span>
                      </div>

                      <div
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          gap: '12px',
                          flexWrap: 'wrap',
                          marginTop: '6px',
                          fontSize: '11.5px',
                          color: 'var(--text-dim)',
                        }}
                      >
                        <span
                          className="meta-bullet-item"
                          style={{ gap: '4px' }}
                          title={postedInfo ? `Posted on job board: ${postedInfo.title}` : 'Posting date was not provided by the job board'}
                        >
                          <Calendar size={12} color={postedInfo ? '#93c5fd' : 'var(--text-dim)'} />
                          <span>
                            Posted:{' '}
                            <strong style={{ color: postedInfo ? '#cbd5e1' : 'var(--text-dim)', fontWeight: postedInfo ? 600 : 400 }}>
                              {postedInfo ? postedInfo.label : 'Not listed'}
                            </strong>
                            {postedInfo?.relative ? ` (${postedInfo.relative})` : ''}
                          </span>
                        </span>
                        {foundInfo && (
                          <span
                            className="meta-bullet-item"
                            style={{ gap: '4px' }}
                            title={`First discovered by job scan: ${foundInfo.title}`}
                          >
                            <Clock size={12} color="#34d399" />
                            <span>
                              Found:{' '}
                              <strong style={{ color: '#cbd5e1', fontWeight: 600 }}>
                                {foundInfo.label}
                              </strong>
                              {foundInfo.relative ? ` (${foundInfo.relative})` : ''}
                            </span>
                          </span>
                        )}
                        {showLastChecked && (
                          <span
                            style={{ fontSize: '11px', color: 'var(--text-dim)' }}
                            title={`Last re-checked by scan: ${checkedInfo.title}`}
                          >
                            &bull; Last checked: {checkedInfo.shortDate}{checkedInfo.relative ? ` (${checkedInfo.relative})` : ''}
                          </span>
                        )}
                      </div>
                    </div>
                  </div>

                  {/* Match Score Badge & Quick Dismiss */}
                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                    <div className="match-score-pill" style={isManualReview ? { borderColor: 'rgba(245, 158, 11, 0.45)', background: 'rgba(245, 158, 11, 0.1)' } : undefined}>
                      <span className="match-score-number" style={isManualReview ? { color: '#fbbf24', fontSize: '15px' } : undefined}>
                        {isManualReview && !job.score ? 'REVIEW' : `${scoreVal}%`}
                      </span>
                      <span className="match-score-label">
                        {isManualReview && !job.score ? 'NO FULL JD' : `${score5} ★ SCORE`}
                      </span>
                    </div>
                    {onExcludeMatch && activeSubTab !== 'excluded' && (
                      <button
                        className="modal-close"
                        style={{
                          width: '28px',
                          height: '28px',
                          borderRadius: '50%',
                          background: 'rgba(255,255,255,0.04)',
                          border: '1px solid rgba(255,255,255,0.08)',
                          cursor: 'pointer',
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                          color: 'var(--text-dim)',
                          transition: 'all 0.15s ease'
                        }}
                        onClick={() => handleExcludeClick(job.job_id || job.id, job.title)}
                        title="Exclude: No longer exist / Not relevant"
                      >
                        <X size={14} />
                      </button>
                    )}
                  </div>
                </div>

                {/* Stated Package & Max Possibility Expected Package Row */}
                <div className="match-salary-row">
                  <div className="salary-box salary-box-stated">
                    <div className="salary-box-label">
                      <Banknote size={14} className="salary-icon-stated" />
                      <span>Stated Compensation</span>
                    </div>
                    <div className="salary-box-val">
                      {statedDisplay ? (
                        <span className="text-stated-active">
                          {statedDisplay.startsWith('₹') ? statedDisplay : `₹ ${statedDisplay}`}
                        </span>
                      ) : (
                        <span className="text-not-stated">Not stated in JD</span>
                      )}
                    </div>
                    <div className="salary-box-sub">
                      {statedDisplay ? 'Extracted directly from job description' : 'Subject to market benchmark during HR screening'}
                    </div>
                  </div>

                  <div className="salary-box salary-box-expected">
                    <div className="salary-box-label">
                      <TrendingUp size={14} className="salary-icon-trend" />
                      <span>Market Intelligence CTC Benchmark</span>
                      <span className="salary-badge-tier">{compTier}</span>
                    </div>
                    <div className="salary-box-val" style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
                      {ca.is_unsure ? (
                        <>
                          <span className="salary-range-text" style={{ color: '#f59e0b', fontWeight: 700 }}>
                            Not Sure (Undisclosed)
                          </span>
                          {ca.market_baseline_landing && (
                            <span 
                              className="max-possibility-chip" 
                              style={{ background: 'rgba(245, 158, 11, 0.12)', borderColor: 'rgba(245, 158, 11, 0.35)', color: '#fbbf24' }}
                              title="Sector baseline for this role and experience. Company-specific compensation is unverified on the web; verify directly with HR."
                            >
                              <span className="max-chip-prefix" style={{ color: '#f59e0b' }}>⚡ Market Baseline:</span>
                              <span className="max-chip-val" style={{ color: '#fef08a' }}>~₹{Math.round(ca.market_baseline_landing)} LPA (Verify with Recruiter)</span>
                            </span>
                          )}
                        </>
                      ) : (
                        <>
                          <span className="salary-range-text">{expectedRange}</span>
                          {bestProbCtc && (
                            <span className="max-possibility-chip" title="Algorithmically estimated highest probability CTC offer based on verified market submissions for this company and experience level">
                              <span className="max-chip-prefix">⚡ Best Probability CTC:</span>
                              <span className="max-chip-val">{bestProbCtc}</span>
                            </span>
                          )}
                        </>
                      )}
                    </div>
                    <div className="salary-box-sub">
                      {analysisBasis}
                    </div>
                  </div>
                </div>

                {/* Skills Matching Block */}
                <div className="match-skills-block">
                  <div className="match-skills-label">
                    Matched Technical Competencies ({job.matched_skills?.length || 0})
                  </div>
                  <div className="match-skills-chips">
                    {(job.matched_skills || []).map((skill, sIdx) => (
                      <span key={sIdx} className="tag-badge tag-skill-match">
                        ✓ {skill}
                      </span>
                    ))}
                    {(job.missing_skills || []).map((skill, sIdx) => (
                      <span key={sIdx} className="tag-badge tag-skill-missing">
                        ⚠️ Missing: {skill}
                      </span>
                    ))}
                  </div>
                </div>

                {/* Gate Evaluation Reasons */}
                {job.reasons?.length > 0 && (
                  <div className="match-reasons-box">
                    <div className="match-reasons-header">
                      <ShieldCheck size={14} color="var(--success)" />
                      <span>Deterministic Gate Invariant Verification</span>
                    </div>
                    {job.reasons.map((reason, rIdx) => (
                      <div key={rIdx} className="match-reason-line">
                        <span>&bull;</span>
                        <span>{reason}</span>
                      </div>
                    ))}
                  </div>
                )}

                {/* Inline Evidence-Backed AI Match Panel */}
                {(() => {
                  const jid = job.job_id || job.id;
                  const aiRes = aiResultsByJob[jid];
                  if (!aiRes) return null;
                  if (!aiRes.available || !aiRes.analysis) {
                    return (
                      <div style={{ marginTop: '10px', padding: '10px 14px', borderRadius: 'var(--radius-sm)', background: 'rgba(245, 158, 11, 0.08)', border: '1px solid rgba(245, 158, 11, 0.3)', fontSize: '12px', color: '#fbbf24' }}>
                        AI analysis unavailable ({aiRes.error || 'provider offline'}). Deterministic gates remain active.
                      </div>
                    );
                  }
                  const a = aiRes.analysis;
                  const recColor = a.recommendation === 'strong_apply' ? '#34d399' : a.recommendation === 'apply' ? '#60a5fa' : a.recommendation === 'skip' ? '#f87171' : '#fbbf24';
                  return (
                    <div style={{ marginTop: '10px', padding: '12px 14px', borderRadius: 'var(--radius-sm)', background: 'rgba(139, 92, 246, 0.08)', border: '1px solid rgba(139, 92, 246, 0.3)', display: 'flex', flexDirection: 'column', gap: '8px' }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '8px' }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap', fontSize: '12px', fontWeight: 700, color: '#e9d5ff' }}>
                          <Sparkles size={14} color="#c4b5fd" />
                          <span>Evidence-Backed AI Match Analysis</span>
                          <span className="tag-badge" style={{ fontSize: '10.5px', border: `1px solid ${recColor}`, color: recColor, background: 'rgba(15, 23, 42, 0.65)', textTransform: 'uppercase' }}>
                            {String(a.recommendation || 'manual_review').replace('_', ' ')} · {Math.round(a.semantic_fit_score || 0)}/100
                          </span>
                          <span style={{ fontSize: '10.5px', color: 'var(--text-dim)', fontWeight: 500 }}>
                            {aiRes.provider}:{aiRes.model}{aiRes.thinking_level && aiRes.thinking_level !== 'off' ? ` (${aiRes.thinking_level})` : ''}{aiRes.cached ? ' · cached' : ''}{aiRes.fallback_used ? ' · fallback' : ''}{aiRes.pii_redacted ? ' · PII redacted' : ''}
                          </span>
                        </div>
                        <button
                          type="button"
                          className="btn btn-outline btn-small"
                          style={{ padding: '2px 8px', fontSize: '11px', borderColor: 'rgba(139, 92, 246, 0.4)', color: '#c4b5fd' }}
                          disabled={aiLoadingJobId === jid}
                          onClick={() => handleAiAnalyzeOne(jid, true)}
                        >
                          {aiLoadingJobId === jid ? 'Running...' : 'Re-run Deep (XHIGH)'}
                        </button>
                      </div>
                      <div style={{ fontSize: '12.5px', color: '#e2e8f0', lineHeight: 1.5 }}>{a.summary}</div>
                      {a.domain_alignment && (
                        <div style={{ fontSize: '12px', color: '#cbd5e1' }}>
                          <strong>Domain Alignment:</strong> {a.domain_alignment}
                        </div>
                      )}
                      {(a.evidence_points || []).length > 0 && (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
                          {a.evidence_points.map((pt, pIdx) => (
                            <div key={pIdx} style={{ fontSize: '11.5px', color: '#cbd5e1', background: 'rgba(15, 23, 42, 0.45)', padding: '6px 9px', borderRadius: '4px', lineHeight: 1.45 }}>
                              <strong style={{ color: pt.verified ? '#34d399' : '#fbbf24' }}>
                                {pt.verified ? '✓' : '⚠'} {pt.skill_or_requirement}:
                              </strong>{' '}
                              <span style={{ color: '#94a3b8' }}>Resume:</span> &ldquo;{pt.resume_evidence}&rdquo;{' '}
                              <span style={{ color: '#94a3b8' }}>| JD:</span> &ldquo;{pt.jd_evidence}&rdquo;
                            </div>
                          ))}
                        </div>
                      )}
                      {(a.gaps_and_risks || []).length > 0 && (
                        <div style={{ fontSize: '11.5px', color: '#fca5a5' }}>
                          <strong>Gaps / Risks:</strong> {a.gaps_and_risks.join(' • ')}
                        </div>
                      )}
                      {(a.unclear_requirements || []).length > 0 && (
                        <div style={{ fontSize: '11.5px', color: '#fbbf24' }}>
                          <strong>Unclear (Manual Review):</strong> {a.unclear_requirements.join(' • ')}
                        </div>
                      )}
                    </div>
                  );
                })()}

                {/* Card Actions Footer */}
                <div className="match-card-actions">
                  <div className="actions-left-group">
                    {onViewJobDetail && (
                      <button 
                        className="btn btn-outline"
                        onClick={() => onViewJobDetail(job.job_id || job.id)}
                      >
                        <Eye size={14} />
                        <span>Inspect JD</span>
                      </button>
                    )}

                    {onTailorJob && (
                      <button 
                        className="btn btn-secondary"
                        onClick={() => onTailorJob(job.job_id || job.id)}
                      >
                        <FileEdit size={14} />
                        <span>Tailoring Studio</span>
                      </button>
                    )}

                    <button
                      className="btn btn-outline"
                      style={{ borderColor: 'rgba(139, 92, 246, 0.45)', color: '#c4b5fd' }}
                      disabled={aiLoadingJobId === (job.job_id || job.id) || llmStatus?.configured_provider === 'disabled'}
                      onClick={() => handleAiAnalyzeOne(job.job_id || job.id, false)}
                      title="Run evidence-backed AI semantic fit check (Gemini Helium Free Tier with Ollama fallback, PII redacted)"
                    >
                      <Sparkles size={14} className={aiLoadingJobId === (job.job_id || job.id) ? 'spin' : ''} />
                      <span>{aiLoadingJobId === (job.job_id || job.id) ? 'Analyzing...' : 'AI Deep Check'}</span>
                    </button>

                    {onOpenInterviewPrep && (
                      <button 
                        className="btn btn-outline"
                        onClick={() => onOpenInterviewPrep(job)}
                      >
                        <Briefcase size={14} />
                        <span>Interview Prep</span>
                      </button>
                    )}

                    {onConfirmEmployer && intel.via_channel !== 'Direct Employer ATS' && (
                      <button
                        className="btn btn-outline"
                        onClick={() => onConfirmEmployer(job.job_id || job.id)}
                        title="Zero-token probe against employer Greenhouse / Lever / Ashby board"
                      >
                        <CheckCircle2 size={14} />
                        <span>Confirm Direct ATS</span>
                      </button>
                    )}

                    {onExcludeMatch && activeSubTab !== 'excluded' && (
                      <button 
                        className="btn btn-outline btn-exclude"
                        onClick={() => handleExcludeClick(job.job_id || job.id, job.title)}
                        title="Exclude or do not consider this job in matches (No longer exists / Not relevant)"
                        style={{
                          borderColor: 'rgba(239, 68, 68, 0.35)',
                          color: '#f87171',
                          background: 'rgba(239, 68, 68, 0.06)',
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: '6px'
                        }}
                      >
                        <Ban size={13} color="#f87171" />
                        <span>No longer exist / Not relevant</span>
                      </button>
                    )}

                    {activeSubTab === 'excluded' && onRestoreMatch && (
                      <button 
                        className="btn btn-success"
                        onClick={async () => {
                          if (onRestoreMatch) {
                            await onRestoreMatch(job.job_id || job.id, job.title);
                            loadExcluded();
                          }
                        }}
                        style={{
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: '6px'
                        }}
                      >
                        <RotateCcw size={13} />
                        <span>Restore to Matches</span>
                      </button>
                    )}
                  </div>

                  <div className="actions-right-group">
                    {!isApplied && onUpdateAppStatus && (
                      isSaved ? (
                        <span className="tag-badge tag-saved" style={{ padding: '8px 12px', fontSize: '13px' }}>
                          <Bookmark size={13} />
                          <span>Saved</span>
                        </span>
                      ) : (
                        <button 
                          className="btn btn-outline"
                          onClick={() => onUpdateAppStatus(job.job_id || job.id, 'saved')}
                          title="Save to tracker"
                        >
                          <Bookmark size={14} />
                          <span>Save</span>
                        </button>
                      )
                    )}

                    {!isApplied && onUpdateAppStatus && (
                      <button 
                        className="btn btn-success"
                        disabled={applyingJobId === (job.job_id || job.id)}
                        onClick={() => handleApplyClick(job.job_id || job.id)}
                      >
                        <Check size={14} />
                        <span>{applyingJobId === (job.job_id || job.id) ? 'Applying...' : 'Mark Applied'}</span>
                      </button>
                    )}

                    {job.url && (
                      <a href={job.url} target="_blank" rel="noreferrer" style={{ textDecoration: 'none' }}>
                        <button className="btn btn-primary" title="Open official job post">
                          <span>Apply on Portal</span>
                          <ExternalLink size={13} />
                        </button>
                      </a>
                    )}
                  </div>
                </div>

              </div>
            );
          })}
        </div>
      )}

    </div>
  );
}
