import React, { useState, useMemo, useEffect } from 'react';
import {
  FilterX,
  Search,
  AlertTriangle,
  Info,
  ExternalLink,
  Building2,
  MapPin,
  Eye,
  SlidersHorizontal,
  ChevronDown,
  ChevronRight,
  Banknote,
  DollarSign,
  ShieldAlert,
  FileQuestion,
  Calendar,
  Clock
} from 'lucide-react';
import { classifyCompany, TIER_ORDER, TIER_COLORS } from '../utils/companyTier';
import { getJobCtcValue, matchesMinCtc, formatJobCtcDisplay } from '../utils/salaryUtils';
import { formatJobTimestamp, getJobFoundRaw, getJobTimestampMs } from '../utils/dateUtils';
import SubNavBar from './SubNavBar';
import PaginationBar from './PaginationBar';
import { SkeletonCardList } from './ui/LoadingSkeleton';
import EmptyState from './ui/EmptyState';

const PAGE_SIZE = 8;

export default function IgnoredTab({ ignoredMatches, isLoading = false, onViewJobDetail, searchConfig, initialFilter = 'all', initialSourceFilter = 'all' }) {
  const [searchQuery, setSearchQuery] = useState('');
  const [filterReason, setFilterReason] = useState(initialFilter);
  const [sourceFilter, setSourceFilter] = useState(initialSourceFilter);
  const [minCtcFilter, setMinCtcFilter] = useState(null);
  const [includeUndisclosed, setIncludeUndisclosed] = useState(false);
  const [sortBy, setSortBy] = useState('recent');
  const [selectedTier, setSelectedTier] = useState('all');
  const [selectedCompany, setSelectedCompany] = useState('all');
  const [showCompanyPanel, setShowCompanyPanel] = useState(false);
  const [expandedTiers, setExpandedTiers] = useState({});
  const [currentPage, setCurrentPage] = useState(1);

  useEffect(() => { if (initialFilter) setFilterReason(initialFilter); }, [initialFilter]);
  useEffect(() => { if (initialSourceFilter) setSourceFilter(initialSourceFilter); }, [initialSourceFilter]);

  // Reset page when any filter changes
  useEffect(() => {
    setCurrentPage(1);
  }, [filterReason, sourceFilter, minCtcFilter, includeUndisclosed, sortBy, selectedTier, selectedCompany, searchQuery]);

  const isImportedJob = (m) => {
    if (!m) return false;
    if (m.is_imported_job) return true;
    if (m.raw?.browser_import || m.raw?.text_import || m.raw?.manual_paste) return true;
    if (m.source === 'manual') return true;
    if (['naukri', 'indeed', 'cutshort', 'hirist', 'foundit'].includes(m.source)) return true;
    return false;
  };

  const isFreshnessFailed = (m) => (
    (m?.reasons || []).some(r => {
      const rl = r.toLowerCase();
      return rl.includes('freshness gate') || (rl.includes('posting is') && rl.includes('days old'));
    })
  );

  const isClosedJob = (m) => (
    m?.decision === 'closed' ||
    m?.availability_status === 'closed' ||
    (m?.reasons || []).some(r => {
      const rl = r.toLowerCase();
      return (
        rl.includes('availability gate') ||
        rl.includes('no longer accepting') ||
        rl.includes('no longer available') ||
        rl.includes('expired')
      );
    })
  );

  // Section entry counts
  const sectionCounts = useMemo(() => {
    const counts = { all: (ignoredMatches || []).length, closed: 0, freshness: 0, ctc: 0, skill: 0, experience: 0, insufficient: 0 };
    (ignoredMatches || []).forEach(m => {
      if (isClosedJob(m)) {
        counts.closed++;
      }
      if (isFreshnessFailed(m)) {
        counts.freshness++;
      }
      if (m.decision === 'ctc_failed' || (m.reasons || []).some(r => r.toLowerCase().includes('ctc') || r.toLowerCase().includes('compensation'))) {
        counts.ctc++;
      }
      if (m.decision === 'hard_skill_failed' || (m.reasons || []).some(r => r.toLowerCase().includes('skill'))) {
        counts.skill++;
      }
      if (m.decision === 'experience_out_of_range' || (m.reasons || []).some(r => r.toLowerCase().includes('experience'))) {
        counts.experience++;
      }
      if (m.decision === 'insufficient_jd') {
        counts.insufficient++;
      }
    });
    return counts;
  }, [ignoredMatches]);

  // Jobs filtered strictly by the selected section/gate category
  const sectionJobs = useMemo(() => {
    if (!ignoredMatches) return [];
    if (filterReason === 'closed') {
      return ignoredMatches.filter(isClosedJob);
    }
    if (filterReason === 'freshness') {
      return ignoredMatches.filter(isFreshnessFailed);
    }
    if (filterReason === 'ctc') {
      return ignoredMatches.filter(m => m.decision === 'ctc_failed' || (m.reasons || []).some(r => r.toLowerCase().includes('ctc') || r.toLowerCase().includes('compensation')));
    }
    if (filterReason === 'skill') {
      return ignoredMatches.filter(m => m.decision === 'hard_skill_failed' || (m.reasons || []).some(r => r.toLowerCase().includes('skill')));
    }
    if (filterReason === 'experience') {
      return ignoredMatches.filter(m => m.decision === 'experience_out_of_range' || (m.reasons || []).some(r => r.toLowerCase().includes('experience')));
    }
    if (filterReason === 'insufficient') {
      return ignoredMatches.filter(m => m.decision === 'insufficient_jd');
    }
    return ignoredMatches;
  }, [ignoredMatches, filterReason]);

  // Jobs scoped by active min CTC filter
  const ctcScopedIgnored = useMemo(() => {
    if (minCtcFilter != null && minCtcFilter > 0) {
      return (sectionJobs || []).filter(m => matchesMinCtc(m, minCtcFilter, includeUndisclosed));
    }
    return sectionJobs || [];
  }, [sectionJobs, minCtcFilter, includeUndisclosed]);

  const importedCount = useMemo(() => (ctcScopedIgnored || []).filter(isImportedJob).length, [ctcScopedIgnored]);
  const autoCount = (ctcScopedIgnored?.length || 0) - importedCount;

  // Reset selected company if it does not exist in the newly selected section
  useEffect(() => {
    if (selectedCompany !== 'all') {
      const exists = sectionJobs.some(m => (m.company || '').trim() === selectedCompany);
      if (!exists) setSelectedCompany('all');
    }
  }, [sectionJobs, selectedCompany]);

  // Tier → company tree built strictly from the currently selected section entries scoped by CTC
  const tierTree = useMemo(() => {
    const tree = {};
    let scoped = ctcScopedIgnored || [];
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
  }, [ctcScopedIgnored, sourceFilter]);

  const filtered = useMemo(() => {
    let list = [...sectionJobs];

    if (sourceFilter === 'imported') {
      list = list.filter(isImportedJob);
    } else if (sourceFilter === 'auto') {
      list = list.filter(m => !isImportedJob(m));
    }

    if (minCtcFilter != null && minCtcFilter > 0) {
      list = list.filter(m => matchesMinCtc(m, minCtcFilter, includeUndisclosed));
    }

    if (selectedTier !== 'all') list = list.filter(m => classifyCompany(m.company) === selectedTier);
    if (selectedCompany !== 'all') list = list.filter(m => (m.company || '').trim() === selectedCompany);

    const q = searchQuery.toLowerCase().trim();
    if (q) list = list.filter(m =>
      (m.title || '').toLowerCase().includes(q) ||
      (m.company || '').toLowerCase().includes(q) ||
      (m.location || '').toLowerCase().includes(q) ||
      (m.source || '').toLowerCase().includes(q) ||
      (m.reasons || []).some(r => r.toLowerCase().includes(q))
    );

    if (sortBy === 'ctc') {
      list.sort((a, b) => getJobCtcValue(b) - getJobCtcValue(a));
    } else if (sortBy === 'recent') {
      const getEvalMs = (item) => (
        getJobTimestampMs(item.evaluated_at) ||
        getJobTimestampMs(getJobFoundRaw(item)) ||
        getJobTimestampMs(item.posted_at)
      );
      list.sort((a, b) => {
        const diff = getEvalMs(b) - getEvalMs(a);
        if (diff !== 0) return diff;
        return (b.job_id || b.id || 0) - (a.job_id || a.id || 0);
      });
    } else if (sortBy === 'posted') {
      const getPostedMs = (item) => (
        getJobTimestampMs(item.posted_at) ||
        getJobTimestampMs(item.evaluated_at) ||
        getJobTimestampMs(getJobFoundRaw(item))
      );
      list.sort((a, b) => {
        const diff = getPostedMs(b) - getPostedMs(a);
        if (diff !== 0) return diff;
        return (b.job_id || b.id || 0) - (a.job_id || a.id || 0);
      });
    } else if (sortBy === 'company') {
      list.sort((a, b) => (a.company || '').localeCompare(b.company || ''));
    }

    return list;
  }, [sectionJobs, sourceFilter, minCtcFilter, includeUndisclosed, searchQuery, sortBy, selectedTier, selectedCompany]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const safeCurrentPage = Math.min(currentPage, totalPages);
  const paginatedJobs = useMemo(() => {
    const start = (safeCurrentPage - 1) * PAGE_SIZE;
    return filtered.slice(start, start + PAGE_SIZE);
  }, [filtered, safeCurrentPage]);

  const toggleTier = (tier) => setExpandedTiers(p => ({ ...p, [tier]: !p[tier] }));
  const selectTier = (tier) => { setSelectedTier(tier); setSelectedCompany('all'); };
  const selectCompany = (co) => setSelectedCompany(co === selectedCompany ? 'all' : co);

  const subNavItems = [
    { id: 'all', label: 'All Ignored', badge: sectionCounts.all },
    { id: 'freshness', label: 'Freshness / Stale', badge: sectionCounts.freshness },
    { id: 'closed', label: 'Closed / Unavailable', badge: sectionCounts.closed },
    { id: 'ctc', label: 'Below Target CTC', badge: sectionCounts.ctc },
    { id: 'skill', label: 'Skill Gate Failed', badge: sectionCounts.skill },
    { id: 'experience', label: 'Experience Out of Range', badge: sectionCounts.experience },
    { id: 'insufficient', label: 'Insufficient JD', badge: sectionCounts.insufficient },
  ];

  return (
    <div className="animate-fade-in" style={{ display: 'flex', flexDirection: 'column', gap: '22px' }}>

      {/* Sub Navigation Bar for Gate Failures */}
      <SubNavBar
        tabs={subNavItems}
        activeTab={filterReason}
        onSelectTab={setFilterReason}
      />

      {/* Control & Filter Deck */}
      <div className="card-box" style={{ padding: '20px 24px' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '16px' }}>
          <div>
            <div className="card-box-title" style={{ fontSize: '18px' }}>
              <FilterX size={20} color="var(--danger)" />
              <span>Transparent Gate Failure Explanations</span>
            </div>
            <div className="card-box-subtitle" style={{ fontSize: '13.5px', marginTop: '4px' }}>
              Every listing below was strictly excluded by algorithmic gates (Hard Skill Existence, Experience Range, or CTC threshold). Zero false positives.
            </div>
          </div>

          <div style={{ display: 'flex', gap: '10px', alignItems: 'center', flexWrap: 'wrap' }}>
            <div style={{ position: 'relative' }}>
              <Search size={15} style={{ position: 'absolute', left: '12px', top: '50%', transform: 'translateY(-50%)', color: 'var(--text-dim)' }} />
              <input
                className="form-input"
                style={{ width: '260px', marginBottom: 0, padding: searchQuery ? '9px 30px 9px 36px' : '9px 14px 9px 36px', fontSize: '14px' }}
                placeholder="Search ignored by role, reason..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
              />
              {searchQuery && (
                <button
                  type="button"
                  onClick={() => setSearchQuery('')}
                  title="Clear search"
                  style={{
                    position: 'absolute',
                    right: '8px',
                    top: '50%',
                    transform: 'translateY(-50%)',
                    background: 'transparent',
                    border: 'none',
                    color: 'var(--text-dim)',
                    cursor: 'pointer',
                    fontSize: '13px',
                    padding: '2px 4px',
                  }}
                >
                  ✕
                </button>
              )}
            </div>
            <select
              className="form-select"
              style={{ width: 'auto', minWidth: '190px', marginBottom: 0, padding: '9px 34px 9px 14px', fontSize: '13.5px' }}
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value)}
            >
              <option value="recent">Recently Evaluated</option>
              <option value="posted">Recently Posted</option>
              <option value="ctc">Highest CTC (Package)</option>
              <option value="company">Company Name</option>
            </select>
            <button
              className={`btn btn-small ${showCompanyPanel ? 'btn-primary' : 'btn-outline'}`}
              onClick={() => setShowCompanyPanel(p => !p)}
              style={{ height: '38px', padding: '0 14px', fontSize: '13px' }}
              title="Filter by company tier"
            >
              <SlidersHorizontal size={14} />
              <span>Company Filter</span>
              {(selectedTier !== 'all' || selectedCompany !== 'all') && (
                <span className="nav-tab-badge" style={{ marginLeft: '4px' }}>ON</span>
              )}
            </button>
          </div>
        </div>

        {/* Source & CTC Filter Bars */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: '12px', marginTop: '16px', paddingTop: '16px', borderTop: '1px solid var(--border-subtle)' }}>
          {/* Source Sub-Bar */}
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
            <span style={{ fontSize: '12px', fontWeight: 800, color: 'var(--text-muted)', textTransform: 'uppercase', letterSpacing: '0.05em' }}>
              Source Origin:
            </span>
            <button
              className={`btn btn-small ${sourceFilter === 'all' ? 'btn-primary' : 'btn-outline'}`}
              style={{ padding: '4px 12px', fontSize: '12px', height: '28px' }}
              onClick={() => setSourceFilter('all')}
            >
              All Sources ({ctcScopedIgnored?.length || 0})
            </button>
            <button
              className={`btn btn-small ${sourceFilter === 'imported' ? 'btn-primary' : 'btn-outline'}`}
              style={{ padding: '4px 12px', fontSize: '12px', height: '28px' }}
              onClick={() => setSourceFilter('imported')}
              title="Listings imported via Naukri, Indeed, or manual paste"
            >
              📥 Method B / Browser ({importedCount})
            </button>
            <button
              className={`btn btn-small ${sourceFilter === 'auto' ? 'btn-primary' : 'btn-outline'}`}
              style={{ padding: '4px 12px', fontSize: '12px', height: '28px' }}
              onClick={() => setSourceFilter('auto')}
              title="Listings discovered via automated background portal scans"
            >
              🌐 Automated Scans ({autoCount})
            </button>
          </div>

          {/* CTC Filter Sub-Bar */}
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
            <span style={{ fontSize: '12px', fontWeight: 800, color: 'var(--text-muted)', textTransform: 'uppercase', letterSpacing: '0.05em', display: 'flex', alignItems: 'center', gap: '4px' }}>
              <Banknote size={14} color="var(--accent-primary)" />
              <span>Min CTC:</span>
            </span>
            <button
              className={`btn btn-small ${minCtcFilter == null ? 'btn-primary' : 'btn-outline'}`}
              style={{ padding: '4px 12px', fontSize: '12px', height: '28px' }}
              onClick={() => setMinCtcFilter(null)}
            >
              All CTCs
            </button>
            {[12, 15, 20, 25, 30, 40, 50].map((ctc) => {
              const isSelected = minCtcFilter === ctc;
              return (
                <button
                  key={ctc}
                  className={`btn btn-small ${isSelected ? 'btn-primary' : 'btn-outline'}`}
                  style={{
                    padding: '4px 12px',
                    fontSize: '12px',
                    height: '28px',
                    fontWeight: isSelected ? 800 : 600
                  }}
                  onClick={() => setMinCtcFilter(isSelected ? null : ctc)}
                >
                  {isSelected ? `✓ ≥ ₹${ctc} LPA` : `≥ ₹${ctc} LPA`}
                </button>
              );
            })}

            {/* Custom CTC inline input */}
            <div style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', marginLeft: '6px' }}>
              <span style={{ fontSize: '12px', color: 'var(--text-dim)' }}>Custom:</span>
              <div style={{ position: 'relative', display: 'inline-flex', alignItems: 'center' }}>
                <span style={{ position: 'absolute', left: '8px', color: 'var(--accent-primary)', fontSize: '12px', fontWeight: 800 }}>₹</span>
                <input
                  type="number"
                  min="0"
                  max="150"
                  step="1"
                  value={minCtcFilter != null ? minCtcFilter : ''}
                  onChange={(e) => {
                    const val = e.target.value === '' ? null : Math.max(0, parseFloat(e.target.value) || 0);
                    setMinCtcFilter(val);
                  }}
                  placeholder="LPA"
                  style={{
                    width: '80px',
                    padding: '4px 8px 4px 20px',
                    fontSize: '12px',
                    background: 'var(--bg-card-subtle)',
                    border: minCtcFilter ? '1px solid var(--accent-primary)' : '1px solid var(--border-default)',
                    borderRadius: 'var(--radius-sm)',
                    color: '#fff',
                    fontWeight: 700,
                    outline: 'none'
                  }}
                />
              </div>
              {minCtcFilter != null && (
                <button
                  type="button"
                  className="btn btn-outline btn-small"
                  style={{ padding: '2px 8px', fontSize: '11px', height: '24px', border: 'none', color: 'var(--text-muted)' }}
                  onClick={() => setMinCtcFilter(null)}
                  title="Clear CTC filter"
                >
                  ✕
                </button>
              )}
            </div>
            {minCtcFilter != null && (
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: '5px', fontSize: '11.5px', color: includeUndisclosed ? '#fcd34d' : 'var(--text-dim)', cursor: 'pointer', whiteSpace: 'nowrap' }}>
                <input
                  type="checkbox"
                  checked={includeUndisclosed}
                  onChange={(e) => setIncludeUndisclosed(e.target.checked)}
                  style={{ cursor: 'pointer' }}
                />
                <span>Include Undisclosed</span>
              </label>
            )}
            {minCtcFilter != null && (
              <span style={{ fontSize: '12px', color: 'var(--accent-primary)', fontWeight: 700 }}>
                ({filtered.length} ignored jobs ≥ ₹{minCtcFilter} LPA{includeUndisclosed ? ' incl. undisclosed' : ''})
              </span>
            )}
          </div>
        </div>

        {/* Company Tier Filter Panel */}
        {showCompanyPanel && (
          <div style={{ marginTop: '16px', borderTop: '1px solid var(--border-subtle)', paddingTop: '16px' }}>
            <div style={{ fontSize: '12px', fontWeight: 800, color: 'var(--text-dim)', textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: '12px' }}>
              Filter by Company Tier &amp; Company
            </div>

            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px', marginBottom: '14px' }}>
              <button
                className={`btn btn-small ${selectedTier === 'all' ? 'btn-primary' : 'btn-outline'}`}
                style={{ fontSize: '12px', padding: '5px 12px' }}
                onClick={() => { setSelectedTier('all'); setSelectedCompany('all'); }}
              >
                All Tiers ({sectionJobs.length})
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
                      padding: '5px 13px',
                      fontSize: '12px',
                      fontWeight: 700,
                      cursor: 'pointer',
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: '6px',
                    }}
                  >
                    {tier} <span style={{ opacity: 0.75 }}>({count})</span>
                  </button>
                );
              })}
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
              {TIER_ORDER.filter(t => tierTree[t] && (selectedTier === 'all' || selectedTier === t)).map(tier => {
                const c = TIER_COLORS[tier];
                const companies = Object.keys(tierTree[tier]).sort();
                const isExpanded = expandedTiers[tier] !== false;
                return (
                  <div key={tier} style={{ border: `1px solid ${c.border}`, borderRadius: 'var(--radius-sm)', overflow: 'hidden' }}>
                    <div
                      style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '9px 14px', background: c.bg, cursor: 'pointer', userSelect: 'none' }}
                      onClick={() => toggleTier(tier)}
                    >
                      <span style={{ fontSize: '13px', fontWeight: 800, color: c.text }}>{tier}</span>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                        <span style={{ fontSize: '11px', color: c.text, opacity: 0.8 }}>{companies.length} companies</span>
                        {isExpanded ? <ChevronDown size={14} color={c.text} /> : <ChevronRight size={14} color={c.text} />}
                      </div>
                    </div>
                    {isExpanded && (
                      <div style={{ padding: '10px 14px', display: 'flex', flexWrap: 'wrap', gap: '8px', background: 'rgba(0,0,0,0.14)' }}>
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
                                padding: '4px 12px',
                                fontSize: '12px',
                                fontWeight: isSelected ? 800 : 500,
                                cursor: 'pointer',
                                display: 'inline-flex',
                                alignItems: 'center',
                                gap: '6px',
                              }}
                            >
                              {co} <span style={{ opacity: 0.7, fontSize: '11px' }}>{jobCount}</span>
                            </button>
                          );
                        })}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>

            {(selectedTier !== 'all' || selectedCompany !== 'all') && (
              <button
                className="btn btn-outline btn-small"
                style={{ marginTop: '12px', fontSize: '12px' }}
                onClick={() => { setSelectedTier('all'); setSelectedCompany('all'); }}
              >
                ✕ Clear Company Filter
              </button>
            )}
          </div>
        )}
      </div>

      {/* Results Header with Count & Editable Pagination Bar */}
      <PaginationBar
        currentPage={safeCurrentPage}
        totalPages={totalPages}
        onPageChange={(p) => {
          setCurrentPage(p);
        }}
        totalItems={filtered.length}
        pageSize={PAGE_SIZE}
        itemLabel="ignored jobs"
        style={{ margin: '0 0 10px 0' }}
      />

      {isLoading ? (
        <SkeletonCardList count={5} />
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={FilterX}
          title="No filtered-out jobs match this view"
          description="None of the evaluated jobs failed this specific gate criterion or matched your current filters."
          tone="success"
        />
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
          {paginatedJobs.map((job) => {
            const isInsufficient = job.decision === 'insufficient_jd';
            const badgeText = isInsufficient ? 'INSUFFICIENT JD' : 'GATE FAILED';
            const badgeClass = isInsufficient ? 'tag-jd-partial' : 'tag-skill-missing';
            const tier = classifyCompany(job.company);
            const tierColor = TIER_COLORS[tier];

            return (
              <div
                key={job.job_id}
                className="card-box"
                style={{
                  padding: '20px 24px',
                  opacity: 0.95,
                  borderLeft: `4px solid ${isInsufficient ? 'var(--warning)' : 'var(--danger)'}`,
                  background: 'var(--bg-card)'
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '16px', marginBottom: '12px' }}>
                  <div style={{ flex: 1 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
                      <span style={{ fontSize: '17px', fontWeight: 800, color: '#f8fafc', letterSpacing: '-0.01em' }}>
                        {job.title}
                      </span>
                      <span className={`tag-badge ${badgeClass}`}>{badgeText}</span>
                      {/* Company tier badge */}
                      <span style={{
                        display: 'inline-flex', alignItems: 'center',
                        background: tierColor.bg, border: `1px solid ${tierColor.border}`,
                        color: tierColor.text, borderRadius: 'var(--radius-full)',
                        padding: '2px 9px', fontSize: '11px', fontWeight: 800,
                      }}>{tier}</span>
                      {/* Compensation badge */}
                      {(() => {
                        const ctcInfo = formatJobCtcDisplay(job);
                        if (ctcInfo.isStated) {
                          return (
                            <span style={{
                              display: 'inline-flex', alignItems: 'center', gap: '4px',
                              background: 'rgba(16, 185, 129, 0.15)', border: '1px solid rgba(16, 185, 129, 0.4)',
                              color: '#34d399', borderRadius: 'var(--radius-full)',
                              padding: '2px 10px', fontSize: '11px', fontWeight: 800
                            }}>
                              💰 Stated: {ctcInfo.label}
                            </span>
                          );
                        } else if (ctcInfo.lpa > 0) {
                          return (
                            <span style={{
                              display: 'inline-flex', alignItems: 'center', gap: '4px',
                              background: 'rgba(99, 102, 241, 0.15)', border: '1px solid rgba(99, 102, 241, 0.4)',
                              color: '#818cf8', borderRadius: 'var(--radius-full)',
                              padding: '2px 10px', fontSize: '11px', fontWeight: 700
                            }}>
                              ⚡ {ctcInfo.label}
                            </span>
                          );
                        } else if (job.salary && job.salary !== 'Not Disclosed in JD') {
                          return (
                            <span style={{
                              display: 'inline-flex', alignItems: 'center', gap: '4px',
                              background: 'rgba(148, 163, 184, 0.15)', border: '1px solid rgba(148, 163, 184, 0.3)',
                              color: '#cbd5e1', borderRadius: 'var(--radius-full)',
                              padding: '2px 10px', fontSize: '11px', fontWeight: 600
                            }}>
                              💵 {job.salary}
                            </span>
                          );
                        }
                        return null;
                      })()}
                    </div>

                    <div style={{ fontSize: '13.5px', color: 'var(--text-muted)', display: 'flex', alignItems: 'center', gap: '14px', marginTop: '6px', flexWrap: 'wrap' }}>
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: '5px', color: '#f1f5f9', fontWeight: 600 }}>
                        <Building2 size={14} color="var(--accent-primary)" />
                        <span>{job.company}</span>
                      </span>
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}>
                        <MapPin size={14} />
                        <span>{job.location}</span>
                      </span>
                      {job.compensation_analysis?.expected_range && (
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: '5px', color: '#cbd5e1' }}>
                          <Banknote size={13} color="var(--accent-primary)" />
                          <span>Est: {job.compensation_analysis.expected_range}</span>
                        </span>
                      )}
                      <span style={{ textTransform: 'uppercase', fontSize: '11px', color: 'var(--text-dim)', background: 'var(--bg-card-subtle)', padding: '2px 7px', borderRadius: '4px' }}>
                        SOURCE: {job.source || 'web'}
                      </span>
                      {(() => {
                        const evalInfo = formatJobTimestamp(job.evaluated_at, { includeTime: true });
                        const foundInfo = formatJobTimestamp(getJobFoundRaw(job), { includeTime: true });
                        const postedInfo = formatJobTimestamp(job.posted_at);
                        return (
                          <>
                            {evalInfo && (
                              <span
                                style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', fontSize: '12px', color: '#93c5fd' }}
                                title={`Evaluated: ${evalInfo.title}`}
                              >
                                <Clock size={12} />
                                <span>Evaluated: {evalInfo.label}{evalInfo.relative ? ` (${evalInfo.relative})` : ''}</span>
                              </span>
                            )}
                            {foundInfo && foundInfo.label !== evalInfo?.label && (
                              <span
                                style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', fontSize: '12px', color: '#34d399' }}
                                title={`Found / Added: ${foundInfo.title}`}
                              >
                                <Clock size={12} />
                                <span>Found: {foundInfo.label}</span>
                              </span>
                            )}
                            {postedInfo && (
                              <span
                                style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', fontSize: '12px', color: 'var(--text-muted)' }}
                                title={`Posted: ${postedInfo.title}`}
                              >
                                <Calendar size={12} />
                                <span>Posted: {postedInfo.label}{postedInfo.relative ? ` (${postedInfo.relative})` : ''}</span>
                              </span>
                            )}
                          </>
                        );
                      })()}
                    </div>
                  </div>

                  <div style={{ display: 'flex', gap: '8px' }}>
                    <button className="btn btn-outline btn-small" onClick={() => onViewJobDetail(job.job_id)}>
                      <Eye size={14} />
                      <span>Inspect JD</span>
                    </button>
                    {job.url && (
                      <a href={job.url} target="_blank" rel="noreferrer">
                        <button className="btn btn-outline btn-small" title="Open source posting">
                          <ExternalLink size={14} />
                        </button>
                      </a>
                    )}
                  </div>
                </div>

                <div className={`match-reasons-box ${isInsufficient ? 'insufficient-box' : 'failure-box'}`} style={{ marginBottom: 0, padding: '12px 16px', borderRadius: 'var(--radius-sm)' }}>
                  <div className="match-reasons-header" style={{ fontSize: '13px', marginBottom: '8px', fontWeight: 700 }}>
                    {isInsufficient ? <Info size={14} color="var(--warning)" /> : <AlertTriangle size={14} color="var(--danger)" />}
                    <span>Algorithmic Gate Failure Reason:</span>
                  </div>
                  {(job.reasons || []).map((r, idx) => (
                    <div key={idx} className="match-reason-line" style={{ fontSize: '13.5px', lineHeight: 1.6, gap: '8px' }}>
                      <span>{isInsufficient ? 'ℹ️' : '⚠️'}</span>
                      <span style={{ color: '#f1f5f9' }}>{r}</span>
                    </div>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Bottom Pagination Bar with Editable Page Number */}
      {totalPages > 1 && (
        <div style={{ display: 'flex', justifyContent: 'center', marginTop: '14px' }}>
          <PaginationBar
            currentPage={safeCurrentPage}
            totalPages={totalPages}
            onPageChange={(p) => {
              setCurrentPage(p);
              window.scrollTo({ top: 0, behavior: 'smooth' });
            }}
            totalItems={filtered.length}
            pageSize={PAGE_SIZE}
            itemLabel="total ignored"
          />
        </div>
      )}

    </div>
  );
}
