import React, { useState, useEffect, useMemo } from 'react';
import {
  Compass,
  Search,
  Globe,
  Building2,
  Cpu,
  Rss,
  Check,
  RotateCcw,
  ExternalLink,
  Layers,
  Sparkles,
  Download,
  AlertCircle,
  Play,
  CheckCircle,
  Terminal,
  Banknote,
  TrendingUp,
  MapPin,
  ChevronLeft,
  ChevronRight,
  Filter,
  Eye,
  FileEdit,
  SlidersHorizontal,
  Bookmark,
  Briefcase,
  Award,
  History
} from 'lucide-react';
import SubNavBar from './SubNavBar';
import PaginationBar from './PaginationBar';
import ScanHistoryPanel from './ScanHistoryPanel';
import { api } from '../api';
import { formatJobTimestamp, getJobFoundRaw } from '../utils/dateUtils';

function parseCommaList(text) {
  return String(text || '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
}

function CommaListInput({ values = [], onChange, ...inputProps }) {
  const normalizedValues = Array.isArray(values) ? values : [];
  const propKey = normalizedValues.join('\0');
  const [draft, setDraft] = useState(() => normalizedValues.join(', '));
  const [lastPropKey, setLastPropKey] = useState(propKey);

  if (propKey !== lastPropKey) {
    setLastPropKey(propKey);
    // Only sync from parent when changed externally (e.g. preset chip, reload, or user switch).
    if (parseCommaList(draft).join('\0') !== propKey) {
      setDraft(normalizedValues.join(', '));
    }
  }

  return (
    <input
      {...inputProps}
      value={draft}
      onChange={(e) => {
        const next = e.target.value;
        setDraft(next);
        const parsed = parseCommaList(next);
        setLastPropKey(parsed.join('\0'));
        onChange(parsed);
      }}
      onBlur={(e) => {
        setDraft(parseCommaList(e.target.value).join(', '));
        if (inputProps.onBlur) inputProps.onBlur(e);
      }}
    />
  );
}

export const SOURCE_CATEGORIES = [
  {
    id: 'careers',
    name: 'Verified Career Portals',
    icon: Building2,
    sources: [
      { id: 'company_careers', name: 'Company Careers', desc: 'Direct Greenhouse, Ashby & Lever ATS', icon: '🏢' },
    ]
  },
  {
    id: 'tech_platforms',
    name: 'Direct Tech Platforms',
    icon: Cpu,
    sources: [
      { id: 'instahyre', name: 'Instahyre', desc: 'Curated Tech & Product Roles', icon: '⚡' },
      { id: 'shine', name: 'Shine.com', desc: 'High-volume Tech Search API', icon: '✨' },
      { id: 'cutshort', name: 'Cutshort', desc: 'Modern Tech Startups & Product', icon: '✂️' },
      { id: 'hirist', name: 'Hirist', desc: 'Premium Tech & Engineering', icon: '💻' },
    ]
  },
  {
    id: 'major_networks',
    name: 'Major Job Networks',
    icon: Globe,
    sources: [
      { id: 'linkedin', name: 'LinkedIn Jobs', desc: 'Public Discovery & Profiles', icon: '💼' },
      { id: 'naukri', name: 'Naukri.com', desc: 'Persistent Profile / Chrome Session', icon: '🇮🇳' },
      { id: 'indeed', name: 'Indeed India', desc: 'Broad Aggregated Tech Listings', icon: '🔍' },
      { id: 'foundit', name: 'Foundit (Monster)', desc: 'Enterprise & IT Services', icon: '🎯' },
      { id: 'talent500', name: 'Talent500', desc: 'Global Capability Center Engineering', icon: '🏛️' },
      { id: 'wellfound', name: 'Wellfound (AngelList)', desc: 'Startup Roles via Alerts / Import', icon: '🚀' },
    ]
  },
  {
    id: 'feeds_web',
    name: 'Additional Feeds & Web Search',
    icon: Rss,
    sources: [
      { id: 'timesjobs', name: 'TimesJobs', desc: 'Corporate Job Stream', icon: '📰' },
      { id: 'freshersworld', name: 'Freshersworld', desc: 'Entry & Mid Level Tech', icon: '🌱' },
      { id: 'ambitionbox', name: 'AmbitionBox', desc: 'Company Insights & Openings', icon: '📈' },
      { id: 'jooble', name: 'Jooble (REST API)', desc: 'Region-Specific API (Settings -> Integrations)', icon: '🔌' },
      { id: 'feeds', name: 'Public Feeds', desc: 'Direct RSS/JSON Job Feeds', icon: '📡' },
      { id: 'search_discovery', name: 'Web Search Discovery', desc: 'API Search (Settings -> Integrations)', icon: '🌐' },
    ]
  }
];

export const ALL_SOURCE_IDS = SOURCE_CATEGORIES.flatMap(c => c.sources.map(s => s.id));
export const RECOMMENDED_SOURCE_IDS = [
  'company_careers',
  'instahyre',
  'shine',
  'cutshort',
  'hirist',
  'linkedin',
  'naukri',
  'indeed',
  'feeds',
  'search_discovery'
];

export default function DiscoveryTab({
  searchConfig,
  setSearchConfig,
  onRunDiscovery,
  onNavigateTab,
  isScanning,
  pipelineData,
  jobStream = [],
  onOpenImport,
  onLaunchBrowser,
  browserFeedback,
  candidate,
  onUpdateCandidate,
  onViewJobDetail,
  onTailorJob,
  onUpdateAppStatus,
  historyRefreshKey = 0,
  requestedSubTab = null,
}) {
  // Sub-navigation state: 'search' | 'stream' | 'browser' | 'telemetry' | 'history'
  const [activeSubTab, setActiveSubTab] = useState(requestedSubTab?.tab || 'search');
  const [historyCount, setHistoryCount] = useState(null);

  useEffect(() => {
    if (requestedSubTab?.tab) {
      setActiveSubTab(requestedSubTab.tab);
    }
  }, [requestedSubTab]);

  // Active Source category filter
  const [activeCatFilter, setActiveCatFilter] = useState('all');

  // Stream state: search, filter, pagination, view mode
  const [streamSearch, setStreamSearch] = useState('');
  const [streamStatusFilter, setStreamStatusFilter] = useState('all');
  const [streamSourceFilter, setStreamSourceFilter] = useState('all');
  const [streamPage, setStreamPage] = useState(1);
  const [streamViewMode, setStreamViewMode] = useState('grid'); // 'grid' | 'list'
  const pageSize = 8;

  // Browser-assisted discovery state
  const [browserUrl, setBrowserUrl] = useState('https://www.naukri.com');
  const [selectedSource, setSelectedSource] = useState('naukri');
  const [searchUrls, setSearchUrls] = useState({});
  const [browserStatus, setBrowserStatus] = useState(null);
  const [isBrowserExtracting, setIsBrowserExtracting] = useState(false);
  const [extractionResult, setExtractionResult] = useState(null);

  // Candidate skills state
  const [skillInput, setSkillInput] = useState('');
  const [localSkills, setLocalSkills] = useState(null);
  const [isSavingSkills, setIsSavingSkills] = useState(false);

  useEffect(() => {
    api.getBrowserStatus().then(st => setBrowserStatus(st)).catch(() => { });
  }, []);

  // Dynamically update external manual-link shortcuts from active user's search config
  useEffect(() => {
    const roles = searchConfig?.target_roles?.length ? searchConfig.target_roles : ['Software Engineer'];
    const locations = searchConfig?.target_locations?.length ? searchConfig.target_locations : ['Remote'];
    const primaryRole = roles[0] || 'Software Engineer';
    const primaryLoc = locations[0] || 'Remote';
    const country = (searchConfig?.target_country || '').trim();
    const currency = (searchConfig?.salary_currency || 'INR').trim().toUpperCase();
    const roleSlug = primaryRole.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/(^-|-$)/g, '');
    const locSlug = primaryLoc.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/(^-|-$)/g, '');
    const queryRole = encodeURIComponent(primaryRole);
    const queryLoc = encodeURIComponent(primaryLoc);
    const locWithCountry = country && !primaryLoc.toLowerCase().includes(country.toLowerCase())
      ? `${primaryLoc}, ${country}`
      : primaryLoc;
    const expRaw = searchConfig?.experience_years ?? searchConfig?.experience_min ?? candidate?.total_experience;
    const expParam = expRaw != null && !Number.isNaN(Number(expRaw)) ? `experience=${Math.max(0, Math.round(Number(expRaw)))}` : '';

    // Only append salary/CTC query params when the user explicitly enabled strict_ctc_filter
    const strictCtcEnabled = searchConfig?.strict_ctc_filter === true;
    const minSal = strictCtcEnabled && searchConfig?.min_salary != null && Number(searchConfig.min_salary) > 0
      ? Math.round(Number(searchConfig.min_salary))
      : null;
    const salaryTerm = minSal ? `${minSal} ${currency}` : '';
    const kwWithSalary = salaryTerm ? `${primaryRole} ${salaryTerm}` : primaryRole;
    const encodedKwWithSalary = encodeURIComponent(kwWithSalary);

    const naukriParams = [expParam, (minSal && currency === 'INR') ? `ctcFilter=${minSal}to100` : ''].filter(Boolean).join('&');
    const naukriUrl = `https://www.naukri.com/${roleSlug}-jobs-in-${locSlug}${naukriParams ? `?${naukriParams}` : ''}`;
    const linkedinUrl = `https://www.linkedin.com/jobs/search/?keywords=${encodedKwWithSalary}&location=${encodeURIComponent(locWithCountry)}&f_TPR=r604800`;
    const indeedHost = country.toLowerCase() === 'india' ? 'in.indeed.com' : 'www.indeed.com';
    const indeedUrl = `https://${indeedHost}/jobs?q=${encodedKwWithSalary}&l=${encodeURIComponent(locWithCountry)}`;
    const googleUrl = `https://www.google.com/search?q=${encodeURIComponent(`${kwWithSalary} jobs in ${locWithCountry}`)}&ibp=htl;jobs`;
    const founditUrl = `https://www.foundit.in/srp/results?query=${encodedKwWithSalary}&locations=${queryLoc}`;
    const skillsList = (candidate?.skills || []).slice(0, 3).join(', ');
    const instahyreUrl = skillsList
      ? `https://www.instahyre.com/candidate/opportunities/?matching_skills=${encodeURIComponent(skillsList)}`
      : 'https://www.instahyre.com/search-jobs/';

    setSearchUrls({
      naukri: naukriUrl,
      linkedin: linkedinUrl,
      indeed: indeedUrl,
      google_jobs: googleUrl,
      foundit: founditUrl,
      instahyre: instahyreUrl,
    });
  }, [
    searchConfig?.min_salary,
    searchConfig?.salary_currency,
    searchConfig?.strict_ctc_filter,
    searchConfig?.experience_years,
    searchConfig?.experience_min,
    searchConfig?.target_roles,
    searchConfig?.target_locations,
    searchConfig?.target_country,
    candidate,
  ]);

  const [lastCandId, setLastCandId] = useState(candidate?.id);
  if (candidate?.id !== lastCandId) {
    setLastCandId(candidate?.id);
    setLocalSkills(null);
  }
  const currentSkills = localSkills ?? (candidate?.skills || []);

  const persistSkills = async (skills) => {
    setLocalSkills(skills);
    if (!onUpdateCandidate) return;
    setIsSavingSkills(true);
    try { await onUpdateCandidate({ skills }); }
    catch (err) { console.error('Failed to save skills:', err); }
    finally { setIsSavingSkills(false); }
  };

  const handleAddSkill = (raw) => {
    const skill = raw.trim();
    if (!skill) return;
    if (currentSkills.some(s => s.toLowerCase() === skill.toLowerCase())) return;
    persistSkills([...currentSkills, skill]);
  };

  const handleRemoveSkill = (idx) => {
    persistSkills(currentSkills.filter((_, i) => i !== idx));
  };

  const handleSkillKeyDown = (e) => {
    if (e.key === 'Enter' || e.key === ',') {
      e.preventDefault();
      handleAddSkill(skillInput);
      setSkillInput('');
    } else if (e.key === 'Backspace' && !skillInput && currentSkills.length > 0) {
      handleRemoveSkill(currentSkills.length - 1);
    }
  };

  const handleBrowserExtract = async () => {
    const target = searchUrls[selectedSource] || browserUrl;
    setIsBrowserExtracting(true);
    setExtractionResult(null);
    try {
      const res = await api.runBrowserAssistedScan(target, selectedSource);
      setExtractionResult(res);
      if (res.status === 'success' && onRunDiscovery) {
        // scan completed
      }
    } catch (err) {
      setExtractionResult({ status: 'error', message: err.message });
    } finally {
      setIsBrowserExtracting(false);
    }
  };

  const enabledSources = new Set(searchConfig.enabled_sources || RECOMMENDED_SOURCE_IDS);

  const toggleSource = (sourceId) => {
    const updated = new Set(enabledSources);
    if (updated.has(sourceId)) {
      updated.delete(sourceId);
    } else {
      updated.add(sourceId);
    }
    setSearchConfig({ ...searchConfig, enabled_sources: Array.from(updated) });
  };

  const selectAllSources = () => {
    setSearchConfig({ ...searchConfig, enabled_sources: [...ALL_SOURCE_IDS] });
  };

  const selectRecommendedSources = () => {
    setSearchConfig({ ...searchConfig, enabled_sources: [...RECOMMENDED_SOURCE_IDS] });
  };

  const deselectAllSources = () => {
    setSearchConfig({ ...searchConfig, enabled_sources: [] });
  };

  const handleRolePreset = (role) => {
    const existing = Array.isArray(searchConfig.target_roles) ? searchConfig.target_roles : [];
    if (!existing.some(r => r.trim().toLowerCase() === role.toLowerCase())) {
      setSearchConfig({
        ...searchConfig,
        target_roles: [...existing, role]
      });
    }
  };

  const handleLocationPreset = (loc) => {
    const existing = Array.isArray(searchConfig.target_locations) ? searchConfig.target_locations : [];
    if (!existing.some(l => l.trim().toLowerCase() === loc.toLowerCase())) {
      setSearchConfig({
        ...searchConfig,
        target_locations: [...existing, loc]
      });
    }
  };

  // Filtered Discovered Job Stream calculations
  const filteredStream = useMemo(() => {
    let list = [...(jobStream || [])];

    if (streamStatusFilter === 'eligible') {
      list = list.filter(j => j.eligible);
    } else if (streamStatusFilter === 'insufficient') {
      list = list.filter(j => !j.eligible && j.decision === 'insufficient_jd');
    } else if (streamStatusFilter === 'ignored') {
      list = list.filter(j => !j.eligible && j.decision !== 'insufficient_jd');
    }

    if (streamSourceFilter !== 'all') {
      list = list.filter(j => (j.source || '').toLowerCase() === streamSourceFilter.toLowerCase());
    }

    if (streamSearch.trim()) {
      const q = streamSearch.toLowerCase().trim();
      list = list.filter(j =>
        (j.title || '').toLowerCase().includes(q) ||
        (j.company || '').toLowerCase().includes(q) ||
        (j.location || '').toLowerCase().includes(q) ||
        (j.source || '').toLowerCase().includes(q)
      );
    }

    return list;
  }, [jobStream, streamStatusFilter, streamSourceFilter, streamSearch]);

  const totalPages = Math.max(1, Math.ceil(filteredStream.length / pageSize));
  const paginatedStream = useMemo(() => {
    const start = (streamPage - 1) * pageSize;
    return filteredStream.slice(start, start + pageSize);
  }, [filteredStream, streamPage, pageSize]);

  // Stream metrics
  const streamEligibleCount = useMemo(() => (jobStream || []).filter(j => j.eligible).length, [jobStream]);
  const streamInsufficientCount = useMemo(() => (jobStream || []).filter(j => j.decision === 'insufficient_jd').length, [jobStream]);
  const streamFullJdCount = useMemo(() => (jobStream || []).filter(j => j.jd_status === 'FULL_JD_AVAILABLE').length, [jobStream]);

  // Available unique sources from stream
  const availableStreamSources = useMemo(() => {
    const s = new Set((jobStream || []).map(j => j.source).filter(Boolean));
    return Array.from(s).sort();
  }, [jobStream]);

  // Sub-Navigation Tabs definition
  const subNavTabs = [
    {
      id: 'search',
      label: 'Search & Sources',
      description: 'Horizontal search query controls & active job sources deck',
      icon: Search,
      badge: `${enabledSources.size}/${ALL_SOURCE_IDS.length} Active`
    },
    {
      id: 'stream',
      label: 'Discovered Stream',
      description: 'Filterable, interactive paginated live stream of discovered listings',
      icon: Compass,
      badge: jobStream?.length || 0,
      badgeVariant: streamEligibleCount > 0 ? 'success-badge' : ''
    },
    {
      id: 'browser',
      label: 'Browser-Assisted',
      description: 'Pre-targeted direct search links, Chrome session, & auto-extraction',
      icon: Globe
    },
    {
      id: 'telemetry',
      label: 'Pipeline Telemetry',
      description: 'Hard gate drop-off funnel & per-source yield analysis',
      icon: Layers,
      badge: pipelineData?.eligible != null ? `${pipelineData.eligible} Eligible` : null
    },
    {
      id: 'history',
      label: 'Scan History',
      description: 'Timestamped run logs, per-site counts, failures & audit file',
      icon: History,
      badge: historyCount != null ? `${historyCount} Runs` : null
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
            <button
              className="btn btn-gradient btn-small"
              disabled={isScanning || enabledSources.size === 0}
              onClick={onRunDiscovery}
              title="Run multi-source deterministic job scan across enabled portals in India"
            >
              {isScanning ? (
                <>
                  <RotateCcw size={13} className="spin" />
                  <span>Scanning...</span>
                </>
              ) : (
                <>
                  <Search size={13} />
                  <span>🚀 Scan Jobs Now</span>
                </>
              )}
            </button>
            <button
              className="btn btn-outline btn-small"
              onClick={onOpenImport}
              title="Paste manual HTML or JSON listings"
            >
              <Download size={13} />
              <span>Import</span>
            </button>
          </div>
        }
      />

      {/* Candidate Profile Banner — Editable Skills */}
      {candidate && (
        <div
          style={{
            background: 'linear-gradient(135deg, rgba(99, 102, 241, 0.12) 0%, rgba(15, 23, 42, 0.9) 100%)',
            border: '1px solid rgba(99, 102, 241, 0.3)',
            borderRadius: 'var(--radius-lg)',
            padding: '16px 22px',
            display: 'flex',
            flexDirection: 'column',
            gap: '12px'
          }}
        >
          {/* Top row */}
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '10px' }}>
            <div>
              <div style={{ fontSize: '11px', textTransform: 'uppercase', letterSpacing: '0.06em', color: 'var(--accent-primary)', fontWeight: 700 }}>
                Active Matching Baseline
              </div>
              <div style={{ fontSize: '17px', fontWeight: 800, color: '#fff', display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap', marginTop: '2px' }}>
                <span>{candidate.name || 'Candidate'} · {(searchConfig.experience_years != null ? searchConfig.experience_years : candidate.total_experience)} Years Experience</span>
                {searchConfig.experience_years != null && candidate.total_experience != null && Number(searchConfig.experience_years) !== Number(candidate.total_experience) && (
                  <span className="tag-badge tag-skill-candidate" style={{ fontSize: '11px', padding: '2px 8px' }}>
                    Custom Match Filter: {searchConfig.experience_years} Yrs
                  </span>
                )}
                {searchConfig.min_salary != null && Number(searchConfig.min_salary) > 0 ? (
                  <span className="tag-badge tag-skill-match" style={{ fontSize: '12px', padding: '3px 10px' }}>
                    💰 Target CTC: ≥ ₹{searchConfig.min_salary} LPA
                  </span>
                ) : (
                  <span className="tag-badge tag-skill-candidate" style={{ fontSize: '12px', padding: '3px 10px' }}>
                    Market Baseline CTC
                  </span>
                )}
              </div>
              <div style={{ fontSize: '13.5px', color: 'var(--text-muted)', marginTop: '4px', lineHeight: 1.5 }}>
                Jobs discovered will be strictly verified against this profile with zero fabrication
                {searchConfig.min_salary != null && Number(searchConfig.min_salary) > 0 ? ` and filtered strictly for ≥ ₹${searchConfig.min_salary} LPA expected CTC.` : '.'}
              </div>
            </div>
          </div>

          {/* Editable Verified Skills */}
          <div>
            <div style={{ fontSize: '12px', fontWeight: 700, color: 'var(--text-dim)', textTransform: 'uppercase', letterSpacing: '0.04em', marginBottom: '8px', display: 'flex', alignItems: 'center', gap: '8px' }}>
              <span>Verified Technical Skills ({currentSkills.length})</span>
              {isSavingSkills && <span style={{ fontWeight: 400, textTransform: 'none', color: 'var(--accent-primary)', fontSize: '11px' }}>Saving…</span>}
            </div>
            <div
              style={{
                display: 'flex',
                flexWrap: 'wrap',
                gap: '6px',
                alignItems: 'center',
                background: 'rgba(0,0,0,0.22)',
                border: '1px solid rgba(99,102,241,0.25)',
                borderRadius: 'var(--radius-sm)',
                padding: '8px 12px',
                minHeight: '44px',
                cursor: 'text',
              }}
              onClick={(e) => { e.currentTarget.querySelector('input')?.focus(); }}
            >
              {currentSkills.map((skill, idx) => (
                <span
                  key={idx}
                  className="tag-badge tag-skill-candidate"
                  style={{ display: 'inline-flex', alignItems: 'center', gap: '5px', paddingRight: '8px' }}
                >
                  {skill}
                  <button
                    type="button"
                    onClick={(e) => { e.stopPropagation(); handleRemoveSkill(idx); }}
                    style={{ background: 'none', border: 'none', cursor: 'pointer', padding: '0 1px', color: 'rgba(165,180,252,0.6)', fontSize: '12px', lineHeight: 1, display: 'flex', alignItems: 'center' }}
                    title={`Remove ${skill}`}
                  >✕</button>
                </span>
              ))}
              <input
                type="text"
                value={skillInput}
                onChange={(e) => setSkillInput(e.target.value)}
                onKeyDown={handleSkillKeyDown}
                onBlur={() => { if (skillInput.trim()) { handleAddSkill(skillInput); setSkillInput(''); } }}
                placeholder={currentSkills.length === 0 ? 'Type a skill and press Enter or comma…' : 'Add skill…'}
                style={{ background: 'none', border: 'none', outline: 'none', color: '#e2e8f0', fontSize: '13px', flex: '1 1 140px', minWidth: '110px', padding: '2px 4px' }}
              />
            </div>
            <div style={{ fontSize: '11.5px', color: 'var(--text-dim)', marginTop: '6px' }}>
              Pre-filled from resume · press <kbd style={{ background: 'rgba(99,102,241,0.15)', borderRadius: '3px', padding: '1px 5px', fontFamily: 'monospace' }}>Enter</kbd> or <kbd style={{ background: 'rgba(99,102,241,0.15)', borderRadius: '3px', padding: '1px 5px', fontFamily: 'monospace' }}>,</kbd> to add · click <b>✕</b> to remove
            </div>
          </div>
        </div>
      )}

      {/* =========================================================================
          SUB-PAGE 1: SEARCH & SOURCES (HORIZONTAL COMMAND CENTER)
         ========================================================================= */}
      {activeSubTab === 'search' && (
        <div className="horizontal-search-deck">

          {/* Main Horizontal Command Bar */}
          <div className="search-command-bar">
            <div className="card-box-header" style={{ marginBottom: '18px' }}>
              <div>
                <div className="card-box-title">
                  <Compass size={20} color="var(--accent-primary)" />
                  <span>Search Criteria & Targeting</span>
                </div>
                <div className="card-box-subtitle">
                  Configure your target roles, locations, work modes, and compensation gates across all sources
                </div>
              </div>
            </div>

            {/* Row 1: 3-Column Horizontal Grid */}
            <div className="horizontal-grid-3">
              {/* Target Roles */}
              <div className="form-group" style={{ marginBottom: 0 }}>
                <label className="form-label">Target Roles (Comma-separated)</label>
                <CommaListInput
                  className="form-input"
                  values={searchConfig.target_roles || []}
                  onChange={(nextRoles) => setSearchConfig({
                    ...searchConfig,
                    target_roles: nextRoles
                  })}
                  placeholder="e.g. Software Engineer, Backend Engineer, Java Developer"
                />
                {(searchConfig.target_roles || []).length > 0 && (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: '5px', marginTop: '8px' }}>
                    {(searchConfig.target_roles || []).map((role) => (
                      <span key={role} className="chip-item">
                        <span>{role}</span>
                        <button
                          type="button"
                          className="chip-item-remove"
                          aria-label={`Remove role ${role}`}
                          onClick={() => setSearchConfig({
                            ...searchConfig,
                            target_roles: (searchConfig.target_roles || []).filter((r) => r !== role),
                          })}
                        >
                          ×
                        </button>
                      </span>
                    ))}
                  </div>
                )}
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px', marginTop: '8px' }}>
                  {['Java Developer', 'Backend Engineer', 'Full Stack', 'Cloud / AWS', 'Python Engineer'].map(tag => (
                    <button
                      key={tag}
                      type="button"
                      className="btn btn-outline btn-small"
                      style={{ padding: '3px 9px', fontSize: '11.5px', borderRadius: 'var(--radius-full)' }}
                      onClick={() => handleRolePreset(tag)}
                    >
                      + {tag}
                    </button>
                  ))}
                </div>
              </div>

              {/* Target Locations */}
              <div className="form-group" style={{ marginBottom: 0 }}>
                <label className="form-label">Target Locations (India Allowlist)</label>
                <CommaListInput
                  className="form-input"
                  values={searchConfig.target_locations || []}
                  onChange={(nextLocations) => setSearchConfig({
                    ...searchConfig,
                    target_locations: nextLocations
                  })}
                  placeholder="e.g. Remote, Bangalore, Hyderabad, Pune, Mumbai"
                />
                {(searchConfig.target_locations || []).length > 0 && (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: '5px', marginTop: '8px' }}>
                    {(searchConfig.target_locations || []).map((loc) => (
                      <span key={loc} className="chip-item">
                        <span>{loc}</span>
                        <button
                          type="button"
                          className="chip-item-remove"
                          aria-label={`Remove location ${loc}`}
                          onClick={() => setSearchConfig({
                            ...searchConfig,
                            target_locations: (searchConfig.target_locations || []).filter((l) => l !== loc),
                          })}
                        >
                          ×
                        </button>
                      </span>
                    ))}
                  </div>
                )}
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px', marginTop: '8px' }}>
                  {['Remote', 'Bangalore', 'Hyderabad', 'Pune', 'Gurgaon'].map(tag => (
                    <button
                      key={tag}
                      type="button"
                      className="btn btn-outline btn-small"
                      style={{ padding: '3px 9px', fontSize: '11.5px', borderRadius: 'var(--radius-full)' }}
                      onClick={() => handleLocationPreset(tag)}
                    >
                      + {tag}
                    </button>
                  ))}
                </div>
              </div>

              {/* Work Mode & Freshness Controls */}
              <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '10px' }}>
                  <div>
                    <label className="form-label">Work Mode</label>
                    <select
                      className="form-select"
                      value={searchConfig.work_modes?.[0] || 'any'}
                      onChange={(e) => setSearchConfig({
                        ...searchConfig,
                        work_modes: [e.target.value]
                      })}
                    >
                      <option value="any">Any Mode</option>
                      <option value="remote">Remote Only</option>
                      <option value="hybrid">Hybrid</option>
                      <option value="on-site">On-Site</option>
                    </select>
                  </div>
                  <div>
                    <label className="form-label">Freshness</label>
                    <select
                      className="form-select"
                      value={searchConfig.freshness || 'any'}
                      onChange={(e) => setSearchConfig({
                        ...searchConfig,
                        freshness: e.target.value
                      })}
                    >
                      <option value="any">Any Time</option>
                      <option value="24h">Last 24 Hours</option>
                      <option value="3d">Last 3 Days</option>
                      <option value="7d">Last 7 Days</option>
                    </select>
                  </div>
                </div>

                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    padding: '8px 12px',
                    background: 'var(--bg-card-subtle)',
                    border: '1px solid var(--border-default)',
                    borderRadius: 'var(--radius-sm)',
                    fontSize: '12.5px',
                    marginTop: '2px'
                  }}
                >
                  <span style={{ fontWeight: 600, color: '#e2e8f0' }}>🇮🇳 India National Scope</span>
                  <span className="tag-badge tag-skill-match" style={{ fontSize: '11px', padding: '2px 8px' }}>Active</span>
                </div>
              </div>
            </div>

            {/* Row 2: Dual Deterministic Gates (Experience Range & Minimum CTC) */}
            <div className="horizontal-grid-gates">
              {/* Gate 1: Candidate Experience Range Filter Card */}
              <div className="gate-filter-box">
                <div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '8px' }}>
                    <label className="form-label" style={{ marginBottom: 0, display: 'flex', alignItems: 'center', gap: '6px' }}>
                      <Briefcase size={16} color="var(--accent-secondary)" />
                      <span>Candidate Experience (Years)</span>
                      <span className="tag-badge tag-skill-candidate" style={{ fontSize: '10.5px', textTransform: 'none', padding: '2px 8px' }}>
                        Strict Range Filter
                      </span>
                    </label>
                    {searchConfig.experience_years != null && candidate?.total_experience != null && Number(searchConfig.experience_years) !== Number(candidate.total_experience) && (
                      <button
                        type="button"
                        className="btn btn-outline btn-small"
                        style={{ fontSize: '11px', padding: '2px 8px', border: 'none', color: 'var(--text-muted)' }}
                        onClick={() => {
                          const resumeExp = candidate.total_experience;
                          setSearchConfig({ ...searchConfig, experience_years: resumeExp });
                          if (onUpdateCandidate) onUpdateCandidate({ total_experience: resumeExp });
                        }}
                      >
                        Reset to Resume ({candidate.total_experience} Yrs)
                      </button>
                    )}
                  </div>

                  <div style={{ display: 'flex', gap: '12px', alignItems: 'center', flexWrap: 'wrap' }}>
                    <div style={{ position: 'relative', width: '160px', flexShrink: 0 }}>
                      <input
                        type="number"
                        min="0"
                        max="40"
                        step="0.5"
                        className="form-input"
                        style={{ paddingRight: '45px', fontWeight: 700, fontSize: '14.5px' }}
                        value={searchConfig.experience_years ?? candidate?.total_experience ?? 4}
                        onChange={(e) => {
                          const val = e.target.value === '' ? null : Math.max(0, parseFloat(e.target.value) || 0);
                          setSearchConfig({ ...searchConfig, experience_years: val });
                          if (val != null && onUpdateCandidate) {
                            onUpdateCandidate({ total_experience: val });
                          }
                        }}
                        placeholder="e.g. 4"
                      />
                      <span style={{ position: 'absolute', right: '12px', top: '12px', color: 'var(--text-muted)', fontSize: '12px', fontWeight: 700 }}>YRS</span>
                    </div>

                    {/* Quick Experience Preset Chips */}
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px', flex: 1 }}>
                      {[1, 2, 3, 4, 5, 6, 8, 10].map((exp) => {
                        const currentVal = Number(searchConfig.experience_years ?? candidate?.total_experience ?? 4);
                        const isSelected = currentVal === exp;
                        return (
                          <button
                            key={exp}
                            type="button"
                            className={`btn btn-small ${isSelected ? 'btn-primary' : 'btn-outline'}`}
                            style={{
                              padding: '4px 9px',
                              fontSize: '11.5px',
                              borderRadius: 'var(--radius-full)',
                              fontWeight: isSelected ? 700 : 500
                            }}
                            onClick={() => {
                              setSearchConfig({ ...searchConfig, experience_years: exp });
                              if (onUpdateCandidate) {
                                onUpdateCandidate({ total_experience: exp });
                              }
                            }}
                          >
                            {isSelected ? `✓ ${exp} Yrs` : `${exp} Yrs`}
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  <div style={{ fontSize: '12px', color: 'var(--text-muted)', marginTop: '8px', lineHeight: 1.45 }}>
                    💡 <strong style={{ color: '#cbd5e1' }}>Deterministic Rule:</strong> Jobs must include your experience in range. E.g. at <strong>{searchConfig.experience_years ?? candidate?.total_experience ?? 4} Yrs</strong>: matches <span style={{ color: 'var(--success)' }}>3-8 Yrs</span> &amp; <span style={{ color: 'var(--success)' }}>&lt; 5 Yrs</span>, but rejects <span style={{ color: 'var(--danger)' }}>5+ Yrs</span> &amp; <span style={{ color: 'var(--danger)' }}>8-10 Yrs</span>.
                  </div>
                </div>

                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginTop: '12px', padding: '6px 12px', background: 'rgba(99, 102, 241, 0.08)', borderRadius: 'var(--radius-sm)', border: '1px solid rgba(99, 102, 241, 0.2)' }}>
                  <span style={{ fontSize: '12px', color: '#e2e8f0', fontWeight: 600 }}>Strict Experience Gate</span>
                  <label style={{ display: 'flex', alignItems: 'center', gap: '6px', cursor: 'pointer', fontSize: '12px', color: searchConfig.require_experience !== false ? 'var(--success)' : 'var(--text-dim)', fontWeight: 600 }}>
                    <input
                      type="checkbox"
                      checked={searchConfig.require_experience !== false}
                      onChange={(e) => setSearchConfig({ ...searchConfig, require_experience: e.target.checked })}
                      style={{ cursor: 'pointer' }}
                    />
                    <span>{searchConfig.require_experience !== false ? 'Strict Range Enforcement' : 'Soft Warning Mode'}</span>
                  </label>
                </div>
              </div>

              {/* Gate 2: Compensation Gate (Expected Minimum CTC) */}
              <div className="gate-filter-box">
                <div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '8px' }}>
                    <label className="form-label" style={{ marginBottom: 0, display: 'flex', alignItems: 'center', gap: '6px' }}>
                      <Banknote size={16} color="var(--accent-primary)" />
                      <span>Expected Minimum CTC (₹ Lakhs Per Annum)</span>
                      <span className="tag-badge tag-skill-candidate" style={{ fontSize: '10.5px', textTransform: 'none', padding: '2px 8px' }}>
                        Strict Filter
                      </span>
                    </label>
                    {searchConfig.min_salary != null && Number(searchConfig.min_salary) > 0 && (
                      <button
                        type="button"
                        className="btn btn-outline btn-small"
                        style={{ fontSize: '11px', padding: '2px 8px', border: 'none', color: 'var(--text-muted)' }}
                        onClick={() => setSearchConfig({ ...searchConfig, min_salary: null })}
                      >
                        Clear CTC
                      </button>
                    )}
                  </div>

                  <div style={{ display: 'flex', gap: '12px', alignItems: 'center', flexWrap: 'wrap' }}>
                    <div style={{ position: 'relative', width: '160px', flexShrink: 0 }}>
                      <span style={{ position: 'absolute', left: '12px', top: '10px', color: 'var(--accent-primary)', fontWeight: 700, fontSize: '15px' }}>₹</span>
                      <input
                        type="number"
                        min="0"
                        max="150"
                        step="1"
                        className="form-input"
                        style={{ paddingLeft: '28px', paddingRight: '45px', fontWeight: 700, fontSize: '14.5px' }}
                        value={searchConfig.min_salary ?? ''}
                        onChange={(e) => {
                          const val = e.target.value === '' ? null : Math.max(0, parseFloat(e.target.value) || 0);
                          setSearchConfig({ ...searchConfig, min_salary: val });
                        }}
                        placeholder="e.g. 20"
                      />
                      <span style={{ position: 'absolute', right: '12px', top: '12px', color: 'var(--text-muted)', fontSize: '12px', fontWeight: 700 }}>LPA</span>
                    </div>

                    {/* CTC Preset Pills */}
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px', flex: 1 }}>
                      {[10, 15, 20, 25, 30, 40, 50].map((ctc) => {
                        const isSelected = Number(searchConfig.min_salary) === ctc;
                        return (
                          <button
                            key={ctc}
                            type="button"
                            className={`btn btn-small ${isSelected ? 'btn-primary' : 'btn-outline'}`}
                            style={{
                              padding: '4px 9px',
                              fontSize: '11.5px',
                              borderRadius: 'var(--radius-full)',
                              fontWeight: isSelected ? 700 : 500
                            }}
                            onClick={() => setSearchConfig({ ...searchConfig, min_salary: isSelected ? null : ctc })}
                          >
                            {isSelected ? `✓ ₹${ctc} LPA` : `+ ${ctc} LPA`}
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  <div style={{ fontSize: '12px', color: 'var(--text-muted)', marginTop: '8px', lineHeight: 1.45 }}>
                    💰 <strong style={{ color: '#cbd5e1' }}>Compensation Intelligence:</strong> Verifies stated JD package &amp; employer review averages before qualifying.
                  </div>
                </div>

                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginTop: '12px', padding: '6px 12px', background: 'rgba(99, 102, 241, 0.08)', borderRadius: 'var(--radius-sm)', border: '1px solid rgba(99, 102, 241, 0.2)' }}>
                  <span style={{ fontSize: '12px', color: '#e2e8f0', fontWeight: 600 }}>Strict CTC Filter Enforcement</span>
                  <label style={{ display: 'flex', alignItems: 'center', gap: '6px', cursor: 'pointer', fontSize: '12px', color: searchConfig.strict_ctc_filter !== false ? 'var(--success)' : 'var(--text-dim)', fontWeight: 600 }}>
                    <input
                      type="checkbox"
                      checked={searchConfig.strict_ctc_filter !== false}
                      onChange={(e) => setSearchConfig({ ...searchConfig, strict_ctc_filter: e.target.checked })}
                      style={{ cursor: 'pointer' }}
                    />
                    <span>{searchConfig.strict_ctc_filter !== false ? 'Strict Filter Enabled' : 'Soft Warning Mode'}</span>
                  </label>
                </div>

                {onNavigateTab && (
                  <div style={{ marginTop: '8px', fontSize: '11.5px', color: 'var(--text-dim)', display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '8px' }}>
                    <span>
                      Global hide floor (all existing records): {searchConfig.hide_below_lpa != null && Number(searchConfig.hide_below_lpa) > 0 ? <strong style={{ color: '#fcd34d' }}>≥ ₹{searchConfig.hide_below_lpa} LPA</strong> : 'Off'}
                    </span>
                    <button
                      type="button"
                      className="btn btn-outline btn-small"
                      style={{ fontSize: '11px', padding: '2px 8px', height: '24px' }}
                      onClick={() => onNavigateTab('settings', { subTab: 'profile' })}
                    >
                      Configure in Settings
                    </button>
                  </div>
                )}
              </div>
            </div>

            {/* Row 2b: Career-Ops Precision Hygiene & Custom ATS Portals */}
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: '12px', padding: '14px', background: 'rgba(15, 23, 42, 0.45)', borderRadius: 'var(--radius-sm)', border: '1px solid var(--border-subtle)' }}>
              <div>
                <label className="form-label" style={{ fontSize: '12px' }}>Negative Filters (`word:`, `stem:`, `+`)</label>
                <CommaListInput
                  className="form-input"
                  values={searchConfig.excluded_keywords || []}
                  onChange={(nextKeywords) => setSearchConfig({ ...searchConfig, excluded_keywords: nextKeywords })}
                  placeholder="e.g. word:intern, stem:sales, php + wordpress"
                />
              </div>
              <div>
                <label className="form-label" style={{ fontSize: '12px' }}>Walk-Away Dealbreakers</label>
                <CommaListInput
                  className="form-input"
                  values={searchConfig.dealbreakers || []}
                  onChange={(nextDealbreakers) => setSearchConfig({ ...searchConfig, dealbreakers: nextDealbreakers })}
                  placeholder="e.g. bond, night shift, unpaid"
                />
              </div>
              <div>
                <label className="form-label" style={{ fontSize: '12px' }}>Blacklisted Companies</label>
                <CommaListInput
                  className="form-input"
                  values={searchConfig.excluded_companies || []}
                  onChange={(nextCompanies) => setSearchConfig({ ...searchConfig, excluded_companies: nextCompanies })}
                  placeholder="e.g. AgencyX, ConsultancyY"
                />
              </div>
              <div>
                <label className="form-label" style={{ fontSize: '12px' }}>Max Posting Age (Days) &amp; Custom ATS URLs</label>
                <div style={{ display: 'flex', gap: '8px' }}>
                  <input
                    type="number"
                    min="1"
                    max="180"
                    className="form-input"
                    style={{ width: '90px' }}
                    value={searchConfig.max_posting_age_days ?? ''}
                    onChange={(e) => setSearchConfig({ ...searchConfig, max_posting_age_days: e.target.value ? Number(e.target.value) : null })}
                    placeholder="30d"
                  />
                  <CommaListInput
                    className="form-input"
                    values={searchConfig.custom_portals || []}
                    onChange={(nextPortals) => setSearchConfig({ ...searchConfig, custom_portals: nextPortals })}
                    placeholder="https://boards.greenhouse.io/..."
                  />
                </div>
              </div>
            </div>

            {/* Row 3: Full-Width Scan Action & Status Ribbon */}
            <div className="horizontal-action-row">
              <div style={{ display: 'flex', flexDirection: 'column', gap: '3px' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '13.5px', fontWeight: 700, color: '#f8fafc', flexWrap: 'wrap' }}>
                  <span>🇮🇳 India National Scope</span>
                  <span style={{ color: 'var(--text-dim)' }}>&bull;</span>
                  <span style={{ color: 'var(--accent-secondary)' }}>Checking {enabledSources.size} Enabled Sources</span>
                  <span style={{ color: 'var(--text-dim)' }}>&bull;</span>
                  <span style={{ color: 'var(--success)' }}>Strict Experience ({searchConfig.experience_years ?? candidate?.total_experience ?? 4} Yrs) &amp; CTC Gates</span>
                </div>
                <div style={{ fontSize: '12.5px', color: 'var(--text-muted)' }}>
                  All jobs strictly evaluated against your skills, required experience bounds, and minimum compensation with zero false positives.
                </div>
              </div>

              <div>
                <button
                  className="btn btn-gradient"
                  style={{ minWidth: '240px', padding: '14px 28px', fontSize: '15.5px', fontWeight: 800, letterSpacing: '0.02em', borderRadius: 'var(--radius-md)' }}
                  disabled={isScanning || enabledSources.size === 0}
                  onClick={onRunDiscovery}
                >
                  {isScanning ? (
                    <>
                      <RotateCcw size={18} className="spin" />
                      <span>Scanning Sources in India...</span>
                    </>
                  ) : (
                    <>
                      <Search size={18} />
                      <span>🚀 FIND MATCHING JOBS</span>
                    </>
                  )}
                </button>
              </div>
            </div>
          </div>

          {/* Active Job Sources Hub (Horizontal Deck) */}
          <div className="horizontal-sources-hub">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '16px', flexWrap: 'wrap', gap: '10px' }}>
              <div>
                <div className="card-box-title" style={{ fontSize: '17px' }}>
                  <Building2 size={18} color="var(--accent-secondary)" />
                  <span>Select Active Job Sources ({enabledSources.size} of {ALL_SOURCE_IDS.length} Active)</span>
                </div>
                <div className="card-box-subtitle">
                  Toggle the platforms you wish to query during automated and on-demand discovery
                </div>
              </div>
              <div style={{ display: 'flex', gap: '8px' }}>
                <button
                  type="button"
                  className="btn btn-outline btn-small"
                  onClick={selectRecommendedSources}
                >
                  Recommended ({RECOMMENDED_SOURCE_IDS.length})
                </button>
                <button
                  type="button"
                  className="btn btn-outline btn-small"
                  onClick={selectAllSources}
                >
                  Select All ({ALL_SOURCE_IDS.length})
                </button>
                <button
                  type="button"
                  className="btn btn-outline btn-small"
                  onClick={deselectAllSources}
                >
                  Clear All
                </button>
              </div>
            </div>

            {/* Category Filter Pills */}
            <div className="source-cat-pills-bar">
              <button
                className={`source-cat-pill ${activeCatFilter === 'all' ? 'active' : ''}`}
                onClick={() => setActiveCatFilter('all')}
              >
                <span>All Categories</span>
                <span className="nav-tab-badge">{ALL_SOURCE_IDS.length}</span>
              </button>
              {SOURCE_CATEGORIES.map(cat => {
                const CatIcon = cat.icon;
                return (
                  <button
                    key={cat.id}
                    className={`source-cat-pill ${activeCatFilter === cat.id ? 'active' : ''}`}
                    onClick={() => setActiveCatFilter(cat.id)}
                  >
                    <CatIcon size={14} />
                    <span>{cat.name}</span>
                    <span className="nav-tab-badge">
                      {cat.sources.filter(s => enabledSources.has(s.id)).length}/{cat.sources.length}
                    </span>
                  </button>
                );
              })}
            </div>

            {/* Categorized Sources Multi-Grid */}
            <div className="source-cards-multi-grid">
              {SOURCE_CATEGORIES
                .filter(cat => activeCatFilter === 'all' || activeCatFilter === cat.id)
                .flatMap(cat => cat.sources)
                .map(src => {
                  const isActive = enabledSources.has(src.id);
                  return (
                    <div
                      key={src.id}
                      className={`source-toggle-card ${isActive ? 'active' : ''}`}
                      onClick={() => toggleSource(src.id)}
                    >
                      <div className="source-info">
                        <div className="source-icon-badge">
                          {src.icon}
                        </div>
                        <div>
                          <div className="source-title-text">{src.name}</div>
                          <span className="source-mode-badge">{src.desc}</span>
                        </div>
                      </div>
                      <div className="switch-control" />
                    </div>
                  );
                })}
            </div>
          </div>

        </div>
      )}

      {/* =========================================================================
          SUB-PAGE 2: DISCOVERED JOB STREAM (MODERN INTERACTIVE STREAM HUB)
         ========================================================================= */}
      {activeSubTab === 'stream' && (
        <div className="stream-hub">

          {/* Summary Stats Ribbon */}
          <div className="stream-stats-ribbon">
            <div className="stream-stat-item">
              <div className="stream-stat-icon" style={{ background: 'rgba(99, 102, 241, 0.15)', color: '#818cf8' }}>
                <Compass size={20} />
              </div>
              <div>
                <div className="stream-stat-val">{jobStream?.length || 0}</div>
                <div className="stream-stat-label">Discovered in Stream</div>
              </div>
            </div>

            <div className="stream-stat-item">
              <div className="stream-stat-icon" style={{ background: 'rgba(16, 185, 129, 0.15)', color: '#34d399' }}>
                <CheckCircle size={20} />
              </div>
              <div>
                <div className="stream-stat-val" style={{ color: 'var(--success)' }}>{streamEligibleCount}</div>
                <div className="stream-stat-label">Passed Hard Gates</div>
              </div>
            </div>

            <div className="stream-stat-item">
              <div className="stream-stat-icon" style={{ background: 'rgba(245, 158, 11, 0.15)', color: '#fbbf24' }}>
                <AlertCircle size={20} />
              </div>
              <div>
                <div className="stream-stat-val" style={{ color: '#fbbf24' }}>{streamInsufficientCount}</div>
                <div className="stream-stat-label">Awaiting Full JD</div>
              </div>
            </div>

            <div className="stream-stat-item">
              <div className="stream-stat-icon" style={{ background: 'rgba(56, 189, 248, 0.15)', color: '#38bdf8' }}>
                <Layers size={20} />
              </div>
              <div>
                <div className="stream-stat-val" style={{ color: '#38bdf8' }}>{streamFullJdCount}</div>
                <div className="stream-stat-label">Full JDs Available</div>
              </div>
            </div>
          </div>

          {/* Stream Filter & Search Toolbar */}
          <div className="stream-toolbar">
            <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flex: '1 1 300px' }}>
              <div style={{ position: 'relative', width: '100%', maxWidth: '360px' }}>
                <Search size={15} style={{ position: 'absolute', left: '12px', top: '12px', color: 'var(--text-dim)' }} />
                <input
                  type="text"
                  className="form-input"
                  style={{ paddingLeft: '34px', fontSize: '13.5px' }}
                  placeholder="Search stream by role, company, location..."
                  value={streamSearch}
                  onChange={(e) => { setStreamSearch(e.target.value); setStreamPage(1); }}
                />
              </div>

              {availableStreamSources.length > 0 && (
                <select
                  className="form-select"
                  style={{ width: 'auto', minWidth: '150px', fontSize: '13px' }}
                  value={streamSourceFilter}
                  onChange={(e) => { setStreamSourceFilter(e.target.value); setStreamPage(1); }}
                >
                  <option value="all">All Sources ({availableStreamSources.length})</option>
                  {availableStreamSources.map(s => (
                    <option key={s} value={s}>{s.toUpperCase()}</option>
                  ))}
                </select>
              )}
            </div>

            {/* Status Filter Pills */}
            <div className="stream-filter-pills">
              <button
                className={`stream-pill-btn ${streamStatusFilter === 'all' ? 'active' : ''}`}
                onClick={() => { setStreamStatusFilter('all'); setStreamPage(1); }}
              >
                <span>All ({jobStream?.length || 0})</span>
              </button>
              <button
                className={`stream-pill-btn ${streamStatusFilter === 'eligible' ? 'active' : ''}`}
                onClick={() => { setStreamStatusFilter('eligible'); setStreamPage(1); }}
              >
                <span>✓ Eligible ({streamEligibleCount})</span>
              </button>
              <button
                className={`stream-pill-btn ${streamStatusFilter === 'insufficient' ? 'active' : ''}`}
                onClick={() => { setStreamStatusFilter('insufficient'); setStreamPage(1); }}
              >
                <span>⚠️ Insufficient JD ({streamInsufficientCount})</span>
              </button>
              <button
                className={`stream-pill-btn ${streamStatusFilter === 'ignored' ? 'active' : ''}`}
                onClick={() => { setStreamStatusFilter('ignored'); setStreamPage(1); }}
              >
                <span>✕ Filtered Out ({((jobStream?.length || 0) - streamEligibleCount - streamInsufficientCount)})</span>
              </button>
            </div>

            {/* View Mode Toggle */}
            <div style={{ display: 'flex', gap: '4px' }}>
              <button
                className={`btn btn-small ${streamViewMode === 'grid' ? 'btn-primary' : 'btn-outline'}`}
                style={{ padding: '6px 12px' }}
                onClick={() => setStreamViewMode('grid')}
                title="Grid view"
              >
                <span>Grid</span>
              </button>
              <button
                className={`btn btn-small ${streamViewMode === 'list' ? 'btn-primary' : 'btn-outline'}`}
                style={{ padding: '6px 12px' }}
                onClick={() => setStreamViewMode('list')}
                title="List view"
              >
                <span>List</span>
              </button>
            </div>
          </div>

          {/* Job Stream Listings Display */}
          {filteredStream.length === 0 ? (
            <div className="card-box" style={{ textAlign: 'center', padding: '60px 20px', color: 'var(--text-muted)' }}>
              <Compass size={40} color="var(--text-dim)" style={{ margin: '0 auto 14px' }} />
              <div style={{ fontSize: '16px', fontWeight: 700, color: '#fff' }}>No Job Stream Listings Found</div>
              <div style={{ fontSize: '13.5px', margin: '6px auto 16px', maxWidth: '420px', lineHeight: 1.5 }}>
                {jobStream?.length === 0
                  ? 'Run discovery or launch browser-assisted scanning to stream live opportunities.'
                  : 'No jobs match your current search and filter criteria. Try clearing filters.'}
              </div>
              <button className="btn btn-gradient btn-small" onClick={onRunDiscovery} disabled={isScanning}>
                <Search size={14} />
                <span>Run Discovery Scan</span>
              </button>
            </div>
          ) : (
            <>
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: streamViewMode === 'grid' ? 'repeat(auto-fill, minmax(460px, 1fr))' : '1fr',
                  gap: '14px'
                }}
              >
                {paginatedStream.map((job, idx) => {
                  let tagBadge = <span className="tag-badge tag-skill-missing">✕ IGNORED</span>;
                  let borderClass = 'ignored-border';
                  if (job.eligible) {
                    tagBadge = <span className="tag-badge tag-skill-match">✓ ELIGIBLE</span>;
                    borderClass = 'eligible-border';
                  } else if (job.decision === 'insufficient_jd') {
                    tagBadge = <span className="tag-badge tag-jd-partial">⚠️ INSUFFICIENT JD</span>;
                    borderClass = 'insufficient-border';
                  }

                  let jdBadge = <span className="tag-badge tag-jd-snippet">SNIPPET</span>;
                  if (job.jd_status === 'FULL_JD_AVAILABLE') jdBadge = <span className="tag-badge tag-jd-full">FULL JD</span>;
                  else if (job.jd_status === 'PARTIAL_JD') jdBadge = <span className="tag-badge tag-jd-partial">PARTIAL</span>;

                  return (
                    <div key={job.job_id || idx} className="stream-card-item">
                      <div className="stream-card-header">
                        <div style={{ display: 'flex', gap: '12px', alignItems: 'flex-start' }}>
                          <div
                            style={{
                              width: '42px',
                              height: '42px',
                              borderRadius: 'var(--radius-sm)',
                              background: 'linear-gradient(135deg, #1e293b, #0f172a)',
                              border: '1px solid var(--border-default)',
                              display: 'flex',
                              alignItems: 'center',
                              justifyContent: 'center',
                              fontWeight: 800,
                              fontSize: '16px',
                              color: '#a5b4fc',
                              flexShrink: 0
                            }}
                          >
                            {(job.company || 'J')[0]}
                          </div>
                          <div>
                            <div className="stream-card-title">{job.title}</div>
                            <div className="stream-card-meta">
                              <span style={{ fontWeight: 600, color: '#f1f5f9' }}>{job.company}</span>
                              <span>&bull;</span>
                              <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                                <MapPin size={13} />
                                {job.location || 'India'}
                              </span>
                              <span>&bull;</span>
                              <span style={{ textTransform: 'uppercase', fontSize: '11px', color: 'var(--text-dim)' }}>
                                {job.source || 'web'}
                              </span>
                            </div>
                          </div>
                        </div>

                        <div style={{ display: 'flex', gap: '6px', alignItems: 'center', flexShrink: 0 }}>
                          {jdBadge}
                          {tagBadge}
                        </div>
                      </div>

                      {/* Gating Evaluation / Reason Banner */}
                      {job.reasons?.[0] && (
                        <div className={`stream-reason-banner ${borderClass}`}>
                          {job.reasons[0]}
                        </div>
                      )}

                      {/* Matched Skills Chips */}
                      {job.matched_skills?.length > 0 && (
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '5px' }}>
                          {job.matched_skills.slice(0, 4).map((s, sIdx) => (
                            <span key={sIdx} className="tag-badge tag-skill-match" style={{ fontSize: '11px', padding: '2px 8px' }}>
                              ✓ {s}
                            </span>
                          ))}
                          {job.matched_skills.length > 4 && (
                            <span style={{ fontSize: '11px', color: 'var(--text-dim)', alignSelf: 'center' }}>
                              +{job.matched_skills.length - 4} more
                            </span>
                          )}
                        </div>
                      )}

                      {/* Card Action Footer */}
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: '6px', paddingTop: '10px', borderTop: '1px solid var(--border-subtle)' }}>
                        <div style={{ fontSize: '12px', color: 'var(--text-dim)', display: 'flex', gap: '10px', flexWrap: 'wrap' }}>
                          {(() => {
                            const postedInfo = formatJobTimestamp(job.posted_at);
                            const foundInfo = formatJobTimestamp(getJobFoundRaw(job, { allowCreatedAt: true }), { includeTime: true });
                            return (
                              <>
                                <span title={postedInfo ? `Posted on job board: ${postedInfo.title}` : 'Posting date not listed'}>
                                  Posted: {postedInfo ? `${postedInfo.shortDate}${postedInfo.relative ? ` (${postedInfo.relative})` : ''}` : 'Not listed'}
                                </span>
                                {foundInfo && (
                                  <span title={`First discovered by job scan: ${foundInfo.title}`}>
                                    &bull; Found: {foundInfo.shortDate}{foundInfo.relative ? ` (${foundInfo.relative})` : ''}
                                  </span>
                                )}
                              </>
                            );
                          })()}
                        </div>
                        <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
                          {onViewJobDetail && (
                            <button
                              className="btn btn-outline btn-small"
                              onClick={() => onViewJobDetail(job.job_id || job.id)}
                            >
                              <Eye size={13} />
                              <span>Inspect JD</span>
                            </button>
                          )}
                          {job.eligible && onTailorJob && (
                            <button
                              className="btn btn-secondary btn-small"
                              onClick={() => onTailorJob(job.job_id || job.id)}
                            >
                              <FileEdit size={13} />
                              <span>Tailor Pack</span>
                            </button>
                          )}
                          {job.url && (
                            <a href={job.url} target="_blank" rel="noreferrer" style={{ textDecoration: 'none' }}>
                              <button className="btn btn-outline btn-small" style={{ padding: '6px 8px' }} title="Open original posting">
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

              {/* Pagination Controls Bar with Editable Page Input */}
              <PaginationBar
                currentPage={streamPage}
                totalPages={totalPages}
                onPageChange={(p) => {
                  setStreamPage(p);
                  window.scrollTo({ top: 0, behavior: 'smooth' });
                }}
                totalItems={filteredStream.length}
                pageSize={pageSize}
                itemLabel="listings"
              />
            </>
          )}

        </div>
      )}

      {/* =========================================================================
          SUB-PAGE 3: BROWSER-ASSISTED DISCOVERY
         ========================================================================= */}
      {activeSubTab === 'browser' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>

          <div className="card-box">
            <div className="card-box-header">
              <div>
                <div className="card-box-title">
                  <Globe size={20} color="var(--accent-primary)" />
                  <span>Browser-Assisted Discovery (Section 13)</span>
                </div>
                <div className="card-box-subtitle">
                  User-controlled authenticated browsing: launch persistent Chrome, log into portals, and auto-extract visible listings
                </div>
              </div>
              {browserStatus && (
                <span className="tag-badge" style={{ background: 'rgba(16, 185, 129, 0.15)', color: '#34d399', fontSize: '12px' }}>
                  {browserStatus.playwright_available ? '✓ Playwright Ready' : 'Manual Session Mode'}
                </span>
              )}
            </div>

            {/* Direct Pre-Targeted Search Links Bar */}
            <div style={{ marginBottom: '20px' }}>
              <div style={{ fontSize: '13px', fontWeight: 700, color: 'var(--text-dim)', textTransform: 'uppercase', letterSpacing: '0.04em', marginBottom: '10px' }}>
                Pre-Targeted Search Portals (India CTC Filter Pre-Baked)
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '10px' }}>
                {searchUrls.naukri && (
                  <a href={searchUrls.naukri} target="_blank" rel="noreferrer" style={{ textDecoration: 'none' }}>
                    <button type="button" className="btn btn-outline" style={{ fontSize: '13px' }}>
                      <span>Naukri Search ↗</span>
                    </button>
                  </a>
                )}
                {searchUrls.linkedin && (
                  <a href={searchUrls.linkedin} target="_blank" rel="noreferrer" style={{ textDecoration: 'none' }}>
                    <button type="button" className="btn btn-outline" style={{ fontSize: '13px' }}>
                      <span>LinkedIn Jobs ↗</span>
                    </button>
                  </a>
                )}
                {searchUrls.indeed && (
                  <a href={searchUrls.indeed} target="_blank" rel="noreferrer" style={{ textDecoration: 'none' }}>
                    <button type="button" className="btn btn-outline" style={{ fontSize: '13px' }}>
                      <span>Indeed India ↗</span>
                    </button>
                  </a>
                )}
                {searchUrls.instahyre && (
                  <a href={searchUrls.instahyre} target="_blank" rel="noreferrer" style={{ textDecoration: 'none' }}>
                    <button type="button" className="btn btn-outline" style={{ fontSize: '13px' }}>
                      <span>Instahyre Opportunities ↗</span>
                    </button>
                  </a>
                )}
                {searchUrls.google_jobs && (
                  <a href={searchUrls.google_jobs} target="_blank" rel="noreferrer" style={{ textDecoration: 'none' }}>
                    <button type="button" className="btn btn-outline" style={{ fontSize: '13px' }}>
                      <span>Google Jobs ↗</span>
                    </button>
                  </a>
                )}
              </div>
            </div>

            {/* Launch Chrome & Extraction Bar */}
            <div style={{ display: 'flex', gap: '12px', flexWrap: 'wrap', alignItems: 'center', padding: '18px', background: 'var(--bg-card-subtle)', borderRadius: 'var(--radius-md)', border: '1px solid var(--border-default)' }}>
              <div style={{ display: 'flex', flexDirection: 'column', gap: '4px', flex: '1 1 200px' }}>
                <label className="form-label" style={{ marginBottom: 0 }}>Target Portal</label>
                <select
                  className="form-select"
                  style={{ marginBottom: 0 }}
                  value={selectedSource}
                  onChange={(e) => {
                    setSelectedSource(e.target.value);
                    const target = searchUrls[e.target.value] || 'https://www.naukri.com';
                    setBrowserUrl(target);
                  }}
                >
                  <option value="naukri">Naukri.com (India)</option>
                  <option value="linkedin">LinkedIn Jobs</option>
                  <option value="indeed">Indeed India</option>
                  <option value="instahyre">Instahyre</option>
                </select>
              </div>

              <div style={{ display: 'flex', gap: '10px', alignItems: 'flex-end', flexWrap: 'wrap' }}>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => onLaunchBrowser(searchUrls[selectedSource] || browserUrl)}
                  title="Launch persistent Chrome session"
                >
                  <Globe size={15} />
                  <span>Open Chrome Session</span>
                </button>

                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={handleBrowserExtract}
                  disabled={isBrowserExtracting}
                  title="Extract visible listings via Playwright"
                >
                  <Play size={15} />
                  <span>{isBrowserExtracting ? 'Extracting Listings...' : 'Auto-Extract Visible Cards'}</span>
                </button>

                <button
                  type="button"
                  className="btn btn-outline"
                  onClick={onOpenImport}
                  title="Paste raw HTML or JSON directly"
                >
                  <Download size={15} />
                  <span>Manual Paste Import</span>
                </button>
              </div>
            </div>

            {/* Extraction Result Feedback */}
            {extractionResult && (
              <div
                style={{
                  marginTop: '16px',
                  padding: '12px 16px',
                  borderRadius: 'var(--radius-sm)',
                  fontSize: '13.5px',
                  background: extractionResult.status === 'success' ? 'rgba(16, 185, 129, 0.12)' : 'rgba(239, 68, 68, 0.12)',
                  border: extractionResult.status === 'success' ? '1px solid rgba(16, 185, 129, 0.3)' : '1px solid rgba(239, 68, 68, 0.3)',
                  color: extractionResult.status === 'success' ? '#34d399' : '#f87171'
                }}
              >
                {extractionResult.status === 'success' ? (
                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                    <CheckCircle size={16} />
                    <span>Extracted {extractionResult.extracted} listings &bull; {extractionResult.eligible} strictly eligible &bull; Added to Stream</span>
                  </div>
                ) : (
                  <div>{extractionResult.message || 'Extraction halted. Please complete login in Chrome and re-try.'}</div>
                )}
              </div>
            )}

            {browserFeedback && (
              <div style={{ marginTop: '12px', fontSize: '13px', color: '#a5b4fc' }}>
                {browserFeedback}
              </div>
            )}

            <div style={{ fontSize: '12px', color: 'var(--text-dim)', fontStyle: 'italic', borderTop: '1px solid var(--border-subtle)', paddingTop: '12px', marginTop: '16px' }}>
              🛡️ Section 13 Safety Invariant: Automated anti-bot bypass is strictly prohibited. You log in manually; the agent extracts visible cards into the deterministic matching pipeline.
            </div>
          </div>

        </div>
      )}

      {/* =========================================================================
          SUB-PAGE 4: PIPELINE TELEMETRY & YIELDS
         ========================================================================= */}
      {activeSubTab === 'telemetry' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>

          {/* Pipeline Telemetry Breakdown */}
          {pipelineData ? (
            <div className="card-box">
              <div className="card-box-header">
                <div>
                  <div className="card-box-title">
                    <Layers size={20} color="var(--accent-primary)" />
                    <span>Discovery & Matching Pipeline Breakdown</span>
                  </div>
                  <div className="card-box-subtitle">
                    Live telemetry across every deterministic gate from raw fetch to strict eligibility
                  </div>
                </div>
              </div>

              <div className="pipeline-metrics-grid">
                <div className="pipeline-step-item">
                  <span className="pipeline-step-val" style={{ color: 'var(--text-muted)' }}>
                    {pipelineData.raw_fetched ?? 0}
                  </span>
                  <span className="pipeline-step-name">Raw Fetched</span>
                </div>
                <div className="pipeline-step-item">
                  <span className="pipeline-step-val" style={{ color: 'var(--danger)' }}>
                    {pipelineData.location_rejected ?? 0}
                  </span>
                  <span className="pipeline-step-name">Location Filtered</span>
                </div>
                <div className="pipeline-step-item">
                  <span className="pipeline-step-val">
                    {pipelineData.discovered ?? 0}
                  </span>
                  <span className="pipeline-step-name">Valid Discovered</span>
                </div>
                <div className="pipeline-step-item">
                  <span className="pipeline-step-val">
                    {pipelineData.deduplicated ?? 0}
                  </span>
                  <span className="pipeline-step-name">Deduplicated</span>
                </div>
                <div className="pipeline-step-item">
                  <span className="pipeline-step-val" style={{ color: 'var(--danger)' }}>
                    {pipelineData.ctc_rejected ?? 0}
                  </span>
                  <span className="pipeline-step-name">Below Expected CTC</span>
                </div>
                <div className="pipeline-step-item">
                  <span className="pipeline-step-val" style={{ color: '#fbbf24' }}>
                    {pipelineData.insufficient_jd ?? 0}
                  </span>
                  <span className="pipeline-step-name">Insufficient JD</span>
                </div>
                <div className="pipeline-step-item">
                  <span className="pipeline-step-val" style={{ color: 'var(--warning)' }}>
                    {pipelineData.skill_rejected ?? 0}
                  </span>
                  <span className="pipeline-step-name">Skill Filtered</span>
                </div>
                <div className="pipeline-step-item">
                  <span className="pipeline-step-val" style={{ color: 'var(--success)' }}>
                    {pipelineData.total_eligible != null ? (
                      <span title={`${pipelineData.eligible ?? 0} added in this run, ${pipelineData.total_eligible} cumulative total`}>
                        {pipelineData.eligible ?? 0} <span style={{ fontSize: '11px', color: 'var(--text-muted)' }}>({pipelineData.total_eligible} total)</span>
                      </span>
                    ) : (
                      pipelineData.eligible ?? 0
                    )}
                  </span>
                  <span className="pipeline-step-name">Passed Hard Gates</span>
                </div>
                <div className="pipeline-step-item">
                  <span className="pipeline-step-val" style={{ color: 'var(--accent-primary)' }}>
                    {pipelineData.strong_matches ?? 0}
                  </span>
                  <span className="pipeline-step-name">Strong Matches</span>
                </div>
              </div>
            </div>
          ) : (
            <div className="card-box" style={{ textAlign: 'center', padding: '40px 20px', color: 'var(--text-muted)' }}>
              <Layers size={36} color="var(--text-dim)" style={{ margin: '0 auto 12px' }} />
              <div style={{ fontSize: '15px', fontWeight: 700, color: '#fff' }}>No Active Scan Telemetry Yet</div>
              <div style={{ fontSize: '13px', margin: '4px auto 14px' }}>
                Run discovery from the Search &amp; Sources tab to view gate-by-gate pass and rejection metrics.
              </div>
            </div>
          )}

          {/* Per-Source Breakdown Table */}
          {pipelineData?.source_breakdown?.length > 0 && (
            <div className="card-box">
              <div className="card-box-header">
                <div>
                  <div className="card-box-title">
                    <Sparkles size={20} color="var(--success)" />
                    <span>Per-Source Discovery &amp; Hard Gate Results</span>
                  </div>
                  <div className="card-box-subtitle">
                    Granular breakdown of yield and gating efficiency by source adapter
                  </div>
                </div>
              </div>

              <div style={{ overflowX: 'auto' }}>
                <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '13px' }}>
                  <thead>
                    <tr style={{ borderBottom: '1px solid var(--border-default)', color: 'var(--text-muted)', textAlign: 'left' }}>
                      <th style={{ padding: '12px 10px' }}>Source Platform</th>
                      <th>Mode / Status</th>
                      <th style={{ textAlign: 'right' }}>Raw</th>
                      <th style={{ textAlign: 'right' }}>Loc Filtered</th>
                      <th style={{ textAlign: 'right' }}>CTC Rej</th>
                      <th style={{ textAlign: 'right' }}>Duplicates</th>
                      <th style={{ textAlign: 'right' }}>Full JDs</th>
                      <th style={{ textAlign: 'right' }}>Insufficient</th>
                      <th style={{ textAlign: 'right' }}>Skill Rej</th>
                      <th style={{ textAlign: 'right' }}>Exp Rej</th>
                      <th style={{ textAlign: 'right', color: 'var(--success)', fontWeight: 800 }}>Eligible</th>
                      <th style={{ textAlign: 'center' }}>Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {pipelineData.source_breakdown.map((sb, idx) => {
                      let badgeClass = 'tag-skill-candidate';
                      if (sb.status === 'SUCCESS') badgeClass = 'tag-skill-match';
                      else if (sb.mode === 'BROWSER_LOGIN_REQUIRED' || sb.status === 'ERROR') badgeClass = 'tag-skill-missing';

                      return (
                        <tr key={idx} style={{ borderBottom: '1px solid var(--border-subtle)' }}>
                          <td style={{ padding: '12px 10px', fontWeight: 700, color: '#f1f5f9' }}>
                            {sb.display_name}
                          </td>
                          <td>
                            <span className={`tag-badge ${badgeClass}`} style={{ fontSize: '11px' }}>
                              {sb.mode}
                            </span>
                          </td>
                          <td style={{ textAlign: 'right', fontWeight: 600 }}>{sb.raw_found}</td>
                          <td style={{ textAlign: 'right', color: 'var(--danger)' }}>{sb.location_rejected}</td>
                          <td style={{ textAlign: 'right', color: 'var(--danger)', fontWeight: (sb.ctc_rejected || 0) > 0 ? 700 : 400 }}>{sb.ctc_rejected ?? 0}</td>
                          <td style={{ textAlign: 'right', color: 'var(--text-dim)' }}>{sb.duplicates_skipped}</td>
                          <td style={{ textAlign: 'right', color: '#38bdf8' }}>{sb.full_jds}</td>
                          <td style={{ textAlign: 'right', color: '#fbbf24' }}>{sb.insufficient_jd}</td>
                          <td style={{ textAlign: 'right', color: 'var(--warning)' }}>{sb.skill_rejected}</td>
                          <td style={{ textAlign: 'right', color: 'var(--danger)' }}>{sb.experience_rejected}</td>
                          <td style={{ textAlign: 'right', fontWeight: 800, color: 'var(--success)' }}>{sb.eligible}</td>
                          <td style={{ textAlign: 'center' }}>
                            {sb.url && (
                              <a href={sb.url} target="_blank" rel="noreferrer">
                                <button className="btn btn-outline btn-small" style={{ padding: '4px 10px', fontSize: '12px' }}>
                                  Open ↗
                                </button>
                              </a>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}

        </div>
      )}

      {/* =========================================================================
          SUB-PAGE 5: SCAN HISTORY & AUDIT LOG
         ========================================================================= */}
      {activeSubTab === 'history' && (
        <ScanHistoryPanel
          refreshKey={historyRefreshKey}
          onCountChange={setHistoryCount}
          onNavigateTab={onNavigateTab}
        />
      )}

    </div>
  );
}
