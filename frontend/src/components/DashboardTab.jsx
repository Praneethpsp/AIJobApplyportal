import React, { useState, useMemo } from 'react';
import { 
  Search, 
  CheckCircle, 
  FilterX, 
  Send, 
  UploadCloud, 
  Sparkles, 
  ArrowRight,
  TrendingUp,
  Award,
  Briefcase,
  AlertTriangle,
  Clock,
  ExternalLink,
  Layers,
  BarChart3,
  Calendar,
  Building2,
  ChevronRight,
  Check,
  FileEdit,
  Eye,
  Bookmark,
  MapPin,
  Banknote,
  SlidersHorizontal,
  RotateCcw,
  ShieldCheck,
  FileSearch,
  Download,
  LayoutDashboard
} from 'lucide-react';
import SubNavBar from './SubNavBar';
import KpiDrilldownModal from './KpiDrilldownModal';
import { SkeletonKpiGrid } from './ui/LoadingSkeleton';
import { api } from '../api';

export default function DashboardTab({
  dashboardData,
  candidate,
  matches = [],
  applications = [],
  ignoredMatches = [],
  isLoading = false,
  onUploadClick,
  onNavigateTab,
  onOpenImport,
  onTailorJob,
  onUpdateAppStatus,
  onViewJobDetail,
  onOpenAtsAudit,
  onOpenInterviewPrep,
  onUpdateCandidate
}) {
  // Sub-navigation: 'overview' | 'top_matches' | 'analytics'
  const [activeSubTab, setActiveSubTab] = useState('overview');

  const [selectedKpi, setSelectedKpi] = useState(null);
  const [skillInput, setSkillInput] = useState('');
  const [localSkills, setLocalSkills] = useState(null);
  const [isSavingSkills, setIsSavingSkills] = useState(false);

  const [lastCandId, setLastCandId] = useState(candidate?.id);
  if (candidate?.id !== lastCandId) {
    setLastCandId(candidate?.id);
    setLocalSkills(null);
  }
  const currentSkills = localSkills ?? (candidate?.skills || []);

  const handleAddSkill = (raw) => {
    const skill = raw.trim();
    if (!skill) return;
    if (currentSkills.some(s => s.toLowerCase() === skill.toLowerCase())) return;
    const updated = [...currentSkills, skill];
    setLocalSkills(updated);
    persistSkills(updated);
  };

  const handleRemoveSkill = (idx) => {
    const updated = currentSkills.filter((_, i) => i !== idx);
    setLocalSkills(updated);
    persistSkills(updated);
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

  const persistSkills = async (skills) => {
    if (!onUpdateCandidate) return;
    setIsSavingSkills(true);
    try {
      await onUpdateCandidate({ skills });
    } catch (err) {
      console.error('Failed to save skills:', err);
    } finally {
      setIsSavingSkills(false);
    }
  };

  const {
    total_jobs = 0,
    eligible_count = 0,
    ignored_count = 0,
    insufficient_jd_count = 0,
    applications_count = 0,
    interviews_count = 0,
    offers_count = 0,
    overdue_count = 0,
    quiet_applications_count = 0,
    overdue_followups = [],
    funnel_metrics = {}
  } = dashboardData || {};

  const stages = funnel_metrics.funnel_stages || funnel_metrics.counts || {
    discovered: total_jobs,
    eligible: eligible_count,
    saved: 0,
    applied: applications_count,
    recruiter_contact: 0,
    screening: 0,
    interview: 0,
    final_round: 0,
    offer: 0,
    rejected: 0,
  };

  const rates = funnel_metrics.conversion_rates || funnel_metrics.rates || {
    eligibility_rate: total_jobs > 0 ? Math.round((eligible_count / total_jobs) * 1000) / 10 : 0,
    application_rate: eligible_count > 0 ? Math.round((applications_count / eligible_count) * 1000) / 10 : 0,
    response_rate: 0,
    interview_rate: 0,
    offer_rate: 0,
  };

  const interviewCount = (interviews_count || 0) || 
    ((stages.screening || 0) + (stages.interview || 0) + (stages.final_round || 0)) ||
    applications.filter(a => ['screening', 'interview_1', 'interview_2', 'final_round', 'interview'].includes((a.status || '').toLowerCase()) || (a.status || '').toLowerCase().includes('interview') || (a.status || '').toLowerCase().includes('screening')).length;

  const offerCount = (offers_count || 0) || 
    (stages.offer || 0) || 
    applications.filter(a => ['offer', 'offered', 'hired'].includes((a.status || '').toLowerCase())).length;

  const sourcePerformance = funnel_metrics.source_performance || [];
  const rolePerformance = funnel_metrics.role_performance || [];
  const recentActivity = funnel_metrics.recent_activity || [];
  const scoreCalibration = funnel_metrics.score_calibration || {};
  const vendorAnalysis = funnel_metrics.vendor_analysis || [];
  const viaChannelAnalysis = funnel_metrics.via_channel_analysis || [];
  const blockerAnalysis = funnel_metrics.blocker_analysis || [];
  const techStackGaps = funnel_metrics.tech_stack_gaps || [];

  // --- Top Matching Jobs Filters State ---
  const [sourceFilter, setSourceFilter] = useState('all');
  const [minScoreFilter, setMinScoreFilter] = useState(0);
  const [locationFilter, setLocationFilter] = useState('all');
  const [companyFilter, setCompanyFilter] = useState('');
  const [roleFilter, setRoleFilter] = useState('');
  const [postedFilter, setPostedFilter] = useState('all');
  const [statusFilter, setStatusFilter] = useState('all');
  const [applyingJobId, setApplyingJobId] = useState(null);

  // Available unique sources & locations from matches
  const availableSources = useMemo(() => {
    const s = new Set((matches || []).map(m => m.source).filter(Boolean));
    return Array.from(s).sort();
  }, [matches]);

  const filteredTopMatches = useMemo(() => {
    let list = [...(matches || [])];

    if (sourceFilter !== 'all') {
      list = list.filter(m => (m.source || '').toLowerCase() === sourceFilter.toLowerCase());
    }

    if (minScoreFilter > 0) {
      list = list.filter(m => (m.score || 0) >= minScoreFilter);
    }

    if (locationFilter !== 'all') {
      list = list.filter(m => (m.location || '').toLowerCase().includes(locationFilter.toLowerCase()));
    }

    if (companyFilter.trim()) {
      const q = companyFilter.toLowerCase().trim();
      list = list.filter(m => (m.company || '').toLowerCase().includes(q));
    }

    if (roleFilter.trim()) {
      const q = roleFilter.toLowerCase().trim();
      list = list.filter(m => (m.title || '').toLowerCase().includes(q));
    }

    if (postedFilter === '24h') {
      const dayAgo = new Date(Date.now() - 24 * 3600 * 1000).toISOString();
      list = list.filter(m => (m.posted_at || m.evaluated_at || '') >= dayAgo);
    } else if (postedFilter === '3d') {
      const threeDaysAgo = new Date(Date.now() - 3 * 24 * 3600 * 1000).toISOString();
      list = list.filter(m => (m.posted_at || m.evaluated_at || '') >= threeDaysAgo);
    } else if (postedFilter === '7d') {
      const sevenDaysAgo = new Date(Date.now() - 7 * 24 * 3600 * 1000).toISOString();
      list = list.filter(m => (m.posted_at || m.evaluated_at || '') >= sevenDaysAgo);
    }

    if (statusFilter === 'unapplied') {
      list = list.filter(m => m.application_status !== 'applied');
    } else if (statusFilter === 'saved') {
      list = list.filter(m => m.application_status === 'saved');
    } else if (statusFilter === 'applied') {
      list = list.filter(m => m.application_status === 'applied');
    } else if (statusFilter === 'interviewing') {
      list = list.filter(m => ['screening', 'interview_1', 'interview_2', 'final_round'].includes(m.application_status));
    } else if (statusFilter === 'offer') {
      list = list.filter(m => m.application_status === 'offer');
    }

    list.sort((a, b) => (b.score || 0) - (a.score || 0));
    return list;
  }, [matches, sourceFilter, minScoreFilter, locationFilter, companyFilter, roleFilter, postedFilter, statusFilter]);

  const handleApplyClick = async (jobId) => {
    if (!onUpdateAppStatus) return;
    setApplyingJobId(jobId);
    try {
      await onUpdateAppStatus(jobId, 'applied');
    } finally {
      setApplyingJobId(null);
    }
  };

  const resetFilters = () => {
    setSourceFilter('all');
    setMinScoreFilter(0);
    setLocationFilter('all');
    setCompanyFilter('');
    setRoleFilter('');
    setPostedFilter('all');
    setStatusFilter('all');
  };

  // Sub-Navigation Tabs definition
  const subNavTabs = [
    {
      id: 'overview',
      label: 'Overview & Funnel',
      description: 'Executive KPIs, candidate profile baseline & conversion pipeline',
      icon: LayoutDashboard,
      badge: `${eligible_count} Eligible`
    },
    {
      id: 'top_matches',
      label: 'Top Matching Jobs',
      description: 'Highest-yield filtered job matches with 1-click tailoring and application actions',
      icon: Sparkles,
      badge: filteredTopMatches.length,
      badgeVariant: 'success-badge'
    },
    {
      id: 'analytics',
      label: 'Performance & Analytics',
      description: 'Source yield breakdown, role classification, & recent activity log',
      icon: BarChart3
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
            {onOpenAtsAudit && (
              <button 
                className="btn btn-secondary btn-small"
                onClick={onOpenAtsAudit}
                title="Audit PDF resume against ATS parsers"
              >
                <ShieldCheck size={14} color="var(--accent-primary)" />
                <span>ATS Audit</span>
              </button>
            )}
            <button
              className="btn btn-outline btn-small"
              onClick={() => window.open(api.getOfflineHtmlUrl(), '_blank')}
              title="Download self-contained offline HTML analytics dashboard"
            >
              <Download size={14} color="var(--success)" />
              <span>Offline Export</span>
            </button>
          </div>
        }
      />

      {/* Quiet Applications Alert Banner */}
      {quiet_applications_count > 0 && (
        <div 
          style={{ 
            background: 'linear-gradient(135deg, rgba(245, 158, 11, 0.15), rgba(180, 83, 9, 0.1))',
            border: '1px solid rgba(245, 158, 11, 0.35)',
            borderRadius: 'var(--radius-md)',
            padding: '14px 20px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '16px'
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
            <div style={{ width: '38px', height: '38px', borderRadius: '50%', background: 'rgba(245, 158, 11, 0.25)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#f59e0b', flexShrink: 0 }}>
              <Clock size={20} />
            </div>
            <div>
              <div style={{ fontWeight: 800, color: '#f59e0b', fontSize: '15px' }}>
                {quiet_applications_count} Application{quiet_applications_count > 1 ? 's' : ''} Quiet (&ge; 10 Days Without Status Change)
              </div>
              <div style={{ fontSize: '13px', color: 'var(--text-muted)', marginTop: '2px' }}>
                Follow up with recruiters using automated polite templates tailored for Email, LinkedIn, or Portal.
              </div>
            </div>
          </div>
          <button 
            className="btn btn-secondary btn-small"
            style={{ borderColor: 'rgba(245, 158, 11, 0.5)', color: '#fbbf24' }}
            onClick={() => onNavigateTab('tracker')}
          >
            <span>Review in Tracker</span>
            <ChevronRight size={14} />
          </button>
        </div>
      )}

      {/* Overdue Follow-ups Alert Banner */}
      {overdue_count > 0 && (
        <div 
          style={{ 
            background: 'linear-gradient(135deg, rgba(239, 68, 68, 0.15), rgba(185, 28, 28, 0.1))',
            border: '1px solid rgba(239, 68, 68, 0.35)',
            borderRadius: 'var(--radius-md)',
            padding: '14px 20px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '16px'
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
            <div style={{ width: '38px', height: '38px', borderRadius: '50%', background: 'rgba(239, 68, 68, 0.25)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#f87171', flexShrink: 0 }}>
              <AlertTriangle size={20} />
            </div>
            <div>
              <div style={{ fontWeight: 800, color: '#f87171', fontSize: '15px' }}>
                {overdue_count} Follow-Up{overdue_count > 1 ? 's' : ''} Require Immediate Attention
              </div>
              <div style={{ fontSize: '13px', color: 'var(--text-muted)', marginTop: '2px' }}>
                {overdue_followups[0]?.title} at {overdue_followups[0]?.company} ({overdue_followups[0]?.next_followup_date})
                {overdue_count > 1 && ` and ${overdue_count - 1} other application(s)`}
              </div>
            </div>
          </div>
          <button 
            className="btn btn-primary btn-small"
            style={{ background: '#ef4444', borderColor: '#ef4444' }}
            onClick={() => onNavigateTab('tracker')}
          >
            <span>View Tracker</span>
            <ChevronRight size={14} />
          </button>
        </div>
      )}

      {/* =========================================================================
          SUB-PAGE 1: OVERVIEW & FUNNEL
         ========================================================================= */}
      {activeSubTab === 'overview' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>

          {/* Guided Getting-Started Checklist (shown until resume + jobs + matches are established) */}
          {!isLoading && (!candidate || total_jobs === 0 || eligible_count === 0) && (
            <section className="onboarding-card" aria-label="Getting started checklist">
              <div className="onboarding-header">
                <div>
                  <h2 className="onboarding-title">Get started with PSP JobTal</h2>
                  <p className="onboarding-subtitle">
                    Follow these three quick steps to build your shortlisted job pipeline.
                  </p>
                </div>
              </div>
              <div className="onboarding-steps">
                <div className={`onboarding-step ${candidate ? 'done' : ''}`}>
                  <div className="onboarding-step-top">
                    <span className="onboarding-step-num">{candidate ? '✓' : '1'}</span>
                    <span>Upload your resume</span>
                  </div>
                  <p className="onboarding-step-desc">
                    Extract verified skills and years of experience so every match stays accurate.
                  </p>
                  <button type="button" className={`btn btn-small ${candidate ? 'btn-secondary' : 'btn-primary'}`} onClick={onUploadClick}>
                    <UploadCloud size={14} />
                    <span>{candidate ? 'Update Resume' : 'Upload Resume'}</span>
                  </button>
                </div>

                <div className={`onboarding-step ${total_jobs > 0 ? 'done' : ''}`}>
                  <div className="onboarding-step-top">
                    <span className="onboarding-step-num">{total_jobs > 0 ? '✓' : '2'}</span>
                    <span>Discover or import jobs</span>
                  </div>
                  <p className="onboarding-step-desc">
                    Run a multi-source search for your target roles and locations, or paste job links.
                  </p>
                  <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
                    <button type="button" className="btn btn-small btn-secondary" onClick={() => onNavigateTab('discovery', 'all')}>
                      <span>Open Discover</span>
                    </button>
                    <button type="button" className="btn btn-small btn-outline" onClick={onOpenImport}>
                      <span>Import Links</span>
                    </button>
                  </div>
                </div>

                <div className={`onboarding-step ${eligible_count > 0 ? 'done' : ''}`}>
                  <div className="onboarding-step-top">
                    <span className="onboarding-step-num">{eligible_count > 0 ? '✓' : '3'}</span>
                    <span>Review & apply</span>
                  </div>
                  <p className="onboarding-step-desc">
                    Tailor your resume with zero fabrication and track interviews and follow-ups.
                  </p>
                  <button type="button" className="btn btn-small btn-outline" onClick={() => onNavigateTab('matches', 'all')}>
                    <span>View Matches</span>
                  </button>
                </div>
              </div>
            </section>
          )}

          {isLoading ? (
            <SkeletonKpiGrid count={7} />
          ) : (
          /* 7 Hero KPI Cards */
          <div className="grid-cols-7">
            <div 
              className="kpi-card" 
              style={{ '--card-accent': '#6366f1' }}
              role="button"
              tabIndex={0}
              onClick={() => setSelectedKpi('jobs_found')}
              onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setSelectedKpi('jobs_found'); } }}
              title="Click to view discovered feeds and sources"
            >
              <div className="kpi-header">
                <span style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
                  JOBS FOUND
                  <button 
                    className="kpi-direct-link"
                    title="Go to Discovery Tab"
                    onClick={(e) => { e.stopPropagation(); onNavigateTab('discovery', 'all'); }}
                  >
                    <ExternalLink size={12} />
                  </button>
                </span>
                <div className="kpi-icon-bubble" style={{ '--icon-bg': 'rgba(99, 102, 241, 0.15)', '--icon-color': '#818cf8' }}>
                  <Search size={16} />
                </div>
              </div>
              <div className="kpi-val">{total_jobs}</div>
              <div className="kpi-sub">Total discovered listings</div>
              <div className="kpi-click-hint">
                <span>Inspect Feeds</span>
                <ChevronRight size={12} />
              </div>
            </div>

            <div 
              className="kpi-card" 
              style={{ '--card-accent': '#10b981' }}
              role="button"
              tabIndex={0}
              onClick={() => setSelectedKpi('eligible')}
              onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setSelectedKpi('eligible'); } }}
              title="Click to inspect eligible job matches"
            >
              <div className="kpi-header">
                <span style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
                  ELIGIBLE
                  <button 
                    className="kpi-direct-link"
                    title="Go to Matches Tab"
                    onClick={(e) => { e.stopPropagation(); onNavigateTab('matches', 'all'); }}
                  >
                    <ExternalLink size={12} />
                  </button>
                </span>
                <div className="kpi-icon-bubble" style={{ '--icon-bg': 'rgba(16, 185, 129, 0.15)', '--icon-color': '#34d399' }}>
                  <CheckCircle size={16} />
                </div>
              </div>
              <div className="kpi-val" style={{ color: 'var(--success)' }}>{eligible_count}</div>
              <div className="kpi-sub">Passed skill &amp; exp gates</div>
              <div className="kpi-click-hint">
                <span>View Matches</span>
                <ChevronRight size={12} />
              </div>
            </div>

            <div 
              className="kpi-card" 
              style={{ '--card-accent': '#f59e0b' }}
              role="button"
              tabIndex={0}
              onClick={() => setSelectedKpi('insufficient_jd')}
              onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setSelectedKpi('insufficient_jd'); } }}
              title="Click to view snippets awaiting full JDs"
            >
              <div className="kpi-header">
                <span style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
                  INSUFFICIENT JD
                  <button 
                    className="kpi-direct-link"
                    title="Go to Ignored Tab (Filtered to Insufficient JDs)"
                    onClick={(e) => { e.stopPropagation(); onNavigateTab('ignored', 'insufficient'); }}
                  >
                    <ExternalLink size={12} />
                  </button>
                </span>
                <div className="kpi-icon-bubble" style={{ '--icon-bg': 'rgba(245, 158, 11, 0.15)', '--icon-color': '#fbbf24' }}>
                  <FileSearch size={16} />
                </div>
              </div>
              <div className="kpi-val" style={{ color: '#fbbf24' }}>{insufficient_jd_count}</div>
              <div className="kpi-sub">Snippets awaiting full JD</div>
              <div className="kpi-click-hint">
                <span>Filter Insufficient</span>
                <ChevronRight size={12} />
              </div>
            </div>

            <div 
              className="kpi-card" 
              style={{ '--card-accent': '#ef4444' }}
              role="button"
              tabIndex={0}
              onClick={() => setSelectedKpi('ignored')}
              onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setSelectedKpi('ignored'); } }}
              title="Click to view non-qualifying jobs and rejection audit"
            >
              <div className="kpi-header">
                <span style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
                  IGNORED
                  <button 
                    className="kpi-direct-link"
                    title="Go to Ignored Tab"
                    onClick={(e) => { e.stopPropagation(); onNavigateTab('ignored', 'all'); }}
                  >
                    <ExternalLink size={12} />
                  </button>
                </span>
                <div className="kpi-icon-bubble" style={{ '--icon-bg': 'rgba(239, 68, 68, 0.15)', '--icon-color': '#f87171' }}>
                  <FilterX size={16} />
                </div>
              </div>
              <div className="kpi-val" style={{ color: 'var(--danger)' }}>{ignored_count}</div>
              <div className="kpi-sub">Strict gate failures logged</div>
              <div className="kpi-click-hint">
                <span>Inspect Failures</span>
                <ChevronRight size={12} />
              </div>
            </div>

            <div 
              className="kpi-card" 
              style={{ '--card-accent': '#8b5cf6' }}
              role="button"
              tabIndex={0}
              onClick={() => setSelectedKpi('applications')}
              onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setSelectedKpi('applications'); } }}
              title="Click to view all active applications"
            >
              <div className="kpi-header">
                <span style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
                  APPLICATIONS
                  <button 
                    className="kpi-direct-link"
                    title="Go to Application Tracker"
                    onClick={(e) => { e.stopPropagation(); onNavigateTab('tracker', 'all'); }}
                  >
                    <ExternalLink size={12} />
                  </button>
                </span>
                <div className="kpi-icon-bubble" style={{ '--icon-bg': 'rgba(139, 92, 246, 0.15)', '--icon-color': '#c084fc' }}>
                  <Send size={16} />
                </div>
              </div>
              <div className="kpi-val" style={{ color: 'var(--accent-secondary)' }}>{applications_count}</div>
              <div className="kpi-sub">Active pipeline entries</div>
              <div className="kpi-click-hint">
                <span>View Pipeline</span>
                <ChevronRight size={12} />
              </div>
            </div>

            <div 
              className="kpi-card" 
              style={{ '--card-accent': '#ec4899' }}
              role="button"
              tabIndex={0}
              onClick={() => setSelectedKpi('interviews')}
              onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setSelectedKpi('interviews'); } }}
              title="Click to view interview details, prep and stages"
            >
              <div className="kpi-header">
                <span style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
                  INTERVIEWS
                  <button 
                    className="kpi-direct-link"
                    title="Go to Tracker (Filtered to Interviews)"
                    onClick={(e) => { e.stopPropagation(); onNavigateTab('tracker', 'interview'); }}
                  >
                    <ExternalLink size={12} />
                  </button>
                </span>
                <div className="kpi-icon-bubble" style={{ '--icon-bg': 'rgba(236, 72, 153, 0.15)', '--icon-color': '#f472b6' }}>
                  <Calendar size={16} />
                </div>
              </div>
              <div className="kpi-val" style={{ color: '#f472b6' }}>{interviewCount}</div>
              <div className="kpi-sub">Screening &amp; tech rounds</div>
              <div className="kpi-click-hint">
                <span>Inspect {interviewCount} Interview{interviewCount !== 1 ? 's' : ''}</span>
                <ChevronRight size={12} />
              </div>
            </div>

            <div 
              className="kpi-card" 
              style={{ '--card-accent': '#059669' }}
              role="button"
              tabIndex={0}
              onClick={() => setSelectedKpi('offers')}
              onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setSelectedKpi('offers'); } }}
              title="Click to view offers"
            >
              <div className="kpi-header">
                <span style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
                  OFFERS
                  <button 
                    className="kpi-direct-link"
                    title="Go to Tracker (Filtered to Offers)"
                    onClick={(e) => { e.stopPropagation(); onNavigateTab('tracker', 'offer'); }}
                  >
                    <ExternalLink size={12} />
                  </button>
                </span>
                <div className="kpi-icon-bubble" style={{ '--icon-bg': 'rgba(5, 150, 105, 0.2)', '--icon-color': '#10b981' }}>
                  <Award size={16} />
                </div>
              </div>
              <div className="kpi-val" style={{ color: '#10b981' }}>{offerCount}</div>
              <div className="kpi-sub">Confirmed offers received 🎉</div>
              <div className="kpi-click-hint">
                <span>View Offers</span>
                <ChevronRight size={12} />
              </div>
            </div>
          </div>
          )}

          {/* Candidate Profile + Recruitment Funnel Grid */}
          <div className="grid-cols-2">
            
            {/* Candidate Profile Card */}
            <div className="card-box">
              <div className="card-box-header">
                <div>
                  <div className="card-box-title">
                    <Award size={20} color="var(--accent-primary)" />
                    <span>Candidate Master Profile</span>
                  </div>
                  <div className="card-box-subtitle">
                    Deterministic matching baseline extracted from verified resume
                  </div>
                </div>
                <button className="btn btn-outline btn-small" onClick={onUploadClick}>
                  <UploadCloud size={14} />
                  <span>{candidate ? 'Update Resume' : 'Upload Resume'}</span>
                </button>
              </div>

              {candidate ? (
                <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '14px' }}>
                    <div 
                      style={{ 
                        width: '50px', 
                        height: '50px', 
                        borderRadius: 'var(--radius-md)', 
                        background: 'var(--accent-gradient)',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        fontSize: '22px',
                        fontWeight: 800,
                        color: '#fff'
                      }}
                    >
                      {(candidate.name || 'C')[0]}
                    </div>
                    <div>
                      <div style={{ fontSize: '18px', fontWeight: 700, color: '#fff' }}>
                        {candidate.name || 'Candidate Profile'}
                      </div>
                      <div style={{ fontSize: '13.5px', color: 'var(--text-muted)' }}>
                        {candidate.total_experience} Years Verified Experience &bull; {candidate.email || 'No email provided'}
                      </div>
                    </div>
                  </div>

                  <div>
                    <div style={{ fontSize: '12px', fontWeight: 700, color: 'var(--text-dim)', textTransform: 'uppercase', marginBottom: '8px', letterSpacing: '0.04em', display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                      <span>Verified Technical Skills ({currentSkills.length})</span>
                      {isSavingSkills && <span style={{ fontSize: '11px', color: 'var(--accent-primary)', fontWeight: 400, textTransform: 'none' }}>Saving…</span>}
                    </div>
                    <div
                      style={{
                        display: 'flex',
                        flexWrap: 'wrap',
                        gap: '6px',
                        alignItems: 'center',
                        maxHeight: '160px',
                        overflowY: 'auto',
                        background: 'rgba(0,0,0,0.22)',
                        border: '1px solid rgba(99,102,241,0.25)',
                        borderRadius: 'var(--radius-sm)',
                        padding: '10px 12px',
                        cursor: 'text',
                      }}
                      onClick={(e) => {
                        const inp = e.currentTarget.querySelector('input');
                        if (inp) inp.focus();
                      }}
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
                            style={{
                              background: 'none',
                              border: 'none',
                              cursor: 'pointer',
                              padding: '0 1px',
                              color: 'rgba(165,180,252,0.6)',
                              fontSize: '12px',
                              lineHeight: 1,
                              display: 'flex',
                              alignItems: 'center',
                            }}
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
                        placeholder={currentSkills.length === 0 ? 'Type a skill, press Enter or comma…' : 'Add skill…'}
                        style={{
                          background: 'none',
                          border: 'none',
                          outline: 'none',
                          color: '#e2e8f0',
                          fontSize: '13px',
                          flex: '1 1 130px',
                          minWidth: '100px',
                          padding: '2px 4px',
                        }}
                      />
                    </div>
                  </div>

                  <div style={{ display: 'flex', gap: '10px', paddingTop: '12px', borderTop: '1px solid var(--border-subtle)' }}>
                    <button 
                      className="btn btn-primary" 
                      style={{ flex: 1 }}
                      onClick={() => onNavigateTab('discovery')}
                    >
                      <Search size={15} />
                      <span>Configure Discovery Search</span>
                    </button>
                    <button 
                      className="btn btn-secondary"
                      onClick={() => setActiveSubTab('top_matches')}
                    >
                      <span>Top Matches ({eligible_count})</span>
                      <ArrowRight size={15} />
                    </button>
                  </div>
                </div>
              ) : (
                <div 
                  style={{ 
                    border: '2px dashed var(--border-default)', 
                    borderRadius: 'var(--radius-md)', 
                    padding: '36px 20px', 
                    textAlign: 'center',
                    background: 'rgba(255, 255, 255, 0.01)'
                  }}
                >
                  <UploadCloud size={40} color="var(--accent-primary)" style={{ margin: '0 auto 12px' }} />
                  <div style={{ fontSize: '16px', fontWeight: 700, color: '#fff' }}>No Candidate Resume Uploaded</div>
                  <div style={{ fontSize: '13.5px', color: 'var(--text-muted)', maxWidth: '380px', margin: '6px auto 18px', lineHeight: 1.5 }}>
                    Upload your resume (PDF, DOCX, TXT) to automatically extract verified skills, experience, and unlock deterministic matching.
                  </div>
                  <button className="btn btn-gradient" onClick={onUploadClick}>
                    <UploadCloud size={16} />
                    <span>Upload Candidate Resume</span>
                  </button>
                </div>
              )}
            </div>

            {/* 10-Stage Recruitment Conversion Funnel */}
            <div className="card-box">
              <div className="card-box-header">
                <div>
                  <div className="card-box-title">
                    <TrendingUp size={20} color="var(--success)" />
                    <span>Recruitment Conversion Funnel</span>
                  </div>
                  <div className="card-box-subtitle">
                    Telemetry from discovery through recruiter contact to offers
                  </div>
                </div>
                <button className="btn btn-outline btn-small" onClick={() => onNavigateTab('tracker')}>
                  <span>Open Tracker</span>
                  <ChevronRight size={14} />
                </button>
              </div>

              {/* 10-Stage Progression Track */}
              <div style={{ marginBottom: '18px' }}>
                <div className="funnel-10-stage">
                  <div className="funnel-stage-cell" style={{ background: 'rgba(71, 85, 105, 0.25)' }}>
                    <div className="funnel-stage-count">{stages.discovered || 0}</div>
                    <div className="funnel-stage-label">Discovered</div>
                  </div>
                  <div className="funnel-stage-cell" style={{ background: 'rgba(59, 130, 246, 0.2)' }}>
                    <div className="funnel-stage-count" style={{ color: '#60a5fa' }}>{stages.eligible || 0}</div>
                    <div className="funnel-stage-label">Eligible</div>
                  </div>
                  <div className="funnel-stage-cell" style={{ background: 'rgba(100, 116, 139, 0.2)' }}>
                    <div className="funnel-stage-count">{stages.saved || 0}</div>
                    <div className="funnel-stage-label">Saved</div>
                  </div>
                  <div className="funnel-stage-cell" style={{ background: 'rgba(99, 102, 241, 0.25)' }}>
                    <div className="funnel-stage-count" style={{ color: '#818cf8' }}>{stages.applied || 0}</div>
                    <div className="funnel-stage-label">Applied</div>
                  </div>
                  <div className="funnel-stage-cell" style={{ background: 'rgba(139, 92, 246, 0.2)' }}>
                    <div className="funnel-stage-count" style={{ color: '#c084fc' }}>{stages.recruiter_contact || 0}</div>
                    <div className="funnel-stage-label">Recruiter</div>
                  </div>
                  <div className="funnel-stage-cell" style={{ background: 'rgba(236, 72, 153, 0.2)' }}>
                    <div className="funnel-stage-count" style={{ color: '#f472b6' }}>{stages.screening || 0}</div>
                    <div className="funnel-stage-label">Screening</div>
                  </div>
                  <div className="funnel-stage-cell" style={{ background: 'rgba(244, 63, 94, 0.2)' }}>
                    <div className="funnel-stage-count" style={{ color: '#fb7185' }}>{stages.interview || 0}</div>
                    <div className="funnel-stage-label">Interview</div>
                  </div>
                  <div className="funnel-stage-cell" style={{ background: 'rgba(16, 185, 129, 0.2)' }}>
                    <div className="funnel-stage-count" style={{ color: '#34d399' }}>{stages.final_round || 0}</div>
                    <div className="funnel-stage-label">Final</div>
                  </div>
                  <div className="funnel-stage-cell" style={{ background: 'rgba(5, 150, 105, 0.3)' }}>
                    <div className="funnel-stage-count" style={{ color: '#10b981' }}>{stages.offer || 0}</div>
                    <div className="funnel-stage-label">Offer 🎉</div>
                  </div>
                  <div className="funnel-stage-cell" style={{ background: 'rgba(239, 68, 68, 0.15)' }}>
                    <div className="funnel-stage-count" style={{ color: '#f87171' }}>{stages.rejected || 0}</div>
                    <div className="funnel-stage-label">Closed</div>
                  </div>
                </div>
              </div>

              {/* Conversion Rates Tiles */}
              <div className="grid-cols-5" style={{ textAlign: 'center', marginBottom: '18px' }}>
                <div style={{ background: 'var(--bg-card-subtle)', padding: '12px 6px', borderRadius: 'var(--radius-sm)', border: '1px solid var(--border-default)' }}>
                  <div style={{ fontSize: '18px', fontWeight: 800, color: '#38bdf8' }}>{rates.eligibility_rate}%</div>
                  <div style={{ fontSize: '11px', color: 'var(--text-muted)', marginTop: '3px' }}>Eligibility Rate</div>
                </div>
                <div style={{ background: 'var(--bg-card-subtle)', padding: '12px 6px', borderRadius: 'var(--radius-sm)', border: '1px solid var(--border-default)' }}>
                  <div style={{ fontSize: '18px', fontWeight: 800, color: '#818cf8' }}>{rates.application_rate}%</div>
                  <div style={{ fontSize: '11px', color: 'var(--text-muted)', marginTop: '3px' }}>Application Rate</div>
                </div>
                <div style={{ background: 'var(--bg-card-subtle)', padding: '12px 6px', borderRadius: 'var(--radius-sm)', border: '1px solid var(--border-default)' }}>
                  <div style={{ fontSize: '18px', fontWeight: 800, color: '#c084fc' }}>{rates.response_rate || 0}%</div>
                  <div style={{ fontSize: '11px', color: 'var(--text-muted)', marginTop: '3px' }}>Response Rate</div>
                </div>
                <div style={{ background: 'var(--bg-card-subtle)', padding: '12px 6px', borderRadius: 'var(--radius-sm)', border: '1px solid var(--border-default)' }}>
                  <div style={{ fontSize: '18px', fontWeight: 800, color: '#f472b6' }}>{rates.interview_rate}%</div>
                  <div style={{ fontSize: '11px', color: 'var(--text-muted)', marginTop: '3px' }}>Interview Rate</div>
                </div>
                <div style={{ background: 'var(--bg-card-subtle)', padding: '12px 6px', borderRadius: 'var(--radius-sm)', border: '1px solid var(--border-default)' }}>
                  <div style={{ fontSize: '18px', fontWeight: 800, color: '#34d399' }}>{rates.offer_rate}%</div>
                  <div style={{ fontSize: '11px', color: 'var(--text-muted)', marginTop: '3px' }}>Offer Rate</div>
                </div>
              </div>

              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '12px 16px', background: 'var(--bg-card-subtle)', borderRadius: 'var(--radius-sm)', border: '1px solid var(--border-default)' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '13px', color: 'var(--text-muted)' }}>
                  <Sparkles size={15} color="var(--accent-primary)" />
                  <span>Import custom listings from browser sessions</span>
                </div>
                <button className="btn btn-outline btn-small" onClick={onOpenImport}>
                  <span>Browser Bulk Import ↗</span>
                </button>
              </div>

            </div>

          </div>

        </div>
      )}

      {/* =========================================================================
          SUB-PAGE 2: TOP MATCHING JOBS
         ========================================================================= */}
      {activeSubTab === 'top_matches' && (
        <div className="card-box">
          <div className="card-box-header" style={{ marginBottom: '16px', flexWrap: 'wrap', gap: '14px' }}>
            <div>
              <div className="card-box-title" style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                <Sparkles size={20} color="var(--accent-primary)" />
                <span>Top Ranked Matching Opportunities</span>
                <span className="tag-badge tag-skill-match" style={{ fontSize: '12px' }}>
                  {filteredTopMatches.length} Eligible
                </span>
              </div>
              <div className="card-box-subtitle">
                Opportunities meeting all verified experience, skill, and expected CTC parameters
              </div>
            </div>
            <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
              <button 
                className="btn btn-outline btn-small"
                onClick={resetFilters}
                title="Reset all filters"
              >
                <RotateCcw size={13} />
                <span>Reset Filters</span>
              </button>
              <button 
                className="btn btn-primary btn-small"
                onClick={() => onNavigateTab('matches')}
              >
                <span>Full Matches Workspace</span>
                <ArrowRight size={14} />
              </button>
            </div>
          </div>

          {/* 7 Section 29 Filter Controls */}
          <div 
            style={{ 
              display: 'grid', 
              gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))', 
              gap: '12px',
              padding: '16px',
              background: 'var(--bg-card-subtle)',
              borderRadius: 'var(--radius-sm)',
              border: '1px solid var(--border-default)',
              marginBottom: '20px'
            }}
          >
            {/* 1. Source Filter */}
            <div>
              <label style={{ fontSize: '11.5px', fontWeight: 700, color: 'var(--text-dim)', textTransform: 'uppercase', display: 'block', marginBottom: '6px' }}>
                Source
              </label>
              <select
                className="form-select"
                style={{ width: '100%', marginBottom: 0, padding: '7px 10px', fontSize: '13px' }}
                value={sourceFilter}
                onChange={(e) => setSourceFilter(e.target.value)}
              >
                <option value="all">All Sources</option>
                {availableSources.map(s => (
                  <option key={s} value={s}>{s.replace('_', ' ').toUpperCase()}</option>
                ))}
              </select>
            </div>

            {/* 2. Score Filter */}
            <div>
              <label style={{ fontSize: '11.5px', fontWeight: 700, color: 'var(--text-dim)', textTransform: 'uppercase', display: 'block', marginBottom: '6px' }}>
                Min Score
              </label>
              <select
                className="form-select"
                style={{ width: '100%', marginBottom: 0, padding: '7px 10px', fontSize: '13px' }}
                value={minScoreFilter}
                onChange={(e) => setMinScoreFilter(Number(e.target.value))}
              >
                <option value={0}>Any Score</option>
                <option value={85}>≥ 85% (Top Affinity)</option>
                <option value={80}>≥ 80% (Strong Match)</option>
                <option value={70}>≥ 70% (Solid Fit)</option>
              </select>
            </div>

            {/* 3. Location Filter */}
            <div>
              <label style={{ fontSize: '11.5px', fontWeight: 700, color: 'var(--text-dim)', textTransform: 'uppercase', display: 'block', marginBottom: '6px' }}>
                Location
              </label>
              <select
                className="form-select"
                style={{ width: '100%', marginBottom: 0, padding: '7px 10px', fontSize: '13px' }}
                value={locationFilter}
                onChange={(e) => setLocationFilter(e.target.value)}
              >
                <option value="all">All Locations</option>
                <option value="remote">Remote Only</option>
                <option value="bangalore">Bangalore</option>
                <option value="hyderabad">Hyderabad</option>
                <option value="gurgaon">Gurgaon / NCR</option>
                <option value="pune">Pune</option>
              </select>
            </div>

            {/* 4. Company Search */}
            <div>
              <label style={{ fontSize: '11.5px', fontWeight: 700, color: 'var(--text-dim)', textTransform: 'uppercase', display: 'block', marginBottom: '6px' }}>
                Company
              </label>
              <input
                className="form-input"
                style={{ width: '100%', marginBottom: 0, padding: '7px 10px', fontSize: '13px' }}
                placeholder="e.g. Google, ADP"
                value={companyFilter}
                onChange={(e) => setCompanyFilter(e.target.value)}
              />
            </div>

            {/* 5. Role Search */}
            <div>
              <label style={{ fontSize: '11.5px', fontWeight: 700, color: 'var(--text-dim)', textTransform: 'uppercase', display: 'block', marginBottom: '6px' }}>
                Role / Title
              </label>
              <input
                className="form-input"
                style={{ width: '100%', marginBottom: 0, padding: '7px 10px', fontSize: '13px' }}
                placeholder="e.g. Java, Backend"
                value={roleFilter}
                onChange={(e) => setRoleFilter(e.target.value)}
              />
            </div>

            {/* 6. Posted Date */}
            <div>
              <label style={{ fontSize: '11.5px', fontWeight: 700, color: 'var(--text-dim)', textTransform: 'uppercase', display: 'block', marginBottom: '6px' }}>
                Freshness
              </label>
              <select
                className="form-select"
                style={{ width: '100%', marginBottom: 0, padding: '7px 10px', fontSize: '13px' }}
                value={postedFilter}
                onChange={(e) => setPostedFilter(e.target.value)}
              >
                <option value="all">Any Time</option>
                <option value="24h">Last 24 Hours</option>
                <option value="3d">Last 3 Days</option>
                <option value="7d">Last 7 Days</option>
              </select>
            </div>

            {/* 7. Application Status */}
            <div>
              <label style={{ fontSize: '11.5px', fontWeight: 700, color: 'var(--text-dim)', textTransform: 'uppercase', display: 'block', marginBottom: '6px' }}>
                Status
              </label>
              <select
                className="form-select"
                style={{ width: '100%', marginBottom: 0, padding: '7px 10px', fontSize: '13px' }}
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
              >
                <option value="all">All Statuses</option>
                <option value="unapplied">Unapplied Only</option>
                <option value="saved">Saved</option>
                <option value="applied">Applied</option>
                <option value="interviewing">Interviewing</option>
                <option value="offer">Offers</option>
              </select>
            </div>
          </div>

          {/* Top Matches Stream List */}
          {filteredTopMatches.length === 0 ? (
            <div style={{ padding: '40px 20px', textAlign: 'center', color: 'var(--text-muted)', fontSize: '14px' }}>
              No jobs match the current filter selection. Try adjusting or resetting filters.
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
              {filteredTopMatches.slice(0, 10).map((job) => {
                const isApplied = job.application_status === 'applied';
                const isSaved = job.application_status === 'saved';
                const scoreVal = job.score ? job.score.toFixed(0) : '85';

                return (
                  <div 
                    key={job.job_id} 
                    style={{ 
                      display: 'flex', 
                      alignItems: 'center', 
                      justifyContent: 'space-between', 
                      flexWrap: 'wrap',
                      gap: '16px',
                      padding: '16px 20px', 
                      background: 'rgba(255, 255, 255, 0.02)', 
                      borderRadius: 'var(--radius-sm)',
                      border: '1px solid var(--border-subtle)',
                      transition: 'border-color 0.2s, background 0.2s'
                    }}
                  >
                    {/* Left: Job Meta & Skills */}
                    <div style={{ flex: '1 1 360px' }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap', marginBottom: '6px' }}>
                        <span style={{ fontSize: '16px', fontWeight: 700, color: '#f8fafc' }}>
                          {job.title}
                        </span>
                        <span className="tag-badge tag-skill-match" style={{ fontSize: '12px', fontWeight: 800 }}>
                          {scoreVal}% PASS
                        </span>
                        {isApplied && (
                          <span className="tag-badge tag-applied" style={{ fontSize: '11px' }}>
                            ✓ APPLIED
                          </span>
                        )}
                        {isSaved && !isApplied && (
                          <span className="tag-badge tag-saved" style={{ fontSize: '11px' }}>
                            ★ SAVED
                          </span>
                        )}
                      </div>
                      
                      <div style={{ display: 'flex', alignItems: 'center', gap: '12px', fontSize: '13.5px', color: 'var(--text-muted)', flexWrap: 'wrap' }}>
                        <span style={{ color: '#cbd5e1', fontWeight: 600 }}>{job.company}</span>
                        <span>&bull;</span>
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                          <MapPin size={13} />
                          {job.location}
                        </span>
                        <span>&bull;</span>
                        <span style={{ textTransform: 'uppercase', fontSize: '11px', color: 'var(--text-dim)' }}>
                          {job.source}
                        </span>
                        {job.experience_text && (
                          <>
                            <span>&bull;</span>
                            <span style={{ color: 'var(--text-dim)' }}>{job.experience_text}</span>
                          </>
                        )}
                      </div>

                      {/* Matched Skills Chips */}
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px', marginTop: '10px' }}>
                        {(job.matched_skills || []).slice(0, 5).map((skill, sIdx) => (
                          <span key={sIdx} className="tag-badge tag-skill-match" style={{ fontSize: '11px', padding: '2px 8px' }}>
                            ✓ {skill}
                          </span>
                        ))}
                        {(job.matched_skills || []).length > 5 && (
                          <span style={{ fontSize: '11px', color: 'var(--text-dim)', alignSelf: 'center' }}>
                            +{job.matched_skills.length - 5} more
                          </span>
                        )}
                      </div>
                    </div>

                    {/* Right: Actions */}
                    <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                      {onViewJobDetail && (
                        <button 
                          className="btn btn-outline btn-small"
                          onClick={() => onViewJobDetail(job.job_id)}
                        >
                          <Eye size={13} />
                          <span>View JD</span>
                        </button>
                      )}

                      {onTailorJob && (
                        <button 
                          className="btn btn-secondary btn-small"
                          onClick={() => {
                            onTailorJob(job.job_id);
                            onNavigateTab('tailoring');
                          }}
                        >
                          <FileEdit size={13} />
                          <span>Tailor Pack</span>
                        </button>
                      )}

                      {!isApplied && onUpdateAppStatus && (
                        isSaved ? (
                          <span className="tag-badge tag-saved" style={{ padding: '6px 10px', fontSize: '12px' }}>
                            <Bookmark size={12} />
                            <span>Saved</span>
                          </span>
                        ) : (
                          <button 
                            className="btn btn-outline btn-small"
                            onClick={() => onUpdateAppStatus(job.job_id, 'saved')}
                            title="Save to tracker"
                          >
                            <Bookmark size={13} />
                            <span>Save</span>
                          </button>
                        )
                      )}

                      {!isApplied && onUpdateAppStatus && (
                        <button 
                          className="btn btn-success btn-small"
                          disabled={applyingJobId === job.job_id}
                          onClick={() => handleApplyClick(job.job_id)}
                        >
                          <Check size={13} />
                          <span>{applyingJobId === job.job_id ? 'Applying...' : 'Mark Applied'}</span>
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* =========================================================================
          SUB-PAGE 3: PERFORMANCE & ANALYTICS
         ========================================================================= */}
      {activeSubTab === 'analytics' && (
        <div className="grid-cols-2">
          
          {/* Source-wise Performance */}
          <div className="card-box">
            <div className="card-box-header">
              <div>
                <div className="card-box-title">
                  <BarChart3 size={20} color="var(--accent-primary)" />
                  <span>Source-Wise Performance Breakdown</span>
                </div>
                <div className="card-box-subtitle">
                  Conversion and application telemetry categorized by hiring platform
                </div>
              </div>
            </div>

            {sourcePerformance.length === 0 ? (
              <div style={{ padding: '28px', textAlign: 'center', color: 'var(--text-dim)', fontSize: '13.5px' }}>
                Run discovery to populate source-wise conversion metrics.
              </div>
            ) : (
              <div style={{ overflowX: 'auto' }}>
                <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '13px' }}>
                  <thead>
                    <tr style={{ borderBottom: '1px solid var(--border-default)', color: 'var(--text-muted)', textAlign: 'left' }}>
                      <th style={{ padding: '10px 12px' }}>Source Platform</th>
                      <th>Discovered</th>
                      <th>Eligible</th>
                      <th>Applied</th>
                      <th>Responses</th>
                      <th>Offers</th>
                      <th style={{ textAlign: 'right', paddingRight: '12px' }}>Conv. Rate</th>
                    </tr>
                  </thead>
                  <tbody>
                    {sourcePerformance.map((src, idx) => (
                      <tr key={idx} style={{ borderBottom: '1px solid var(--border-subtle)' }}>
                        <td style={{ padding: '12px', fontWeight: 700, color: '#f8fafc', textTransform: 'capitalize' }}>
                          {src.source}
                        </td>
                        <td style={{ color: 'var(--text-muted)' }}>{src.discovered}</td>
                        <td style={{ color: '#38bdf8', fontWeight: 600 }}>{src.eligible}</td>
                        <td style={{ color: '#818cf8', fontWeight: 600 }}>{src.applied}</td>
                        <td style={{ color: '#c084fc' }}>{src.responses}</td>
                        <td style={{ color: '#34d399', fontWeight: 700 }}>{src.offers}</td>
                        <td style={{ textAlign: 'right', paddingRight: '12px', color: src.conversion_rate > 0 ? '#34d399' : 'var(--text-dim)', fontWeight: 700 }}>
                          {src.conversion_rate}%
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {/* Role-wise Breakdown & Recent Activity */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
            
            {/* Role Performance */}
            <div className="card-box">
              <div className="card-box-header">
                <div>
                  <div className="card-box-title">
                    <Layers size={20} color="var(--accent-secondary)" />
                    <span>Role-Wise Breakdown</span>
                  </div>
                  <div className="card-box-subtitle">
                    Eligibility and application distribution by target role
                  </div>
                </div>
              </div>

              {rolePerformance.length === 0 ? (
                <div style={{ padding: '24px', textAlign: 'center', color: 'var(--text-dim)', fontSize: '13.5px' }}>
                  Run discovery to classify role categories.
                </div>
              ) : (
                <div style={{ overflowX: 'auto' }}>
                  <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '13px' }}>
                    <thead>
                      <tr style={{ borderBottom: '1px solid var(--border-default)', color: 'var(--text-muted)', textAlign: 'left' }}>
                        <th style={{ padding: '10px 12px' }}>Role Category</th>
                        <th>Discovered</th>
                        <th>Eligible</th>
                        <th>Applied</th>
                        <th style={{ textAlign: 'right', paddingRight: '12px' }}>Eligibility %</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rolePerformance.map((role, idx) => (
                        <tr key={idx} style={{ borderBottom: '1px solid var(--border-subtle)' }}>
                          <td style={{ padding: '12px', fontWeight: 700, color: '#f8fafc' }}>
                            {role.role}
                          </td>
                          <td style={{ color: 'var(--text-muted)' }}>{role.discovered}</td>
                          <td style={{ color: '#38bdf8', fontWeight: 600 }}>{role.eligible}</td>
                          <td style={{ color: '#818cf8', fontWeight: 600 }}>{role.applied}</td>
                          <td style={{ textAlign: 'right', paddingRight: '12px', color: '#34d399', fontWeight: 700 }}>
                            {role.eligibility_rate}%
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            {/* Recent Activity Feed */}
            <div className="card-box">
              <div className="card-box-header">
                <div>
                  <div className="card-box-title">
                    <Clock size={18} color="var(--text-muted)" />
                    <span>Recent Pipeline Activity</span>
                  </div>
                  <div className="card-box-subtitle">
                    Audit log of recent application and status changes
                  </div>
                </div>
              </div>

              {recentActivity.length === 0 ? (
                <div style={{ padding: '20px', textAlign: 'center', color: 'var(--text-dim)', fontSize: '13px', fontStyle: 'italic' }}>
                  No recent activity events recorded yet. Mark jobs as applied to track events.
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                  {recentActivity.slice(0, 6).map((ev, idx) => (
                    <div 
                      key={idx} 
                      style={{ 
                        display: 'flex', 
                        alignItems: 'center', 
                        justifyContent: 'space-between', 
                        padding: '10px 14px', 
                        background: 'rgba(255, 255, 255, 0.02)', 
                        borderRadius: 'var(--radius-sm)',
                        border: '1px solid var(--border-subtle)',
                        fontSize: '13px'
                      }}
                    >
                      <div>
                        <div style={{ fontWeight: 600, color: '#f1f5f9' }}>
                          {ev.title} <span style={{ color: 'var(--text-muted)', fontWeight: 400 }}>at {ev.company}</span>
                        </div>
                        <div style={{ color: 'var(--text-dim)', fontSize: '12px', marginTop: '2px' }}>
                          {ev.description}
                        </div>
                      </div>
                      <div style={{ fontSize: '12px', color: 'var(--text-dim)', whiteSpace: 'nowrap', marginLeft: '12px' }}>
                        {ev.created_at ? ev.created_at.substring(0, 10) : ''}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

          </div>

          {/* Career-Ops Score-Band Calibration */}
          <div className="card-box">
            <div className="card-box-header">
              <div>
                <div className="card-box-title">
                  <TrendingUp size={20} color="var(--success)" />
                  <span>Outcome Calibration &amp; Score-Band Signal</span>
                </div>
                <div className="card-box-subtitle">
                  Decided Rate: <strong style={{ color: '#34d399' }}>{scoreCalibration.overall_decided_rate ?? 0}%</strong> ({scoreCalibration.decided_total ?? 0} decided, {scoreCalibration.in_flight_total ?? 0} in-flight) &bull; Trend:{' '}
                  <strong style={{ textTransform: 'uppercase', color: '#93c5fd' }}>{scoreCalibration.verdict || 'insufficient'}</strong>
                </div>
              </div>
            </div>
            {scoreCalibration.guidance && (
              <div style={{ fontSize: '12.5px', color: 'var(--text-muted)', marginBottom: '12px' }}>
                {scoreCalibration.guidance}
              </div>
            )}
            <div style={{ overflowX: 'auto' }}>
              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '12.5px' }}>
                <thead>
                  <tr style={{ borderBottom: '1px solid var(--border-default)', color: 'var(--text-muted)', textAlign: 'left' }}>
                    <th style={{ padding: '8px 10px' }}>Score Band</th>
                    <th>Submitted</th>
                    <th>Decided</th>
                    <th>Positives</th>
                    <th style={{ textAlign: 'right', paddingRight: '10px' }}>Decided Rate</th>
                  </tr>
                </thead>
                <tbody>
                  {(scoreCalibration.bands || []).map((b, idx) => (
                    <tr key={idx} style={{ borderBottom: '1px solid var(--border-subtle)' }}>
                      <td style={{ padding: '9px 10px', fontWeight: 700, color: '#f8fafc' }}>{b.band}</td>
                      <td style={{ color: 'var(--text-muted)' }}>{b.submitted}</td>
                      <td style={{ color: '#cbd5e1' }}>{b.decided}</td>
                      <td style={{ color: '#34d399', fontWeight: 700 }}>{b.positive}</td>
                      <td style={{ textAlign: 'right', paddingRight: '10px', color: b.decided_rate > 0 ? '#34d399' : 'var(--text-dim)', fontWeight: 700 }}>{b.decided_rate}%</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* ATS Vendor Yield, Channel Yield & Tech Stack Gaps */}
          <div className="card-box">
            <div className="card-box-header">
              <div>
                <div className="card-box-title">
                  <Building2 size={20} color="var(--accent-secondary)" />
                  <span>ATS Vendor Monoculture &amp; Channel Telemetry</span>
                </div>
                <div className="card-box-subtitle">
                  Track yield by ATS engine (Greenhouse/Lever/Workday/Ashby), discovery channel, and top skill gaps
                </div>
              </div>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
              {vendorAnalysis.length > 0 && (
                <div style={{ overflowX: 'auto' }}>
                  <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '12.5px' }}>
                    <thead>
                      <tr style={{ borderBottom: '1px solid var(--border-default)', color: 'var(--text-muted)', textAlign: 'left' }}>
                        <th style={{ padding: '8px 10px' }}>ATS / Board</th>
                        <th>Eligible</th>
                        <th>Applied</th>
                        <th>Positives</th>
                        <th style={{ textAlign: 'right', paddingRight: '10px' }}>Decided Yield</th>
                      </tr>
                    </thead>
                    <tbody>
                      {vendorAnalysis.slice(0, 6).map((v, idx) => (
                        <tr key={idx} style={{ borderBottom: '1px solid var(--border-subtle)' }}>
                          <td style={{ padding: '8px 10px', fontWeight: 700, color: v.monoculture_alert ? '#f87171' : '#f8fafc' }}>
                            {v.vendor} {v.monoculture_alert ? '⚠ Monoculture' : ''}
                          </td>
                          <td style={{ color: '#38bdf8' }}>{v.eligible}</td>
                          <td style={{ color: '#818cf8' }}>{v.applied}</td>
                          <td style={{ color: '#34d399' }}>{v.positives}</td>
                          <td style={{ textAlign: 'right', paddingRight: '10px', color: '#cbd5e1', fontWeight: 700 }}>{v.decided_rate}%</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {viaChannelAnalysis.length > 0 && (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px' }}>
                  {viaChannelAnalysis.map((c, idx) => (
                    <span key={idx} className="tag-badge tag-skill-candidate" style={{ fontSize: '11.5px' }}>
                      {c.channel}: {c.applied} applied &bull; {c.decided_rate}% yield
                    </span>
                  ))}
                </div>
              )}

              {techStackGaps.length > 0 && (
                <div>
                  <div style={{ fontSize: '11.5px', fontWeight: 700, color: 'var(--text-dim)', textTransform: 'uppercase', marginBottom: '6px' }}>
                    Top Missing Tech Stack Gaps Across Eligible JDs
                  </div>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px' }}>
                    {techStackGaps.slice(0, 6).map((g, idx) => (
                      <span key={idx} className="tag-badge tag-skill-missing" style={{ fontSize: '11px' }}>
                        {g.skill} ({g.count})
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {blockerAnalysis.length > 0 && (
                <div>
                  <div style={{ fontSize: '11.5px', fontWeight: 700, color: 'var(--text-dim)', textTransform: 'uppercase', marginBottom: '6px' }}>
                    Top Logged Rejection Blockers
                  </div>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px' }}>
                    {blockerAnalysis.slice(0, 5).map((b, idx) => (
                      <span key={idx} className="tag-badge" style={{ fontSize: '11px', background: 'rgba(239,68,68,0.1)', color: '#fca5a5', border: '1px solid rgba(239,68,68,0.25)' }}>
                        {b.blocker} ({b.count})
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>

        </div>
      )}

      {/* Interactive KPI Drilldown Modal */}
      {selectedKpi && (
        <KpiDrilldownModal
          isOpen={Boolean(selectedKpi)}
          onClose={() => setSelectedKpi(null)}
          selectedKpi={selectedKpi}
          dashboardData={dashboardData}
          matches={matches}
          applications={applications}
          ignoredMatches={ignoredMatches}
          onNavigateTab={onNavigateTab}
          onViewJobDetail={onViewJobDetail}
          onOpenInterviewPrep={onOpenInterviewPrep}
          onTailorJob={onTailorJob}
          onUpdateAppStatus={onUpdateAppStatus}
        />
      )}

    </div>
  );
}
