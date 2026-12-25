import React, { useState, useMemo, useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { 
  Kanban, 
  List, 
  RotateCcw, 
  Calendar, 
  User, 
  Building2, 
  FileText, 
  ExternalLink,
  CheckCircle,
  Clock,
  Briefcase,
  AlertTriangle,
  ChevronRight,
  X,
  Send,
  Save,
  MessageSquare,
  Sparkles,
  Info,
  ShieldCheck,
  Check
} from 'lucide-react';
import SubNavBar from './SubNavBar';
import { api } from '../api';
import { formatJobTimestamp, getJobFoundRaw, getJobCheckedRaw } from '../utils/dateUtils';

// Complete set of 16 statuses per Section 26
export const ALL_APPLICATION_STATUSES = [
  { id: 'saved', label: 'Saved', group: 'saved', color: '#64748b' },
  { id: 'preparing', label: 'Preparing', group: 'saved', color: '#64748b' },
  { id: 'discovered', label: 'Discovered', group: 'saved', color: '#64748b' },
  { id: 'eligible', label: 'Eligible', group: 'saved', color: '#64748b' },
  { id: 'applied', label: 'Applied', group: 'applied', color: '#3b82f6' },
  { id: 'recruiter_viewed', label: 'Recruiter Viewed', group: 'recruiter', color: '#8b5cf6' },
  { id: 'recruiter_contacted', label: 'Recruiter Contacted', group: 'recruiter', color: '#a855f7' },
  { id: 'screening', label: 'Screening Round', group: 'interview', color: '#ec4899' },
  { id: 'interview_1', label: 'Technical Round 1', group: 'interview', color: '#f43f5e' },
  { id: 'interview_2', label: 'Technical Round 2', group: 'interview', color: '#e11d48' },
  { id: 'final_round', label: 'Final Round', group: 'offer', color: '#10b981' },
  { id: 'offer', label: 'Offer Extended 🎉', group: 'offer', color: '#059669' },
  { id: 'rejected', label: 'Rejected', group: 'closed', color: '#ef4444' },
  { id: 'withdrawn', label: 'Withdrawn', group: 'closed', color: '#94a3b8' },
  { id: 'closed', label: 'Role Closed', group: 'closed', color: '#64748b' },
  { id: 'no_response', label: 'No Response', group: 'closed', color: '#475569' },
];

export const KANBAN_COLUMNS = [
  { 
    id: 'saved', 
    title: 'Saved / Preparing', 
    color: '#64748b', 
    statuses: ['saved', 'preparing', 'discovered', 'eligible'],
    badgeBg: 'rgba(100, 116, 139, 0.2)'
  },
  { 
    id: 'applied', 
    title: 'Applied', 
    color: '#3b82f6', 
    statuses: ['applied'],
    badgeBg: 'rgba(59, 130, 246, 0.2)'
  },
  { 
    id: 'recruiter', 
    title: 'Recruiter Contact', 
    color: '#8b5cf6', 
    statuses: ['recruiter_viewed', 'recruiter_contacted'],
    badgeBg: 'rgba(139, 92, 246, 0.2)'
  },
  { 
    id: 'interview', 
    title: 'Screening & Interviews', 
    color: '#ec4899', 
    statuses: ['screening', 'interview_1', 'interview_2'],
    badgeBg: 'rgba(236, 72, 153, 0.2)'
  },
  { 
    id: 'offer', 
    title: 'Final & Offers', 
    color: '#10b981', 
    statuses: ['final_round', 'offer'],
    badgeBg: 'rgba(16, 185, 129, 0.2)'
  },
  { 
    id: 'closed', 
    title: 'Closed / Inactive', 
    color: '#ef4444', 
    statuses: ['rejected', 'withdrawn', 'closed', 'no_response'],
    badgeBg: 'rgba(239, 68, 68, 0.2)'
  }
];

function getFollowupStatus(dateStr) {
  if (!dateStr) return null;
  const today = new Date().toISOString().substring(0, 10);
  if (dateStr < today) return 'overdue';
  if (dateStr === today) return 'today';
  return 'future';
}

export default function TrackerTab({
  applications = [],
  onRefresh,
  onUpdateStatus,
  onTailorJob,
  onOpenInterviewPrep,
  showToast,
  initialFilter = 'all'
}) {
  // Sub-navigation: 'kanban' | 'list' | 'followups'
  const [activeSubTab, setActiveSubTab] = useState('kanban');
  const [filterStage, setFilterStage] = useState(initialFilter);

  useEffect(() => {
    if (initialFilter) {
      setFilterStage(initialFilter);
    }
  }, [initialFilter]);

  const [selectedApp, setSelectedApp] = useState(null);
  const [events, setEvents] = useState([]);
  const [isLoadingEvents, setIsLoadingEvents] = useState(false);

  // Stale Sweep state
  const [isSweeping, setIsSweeping] = useState(false);
  const [staleSweepData, setStaleSweepData] = useState(null);

  // Followup Draft state
  const [followupApp, setFollowupApp] = useState(null);
  const [followupChannel, setFollowupChannel] = useState('email');
  const [followupDraft, setFollowupDraft] = useState(null);
  const [isDraftingFollowup, setIsDraftingFollowup] = useState(false);

  // Form states in detail drawer
  const [editStatus, setEditStatus] = useState('');
  const [editNotes, setEditNotes] = useState('');
  const [editFollowup, setEditFollowup] = useState('');
  const [editRecruiterName, setEditRecruiterName] = useState('');
  const [editRecruiterContact, setEditRecruiterContact] = useState('');
  const [editVia, setEditVia] = useState('');
  const [editBlockerReason, setEditBlockerReason] = useState('');
  const [isSaving, setIsSaving] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [updatingStatusJobIds, setUpdatingStatusJobIds] = useState(() => new Set());
  const selectedJobIdRef = useRef(null);
  const eventsRequestSeqRef = useRef(0);

  const handleQuickStatusChange = async (jobId, newStatus) => {
    if (!jobId || updatingStatusJobIds.has(jobId)) return;
    setUpdatingStatusJobIds(prev => {
      const next = new Set(prev);
      next.add(jobId);
      return next;
    });
    try {
      await onUpdateStatus(jobId, newStatus);
    } catch (err) {
      console.error('Failed to update application status:', err);
    } finally {
      setUpdatingStatusJobIds(prev => {
        const next = new Set(prev);
        next.delete(jobId);
        return next;
      });
    }
  };

  // Open Detail Drawer
  const handleOpenDetail = async (app) => {
    const targetJobId = app?.job_id ?? null;
    selectedJobIdRef.current = targetJobId;
    const reqId = ++eventsRequestSeqRef.current;

    setSelectedApp(app);
    setEditStatus(app.status || 'saved');
    setEditNotes(app.notes || '');
    setEditFollowup(app.next_followup_date || '');
    setEditRecruiterName(app.recruiter_name || '');
    setEditRecruiterContact(app.recruiter_contact || '');
    setEditVia(app.via || '');
    setEditBlockerReason(app.blocker_reason || '');
    setSaveError('');
    setEvents([]);

    if (!targetJobId) {
      setIsLoadingEvents(false);
      return;
    }

    setIsLoadingEvents(true);
    try {
      const history = await api.getApplicationEvents(targetJobId);
      if (
        eventsRequestSeqRef.current === reqId &&
        selectedJobIdRef.current === targetJobId
      ) {
        setEvents(history || []);
      }
    } catch (err) {
      if (
        eventsRequestSeqRef.current === reqId &&
        selectedJobIdRef.current === targetJobId
      ) {
        setEvents([]);
        showToast?.(`Could not load application history: ${err?.message || 'Unknown error'}`, 'error');
      }
    } finally {
      if (eventsRequestSeqRef.current === reqId) {
        setIsLoadingEvents(false);
      }
    }
  };

  // Close Detail Drawer
  const handleCloseDetail = () => {
    selectedJobIdRef.current = null;
    eventsRequestSeqRef.current += 1;
    setSelectedApp(null);
    setEvents([]);
    setIsLoadingEvents(false);
    setSaveError('');
  };

  const handleStaleSweep = async (execute = false) => {
    setIsSweeping(true);
    try {
      const res = await api.sweepStaleApplications(60, execute);
      setStaleSweepData(res);
      if (execute) {
        showToast?.(`Archived ${res.updated_count} stale application(s) to 'No Response'`, 'success');
        onRefresh?.();
      }
    } catch (err) {
      showToast?.('Stale sweep error', 'error');
    } finally {
      setIsSweeping(false);
    }
  };

  const handleOpenFollowup = async (app, channel = 'email') => {
    if (!app?.job_id) {
      showToast?.('Cannot draft follow-up: missing job identifier', 'error');
      return;
    }
    setFollowupApp(app);
    setFollowupChannel(channel);
    setIsDraftingFollowup(true);
    try {
      const draft = await api.draftFollowupNote(app.job_id, channel);
      setFollowupDraft(draft);
    } catch (err) {
      showToast?.('Failed to draft follow-up note', 'error');
    } finally {
      setIsDraftingFollowup(false);
    }
  };

  // Save changes in drawer (diff-only partial update)
  const handleSaveDrawer = async (e) => {
    if (e) e.preventDefault();
    if (!selectedApp || isSaving) return;

    const targetJobId = selectedApp.job_id;
    const normText = (v) => (v == null ? '' : String(v));
    const normDate = (v) => {
      const s = v == null ? '' : String(v).trim();
      return s === '' ? null : s;
    };

    const payload = {};
    const initialStatus = selectedApp.status || 'saved';
    if (editStatus !== initialStatus) payload.status = editStatus;
    if (editNotes !== normText(selectedApp.notes)) payload.notes = editNotes;
    if (normDate(editFollowup) !== normDate(selectedApp.next_followup_date)) {
      payload.next_followup_date = normDate(editFollowup);
    }
    if (editRecruiterName !== normText(selectedApp.recruiter_name)) {
      payload.recruiter_name = editRecruiterName;
    }
    if (editRecruiterContact !== normText(selectedApp.recruiter_contact)) {
      payload.recruiter_contact = editRecruiterContact;
    }
    if (editVia !== normText(selectedApp.via)) {
      payload.via = editVia;
    }
    if (editBlockerReason !== normText(selectedApp.blocker_reason)) {
      payload.blocker_reason = editBlockerReason;
    }

    if (Object.keys(payload).length === 0) {
      showToast?.('No changes to save.', 'info');
      return;
    }

    let res;
    setSaveError('');
    setIsSaving(true);
    try {
      res = await onUpdateStatus(targetJobId, payload);
    } catch (err) {
      console.error('Failed to save application changes:', err);
      setSaveError(err?.message || 'Failed to save changes. Your edits were preserved.');
      return;
    } finally {
      setIsSaving(false);
    }

    // Immediately synchronize drawer baseline and form fields from the persisted server response
    const serverApp = res?.application;
    if (selectedJobIdRef.current === targetJobId) {
      if (serverApp) {
        setEditStatus(serverApp.status || 'saved');
        setEditNotes(normText(serverApp.notes));
        setEditFollowup(normText(serverApp.next_followup_date));
        setEditRecruiterName(normText(serverApp.recruiter_name));
        setEditRecruiterContact(normText(serverApp.recruiter_contact));
        setEditVia(normText(serverApp.via));
        setEditBlockerReason(normText(serverApp.blocker_reason));
      }
      setSelectedApp(prev => {
        if (!prev || prev.job_id !== targetJobId) return prev;
        if (serverApp) {
          return { ...prev, ...serverApp };
        }
        return {
          ...prev,
          ...payload,
          ...(res?.application_status ? { status: res.application_status } : {}),
          ...(res?.applied_at !== undefined ? { applied_at: res.applied_at || null } : {}),
        };
      });
    }

    // Refresh event history independently so secondary fetch errors never undo a successful save
    const reqId = ++eventsRequestSeqRef.current;
    setIsLoadingEvents(true);
    try {
      const updatedEvents = await api.getApplicationEvents(targetJobId);
      if (
        eventsRequestSeqRef.current === reqId &&
        selectedJobIdRef.current === targetJobId
      ) {
        setEvents(updatedEvents || []);
      }
    } catch (err) {
      console.error('Failed to refresh application events:', err);
      if (
        eventsRequestSeqRef.current === reqId &&
        selectedJobIdRef.current === targetJobId
      ) {
        showToast?.(
          `Changes saved, but event history could not be refreshed: ${err?.message || 'Unknown error'}`,
          'error'
        );
      }
    } finally {
      if (eventsRequestSeqRef.current === reqId) {
        setIsLoadingEvents(false);
      }
    }
  };

  // Quick preset follow-up date setter
  const handleSetFollowupDays = (days) => {
    const d = new Date();
    d.setDate(d.getDate() + days);
    const dateStr = d.toISOString().substring(0, 10);
    setEditFollowup(dateStr);
  };

  // Mark follow-up complete
  const handleClearFollowup = () => {
    setEditFollowup('');
  };

  const overdueApps = useMemo(() => {
    const today = new Date().toISOString().substring(0, 10);
    return (applications || []).filter(a => {
      const st = (a.status || '').toLowerCase();
      return a.next_followup_date && a.next_followup_date < today && !['offer', 'rejected', 'closed', 'withdrawn'].includes(st);
    });
  }, [applications]);

  const overdueCount = overdueApps.length;

  const filteredApps = useMemo(() => {
    if (!applications) return [];
    if (filterStage === 'all') return applications;
    if (filterStage === 'overdue') {
      const today = new Date().toISOString().substring(0, 10);
      return applications.filter(a => a.next_followup_date && a.next_followup_date <= today);
    }
    if (filterStage === 'interview' || filterStage === 'interviews') {
      return applications.filter(a => ['screening', 'interview_1', 'interview_2', 'interview', 'final_round'].includes((a.status || '').toLowerCase()));
    }
    if (filterStage === 'offer' || filterStage === 'offers') {
      return applications.filter(a => ['offer', 'hired'].includes((a.status || '').toLowerCase()));
    }
    if (filterStage === 'applied' || filterStage === 'applications') {
      return applications.filter(a => ['applied', 'recruiter_viewed', 'recruiter_contacted'].includes((a.status || '').toLowerCase()));
    }
    return applications.filter(a => (a.status || '').toLowerCase() === filterStage.toLowerCase());
  }, [applications, filterStage]);

  // Sub-Navigation Tabs definition
  const subNavTabs = [
    {
      id: 'kanban',
      label: 'Kanban Board',
      description: 'Visual 6-stage candidate pipeline with quick drag & click transitions',
      icon: Kanban,
      badge: applications?.length || 0
    },
    {
      id: 'list',
      label: 'Applications Table',
      description: 'Tabular audit log with quick status changes, contacts, and notes',
      icon: List,
      badge: filteredApps.length
    },
    {
      id: 'followups',
      label: 'Follow-ups & Stale Sweep',
      description: 'Overdue follow-up reminders, outreach note drafter, & 60-day quiet sweeper',
      icon: Clock,
      badge: overdueCount > 0 ? `${overdueCount} Overdue` : null,
      badgeVariant: overdueCount > 0 ? 'danger-badge' : ''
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
              className="btn btn-outline btn-small"
              onClick={() => handleStaleSweep(false)}
              title="Sweep applications quiet for >60 days"
            >
              <span>🧹 Stale Sweep</span>
            </button>
            <button className="btn btn-secondary btn-small" onClick={onRefresh}>
              <RotateCcw size={13} />
              <span>Refresh</span>
            </button>
          </div>
        }
      />

      {/* Filter Bar (for Kanban & List views) */}
      {activeSubTab !== 'followups' && (
        <div className="card-box" style={{ padding: '16px 22px' }}>
          <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', alignItems: 'center' }}>
            <span style={{ fontSize: '13px', fontWeight: 700, color: 'var(--text-dim)', marginRight: '6px' }}>Filter:</span>
            
            <button
              className={`btn btn-small ${filterStage === 'all' ? 'btn-primary' : 'btn-outline'}`}
              onClick={() => setFilterStage('all')}
            >
              All Applications ({applications?.length || 0})
            </button>

            <button
              className={`btn btn-small ${['interview', 'interviews'].includes(filterStage) ? 'btn-primary' : 'btn-outline'}`}
              style={{ borderColor: 'rgba(236, 72, 153, 0.5)', color: ['interview', 'interviews'].includes(filterStage) ? '#fff' : '#f472b6' }}
              onClick={() => setFilterStage(filterStage === 'interview' ? 'all' : 'interview')}
            >
              <Calendar size={12} style={{ marginRight: '4px' }} />
              <span>Interviews & Screenings</span>
              <span className="nav-tab-badge" style={{ marginLeft: '4px' }}>
                {(applications || []).filter(a => ['screening', 'interview_1', 'interview_2', 'interview', 'final_round'].includes((a.status || '').toLowerCase())).length}
              </span>
            </button>

            {overdueCount > 0 && (
              <button
                className={`btn btn-small ${filterStage === 'overdue' ? 'btn-primary' : 'btn-outline'}`}
                style={{ borderColor: 'rgba(239, 68, 68, 0.5)', color: filterStage === 'overdue' ? '#fff' : '#f87171' }}
                onClick={() => setFilterStage('overdue')}
              >
                <AlertTriangle size={12} style={{ marginRight: '4px' }} />
                <span>Overdue Follow-ups</span>
                <span className="nav-tab-badge" style={{ background: '#ef4444', color: '#fff', marginLeft: '4px' }}>{overdueCount}</span>
              </button>
            )}

            {ALL_APPLICATION_STATUSES.filter(st => ['saved', 'applied', 'recruiter_contacted', 'screening', 'interview_1', 'offer', 'rejected'].includes(st.id)).map(st => {
              const count = (applications || []).filter(a => a.status === st.id).length;
              if (count === 0 && filterStage !== st.id) return null;
              return (
                <button
                  key={st.id}
                  className={`btn btn-small ${filterStage === st.id ? 'btn-primary' : 'btn-outline'}`}
                  onClick={() => setFilterStage(st.id)}
                >
                  <span style={{ display: 'inline-block', width: '8px', height: '8px', borderRadius: '50%', background: st.color, marginRight: '4px' }} />
                  <span>{st.label}</span>
                  <span className="nav-tab-badge" style={{ marginLeft: '4px' }}>{count}</span>
                </button>
              );
            })}

            {filterStage !== 'all' && (
              <button
                className="btn btn-secondary btn-small"
                onClick={() => setFilterStage('all')}
                style={{ fontSize: '11px', padding: '4px 10px', marginLeft: 'auto' }}
              >
                <span>Clear Filter (✕)</span>
              </button>
            )}
          </div>
        </div>
      )}

      {/* =========================================================================
          SUB-PAGE 1: KANBAN BOARD
         ========================================================================= */}
      {activeSubTab === 'kanban' && (
        <div className="kanban-board">
          {KANBAN_COLUMNS.map(col => {
            let colApps = (applications || []).filter(a => {
              const st = (a.status || 'saved').toLowerCase();
              return col.statuses.includes(st);
            });

            if (filterStage !== 'all') {
              const allowedJobIds = new Set(filteredApps.map(a => a.job_id));
              colApps = colApps.filter(a => allowedJobIds.has(a.job_id));
            }

            return (
              <div key={col.id} className="kanban-column">
                <div className="kanban-col-header" style={{ borderTop: `3px solid ${col.color}` }}>
                  <div className="kanban-col-title">
                    <span style={{ width: '8px', height: '8px', borderRadius: '50%', background: col.color }} />
                    <span>{col.title}</span>
                  </div>
                  <span className="kanban-col-badge">{colApps.length}</span>
                </div>

                <div className="kanban-cards-container">
                  {colApps.length === 0 ? (
                    <div style={{ textAlign: 'center', padding: '36px 10px', color: 'var(--text-dim)', fontSize: '13px' }}>
                      No jobs in this stage
                    </div>
                  ) : (
                    colApps.map(app => {
                      const fStatus = getFollowupStatus(app.next_followup_date);
                      const postedInfo = formatJobTimestamp(app.posted_at);
                      const foundInfo = formatJobTimestamp(getJobFoundRaw(app));
                      return (
                        <div 
                          key={app.job_id} 
                          className="kanban-card"
                          onClick={() => handleOpenDetail(app)}
                        >
                          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '8px', minWidth: 0 }}>
                            <div style={{ fontWeight: 700, color: '#f8fafc', fontSize: '14px', lineHeight: 1.35, minWidth: 0, overflowWrap: 'anywhere' }}>
                              {app.title}
                            </div>
                            {app.match_score && (
                              <span className="tag-badge" style={{ background: 'rgba(16, 185, 129, 0.15)', color: '#34d399', fontSize: '11px', padding: '2px 6px', flexShrink: 0 }}>
                                {Math.round(app.match_score)}%
                              </span>
                            )}
                          </div>

                          <div style={{ fontSize: '13px', color: 'var(--text-muted)', display: 'flex', alignItems: 'center', gap: '6px', minWidth: 0, flexWrap: 'wrap' }}>
                            <Building2 size={13} style={{ flexShrink: 0 }} />
                            <span style={{ minWidth: 0, overflowWrap: 'anywhere' }}>{app.company}</span>
                            {app.source && (
                              <span style={{ textTransform: 'uppercase', fontSize: '10.5px', background: 'rgba(255, 255, 255, 0.06)', padding: '1px 5px', borderRadius: '3px', marginLeft: 'auto', flexShrink: 0 }}>
                                {app.source}
                              </span>
                            )}
                          </div>

                          {/* Follow-up / Overdue Indicator */}
                          {app.next_followup_date && (
                            <div>
                              {fStatus === 'overdue' && (
                                <span className="badge-overdue">
                                  <AlertTriangle size={12} />
                                  <span>Overdue ({app.next_followup_date})</span>
                                </span>
                              )}
                              {fStatus === 'today' && (
                                <span className="badge-today">
                                  <Clock size={12} />
                                  <span>Follow-up Due Today</span>
                                </span>
                              )}
                              {fStatus === 'future' && (
                                <span className="badge-scheduled">
                                  <Clock size={12} />
                                  <span>Follow-up: {app.next_followup_date}</span>
                                </span>
                              )}
                            </div>
                          )}

                          {/* Recruiter info snippet */}
                          {app.recruiter_name && (
                            <div style={{ fontSize: '12px', color: '#cbd5e1', display: 'flex', alignItems: 'center', gap: '5px' }}>
                              <User size={12} color="var(--text-dim)" />
                              <span>{app.recruiter_name}</span>
                            </div>
                          )}

                          {/* Job Posted & Scan Discovery Dates */}
                          {(postedInfo || foundInfo) && (
                            <div style={{ display: 'flex', flexDirection: 'column', gap: '2px', fontSize: '11px', color: 'var(--text-dim)' }}>
                              {postedInfo && (
                                <span title={`Posted on job board: ${postedInfo.title}`}>
                                  Posted: {postedInfo.shortDate}{postedInfo.relative ? ` (${postedInfo.relative})` : ''}
                                </span>
                              )}
                              {foundInfo && (
                                <span title={`First discovered by job scan: ${foundInfo.title}`}>
                                  Found: {foundInfo.shortDate}{foundInfo.relative ? ` (${foundInfo.relative})` : ''}
                                </span>
                              )}
                            </div>
                          )}

                          {/* Footer Actions */}
                          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: '4px', paddingTop: '8px', borderTop: '1px solid var(--border-subtle)', gap: '8px', flexWrap: 'wrap' }}>
                            <span style={{ fontSize: '11.5px', color: 'var(--text-dim)' }}>
                              {app.applied_at ? `Applied: ${app.applied_at.substring(0, 10)}` : 'Recently saved'}
                            </span>
                            <div style={{ display: 'flex', gap: '4px', flexShrink: 0 }}>
                              <button 
                                className="btn-icon" 
                                style={{ padding: '4px' }}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  onTailorJob(app.job_id);
                                }}
                                title="Tailor Application Materials"
                              >
                                <FileText size={13} />
                              </button>
                              {onOpenInterviewPrep && (
                                <button
                                  className="btn-icon"
                                  style={{ padding: '4px' }}
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    onOpenInterviewPrep(app);
                                  }}
                                  title="Prepare for Interview"
                                >
                                  <Briefcase size={13} />
                                </button>
                              )}
                            </div>
                          </div>
                        </div>
                      );
                    })
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* =========================================================================
          SUB-PAGE 2: APPLICATIONS LIST & AUDIT TABLE
         ========================================================================= */}
      {activeSubTab === 'list' && (
        <div className="card-box">
          <div className="card-box-header">
            <div>
              <div className="card-box-title">
                <List size={20} color="var(--accent-primary)" />
                <span>Application Lifecycle Table</span>
              </div>
              <div className="card-box-subtitle">
                Complete structured registry of tracked positions, follow-up deadlines, and recruiter contacts
              </div>
            </div>
          </div>

          {filteredApps.length === 0 ? (
            <div style={{ padding: '40px 20px', textAlign: 'center', color: 'var(--text-muted)', fontSize: '14px' }}>
              No applications match this filter selection.
            </div>
          ) : (
            <div style={{ overflowX: 'auto' }}>
              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '13.5px' }}>
                <thead>
                  <tr style={{ borderBottom: '1px solid var(--border-default)', color: 'var(--text-muted)', textAlign: 'left' }}>
                    <th style={{ padding: '12px 14px' }}>Role & Company</th>
                    <th>Source</th>
                    <th>Status</th>
                    <th>Next Follow-up</th>
                    <th>Recruiter</th>
                    <th>Posted / Found</th>
                    <th>Applied Date</th>
                    <th style={{ textAlign: 'right', paddingRight: '14px' }}>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredApps.map((app) => {
                    const fStatus = getFollowupStatus(app.next_followup_date);
                    const postedInfo = formatJobTimestamp(app.posted_at);
                    const foundInfo = formatJobTimestamp(getJobFoundRaw(app), { includeTime: true });
                    return (
                      <tr 
                        key={app.job_id} 
                        style={{ borderBottom: '1px solid var(--border-subtle)', transition: 'background 0.15s' }}
                        className="table-row-hover"
                      >
                        <td style={{ padding: '14px' }}>
                          <div style={{ fontWeight: 700, color: '#f8fafc', fontSize: '14.5px' }}>
                            {app.title}
                          </div>
                          <div style={{ fontSize: '13px', color: 'var(--text-muted)', display: 'flex', alignItems: 'center', gap: '6px', marginTop: '2px' }}>
                            <span>{app.company}</span>
                            {app.location && <span>&bull; {app.location}</span>}
                          </div>
                        </td>

                        <td>
                          <span style={{ textTransform: 'uppercase', fontSize: '11px', color: 'var(--text-dim)', background: 'rgba(255, 255, 255, 0.04)', padding: '2px 6px', borderRadius: '4px' }}>
                            {app.source || 'Direct'}
                          </span>
                        </td>

                        <td>
                          <select
                            className="form-select"
                            style={{ width: 'auto', minWidth: '150px', fontSize: '12.5px', padding: '6px 26px 6px 8px', marginBottom: 0 }}
                            value={app.status || 'saved'}
                            disabled={updatingStatusJobIds.has(app.job_id)}
                            onChange={(e) => handleQuickStatusChange(app.job_id, e.target.value)}
                          >
                            {ALL_APPLICATION_STATUSES.map(st => (
                              <option key={st.id} value={st.id}>{st.label}</option>
                            ))}
                          </select>
                        </td>

                        <td>
                          {app.next_followup_date ? (
                            fStatus === 'overdue' ? (
                              <span className="badge-overdue">
                                <AlertTriangle size={12} />
                                <span>{app.next_followup_date} (Overdue)</span>
                              </span>
                            ) : fStatus === 'today' ? (
                              <span className="badge-today">
                                <Clock size={12} />
                                <span>Due Today</span>
                              </span>
                            ) : (
                              <div style={{ display: 'flex', alignItems: 'center', gap: '6px', color: '#cbd5e1' }}>
                                <Calendar size={13} color="var(--text-dim)" />
                                <span>{app.next_followup_date}</span>
                              </div>
                            )
                          ) : (
                            <span style={{ color: 'var(--text-dim)' }}>None set</span>
                          )}
                        </td>

                        <td style={{ color: app.recruiter_name ? '#cbd5e1' : 'var(--text-dim)' }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                            <User size={13} color="var(--text-dim)" />
                            <span>{app.recruiter_name || 'Not specified'}</span>
                          </div>
                          {app.recruiter_contact && (
                            <div style={{ fontSize: '11.5px', color: 'var(--text-dim)', marginLeft: '19px' }}>
                              {app.recruiter_contact}
                            </div>
                          )}
                        </td>

                        <td style={{ color: 'var(--text-dim)', fontSize: '12px', lineHeight: 1.45 }}>
                          <div title={postedInfo ? `Posted on job board: ${postedInfo.title}` : 'Posting date not listed'}>
                            Posted:{' '}
                            <span style={{ color: postedInfo ? '#cbd5e1' : 'var(--text-dim)' }}>
                              {postedInfo ? postedInfo.shortDate : '—'}
                            </span>
                          </div>
                          <div title={foundInfo ? `First discovered by job scan: ${foundInfo.title}` : 'Scan discovery date unavailable'}>
                            Found:{' '}
                            <span style={{ color: foundInfo ? '#cbd5e1' : 'var(--text-dim)' }}>
                              {foundInfo ? foundInfo.shortDate : '—'}
                            </span>
                          </div>
                        </td>

                        <td style={{ color: 'var(--text-muted)', fontSize: '13px' }}>
                          {app.applied_at ? app.applied_at.substring(0, 10) : '—'}
                        </td>

                        <td style={{ textAlign: 'right', paddingRight: '14px' }}>
                          <div style={{ display: 'inline-flex', gap: '6px' }}>
                            <button
                              className="btn btn-outline btn-small"
                              onClick={() => handleOpenDetail(app)}
                            >
                              <span>Details</span>
                            </button>
                            <button
                              className="btn btn-outline btn-small"
                              onClick={() => onTailorJob(app.job_id)}
                              title="Tailoring Studio"
                            >
                              <FileText size={13} />
                            </button>
                            {app.application_url && (
                              <a href={app.application_url} target="_blank" rel="noreferrer">
                                <button className="btn btn-outline btn-small">
                                  <ExternalLink size={13} />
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
      )}

      {/* =========================================================================
          SUB-PAGE 3: FOLLOW-UPS & STALE SWEEP
         ========================================================================= */}
      {activeSubTab === 'followups' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '22px' }}>
          
          {/* Overdue Follow-ups Dedicated Section */}
          <div className="card-box">
            <div className="card-box-header">
              <div>
                <div className="card-box-title">
                  <Clock size={20} color="var(--warning)" />
                  <span>Pending & Overdue Follow-Ups ({overdueCount})</span>
                </div>
                <div className="card-box-subtitle">
                  Applications requiring attention to keep conversations warm with recruiters
                </div>
              </div>
            </div>

            {overdueApps.length === 0 ? (
              <div style={{ padding: '36px 20px', textAlign: 'center', color: 'var(--text-muted)', fontSize: '14px' }}>
                <CheckCircle size={36} color="var(--success)" style={{ margin: '0 auto 12px' }} />
                <div style={{ fontWeight: 700, color: '#fff', fontSize: '15px' }}>All caught up! No overdue follow-ups.</div>
                <div style={{ color: 'var(--text-dim)', marginTop: '4px' }}>All application follow-ups are on schedule.</div>
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
                {overdueApps.map(app => (
                  <div
                    key={app.job_id}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      padding: '16px 20px',
                      background: 'rgba(239, 68, 68, 0.06)',
                      border: '1px solid rgba(239, 68, 68, 0.25)',
                      borderRadius: 'var(--radius-md)',
                      flexWrap: 'wrap',
                      gap: '14px'
                    }}
                  >
                    <div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                        <span style={{ fontSize: '16px', fontWeight: 700, color: '#fff' }}>{app.title}</span>
                        <span className="badge-overdue">Due: {app.next_followup_date}</span>
                      </div>
                      <div style={{ fontSize: '13.5px', color: 'var(--text-muted)', marginTop: '4px' }}>
                        {app.company} &bull; Recruiter: {app.recruiter_name || 'Hiring Team'} {app.recruiter_contact && `(${app.recruiter_contact})`}
                      </div>
                    </div>

                    <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
                      <button
                        className="btn btn-primary btn-small"
                        onClick={() => handleOpenFollowup(app, 'email')}
                      >
                        <Send size={13} />
                        <span>Draft Follow-Up Note</span>
                      </button>
                      <button
                        className="btn btn-outline btn-small"
                        onClick={() => handleOpenDetail(app)}
                      >
                        <span>Update Status</span>
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Stale Application Sweep Section */}
          <div className="card-box">
            <div className="card-box-header">
              <div>
                <div className="card-box-title">
                  <Briefcase size={20} color="var(--accent-secondary)" />
                  <span>Stale Applications Sweep (Quiet &gt; 60 Days)</span>
                </div>
                <div className="card-box-subtitle">
                  Automatically identify and archive applications with no response to keep your pipeline accurate
                </div>
              </div>
              <button 
                className="btn btn-primary"
                onClick={() => handleStaleSweep(false)}
                disabled={isSweeping}
              >
                <span>{isSweeping ? 'Scanning...' : '🧹 Run Stale Sweep'}</span>
              </button>
            </div>

            <div className="readable-lead">
              Applications that have been inactive for more than 60 days without recruiter contact can be batch-archived to <code>No Response</code>. This cleanses your active funnel metrics and prevents stale noise.
            </div>
          </div>

        </div>
      )}

      {/* Application Detail Drawer / Modal */}
      {selectedApp && createPortal(
        <div className="app-detail-modal" onClick={handleCloseDetail} style={{ zIndex: 99999 }}>
          <div className="app-detail-panel" onClick={(e) => e.stopPropagation()}>
            
            {/* Header */}
            <div className="app-detail-header">
              <div>
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                  <span style={{ textTransform: 'uppercase', fontSize: '11px', background: 'rgba(99, 102, 241, 0.2)', color: '#818cf8', padding: '2px 8px', borderRadius: '4px', fontWeight: 700 }}>
                    {selectedApp.source || 'Direct'}
                  </span>
                  {selectedApp.match_score && (
                    <span style={{ fontSize: '12px', color: '#34d399', fontWeight: 700 }}>
                      {Math.round(selectedApp.match_score)}% Match
                    </span>
                  )}
                </div>
                <h3 style={{ fontSize: '19px', fontWeight: 800, color: '#fff', margin: '6px 0 2px' }}>
                  {selectedApp.title}
                </h3>
                <div style={{ fontSize: '13.5px', color: 'var(--text-muted)', display: 'flex', alignItems: 'center', gap: '6px' }}>
                  <Building2 size={14} />
                  <span>{selectedApp.company}</span>
                  {selectedApp.location && <span>&bull; {selectedApp.location}</span>}
                </div>
              </div>

              <button className="modal-close" onClick={handleCloseDetail} title="Close application details">
                <X size={18} color="#f8fafc" />
              </button>
            </div>

            {/* Body */}
            <div className="app-detail-body">
              
              {/* Status & Quick Links */}
              <div style={{ display: 'flex', gap: '12px', alignItems: 'center', justifyContent: 'space-between', padding: '14px 16px', background: 'var(--bg-card-subtle)', borderRadius: 'var(--radius-sm)', border: '1px solid var(--border-default)', flexWrap: 'wrap' }}>
                <div>
                  <div style={{ fontSize: '11.5px', textTransform: 'uppercase', color: 'var(--text-dim)', fontWeight: 700 }}>
                    Current Pipeline Status
                  </div>
                  <select
                    className="form-select"
                    style={{ width: 'auto', minWidth: '220px', marginTop: '6px', marginBottom: 0, padding: '7px 32px 7px 10px', fontSize: '13.5px', fontWeight: 600 }}
                    value={editStatus}
                    onChange={(e) => setEditStatus(e.target.value)}
                  >
                    {ALL_APPLICATION_STATUSES.map(st => (
                      <option key={st.id} value={st.id}>{st.label}</option>
                    ))}
                  </select>
                </div>

                <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                  {onOpenInterviewPrep && (
                    <button 
                      className="btn btn-primary btn-small" 
                      onClick={() => {
                        handleCloseDetail();
                        onOpenInterviewPrep(selectedApp);
                      }}
                    >
                      <span>🎙️ Prep Interview</span>
                    </button>
                  )}
                  <button 
                    className="btn btn-secondary btn-small"
                    onClick={() => handleOpenFollowup(selectedApp)}
                  >
                    <span>✉️ Follow-Up</span>
                  </button>
                  <button className="btn btn-secondary btn-small" onClick={() => onTailorJob(selectedApp.job_id)}>
                    <FileText size={13} />
                    <span>Tailor Pack</span>
                  </button>
                  {selectedApp.application_url && (
                    <a href={selectedApp.application_url} target="_blank" rel="noreferrer">
                      <button className="btn btn-outline btn-small">
                        <ExternalLink size={13} />
                        <span>Job Link</span>
                      </button>
                    </a>
                  )}
                </div>
              </div>

              {/* Job Posting & Scan Timeline Strip */}
              {(() => {
                const postedInfo = formatJobTimestamp(selectedApp.posted_at);
                const foundInfo = formatJobTimestamp(getJobFoundRaw(selectedApp), { includeTime: true });
                const checkedInfo = formatJobTimestamp(getJobCheckedRaw(selectedApp), { includeTime: true });
                const appliedInfo = formatJobTimestamp(selectedApp.applied_at, { includeTime: true });
                const showChecked = Boolean(
                  checkedInfo && foundInfo && checkedInfo.timestamp - foundInfo.timestamp > 3600000
                );
                return (
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))', gap: '10px' }}>
                    <div style={{ padding: '10px 12px', background: 'var(--bg-card-subtle)', border: '1px solid var(--border-subtle)', borderRadius: 'var(--radius-sm)' }}>
                      <div style={{ fontSize: '10.5px', textTransform: 'uppercase', color: 'var(--text-dim)', fontWeight: 700, display: 'flex', alignItems: 'center', gap: '5px' }}>
                        <Calendar size={11} color="#93c5fd" />
                        <span>Posted on Board</span>
                      </div>
                      <div style={{ fontSize: '12.5px', fontWeight: 600, color: postedInfo ? '#f1f5f9' : 'var(--text-dim)', marginTop: '4px' }} title={postedInfo?.title || ''}>
                        {postedInfo ? postedInfo.label : 'Not listed'}
                      </div>
                      {postedInfo?.relative && (
                        <div style={{ fontSize: '11px', color: 'var(--text-dim)', marginTop: '1px' }}>{postedInfo.relative}</div>
                      )}
                    </div>

                    <div style={{ padding: '10px 12px', background: 'var(--bg-card-subtle)', border: '1px solid var(--border-subtle)', borderRadius: 'var(--radius-sm)' }}>
                      <div style={{ fontSize: '10.5px', textTransform: 'uppercase', color: 'var(--text-dim)', fontWeight: 700, display: 'flex', alignItems: 'center', gap: '5px' }}>
                        <Clock size={11} color="#34d399" />
                        <span>Found by Scan</span>
                      </div>
                      <div style={{ fontSize: '12.5px', fontWeight: 600, color: foundInfo ? '#f1f5f9' : 'var(--text-dim)', marginTop: '4px' }} title={foundInfo?.title || ''}>
                        {foundInfo ? foundInfo.label : 'Unavailable'}
                      </div>
                      {foundInfo?.relative && (
                        <div style={{ fontSize: '11px', color: 'var(--text-dim)', marginTop: '1px' }}>{foundInfo.relative}</div>
                      )}
                    </div>

                    <div style={{ padding: '10px 12px', background: 'var(--bg-card-subtle)', border: '1px solid var(--border-subtle)', borderRadius: 'var(--radius-sm)' }}>
                      <div style={{ fontSize: '10.5px', textTransform: 'uppercase', color: 'var(--text-dim)', fontWeight: 700, display: 'flex', alignItems: 'center', gap: '5px' }}>
                        <CheckCircle size={11} color="#60a5fa" />
                        <span>Applied Date</span>
                      </div>
                      <div style={{ fontSize: '12.5px', fontWeight: 600, color: appliedInfo ? '#f1f5f9' : 'var(--text-dim)', marginTop: '4px' }} title={appliedInfo?.title || ''}>
                        {appliedInfo ? appliedInfo.label : 'Not yet applied'}
                      </div>
                      {appliedInfo?.relative && (
                        <div style={{ fontSize: '11px', color: 'var(--text-dim)', marginTop: '1px' }}>{appliedInfo.relative}</div>
                      )}
                    </div>

                    {showChecked && (
                      <div style={{ padding: '10px 12px', background: 'var(--bg-card-subtle)', border: '1px solid var(--border-subtle)', borderRadius: 'var(--radius-sm)' }}>
                        <div style={{ fontSize: '10.5px', textTransform: 'uppercase', color: 'var(--text-dim)', fontWeight: 700, display: 'flex', alignItems: 'center', gap: '5px' }}>
                          <RotateCcw size={11} color="var(--text-muted)" />
                          <span>Last Checked</span>
                        </div>
                        <div style={{ fontSize: '12.5px', fontWeight: 600, color: '#f1f5f9', marginTop: '4px' }} title={checkedInfo.title}>
                          {checkedInfo.label}
                        </div>
                        {checkedInfo.relative && (
                          <div style={{ fontSize: '11px', color: 'var(--text-dim)', marginTop: '1px' }}>{checkedInfo.relative}</div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })()}

              {/* Follow-up Scheduler */}
              <div className="card-box" style={{ padding: '18px' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '12px' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '14px', fontWeight: 700, color: '#f8fafc' }}>
                    <Calendar size={16} color="var(--accent-primary)" />
                    <span>Follow-up Date & Reminders</span>
                  </div>
                  {getFollowupStatus(editFollowup) === 'overdue' && (
                    <span className="badge-overdue">
                      <AlertTriangle size={12} />
                      <span>Overdue</span>
                    </span>
                  )}
                </div>

                <div style={{ display: 'flex', gap: '10px', alignItems: 'center', flexWrap: 'wrap' }}>
                  <input
                    type="date"
                    className="form-input"
                    style={{ width: '180px', marginBottom: 0 }}
                    value={editFollowup}
                    onChange={(e) => setEditFollowup(e.target.value)}
                  />
                  
                  <div style={{ display: 'flex', gap: '6px' }}>
                    <button type="button" className="btn btn-outline btn-small" onClick={() => handleSetFollowupDays(3)}>
                      +3 Days
                    </button>
                    <button type="button" className="btn btn-outline btn-small" onClick={() => handleSetFollowupDays(7)}>
                      +7 Days
                    </button>
                    <button type="button" className="btn btn-outline btn-small" onClick={() => handleSetFollowupDays(14)}>
                      +14 Days
                    </button>
                    {editFollowup && (
                      <button type="button" className="btn btn-outline btn-small" onClick={handleClearFollowup} style={{ color: 'var(--text-muted)' }}>
                        Clear / Complete
                      </button>
                    )}
                  </div>
                </div>
              </div>

              {/* Notes */}
              <div className="card-box" style={{ padding: '18px' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '14px', fontWeight: 700, color: '#f8fafc', marginBottom: '10px' }}>
                  <MessageSquare size={16} color="var(--accent-secondary)" />
                  <span>Application Notes & Interview Logs</span>
                </div>
                <textarea
                  className="form-input"
                  rows={3}
                  placeholder="e.g. Recruiter asked about microservices & Kafka. Next round scheduled with VP Engg..."
                  style={{ width: '100%', marginBottom: 0, resize: 'vertical' }}
                  value={editNotes}
                  onChange={(e) => setEditNotes(e.target.value)}
                />
              </div>

              {/* Recruiter / Contact Info */}
              <div className="card-box" style={{ padding: '18px' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '14px', fontWeight: 700, color: '#f8fafc', marginBottom: '10px' }}>
                  <User size={16} color="var(--accent-primary)" />
                  <span>Recruiter / Contact Information</span>
                </div>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '12px' }}>
                  <div>
                    <label style={{ fontSize: '12px', color: 'var(--text-dim)', marginBottom: '5px', display: 'block' }}>
                      Contact Name
                    </label>
                    <input
                      type="text"
                      className="form-input"
                      placeholder="e.g. Priya Sharma"
                      style={{ width: '100%', marginBottom: 0 }}
                      value={editRecruiterName}
                      onChange={(e) => setEditRecruiterName(e.target.value)}
                    />
                  </div>
                  <div>
                    <label style={{ fontSize: '12px', color: 'var(--text-dim)', marginBottom: '5px', display: 'block' }}>
                      Email / LinkedIn / Phone
                    </label>
                    <input
                      type="text"
                      className="form-input"
                      placeholder="e.g. priya@recruiter.com"
                      style={{ width: '100%', marginBottom: 0 }}
                      value={editRecruiterContact}
                      onChange={(e) => setEditRecruiterContact(e.target.value)}
                    />
                  </div>
                  <div>
                    <label style={{ fontSize: '12px', color: 'var(--text-dim)', marginBottom: '5px', display: 'block' }}>
                      Channel / Via
                    </label>
                    <input
                      type="text"
                      className="form-input"
                      placeholder="e.g. Direct Employer ATS, Referral, Agency"
                      style={{ width: '100%', marginBottom: 0 }}
                      value={editVia}
                      onChange={(e) => setEditVia(e.target.value)}
                    />
                  </div>
                  <div>
                    <label style={{ fontSize: '12px', color: 'var(--text-dim)', marginBottom: '5px', display: 'block' }}>
                      Outcome / Rejection Blocker
                    </label>
                    <input
                      type="text"
                      className="form-input"
                      placeholder="e.g. Missing Kubernetes, CTC cap, Ghosted"
                      style={{ width: '100%', marginBottom: 0 }}
                      value={editBlockerReason}
                      onChange={(e) => setEditBlockerReason(e.target.value)}
                    />
                  </div>
                </div>
              </div>

              {/* Save Button */}
              <div>
                {saveError && (
                  <div
                    role="alert"
                    style={{
                      marginBottom: '10px',
                      padding: '10px 12px',
                      borderRadius: 'var(--radius-sm)',
                      background: 'rgba(239, 68, 68, 0.12)',
                      border: '1px solid rgba(239, 68, 68, 0.35)',
                      color: '#fca5a5',
                      fontSize: '13px',
                    }}
                  >
                    {saveError}
                  </div>
                )}
                <button
                  className="btn btn-primary"
                  style={{ width: '100%', padding: '12px', fontSize: '14.5px' }}
                  onClick={handleSaveDrawer}
                  disabled={isSaving}
                >
                  <Save size={16} />
                  <span>{isSaving ? 'Saving Changes...' : 'Save Application Changes'}</span>
                </button>
              </div>

              {/* Complete Event History Timeline */}
              <div style={{ marginTop: '12px' }}>
                <div style={{ fontSize: '14px', fontWeight: 700, color: '#f8fafc', display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '14px' }}>
                  <Clock size={16} color="var(--text-muted)" />
                  <span>Application Event History & Audit Log</span>
                </div>

                {isLoadingEvents ? (
                  <div style={{ fontSize: '13px', color: 'var(--text-dim)' }}>Loading history events...</div>
                ) : events.length === 0 ? (
                  <div style={{ fontSize: '13px', color: 'var(--text-dim)', fontStyle: 'italic', padding: '12px', background: 'rgba(255,255,255,0.02)', borderRadius: '6px' }}>
                    No audit events logged yet. Status updates and note changes will automatically appear here.
                  </div>
                ) : (
                  <div className="timeline-container">
                    {events.map((ev, idx) => (
                      <div key={idx} className="timeline-item">
                        <div className="timeline-dot" />
                        <div className="timeline-time">
                          {ev.created_at ? ev.created_at.substring(0, 19).replace('T', ' ') : 'Just now'} &bull; <span style={{ textTransform: 'uppercase', fontWeight: 700 }}>{ev.event_type}</span>
                        </div>
                        <div className="timeline-desc">{ev.description}</div>
                      </div>
                    ))}
                  </div>
                )}
              </div>

            </div>

          </div>
        </div>,
        document.body
      )}

      {/* Stale Sweep Modal */}
      {staleSweepData && createPortal(
        <div className="modal-backdrop" onClick={() => setStaleSweepData(null)} style={{ zIndex: 99999 }}>
          <div className="modal-content" style={{ maxWidth: '640px' }} onClick={e => e.stopPropagation()}>
            <div className="modal-header">
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                <span style={{ fontSize: '1.25rem' }}>🧹</span>
                <h3 className="modal-title">Stale Applications Sweep (Quiet &gt; 60 Days)</h3>
              </div>
              <button className="modal-close" onClick={() => setStaleSweepData(null)}><X size={18} /></button>
            </div>
            <div className="modal-body" style={{ padding: '24px' }}>
              <p style={{ fontSize: '14px', color: 'var(--text-muted)', marginBottom: '16px', lineHeight: 1.6 }}>
                Found <strong>{staleSweepData.stale_count}</strong> application(s) that have had no response for over 60 days.
                Batch-updating will mark them as <code>no_response</code> to keep your active pipeline clean and analytics accurate.
              </p>
              {staleSweepData.candidates?.length > 0 && (
                <div style={{ maxHeight: '220px', overflowY: 'auto', background: 'rgba(15, 23, 42, 0.6)', borderRadius: '6px', padding: '12px', marginBottom: '18px', border: '1px solid var(--border-default)' }}>
                  {staleSweepData.candidates.map((c, i) => (
                    <div key={i} style={{ display: 'flex', justifyContent: 'space-between', fontSize: '13px', padding: '6px 0', borderBottom: '1px solid rgba(255,255,255,0.05)' }}>
                      <span><strong>{c.company}</strong> &mdash; {c.title}</span>
                      <span style={{ color: 'var(--text-muted)' }}>Quiet: {c.days_quiet} days</span>
                    </div>
                  ))}
                </div>
              )}
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '10px' }}>
                <button className="btn btn-secondary" onClick={() => setStaleSweepData(null)}>Cancel</button>
                <button 
                  className="btn btn-primary"
                  disabled={isSweeping || staleSweepData.stale_count === 0}
                  onClick={() => {
                    handleStaleSweep(true);
                    setStaleSweepData(null);
                  }}
                >
                  Mark All as No Response
                </button>
              </div>
            </div>
          </div>
        </div>,
        document.body
      )}

      {/* Follow-up Note Drafter Modal */}
      {followupApp && createPortal(
        <div className="modal-backdrop" onClick={() => setFollowupApp(null)} style={{ zIndex: 99999 }}>
          <div className="modal-content" style={{ maxWidth: '640px' }} onClick={e => e.stopPropagation()}>
            <div className="modal-header">
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                <span style={{ fontSize: '1.25rem' }}>✉️</span>
                <h3 className="modal-title">Proactive Follow-Up Drafter</h3>
              </div>
              <button className="modal-close" onClick={() => setFollowupApp(null)}><X size={18} /></button>
            </div>
            <div className="modal-body" style={{ padding: '24px' }}>
              <div style={{ fontSize: '14px', color: 'var(--text-muted)', marginBottom: '14px', lineHeight: 1.5 }}>
                Drafting concise, professional follow-up for: <strong>{followupApp.title}</strong> at <strong>{followupApp.company}</strong>
              </div>

              {/* Channel Selector */}
              <div style={{ display: 'flex', gap: '8px', marginBottom: '16px' }}>
                {['email', 'linkedin', 'portal'].map(ch => (
                  <button
                    key={ch}
                    className={`stream-pill-btn ${followupChannel === ch ? 'active' : ''}`}
                    onClick={() => handleOpenFollowup(followupApp, ch)}
                    style={{ textTransform: 'capitalize' }}
                  >
                    {ch}
                  </button>
                ))}
              </div>

              {isDraftingFollowup ? (
                <div style={{ textAlign: 'center', padding: '36px', color: 'var(--text-muted)', fontSize: '14px' }}>
                  Drafting customized note in candidate's authentic voice...
                </div>
              ) : followupDraft ? (
                <div>
                  {followupDraft.subject && (
                    <div style={{ marginBottom: '12px' }}>
                      <label style={{ fontSize: '12px', textTransform: 'uppercase', color: 'var(--text-muted)', fontWeight: 700, marginBottom: '6px', display: 'block' }}>Subject Line</label>
                      <input 
                        type="text" 
                        readOnly 
                        className="form-input" 
                        style={{ width: '100%', fontSize: '13.5px', fontWeight: 600 }}
                        value={followupDraft.subject} 
                      />
                    </div>
                  )}
                  <div>
                    <label style={{ fontSize: '12px', textTransform: 'uppercase', color: 'var(--text-muted)', fontWeight: 700, marginBottom: '6px', display: 'block' }}>Message Body ({followupDraft.word_count} words)</label>
                    <textarea
                      readOnly
                      className="form-textarea"
                      style={{ width: '100%', minHeight: '150px', fontSize: '13.5px', lineHeight: 1.6 }}
                      value={followupDraft.body}
                    />
                  </div>
                  <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '10px', marginTop: '16px' }}>
                    <button className="btn btn-secondary" onClick={() => setFollowupApp(null)}>Close</button>
                    <button 
                      className="btn btn-primary"
                      onClick={() => {
                        navigator.clipboard.writeText(followupDraft.body);
                        showToast?.('Follow-up message copied to clipboard!', 'success');
                        setFollowupApp(null);
                      }}
                    >
                      Copy to Clipboard
                    </button>
                  </div>
                </div>
              ) : null}
            </div>
          </div>
        </div>,
        document.body
      )}

    </div>
  );
}
