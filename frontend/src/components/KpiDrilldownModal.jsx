import React, { useState, useEffect, useMemo, useCallback } from 'react';
import { createPortal } from 'react-dom';
import { 
  X, 
  ExternalLink, 
  ChevronRight, 
  Calendar, 
  Building2, 
  MapPin, 
  Sparkles, 
  Clock, 
  Send, 
  CheckCircle2,
  Check,
  FilterX, 
  Search, 
  Award, 
  FileSearch, 
  Briefcase, 
  FileText,
  Loader2,
  AlertCircle
} from 'lucide-react';
import { api } from '../api';
import PaginationBar from './PaginationBar';

const PAGE_SIZE = 6;

export default function KpiDrilldownModal({
  isOpen,
  onClose,
  selectedKpi,
  dashboardData,
  matches = [],
  applications = [],
  ignoredMatches = [],
  onNavigateTab,
  onViewJobDetail,
  onOpenInterviewPrep,
  onTailorJob,
  onUpdateAppStatus
}) {
  const [searchQuery, setSearchQuery] = useState('');
  const [subFilter, setSubFilter] = useState('all');
  const [sortBy, setSortBy] = useState('recent');
  const [currentPage, setCurrentPage] = useState(1);
  const [fetchedData, setFetchedData] = useState([]);
  const [isLoading, setIsLoading] = useState(false);
  const [loadError, setLoadError] = useState(null);
  const [applyingJobId, setApplyingJobId] = useState(null);

  // Body scroll lock on open and ESC key handler
  useEffect(() => {
    if (isOpen) {
      const origOverflow = document.body.style.overflow;
      document.body.style.overflow = 'hidden';
      const handleKeyDown = (e) => {
        if (e.key === 'Escape') onClose();
      };
      window.addEventListener('keydown', handleKeyDown);
      return () => {
        document.body.style.overflow = origOverflow;
        window.removeEventListener('keydown', handleKeyDown);
      };
    }
  }, [isOpen, onClose]);

  // Reset search, filters, error, and page when KPI type changes
  useEffect(() => {
    setSearchQuery('');
    setSubFilter('all');
    setSortBy('recent');
    setCurrentPage(1);
    setLoadError(null);
  }, [selectedKpi]);

  // Reset page when search, subFilter, or sortBy changes
  useEffect(() => {
    setCurrentPage(1);
  }, [searchQuery, subFilter, sortBy]);

  // Self-sufficient data fetching fallback if parent prop is empty
  useEffect(() => {
    if (!isOpen || !selectedKpi) return;

    let isMounted = true;

    async function ensureData() {
      // Check if data is already available from parent props
      if (selectedKpi === 'interviews' || selectedKpi === 'applications' || selectedKpi === 'offers') {
        if (applications && applications.length > 0) {
          setFetchedData(applications);
          return;
        }
        setIsLoading(true);
        try {
          const apps = await api.getApplications();
          if (isMounted) {
            setFetchedData(apps || []);
          }
        } catch (err) {
          if (isMounted) setLoadError(err.message || 'Failed to fetch application data');
        } finally {
          if (isMounted) setIsLoading(false);
        }
      } else if (selectedKpi === 'eligible') {
        if (matches && matches.length > 0) {
          setFetchedData(matches);
          return;
        }
        setIsLoading(true);
        try {
          const matchData = await api.getMatches(true);
          if (isMounted) {
            setFetchedData(matchData || []);
          }
        } catch (err) {
          if (isMounted) setLoadError(err.message || 'Failed to fetch eligible matches');
        } finally {
          if (isMounted) setIsLoading(false);
        }
      } else if (selectedKpi === 'insufficient_jd' || selectedKpi === 'ignored') {
        if (ignoredMatches && ignoredMatches.length > 0) {
          setFetchedData(ignoredMatches);
          return;
        }
        setIsLoading(true);
        try {
          const ignored = await api.getIgnoredMatches();
          if (isMounted) {
            setFetchedData(ignored || []);
          }
        } catch (err) {
          if (isMounted) setLoadError(err.message || 'Failed to fetch ignored jobs');
        } finally {
          if (isMounted) setIsLoading(false);
        }
      } else if (selectedKpi === 'jobs_found') {
        setIsLoading(true);
        try {
          const allJobs = await api.getJobs();
          if (isMounted) {
            setFetchedData(allJobs || []);
          }
        } catch (err) {
          if (isMounted) setLoadError(err.message || 'Failed to fetch discovered jobs');
        } finally {
          if (isMounted) setIsLoading(false);
        }
      }
    }

    ensureData();

    return () => {
      isMounted = false;
    };
  }, [isOpen, selectedKpi, applications, matches, ignoredMatches]);

  // Synchronize when parent props change
  useEffect(() => {
    if (selectedKpi === 'interviews' || selectedKpi === 'applications' || selectedKpi === 'offers') {
      if (applications && applications.length > 0) {
        setFetchedData(applications);
      }
    } else if (selectedKpi === 'eligible') {
      if (matches && matches.length > 0) {
        setFetchedData(matches);
      }
    } else if (selectedKpi === 'insufficient_jd' || selectedKpi === 'ignored') {
      if (ignoredMatches && ignoredMatches.length > 0) {
        setFetchedData(ignoredMatches);
      }
    }
  }, [applications, matches, ignoredMatches, selectedKpi]);

  // Configuration per KPI type
  const config = {
    jobs_found: {
      title: 'Discovered Jobs Overview',
      subtitle: 'Complete verified listings discovered from enabled Indian job platforms and feeds.',
      accent: '#6366f1',
      accentBg: 'rgba(99, 102, 241, 0.15)',
      icon: Search,
      targetTab: 'discovery',
      targetFilter: 'all',
      targetLabel: 'Discovery Pipeline',
    },
    eligible: {
      title: 'Eligible Matched Positions',
      subtitle: 'Listings that passed every strict gate (Location allowlist, Full JD completeness, Skill existence, and Experience range).',
      accent: '#10b981',
      accentBg: 'rgba(16, 185, 129, 0.15)',
      icon: CheckCircle2,
      targetTab: 'matches',
      targetFilter: 'all',
      targetLabel: 'Eligible Matches',
    },
    insufficient_jd: {
      title: 'Insufficient Job Descriptions',
      subtitle: 'Partial descriptions or snippets held back from false rejection until full text can be retrieved.',
      accent: '#f59e0b',
      accentBg: 'rgba(245, 158, 11, 0.15)',
      icon: FileSearch,
      targetTab: 'ignored',
      targetFilter: 'insufficient',
      targetLabel: 'Ignored Jobs (Insufficient)',
    },
    ignored: {
      title: 'Strict Gate Failures',
      subtitle: 'Listings strictly filtered out with transparent reasons logged (zero hallucinated matching).',
      accent: '#ef4444',
      accentBg: 'rgba(239, 68, 68, 0.15)',
      icon: FilterX,
      targetTab: 'ignored',
      targetFilter: 'all',
      targetLabel: 'Ignored Jobs Tab',
    },
    applications: {
      title: 'Active Applications Pipeline',
      subtitle: 'Positions where you have prepared or submitted applications.',
      accent: '#8b5cf6',
      accentBg: 'rgba(139, 92, 246, 0.15)',
      icon: Send,
      targetTab: 'tracker',
      targetFilter: 'all',
      targetLabel: 'Application Tracker',
    },
    interviews: {
      title: 'Active Interviews & Screenings',
      subtitle: 'Applications currently in recruiter screening, technical interview, or final round stages.',
      accent: '#ec4899',
      accentBg: 'rgba(236, 72, 153, 0.15)',
      icon: Calendar,
      targetTab: 'tracker',
      targetFilter: 'interview',
      targetLabel: 'Application Tracker (Interviews)',
    },
    offers: {
      title: 'Confirmed Offers & Final Rounds',
      subtitle: 'Extended employment offers and celebratory milestones 🎉',
      accent: '#059669',
      accentBg: 'rgba(5, 150, 105, 0.2)',
      icon: Award,
      targetTab: 'tracker',
      targetFilter: 'offer',
      targetLabel: 'Application Tracker (Offers)',
    },
  }[selectedKpi] || {
    title: 'KPI Details',
    subtitle: 'Detailed metric breakdown',
    accent: 'var(--accent-primary)',
    accentBg: 'rgba(99, 102, 241, 0.15)',
    icon: Briefcase,
    targetTab: 'dashboard',
    targetFilter: 'all',
    targetLabel: 'Dashboard',
  };

  const Icon = config.icon;

  // Filtered dataset according to KPI type and search query
  const rawList = fetchedData && fetchedData.length > 0 ? fetchedData : (
    selectedKpi === 'interviews' || selectedKpi === 'applications' || selectedKpi === 'offers' 
      ? (applications || [])
      : selectedKpi === 'eligible' 
        ? (matches || [])
        : (ignoredMatches || [])
  );

  const items = useMemo(() => {
    let result = [];

    if (selectedKpi === 'interviews') {
      result = rawList.filter(a => {
        const s = (a.status || '').toLowerCase();
        return ['screening', 'interview_1', 'interview_2', 'interview', 'final_round'].includes(s) ||
               s.includes('interview') || s.includes('screening');
      });
    } else if (selectedKpi === 'applications') {
      result = rawList;
    } else if (selectedKpi === 'offers') {
      result = rawList.filter(a => {
        const s = (a.status || '').toLowerCase();
        return ['offer', 'offered', 'hired'].includes(s) || s.includes('offer');
      });
    } else if (selectedKpi === 'eligible') {
      result = rawList.filter(m => m.eligible === 1 || m.eligible === true);
      if (result.length === 0 && rawList.length > 0) result = rawList;
    } else if (selectedKpi === 'insufficient_jd') {
      result = rawList.filter(m => m.decision === 'insufficient_jd');
    } else if (selectedKpi === 'ignored') {
      result = rawList;
    } else if (selectedKpi === 'jobs_found') {
      result = rawList;
    }

    const q = searchQuery.toLowerCase().trim();
    if (q) {
      result = result.filter(item => {
        const titleStr = (item.title || item.role || item.job_title || '').toLowerCase();
        const companyStr = (item.company || item.company_name || '').toLowerCase();
        const locStr = (item.location || '').toLowerCase();
        const notesStr = (item.notes || '').toLowerCase();
        const statusStr = (item.status || item.decision || '').toLowerCase();
        return titleStr.includes(q) || companyStr.includes(q) || locStr.includes(q) || notesStr.includes(q) || statusStr.includes(q);
      });
    }

    // Contextual sub-filters
    if (subFilter !== 'all') {
      if (selectedKpi === 'jobs_found') {
        if (subFilter === 'eligible') {
          result = result.filter(m => m.eligible === 1 || m.eligible === true);
        } else if (subFilter === 'insufficient') {
          result = result.filter(m => m.decision === 'insufficient_jd');
        } else if (subFilter === 'ignored') {
          result = result.filter(m => m.decision && m.decision !== 'insufficient_jd' && !m.eligible);
        }
      } else if (selectedKpi === 'eligible') {
        if (subFilter === 'strong') {
          result = result.filter(m => (m.match_score || m.score || 0) >= 80);
        } else if (subFilter === 'good') {
          result = result.filter(m => {
            const sc = m.match_score || m.score || 0;
            return sc >= 65 && sc < 80;
          });
        }
      } else if (selectedKpi === 'ignored') {
        if (subFilter === 'closed') {
          result = result.filter(m => m.decision === 'closed' || m.availability_status === 'closed' || (m.reasons || []).some(r => {
            const rl = r.toLowerCase();
            return rl.includes('availability gate') || rl.includes('no longer accepting') || rl.includes('no longer available') || rl.includes('expired');
          }));
        } else if (subFilter === 'ctc') {
          result = result.filter(m => m.decision === 'ctc_failed' || (m.reasons || []).some(r => r.toLowerCase().includes('ctc') || r.toLowerCase().includes('compensation')));
        } else if (subFilter === 'skill') {
          result = result.filter(m => m.decision === 'hard_skill_failed' || (m.reasons || []).some(r => r.toLowerCase().includes('skill')));
        } else if (subFilter === 'experience') {
          result = result.filter(m => m.decision === 'experience_out_of_range' || (m.reasons || []).some(r => r.toLowerCase().includes('experience')));
        } else if (subFilter === 'insufficient') {
          result = result.filter(m => m.decision === 'insufficient_jd');
        }
      } else if (selectedKpi === 'applications' || selectedKpi === 'interviews') {
        result = result.filter(a => (a.status || '').toLowerCase().includes(subFilter.toLowerCase()));
      }
    }

    // Sort order
    if (sortBy === 'score') {
      result.sort((a, b) => (b.match_score || b.score || 0) - (a.match_score || a.score || 0));
    } else if (sortBy === 'company') {
      result.sort((a, b) => (a.company || a.company_name || '').localeCompare(b.company || b.company_name || ''));
    } else if (sortBy === 'recent') {
      result.sort((a, b) => (b.posted_at || b.applied_at || b.created_at || '').localeCompare(a.posted_at || a.applied_at || a.created_at || ''));
    }

    return result;
  }, [selectedKpi, rawList, searchQuery, subFilter, sortBy]);

  const totalPages = Math.max(1, Math.ceil(items.length / PAGE_SIZE));
  const paginatedItems = useMemo(() => {
    const start = (currentPage - 1) * PAGE_SIZE;
    return items.slice(start, start + PAGE_SIZE);
  }, [items, currentPage]);

  if (!isOpen || !selectedKpi) return null;

  const handleNavigateToScreen = () => {
    onClose();
    if (onNavigateTab) {
      onNavigateTab(config.targetTab, config.targetFilter);
    }
  };

  const isJobApplied = (item) => {
    const rawStatus = item?.application_status || item?.status;
    if (!rawStatus) return false;
    const s = String(rawStatus).toLowerCase().trim();
    if (!s) return false;
    return !['saved', 'discovered', 'eligible', 'preparing', 'unapplied', 'matched', 'shortlisted'].includes(s);
  };

  const handleMarkApplied = async (jobId) => {
    if (!jobId) return;
    setApplyingJobId(jobId);
    try {
      if (onUpdateAppStatus) {
        await onUpdateAppStatus(jobId, 'applied');
      } else {
        await api.updateApplication(jobId, { status: 'applied' });
      }
      setFetchedData(prev => prev.map(m =>
        (m.job_id || m.id) === jobId
          ? { ...m, application_status: 'applied', applied_at: m.applied_at || new Date().toISOString() }
          : m
      ));
    } catch (err) {
      console.error('Failed to mark applied:', err);
    } finally {
      setApplyingJobId(null);
    }
  };

  const getStatusBadge = (status) => {
    const s = String(status || 'applied').toLowerCase();
    let bg = 'rgba(59, 130, 246, 0.15)';
    let color = '#60a5fa';
    let label = s.replace(/_/g, ' ').toUpperCase();

    if (['screening', 'interview_1', 'interview_2', 'interview'].some(st => s.includes(st))) {
      bg = 'rgba(236, 72, 153, 0.2)';
      color = '#f472b6';
      label = s === 'screening' ? 'Screening Round' : (s === 'interview_1' ? 'Technical Round 1' : (s === 'interview_2' ? 'Technical Round 2' : 'Interview Stage'));
    } else if (['final_round', 'offer', 'hired'].some(st => s.includes(st))) {
      bg = 'rgba(16, 185, 129, 0.2)';
      color = '#34d399';
      label = s.includes('offer') ? 'Offer Extended 🎉' : 'Final Round';
    } else if (['rejected', 'withdrawn', 'closed', 'no_response'].some(st => s.includes(st))) {
      bg = 'rgba(239, 68, 68, 0.15)';
      color = '#f87171';
      label = s === 'no_response' ? 'No Response (60d)' : label;
    }

    return (
      <span style={{
        background: bg,
        color: color,
        padding: '3px 8px',
        borderRadius: '6px',
        fontSize: '11px',
        fontWeight: 700,
        letterSpacing: '0.02em',
        border: `1px solid ${color}33`,
        display: 'inline-flex',
        alignItems: 'center',
        gap: '4px'
      }}>
        {label}
      </span>
    );
  };

  return createPortal(
    <div className="modal-backdrop" onClick={onClose} style={{ zIndex: 99999 }}>
      <div 
        className="modal-content" 
        style={{ 
          maxWidth: '1200px', 
          width: '96%', 
          maxHeight: '90vh',
          background: '#0d1527',
          border: '1px solid #1e293b',
          color: '#f8fafc',
          boxShadow: '0 25px 60px -15px rgba(0,0,0,0.85)'
        }} 
        onClick={e => e.stopPropagation()}
      >
        
        {/* Header */}
        <div className="modal-header" style={{ borderTop: `4px solid ${config.accent}`, background: '#090e1c', padding: '16px 24px' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
            <div style={{
              width: '42px',
              height: '42px',
              borderRadius: '10px',
              background: config.accentBg,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: config.accent,
              flexShrink: 0
            }}>
              <Icon size={22} />
            </div>
            <div>
              <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                <h3 className="modal-title" style={{ fontSize: '1.25rem', color: '#fff', fontWeight: 800 }}>{config.title}</h3>
                <span style={{
                  background: config.accentBg,
                  color: config.accent,
                  border: `1px solid ${config.accent}44`,
                  padding: '2px 9px',
                  borderRadius: '12px',
                  fontSize: '11.5px',
                  fontWeight: 800
                }}>
                  {items.length} {items.length === 1 ? 'Entry' : 'Entries'}
                </span>
              </div>
              <div style={{ fontSize: '13px', color: '#94a3b8', marginTop: '3px' }}>
                {config.subtitle}
              </div>
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            <button
              className="btn btn-primary btn-sm"
              onClick={handleNavigateToScreen}
              style={{ background: config.accent, borderColor: config.accent, color: '#fff', fontSize: '12px', fontWeight: 700 }}
              title={`Switch view to ${config.targetLabel}`}
            >
              <span>{config.targetLabel}</span>
              <ExternalLink size={13} />
            </button>
            <button className="modal-close" onClick={onClose} title="Close (Esc)">
              <X size={18} color="#f8fafc" />
            </button>
          </div>
        </div>

        {/* Live Search, Contextual Sub-Filters & Toolbar */}
        <div style={{
          padding: '14px 24px',
          background: 'rgba(15, 23, 42, 0.98)',
          borderBottom: '1px solid #1e293b',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: '14px',
          flexWrap: 'wrap'
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flex: 1, minWidth: '280px', flexWrap: 'wrap' }}>
            <div style={{ position: 'relative', width: '260px' }}>
              <Search size={14} style={{ position: 'absolute', left: '12px', top: '50%', transform: 'translateY(-50%)', color: '#64748b' }} />
              <input 
                type="text"
                className="form-input"
                placeholder={`Search ${items.length} entries...`}
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                style={{ paddingLeft: '34px', marginBottom: 0, fontSize: '13px', background: '#090e1c', color: '#fff', borderColor: '#334155' }}
              />
            </div>

            {/* Contextual Sub-Filter Buttons */}
            <div style={{ display: 'flex', gap: '6px', alignItems: 'center', flexWrap: 'wrap' }}>
              <button
                className={`btn btn-small ${subFilter === 'all' ? 'btn-primary' : 'btn-outline'}`}
                style={{ padding: '4px 10px', fontSize: '12px', height: '30px' }}
                onClick={() => setSubFilter('all')}
              >
                All ({rawList.length})
              </button>

              {selectedKpi === 'jobs_found' && (
                <>
                  <button
                    className={`btn btn-small ${subFilter === 'eligible' ? 'btn-primary' : 'btn-outline'}`}
                    style={{ padding: '4px 10px', fontSize: '12px', height: '30px' }}
                    onClick={() => setSubFilter('eligible')}
                  >
                    Eligible
                  </button>
                  <button
                    className={`btn btn-small ${subFilter === 'insufficient' ? 'btn-primary' : 'btn-outline'}`}
                    style={{ padding: '4px 10px', fontSize: '12px', height: '30px' }}
                    onClick={() => setSubFilter('insufficient')}
                  >
                    Insufficient JD
                  </button>
                  <button
                    className={`btn btn-small ${subFilter === 'ignored' ? 'btn-primary' : 'btn-outline'}`}
                    style={{ padding: '4px 10px', fontSize: '12px', height: '30px' }}
                    onClick={() => setSubFilter('ignored')}
                  >
                    Gate Failed
                  </button>
                </>
              )}

              {selectedKpi === 'eligible' && (
                <>
                  <button
                    className={`btn btn-small ${subFilter === 'strong' ? 'btn-primary' : 'btn-outline'}`}
                    style={{ padding: '4px 10px', fontSize: '12px', height: '30px' }}
                    onClick={() => setSubFilter('strong')}
                  >
                    Strong (80%+)
                  </button>
                  <button
                    className={`btn btn-small ${subFilter === 'good' ? 'btn-primary' : 'btn-outline'}`}
                    style={{ padding: '4px 10px', fontSize: '12px', height: '30px' }}
                    onClick={() => setSubFilter('good')}
                  >
                    Good (65-79%)
                  </button>
                </>
              )}

              {selectedKpi === 'ignored' && (
                <>
                  <button
                    className={`btn btn-small ${subFilter === 'closed' ? 'btn-primary' : 'btn-outline'}`}
                    style={{ padding: '4px 10px', fontSize: '12px', height: '30px' }}
                    onClick={() => setSubFilter('closed')}
                  >
                    Closed / Expired
                  </button>
                  <button
                    className={`btn btn-small ${subFilter === 'ctc' ? 'btn-primary' : 'btn-outline'}`}
                    style={{ padding: '4px 10px', fontSize: '12px', height: '30px' }}
                    onClick={() => setSubFilter('ctc')}
                  >
                    Below CTC
                  </button>
                  <button
                    className={`btn btn-small ${subFilter === 'skill' ? 'btn-primary' : 'btn-outline'}`}
                    style={{ padding: '4px 10px', fontSize: '12px', height: '30px' }}
                    onClick={() => setSubFilter('skill')}
                  >
                    Skill Gate
                  </button>
                  <button
                    className={`btn btn-small ${subFilter === 'experience' ? 'btn-primary' : 'btn-outline'}`}
                    style={{ padding: '4px 10px', fontSize: '12px', height: '30px' }}
                    onClick={() => setSubFilter('experience')}
                  >
                    Exp Range
                  </button>
                  <button
                    className={`btn btn-small ${subFilter === 'insufficient' ? 'btn-primary' : 'btn-outline'}`}
                    style={{ padding: '4px 10px', fontSize: '12px', height: '30px' }}
                    onClick={() => setSubFilter('insufficient')}
                  >
                    Insufficient JD
                  </button>
                </>
              )}

              {(selectedKpi === 'applications' || selectedKpi === 'interviews') && (
                <>
                  <button
                    className={`btn btn-small ${subFilter === 'screening' ? 'btn-primary' : 'btn-outline'}`}
                    style={{ padding: '4px 10px', fontSize: '12px', height: '30px' }}
                    onClick={() => setSubFilter('screening')}
                  >
                    Screening
                  </button>
                  <button
                    className={`btn btn-small ${subFilter === 'interview' ? 'btn-primary' : 'btn-outline'}`}
                    style={{ padding: '4px 10px', fontSize: '12px', height: '30px' }}
                    onClick={() => setSubFilter('interview')}
                  >
                    Interview
                  </button>
                  <button
                    className={`btn btn-small ${subFilter === 'offer' ? 'btn-primary' : 'btn-outline'}`}
                    style={{ padding: '4px 10px', fontSize: '12px', height: '30px' }}
                    onClick={() => setSubFilter('offer')}
                  >
                    Offer
                  </button>
                </>
              )}
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            <select
              className="form-select"
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value)}
              style={{ width: 'auto', marginBottom: 0, padding: '6px 28px 6px 10px', fontSize: '12px', background: '#090e1c', color: '#cbd5e1', borderColor: '#334155' }}
            >
              <option value="recent">Recently Added</option>
              <option value="score">Highest Match Score</option>
              <option value="company">Company Name</option>
            </select>

            {totalPages > 1 && (
              <PaginationBar
                currentPage={currentPage}
                totalPages={totalPages}
                onPageChange={(p) => {
                  setCurrentPage(p);
                  document.querySelector('.modal-body')?.scrollTo({ top: 0, behavior: 'smooth' });
                }}
                showInfo={false}
                style={{ padding: '2px 6px', margin: 0, border: 'none', background: 'transparent' }}
              />
            )}
          </div>
        </div>

        {/* Modal Body */}
        <div className="modal-body" style={{ display: 'flex', flexDirection: 'column', gap: '12px', padding: '20px 24px', background: '#0b1120' }}>
          
          {/* Loading Indicator */}
          {isLoading ? (
            <div style={{
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              padding: '60px 20px',
              gap: '12px',
              color: '#94a3b8'
            }}>
              <Loader2 size={32} className="spin" color={config.accent} />
              <div style={{ fontSize: '14px', fontWeight: 600, color: '#f1f5f9' }}>Loading {config.title}...</div>
            </div>
          ) : loadError ? (
            <div style={{
              padding: '24px',
              background: 'rgba(239, 68, 68, 0.08)',
              border: '1px solid rgba(239, 68, 68, 0.3)',
              borderRadius: '8px',
              color: '#f87171',
              display: 'flex',
              alignItems: 'center',
              gap: '12px'
            }}>
              <AlertCircle size={20} />
              <div>{loadError}</div>
            </div>
          ) : items.length === 0 ? (
            <div style={{
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              padding: '50px 20px',
              textAlign: 'center',
              color: '#94a3b8'
            }}>
              <Briefcase size={40} color="#475569" style={{ marginBottom: '14px' }} />
              <div style={{ fontSize: '16px', fontWeight: 800, color: '#f8fafc' }}>
                {searchQuery ? 'No Matches Found' : 'No Entries Currently In This Category'}
              </div>
              <p style={{ fontSize: '12.5px', maxWidth: '420px', marginTop: '6px', color: '#94a3b8', lineHeight: 1.5 }}>
                {searchQuery 
                  ? `No entries match "${searchQuery}". Clear your search query to inspect all items.` 
                  : selectedKpi === 'offers'
                    ? 'No confirmed offers yet. Advance candidates through Screening and Technical rounds in the Application Tracker to celebrate your first offer milestone!'
                    : 'No records currently meet this exact filter criteria.'}
              </p>
              <button 
                className="btn btn-secondary btn-sm"
                onClick={handleNavigateToScreen}
                style={{ marginTop: '16px', gap: '6px' }}
              >
                <span>Open {config.targetLabel}</span>
                <ChevronRight size={13} />
              </button>
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
              
              {/* Optional Top Telemetry Card for JOBS FOUND */}
              {selectedKpi === 'jobs_found' && dashboardData && (
                <div style={{
                  background: 'rgba(15, 23, 42, 0.8)',
                  border: '1px solid #1e293b',
                  borderRadius: '8px',
                  padding: '14px 18px',
                  display: 'grid',
                  gridTemplateColumns: 'repeat(auto-fit, minmax(130px, 1fr))',
                  gap: '10px'
                }}>
                  <div>
                    <div style={{ fontSize: '11px', color: '#64748b', fontWeight: 700, textTransform: 'uppercase' }}>Discovered</div>
                    <div style={{ fontSize: '18px', fontWeight: 800, color: '#818cf8', marginTop: '2px' }}>{dashboardData.total_jobs || items.length}</div>
                  </div>
                  <div>
                    <div style={{ fontSize: '11px', color: '#64748b', fontWeight: 700, textTransform: 'uppercase' }}>Eligible</div>
                    <div style={{ fontSize: '18px', fontWeight: 800, color: '#34d399', marginTop: '2px' }}>{dashboardData.eligible_count || 0}</div>
                  </div>
                  <div>
                    <div style={{ fontSize: '11px', color: '#64748b', fontWeight: 700, textTransform: 'uppercase' }}>Insufficient JD</div>
                    <div style={{ fontSize: '18px', fontWeight: 800, color: '#fbbf24', marginTop: '2px' }}>{dashboardData.insufficient_jd_count || 0}</div>
                  </div>
                  <div>
                    <div style={{ fontSize: '11px', color: '#64748b', fontWeight: 700, textTransform: 'uppercase' }}>Strict Ignored</div>
                    <div style={{ fontSize: '18px', fontWeight: 800, color: '#f87171', marginTop: '2px' }}>{dashboardData.ignored_count || 0}</div>
                  </div>
                </div>
              )}

              {/* Items List (Paginated) */}
              {paginatedItems.map((item, idx) => {
                const isApplication = selectedKpi === 'interviews' || selectedKpi === 'applications' || selectedKpi === 'offers';
                const jobId = item.job_id || item.id;
                const title = item.title || item.role || item.job_title || 'Untitled Position';
                const company = item.company || item.company_name || 'Organization';
                const location = item.location || 'India';
                const source = item.source || 'Portal';
                const score = item.match_score || item.score;

                // Safely format reasons
                let reasonsList = [];
                if (Array.isArray(item.reasons)) {
                  reasonsList = item.reasons;
                } else if (typeof item.reasons === 'string') {
                  try {
                    const parsed = JSON.parse(item.reasons);
                    reasonsList = Array.isArray(parsed) ? parsed : [item.reasons];
                  } catch (_) {
                    reasonsList = [item.reasons];
                  }
                }

                // Safely format decision
                const decisionStr = typeof item.decision === 'string' ? item.decision : '';
                const isEligibleItem = Boolean(item.eligible === 1 || item.eligible === true || decisionStr === 'apply');
                const appliedAlready = isJobApplied(item);
                const applyUrl = item.application_url || item.url || '';

                // Safely format dates
                const appliedDate = typeof item.applied_at === 'string' ? item.applied_at.substring(0, 10) : '';
                const followupDate = typeof item.next_followup_date === 'string' ? item.next_followup_date.substring(0, 10) : '';

                return (
                  <div 
                    key={jobId ? `job-${jobId}-${idx}` : `item-${idx}`}
                    style={{
                      background: '#0f172a',
                      border: '1px solid #1e293b',
                      borderRadius: '10px',
                      padding: '16px 18px',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: '12px',
                      transition: 'border-color 0.15s ease'
                    }}
                  >
                    {/* Header Row: Title, Company, Status/Decision, Score */}
                    <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', flexWrap: 'wrap', gap: '8px' }}>
                      <div style={{ flex: 1, minWidth: '260px' }}>
                        <div style={{ fontSize: '15px', fontWeight: 800, color: '#f8fafc', display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                          <span>{title}</span>
                          {score ? (
                            <span style={{
                              background: 'rgba(16, 185, 129, 0.15)',
                              color: '#34d399',
                              border: '1px solid rgba(16, 185, 129, 0.3)',
                              padding: '2px 7px',
                              borderRadius: '8px',
                              fontSize: '11px',
                              fontWeight: 800
                            }}>
                              {Math.round(score)}% Match
                            </span>
                          ) : null}
                        </div>

                        <div style={{ display: 'flex', alignItems: 'center', gap: '12px', fontSize: '12px', color: '#94a3b8', marginTop: '5px', flexWrap: 'wrap' }}>
                          <span style={{ fontWeight: 600, color: '#e2e8f0', display: 'flex', alignItems: 'center', gap: '4px' }}>
                            <Building2 size={13} color="var(--accent-primary)" />
                            {company}
                          </span>
                          {location && (
                            <span style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
                              <MapPin size={13} color="#64748b" />
                              {location}
                            </span>
                          )}
                          {source && (
                            <span style={{ textTransform: 'uppercase', fontSize: '10px', background: 'rgba(255,255,255,0.06)', padding: '2px 6px', borderRadius: '4px', fontWeight: 700, color: '#cbd5e1' }}>
                              {source}
                            </span>
                          )}
                          {item.posted_at && (
                            <span style={{ fontSize: '11px', color: '#64748b' }}>
                              Posted: {String(item.posted_at).substring(0, 10)}
                            </span>
                          )}
                        </div>
                      </div>

                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                        {isApplication && getStatusBadge(item.status)}
                        {decisionStr && (
                          decisionStr === 'apply' ? (
                            <span style={{
                              fontSize: '11px',
                              fontWeight: 800,
                              padding: '3px 8px',
                              borderRadius: '6px',
                              background: 'rgba(16, 185, 129, 0.15)',
                              color: '#34d399',
                              border: '1px solid rgba(16, 185, 129, 0.3)'
                            }}>
                              {appliedAlready ? '✓ APPLIED' : 'ELIGIBLE'}
                            </span>
                          ) : (
                            <span style={{
                              fontSize: '11px',
                              fontWeight: 800,
                              padding: '3px 8px',
                              borderRadius: '6px',
                              background: decisionStr === 'insufficient_jd' ? 'rgba(245, 158, 11, 0.15)' : 'rgba(239, 68, 68, 0.15)',
                              color: decisionStr === 'insufficient_jd' ? '#fbbf24' : '#f87171',
                              border: `1px solid ${decisionStr === 'insufficient_jd' ? '#fbbf2433' : '#f8717133'}`
                            }}>
                              {decisionStr === 'insufficient_jd' ? 'Insufficient JD' : decisionStr.replace(/_/g, ' ').toUpperCase()}
                            </span>
                          )
                        )}
                      </div>
                    </div>

                    {/* Metadata & Notes Box for Applications */}
                    {isApplication && (
                      <div style={{
                        background: '#090e1c',
                        border: '1px solid #1e293b',
                        borderRadius: '6px',
                        padding: '10px 14px',
                        fontSize: '12px',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: '6px'
                      }}>
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '16px', color: '#94a3b8' }}>
                          {appliedDate && (
                            <span>Applied: <strong style={{ color: '#fff' }}>{appliedDate}</strong></span>
                          )}
                          {followupDate && (
                            <span style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
                              <Clock size={12} color="#f59e0b" />
                              Next Follow-up: <strong style={{ color: '#f59e0b' }}>{followupDate}</strong>
                            </span>
                          )}
                          {item.recruiter_name && (
                            <span>Recruiter: <strong style={{ color: '#fff' }}>{item.recruiter_name}</strong></span>
                          )}
                        </div>

                        {item.notes ? (
                          <div style={{ color: '#cbd5e1', fontStyle: 'italic', borderTop: '1px solid #1e293b', paddingTop: '6px' }}>
                            "{item.notes}"
                          </div>
                        ) : null}
                      </div>
                    )}

                    {/* Reasons list for Eligible / Ignored / Insufficient Jobs */}
                    {reasonsList.length > 0 && (
                      <div style={{
                        background: isEligibleItem ? 'rgba(16, 185, 129, 0.05)' : (decisionStr === 'insufficient_jd' ? 'rgba(245, 158, 11, 0.05)' : 'rgba(239, 68, 68, 0.05)'),
                        border: `1px solid ${isEligibleItem ? 'rgba(16, 185, 129, 0.2)' : (decisionStr === 'insufficient_jd' ? 'rgba(245, 158, 11, 0.2)' : 'rgba(239, 68, 68, 0.2)')}`,
                        borderRadius: '6px',
                        padding: '8px 12px',
                        fontSize: '12px',
                        color: '#cbd5e1'
                      }}>
                        <strong style={{ color: isEligibleItem ? '#34d399' : (decisionStr === 'insufficient_jd' ? '#fbbf24' : '#f87171') }}>
                          {isEligibleItem ? 'Gate Verification Passed:' : (decisionStr === 'insufficient_jd' ? 'JD Completeness Note:' : 'Strict Gate Failure Reason:')}
                        </strong>{' '}
                        {reasonsList.join(' • ')}
                      </div>
                    )}

                    {/* Action Buttons Toolbar */}
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'flex-end', gap: '8px', paddingTop: '4px', flexWrap: 'wrap' }}>
                      
                      {/* For interviews: prominent STAR prep button */}
                      {(selectedKpi === 'interviews' || (isApplication && ['screening', 'interview_1', 'interview_2', 'interview'].some(st => (item.status || '').toLowerCase().includes(st)))) && onOpenInterviewPrep && (
                        <button
                          className="btn btn-primary btn-sm"
                          onClick={() => {
                            onClose();
                            onOpenInterviewPrep(item);
                          }}
                          style={{ gap: '6px', background: '#ec4899', borderColor: '#ec4899', fontSize: '11.5px', fontWeight: 700 }}
                          title="Generate STAR structured interview prep"
                        >
                          <Sparkles size={13} />
                          <span>AI Interview Prep (STAR)</span>
                        </button>
                      )}

                      {/* Mark Applied / Applied status for Eligible Jobs */}
                      {(selectedKpi === 'eligible' || (selectedKpi === 'jobs_found' && isEligibleItem)) && jobId && (
                        appliedAlready ? (
                          <span style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: '5px',
                            padding: '5px 10px',
                            borderRadius: '6px',
                            fontSize: '11.5px',
                            fontWeight: 700,
                            background: 'rgba(16, 185, 129, 0.15)',
                            color: '#34d399',
                            border: '1px solid rgba(16, 185, 129, 0.35)'
                          }}>
                            <Check size={13} />
                            <span>Applied</span>
                          </span>
                        ) : (
                          <button
                            className="btn btn-success btn-small"
                            disabled={applyingJobId === jobId}
                            onClick={() => handleMarkApplied(jobId)}
                            style={{ gap: '5px', fontSize: '11.5px', fontWeight: 700 }}
                          >
                            <Check size={13} />
                            <span>{applyingJobId === jobId ? 'Applying...' : 'Mark Applied'}</span>
                          </button>
                        )
                      )}

                      {/* Apply on Portal link */}
                      {(selectedKpi === 'eligible' || (selectedKpi === 'jobs_found' && isEligibleItem)) && applyUrl && (
                        <a href={applyUrl} target="_blank" rel="noreferrer" style={{ textDecoration: 'none' }}>
                          <button className="btn btn-primary btn-small" style={{ gap: '5px', fontSize: '11.5px', fontWeight: 700 }}>
                            <span>Apply on Portal</span>
                            <ExternalLink size={12} />
                          </button>
                        </a>
                      )}

                      {/* Tailor Materials for Eligible Jobs */}
                      {selectedKpi === 'eligible' && onTailorJob && (
                        <button
                          className="btn btn-secondary btn-sm"
                          onClick={() => {
                            onClose();
                            onTailorJob(jobId);
                          }}
                          style={{ gap: '6px', fontSize: '11.5px', fontWeight: 700 }}
                        >
                          <FileText size={13} />
                          <span>Tailor Application</span>
                        </button>
                      )}

                      {/* View JD details modal */}
                      {onViewJobDetail && jobId && (
                        <button
                          className="btn btn-secondary btn-sm"
                          onClick={() => onViewJobDetail(jobId)}
                          style={{ fontSize: '11.5px' }}
                        >
                          <span>View Full JD</span>
                        </button>
                      )}

                      {/* Manage in tracker button */}
                      {isApplication && (
                        <button
                          className="btn btn-outline btn-sm"
                          onClick={handleNavigateToScreen}
                          style={{ fontSize: '11.5px', color: '#cbd5e1' }}
                        >
                          <span>Manage in Tracker</span>
                          <ChevronRight size={12} />
                        </button>
                      )}
                    </div>

                  </div>
                );
              })}

              {/* Bottom Pagination Bar */}
              {totalPages > 1 && (
                <div style={{ display: 'flex', justifyContent: 'center', marginTop: '10px' }}>
                  <PaginationBar
                    currentPage={currentPage}
                    totalPages={totalPages}
                    onPageChange={(p) => {
                      setCurrentPage(p);
                      document.querySelector('.modal-body')?.scrollTo({ top: 0, behavior: 'smooth' });
                    }}
                    totalItems={items.length}
                    pageSize={PAGE_SIZE}
                    itemLabel="entries"
                  />
                </div>
              )}
            </div>
          )}

        </div>

        {/* Footer */}
        <div className="modal-footer" style={{ background: '#090e1c', borderTop: '1px solid #1e293b', padding: '14px 24px' }}>
          <div style={{ marginRight: 'auto', display: 'flex', alignItems: 'center', gap: '6px', fontSize: '11.5px', color: '#64748b' }}>
            <span style={{ width: '8px', height: '8px', borderRadius: '50%', background: config.accent }} />
            <span>Deterministic Classification • Filtered Navigation Ready</span>
          </div>

          <button 
            className="btn btn-secondary btn-sm"
            onClick={onClose}
            style={{ padding: '7px 18px', fontSize: '12px' }}
          >
            Close
          </button>

          <button
            className="btn btn-primary btn-sm"
            onClick={handleNavigateToScreen}
            style={{ background: config.accent, borderColor: config.accent, padding: '7px 18px', fontSize: '12px', fontWeight: 700 }}
          >
            <span>Open in {config.targetLabel}</span>
            <ChevronRight size={14} />
          </button>
        </div>

      </div>
    </div>,
    document.body
  );
}
