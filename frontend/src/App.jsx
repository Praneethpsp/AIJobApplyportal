import React, { useState, useEffect, useCallback, useRef } from 'react';
import Sidebar from './components/ui/Sidebar';
import TopBar from './components/ui/TopBar';
import ErrorBoundary from './components/ui/ErrorBoundary';
import DashboardTab from './components/DashboardTab';
import DiscoveryTab, { RECOMMENDED_SOURCE_IDS } from './components/DiscoveryTab';
import MatchesTab from './components/MatchesTab';
import IgnoredTab from './components/IgnoredTab';
import TrackerTab from './components/TrackerTab';
import TailoringTab from './components/TailoringTab';
import SettingsTab from './components/SettingsTab';
import UpskillTab from './components/UpskillTab';
import JobModal from './components/JobModal';
import ImportModal from './components/ImportModal';
import ResumeUploadModal from './components/ResumeUploadModal';
import UserManagementModal from './components/UserManagementModal';
import InterviewPrepModal from './components/InterviewPrepModal';
import AtsAuditModal from './components/AtsAuditModal';
import Toast from './components/Toast';
import { VALID_TAB_IDS } from './constants/navigation';
import { api, setActiveCandidateId, getActiveCandidateId } from './api';

const DEFAULT_SEARCH_CONFIG = {
  target_roles: ['Software Engineer', 'Backend Engineer', 'Java Developer'],
  target_locations: ['Remote', 'Bangalore', 'Hyderabad', 'Pune'],
  target_country: 'India',
  work_modes: ['any'],
  freshness: 'any',
  min_salary: null,
  hide_below_lpa: null,
  strict_ctc_filter: true,
  enabled_sources: RECOMMENDED_SOURCE_IDS,
};

function readTabFromHash() {
  if (typeof window === 'undefined') return 'dashboard';
  const raw = window.location.hash.replace(/^#\/?/, '').split('?')[0].trim().toLowerCase();
  if (raw === 'overview') return 'dashboard';
  if (raw === 'discover') return 'discovery';
  if (raw === 'filtered-out') return 'ignored';
  return VALID_TAB_IDS.has(raw) ? raw : 'dashboard';
}

function writeTabToHash(tabId) {
  if (typeof window === 'undefined') return;
  const target = `#/${tabId}`;
  if (window.location.hash !== target) {
    window.history.pushState(null, '', target);
  }
}

function mergeJobStream(prev, incoming) {
  const map = new Map();
  (incoming || []).forEach((m) => map.set(m.job_id || m.id, m));
  (prev || []).forEach((m) => {
    const id = m.job_id || m.id;
    if (!map.has(id)) map.set(id, m);
  });
  return Array.from(map.values());
}

export default function App() {
  const [currentTab, setCurrentTabState] = useState(readTabFromHash);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => {
    try {
      return localStorage.getItem('sidebarCollapsed') === 'true';
    } catch {
      return false;
    }
  });
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const [trackerFilter, setTrackerFilter] = useState('all');
  const [ignoredFilter, setIgnoredFilter] = useState('all');
  const [ignoredSourceFilter, setIgnoredSourceFilter] = useState('all');
  const [matchesSourceFilter, setMatchesSourceFilter] = useState('all');
  const [discoverySubTabRequest, setDiscoverySubTabRequest] = useState(null);
  const [settingsSubTabRequest, setSettingsSubTabRequest] = useState(null);
  const [historyRefreshKey, setHistoryRefreshKey] = useState(0);
  const currentTabRef = useRef(currentTab);

  useEffect(() => {
    currentTabRef.current = currentTab;
  }, [currentTab]);

  const setCurrentTab = useCallback((tab) => {
    const nextTab = VALID_TAB_IDS.has(tab) ? tab : 'dashboard';
    currentTabRef.current = nextTab;
    setCurrentTabState(nextTab);
    writeTabToHash(nextTab);
  }, []);

  const handleNavigateWithFilter = useCallback((tab, filterOrOptions = 'all') => {
    setCurrentTab(tab);
    const isObj = filterOrOptions && typeof filterOrOptions === 'object';
    const nextFilter = isObj ? (filterOrOptions.filter || 'all') : (filterOrOptions || 'all');
    const nextSource = isObj ? (filterOrOptions.sourceFilter || 'all') : null;
    if (tab === 'tracker') {
      setTrackerFilter(nextFilter);
    } else if (tab === 'ignored') {
      setIgnoredFilter(nextFilter);
      if (nextSource !== null) setIgnoredSourceFilter(nextSource);
    } else if (tab === 'matches') {
      if (nextSource !== null) setMatchesSourceFilter(nextSource);
    } else if (tab === 'discovery' && isObj && filterOrOptions.subTab) {
      setDiscoverySubTabRequest({ tab: filterOrOptions.subTab, nonce: Date.now() });
    } else if (tab === 'settings' && isObj && filterOrOptions.subTab) {
      setSettingsSubTabRequest({
        tab: filterOrOptions.subTab,
        integrationId: filterOrOptions.integrationId || null,
        nonce: Date.now(),
      });
    }
  }, [setCurrentTab]);

  useEffect(() => {
    const onHashChange = () => {
      setCurrentTabState(readTabFromHash());
    };
    window.addEventListener('hashchange', onHashChange);
    return () => window.removeEventListener('hashchange', onHashChange);
  }, []);

  const handleToggleSidebar = useCallback(() => {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      try {
        localStorage.setItem('sidebarCollapsed', String(next));
      } catch {
        // Ignore storage errors (private browsing)
      }
      return next;
    });
  }, []);

  // App Data
  const [candidates, setCandidates] = useState([]);
  const [activeCandidateId, setActiveCandidateIdState] = useState(getActiveCandidateId() || null);
  const [isUserModalOpen, setIsUserModalOpen] = useState(false);

  const [dashboardData, setDashboardData] = useState(null);
  const [candidate, setCandidate] = useState(null);
  const [searchConfig, setSearchConfig] = useState(DEFAULT_SEARCH_CONFIG);
  const [matches, setMatches] = useState([]);
  const [ignoredMatches, setIgnoredMatches] = useState([]);
  const [isIgnoredLoading, setIsIgnoredLoading] = useState(false);
  const [applications, setApplications] = useState([]);
  const [sources, setSources] = useState([]);
  const [notifications, setNotifications] = useState([]);
  const [pipelineData, setPipelineData] = useState(null);
  const [jobStream, setJobStream] = useState([]);
  const [isInitialLoading, setIsInitialLoading] = useState(true);
  const [isSyncing, setIsSyncing] = useState(false);

  // Active Tailoring
  const [activeTailorJobId, setActiveTailorJobId] = useState(null);
  const [tailoringPack, setTailoringPack] = useState(null);
  const [isTailoringLoading, setIsTailoringLoading] = useState(false);

  // Modals & Drawers
  const [isUploadOpen, setIsUploadOpen] = useState(false);
  const [isImportOpen, setIsImportOpen] = useState(false);
  const [inspectJob, setInspectJob] = useState(null);
  const [isInterviewModalOpen, setIsInterviewModalOpen] = useState(false);
  const [interviewJob, setInterviewJob] = useState(null);
  const [isAtsAuditOpen, setIsAtsAuditOpen] = useState(false);

  // Operation States
  const [isScanning, setIsScanning] = useState(false);
  const [isMatching, setIsMatching] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [isImporting, setIsImporting] = useState(false);
  const [browserFeedback, setBrowserFeedback] = useState(null);

  // Toast with proper timer cleanup
  const [toast, setToast] = useState(null);
  const toastTimerRef = useRef(null);

  const showToast = useCallback((message, type = 'success', actionOptions = null) => {
    if (toastTimerRef.current) {
      clearTimeout(toastTimerRef.current);
      toastTimerRef.current = null;
    }
    setToast({
      message,
      type,
      actionText: actionOptions?.actionText,
      onAction: actionOptions?.onAction,
    });
    toastTimerRef.current = setTimeout(() => {
      setToast(null);
      toastTimerRef.current = null;
    }, actionOptions?.actionText ? 6000 : 4000);
  }, []);

  useEffect(() => () => {
    if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
  }, []);

  // Request sequence counter prevents stale responses from overwriting newer candidate data
  const loadSeqRef = useRef(0);
  const ignoredLoadedForRef = useRef(null);

  const loadIgnoredMatches = useCallback(async ({ force = false } = {}) => {
    const activeKey = getActiveCandidateId() || '__default__';
    if (!force && ignoredLoadedForRef.current === activeKey) return;
    const seq = loadSeqRef.current;
    setIsIgnoredLoading(true);
    try {
      const ignoredData = await api.getIgnoredMatches();
      if (seq !== loadSeqRef.current) return;
      const list = ignoredData || [];
      setIgnoredMatches(list);
      ignoredLoadedForRef.current = activeKey;
      setJobStream((prev) => mergeJobStream(prev, list));
    } catch (err) {
      console.error('Ignored matches load error:', err);
    } finally {
      if (seq === loadSeqRef.current) {
        setIsIgnoredLoading(false);
      }
    }
  }, []);

  const loadAllData = useCallback(async ({ refreshIgnored = false } = {}) => {
    const seq = ++loadSeqRef.current;
    setIsSyncing(true);

    if (refreshIgnored) {
      ignoredLoadedForRef.current = null;
    }

    const tasks = [
      api.getCandidates(true).then((candList) => {
        if (seq !== loadSeqRef.current) return;
        if (candList && candList.length > 0) {
          setCandidates(candList);
          const activeOnes = candList.filter((c) => !c.is_deleted);
          const currentStored = getActiveCandidateId();
          const existsActive = activeOnes.some((c) => String(c.id) === String(currentStored));
          if (!currentStored || !existsActive) {
            const effectiveId = activeOnes.length > 0 ? String(activeOnes[0].id) : null;
            if (effectiveId) {
              setActiveCandidateId(effectiveId);
              setActiveCandidateIdState(effectiveId);
            }
          }
        } else {
          setCandidates([]);
        }
      }).catch((err) => console.error('Candidates load error:', err)),

      api.getDashboard().then((dash) => {
        if (seq !== loadSeqRef.current) return;
        if (dash) {
          setDashboardData(dash);
          setCandidate(dash.candidate || null);
          const currentStored = getActiveCandidateId();
          if (!currentStored && dash.candidate?.id) {
            setActiveCandidateId(dash.candidate.id);
            setActiveCandidateIdState(String(dash.candidate.id));
          }
        }
      }).catch((err) => console.error('Dashboard load error:', err)),

      api.getApplications().then((apps) => {
        if (seq !== loadSeqRef.current) return;
        setApplications(apps || []);
      }).catch((err) => console.error('Applications load error:', err)),

      api.getMatches(true).then((matchData) => {
        if (seq !== loadSeqRef.current) return;
        const list = matchData || [];
        setMatches(list);
        setJobStream((prev) => (refreshIgnored ? list : mergeJobStream(prev, list)));
      }).catch((err) => console.error('Matches load error:', err)),

      api.getSearchConfig().then((cfg) => {
        if (seq !== loadSeqRef.current) return;
        if (cfg && cfg.target_roles?.length) {
          setSearchConfig((prev) => ({
            ...prev,
            ...cfg,
            enabled_sources: cfg.enabled_sources?.length ? cfg.enabled_sources : prev.enabled_sources,
          }));
        }
      }).catch((err) => console.error('SearchConfig load error:', err)),

      api.getPortalsHealth().then((healthRes) => {
        if (seq !== loadSeqRef.current) return;
        setSources(healthRes?.portals || []);
      }).catch((err) => console.error('Sources load error:', err)),

      api.getNotifications().then((notifList) => {
        if (seq !== loadSeqRef.current) return;
        setNotifications(notifList || []);
      }).catch((err) => console.error('Notifications load error:', err)),
    ];

    if (refreshIgnored && (currentTabRef.current === 'ignored' || currentTabRef.current === 'matches' || currentTabRef.current === 'discovery')) {
      tasks.push(loadIgnoredMatches({ force: true }));
    }

    await Promise.allSettled(tasks);
    if (seq === loadSeqRef.current) {
      setIsInitialLoading(false);
      setIsSyncing(false);
    }
  }, [loadIgnoredMatches]);

  useEffect(() => {
    loadAllData();
  }, [loadAllData]);

  // Lazily fetch ignored matches when opening Filtered Out, Matches (for Manual Review), or Discovery Stream
  useEffect(() => {
    if (currentTab === 'ignored' || currentTab === 'matches' || currentTab === 'discovery') {
      loadIgnoredMatches();
    }
  }, [currentTab, activeCandidateId, loadIgnoredMatches]);

  const handleOpenInterviewPrep = useCallback((jobOrApp) => {
    setInterviewJob(jobOrApp);
    setIsInterviewModalOpen(true);
  }, []);

  // Candidate Management Handlers
  const resetCandidateScopedState = useCallback(() => {
    ignoredLoadedForRef.current = null;
    setIgnoredMatches([]);
    setMatches([]);
    setApplications([]);
    setJobStream([]);
    setActiveTailorJobId(null);
    setTailoringPack(null);
    setInspectJob(null);
    setPipelineData(null);
  }, []);

  const handleSwitchCandidate = useCallback(async (newCandId) => {
    const idStr = String(newCandId);
    setActiveCandidateId(idStr);
    setActiveCandidateIdState(idStr);
    resetCandidateScopedState();

    const target = candidates.find((c) => String(c.id) === idStr);
    const name = target ? target.name : `Profile #${idStr}`;
    showToast(`Switched active profile to ${name}`);

    await loadAllData({ refreshIgnored: true });
    if (currentTab === 'ignored' || currentTab === 'matches' || currentTab === 'discovery') {
      loadIgnoredMatches({ force: true });
    }
  }, [candidates, currentTab, loadAllData, loadIgnoredMatches, resetCandidateScopedState, showToast]);

  const handleCreateCandidate = async (formData) => {
    try {
      const res = await api.createCandidate(formData);
      const newId = res.candidate_id || res.candidate?.id;
      if (newId) {
        setActiveCandidateId(newId);
        setActiveCandidateIdState(String(newId));
        resetCandidateScopedState();
      }
      await loadAllData({ refreshIgnored: true });
      showToast(`Created profile "${formData.name}" and evaluated stored jobs.`);
      return res;
    } catch (err) {
      showToast(`Failed to create profile: ${err.message}`, 'error');
      throw err;
    }
  };

  const handleDeleteCandidate = async (candId) => {
    try {
      const res = await api.deleteCandidate(candId);
      showToast(res.message || 'Profile archived successfully');

      const candList = await api.getCandidates(true);
      setCandidates(candList);
      const remainingActive = candList.filter((c) => !c.is_deleted && String(c.id) !== String(candId));
      if (String(activeCandidateId) === String(candId) && remainingActive.length > 0) {
        const nextId = String(remainingActive[0].id);
        setActiveCandidateId(nextId);
        setActiveCandidateIdState(nextId);
        resetCandidateScopedState();
      }
      await loadAllData({ refreshIgnored: true });
    } catch (err) {
      showToast(`Failed to archive profile: ${err.message}`, 'error');
      throw err;
    }
  };

  const handleRestoreCandidate = async (candId) => {
    try {
      const res = await api.restoreCandidate(candId);
      showToast(res.message || 'Profile restored successfully');
      await loadAllData();
    } catch (err) {
      showToast(`Failed to restore profile: ${err.message}`, 'error');
      throw err;
    }
  };

  // Persist per-user search / salary visibility config without running a web scrape
  const handleSaveSearchConfig = async (nextConfig) => {
    const payload = nextConfig ?? searchConfig;
    try {
      await api.saveSearchConfig(payload, { accumulateRoles: false });
      setSearchConfig(payload);
      // Clear cached stream/pipeline state so hidden low-LPA jobs never linger in the UI
      setJobStream([]);
      setPipelineData(null);
      await loadAllData({ refreshIgnored: true });
      await loadIgnoredMatches({ force: true });
      const floor = payload.hide_below_lpa != null && Number(payload.hide_below_lpa) > 0
        ? `Hide Floor: ₹${payload.hide_below_lpa} LPA`
        : 'Hide Floor cleared';
      showToast(`Saved profile preferences (${floor}).`);
    } catch (err) {
      showToast(`Failed to save preferences: ${err.message}`, 'error');
    }
  };

  // Run Discovery Flow (accumulateRoles: false so removed roles/locations stay removed)
  const handleRunDiscovery = async () => {
    setIsScanning(true);
    setBrowserFeedback(null);
    try {
      await api.saveSearchConfig(searchConfig, { accumulateRoles: false });
      const res = await api.runDiscovery();
      setPipelineData(res);
      setHistoryRefreshKey((k) => k + 1);

      await loadAllData({ refreshIgnored: true });
      if (currentTab === 'ignored' || currentTab === 'matches' || currentTab === 'discovery') {
        loadIgnoredMatches({ force: true });
      }
      const newCount = res.new_eligible ?? res.eligible;
      const totalCount = res.total_eligible ?? res.eligible;
      const ctcMsg = res.ctc_rejected ? `, ${res.ctc_rejected} below target CTC` : '';
      showToast(`Discovery complete: ${newCount} new matches (${totalCount} total eligible${ctcMsg}).`);
    } catch (err) {
      showToast(`Discovery failed: ${err.message}`, 'error');
    } finally {
      setIsScanning(false);
    }
  };

  // Run Matching Engine
  const handleRunMatching = async () => {
    setIsMatching(true);
    try {
      const res = await api.runMatching();
      await loadAllData({ refreshIgnored: true });
      if (currentTab === 'ignored' || currentTab === 'matches' || currentTab === 'discovery') {
        loadIgnoredMatches({ force: true });
      }
      showToast(`Evaluated ${res.evaluated} jobs. Found ${res.eligible} eligible matches.`);
    } catch (err) {
      showToast(`Matching failed: ${err.message}`, 'error');
    } finally {
      setIsMatching(false);
    }
  };

  // Upload Resume
  const handleResumeUpload = async (file, isNewUser = false) => {
    setIsUploading(true);
    try {
      let res;
      if (isNewUser) {
        res = await api.uploadResumeForUser(file, null, true);
        const newId = res.candidate_id || res.profile?.id;
        if (newId) {
          setActiveCandidateId(newId);
          setActiveCandidateIdState(String(newId));
          resetCandidateScopedState();
        }
        showToast(`Created profile for "${res.profile?.name || 'New Candidate'}" from resume.`);
      } else {
        res = await api.uploadResumeForUser(file, activeCandidateId, false);
        if (res.profile) setCandidate(res.profile);
        showToast('Resume parsed and profile updated.');
      }
      await loadAllData({ refreshIgnored: true });
      return res;
    } catch (err) {
      showToast(`Upload failed: ${err.message}`, 'error');
      throw err;
    } finally {
      setIsUploading(false);
    }
  };

  // Update Application Status
  const handleUpdateAppStatus = async (jobId, statusOrPayload, extraData = {}) => {
    try {
      const payload = typeof statusOrPayload === 'object'
        ? statusOrPayload
        : { status: statusOrPayload, ...extraData };

      const res = await api.updateApplication(jobId, payload);
      const effectiveStatus = res?.application_status || payload.status;

      setMatches((prev) => prev.map((m) => (
        String(m.job_id ?? m.id) === String(jobId)
          ? {
              ...m,
              ...(effectiveStatus ? { application_status: effectiveStatus } : {}),
              applied_at: res?.applied_at !== undefined ? (res.applied_at || null) : m.applied_at,
            }
          : m
      )));

      const [apps, dash] = await Promise.all([
        api.getApplications(),
        api.getDashboard(),
      ]);
      setApplications(apps || []);
      if (dash) setDashboardData(dash);

      const toastLabel = effectiveStatus
        ? effectiveStatus.replaceAll('_', ' ').toUpperCase()
        : 'SAVED';
      showToast(`Application updated (${toastLabel}).`);
      return res;
    } catch (err) {
      showToast(`Failed to update application: ${err.message}`, 'error');
      throw err;
    }
  };

  // Restore Match (declared before handleExcludeMatch for clean callback reference)
  const handleRestoreMatch = useCallback(async (jobId, jobTitle = '') => {
    try {
      await api.restoreMatch(jobId);
      const [newMatches, dash] = await Promise.all([
        api.getMatches(true),
        api.getDashboard(),
      ]);
      if (newMatches) setMatches(newMatches);
      if (dash) setDashboardData(dash);
      ignoredLoadedForRef.current = null;
      if (currentTab === 'ignored' || currentTab === 'matches') {
        loadIgnoredMatches({ force: true });
      }
      showToast(`Restored "${jobTitle || 'Job'}" to matches.`, 'success');
    } catch (err) {
      showToast(`Failed to restore match: ${err.message}`, 'error');
    }
  }, [currentTab, loadIgnoredMatches, showToast]);

  // Exclude Match
  const handleExcludeMatch = async (jobId, jobTitle = '') => {
    const excludedJob = matches.find((m) => (m.job_id || m.id) === jobId);
    setMatches((prev) => prev.filter((m) => (m.job_id || m.id) !== jobId));

    try {
      await api.excludeMatch(jobId, 'No longer exists / Not relevant');

      if (excludedJob) {
        setIgnoredMatches((prev) => [{
          ...excludedJob,
          decision: 'not_relevant',
          eligible: 0,
          reasons: ['No longer exists / Not relevant (Manually excluded)'],
        }, ...prev]);
      }

      api.getDashboard().then((dash) => { if (dash) setDashboardData(dash); }).catch(() => {});

      showToast(
        `Excluded "${jobTitle || 'Job'}"`,
        'info',
        {
          actionText: 'Undo',
          onAction: () => handleRestoreMatch(jobId, jobTitle),
        }
      );
    } catch (err) {
      if (excludedJob) {
        setMatches((prev) => [excludedJob, ...prev]);
      }
      showToast(`Failed to exclude job: ${err.message}`, 'error');
    }
  };

  // Launch Persistent Chrome Browser
  const handleLaunchBrowser = async (url) => {
    setBrowserFeedback('Launching Chrome session...');
    try {
      const res = await api.launchBrowser(url);
      setBrowserFeedback(res.message || 'Chrome window launched. Sign in and return when ready.');
      showToast('Chrome browser launched.');
    } catch (err) {
      setBrowserFeedback(`Error launching browser: ${err.message}`);
      showToast(err.message, 'error');
    }
  };

  // Bulk Ingestion from Browser
  const handleBulkImport = async (content, source) => {
    setIsImporting(true);
    try {
      const res = await api.importBrowserJobs(content, source);
      await loadAllData({ refreshIgnored: true });
      const importedCnt = res.imported_count ?? res.newly_saved ?? 0;
      const dupCnt = res.exact_duplicate_count ?? res.duplicates_skipped ?? 0;
      const conflictCnt = res.conflict_count ?? 0;
      const failedCnt = res.failed_count ?? 0;
      const parts = [`Imported ${importedCnt} new`];
      if (dupCnt > 0) parts.push(`${dupCnt} duplicate${dupCnt === 1 ? '' : 's'} skipped`);
      if (conflictCnt > 0) parts.push(`${conflictCnt} conflict${conflictCnt === 1 ? '' : 's'} saved separately`);
      if (failedCnt > 0) parts.push(`${failedCnt} failed`);
      showToast(
        `${parts.join(' · ')} (${res.passed_hard_gates || 0} eligible).`,
        failedCnt > 0 ? 'error' : conflictCnt > 0 ? 'info' : 'success'
      );
      return res;
    } finally {
      setIsImporting(false);
    }
  };

  // Single Job Ingestion
  const handleSingleJobImport = async (jobData) => {
    setIsImporting(true);
    try {
      await api.createJob(jobData);
      await api.runMatching();
      await loadAllData({ refreshIgnored: true });
      showToast('Job added and evaluated against your profile.');
    } catch (err) {
      showToast(`Import failed: ${err.message}`, 'error');
    } finally {
      setIsImporting(false);
    }
  };

  // Tailor For Specific Job
  const handleTailorJob = async (jobId) => {
    setActiveTailorJobId(jobId);
    setCurrentTab('tailoring');
    setIsTailoringLoading(true);
    try {
      const pack = await api.getTailoredPack(jobId);
      setTailoringPack(pack);
    } catch (err) {
      showToast(`Failed to load tailoring pack: ${err.message}`, 'error');
    } finally {
      setIsTailoringLoading(false);
    }
  };

  // Inspect Job Details Modal
  const handleViewJobDetail = async (jobId) => {
    try {
      const existing = matches.find((m) => (m.job_id || m.id) === jobId)
        || ignoredMatches.find((m) => (m.job_id || m.id) === jobId);
      const [job, intelRes] = await Promise.all([
        api.getJob(jobId),
        api.getJobIntelligence(jobId).catch(() => null),
      ]);
      setInspectJob({
        ...existing,
        ...job,
        intelligence: intelRes?.intelligence || existing?.intelligence,
        compensation_analysis: intelRes?.compensation_analysis || existing?.compensation_analysis,
      });
    } catch (err) {
      showToast(`Failed to load job details: ${err.message}`, 'error');
    }
  };

  // Direct Employer ATS Confirmation
  const handleConfirmEmployer = async (jobId) => {
    try {
      const res = await api.confirmAtEmployer(jobId);
      if (res.verdict === 'found' || res.verdict === 'employer_url') {
        showToast(`Confirmed on ${res.ats_vendor}: ${res.employer_url}`);
        await loadAllData();
      } else if (res.verdict === 'board_without_role') {
        showToast(`Warning: ${res.evidence}`, 'error');
      } else {
        showToast(res.evidence || 'No public employer ATS board detected.', 'info');
      }
      if (inspectJob && (inspectJob.id === jobId || inspectJob.job_id === jobId)) {
        handleViewJobDetail(jobId);
      }
    } catch (err) {
      showToast(`Employer ATS check failed: ${err.message}`, 'error');
    }
  };

  // Toggle Source Adapter (strictly per-user in search_configs.enabled_sources_json)
  const handleToggleSource = async (name, enable) => {
    try {
      const res = await api.togglePortal(name, Boolean(enable));
      if (Array.isArray(res?.enabled_sources)) {
        setSearchConfig((prev) => ({ ...prev, enabled_sources: res.enabled_sources }));
      }
      const updated = await api.getPortalsHealth();
      setSources(updated?.portals || []);
      setHistoryRefreshKey((k) => k + 1);
      showToast(`Portal "${name}" ${enable ? 'enabled' : 'disabled'} for your profile.`);
    } catch (err) {
      showToast(`Failed to toggle source: ${err.message}`, 'error');
    }
  };

  // Notification Actions
  const handleMarkNotifRead = async (id) => {
    try {
      await api.markNotificationRead(id);
      setNotifications((prev) => prev.map((n) => (n.id === id ? { ...n, read: 1 } : n)));
    } catch (err) {
      console.error('Failed to mark notification read:', err);
    }
  };

  const handleMarkAllNotifsRead = async () => {
    try {
      await api.markAllNotificationsRead();
      setNotifications((prev) => prev.map((n) => ({ ...n, read: 1 })));
      showToast('All notifications marked as read.');
    } catch (err) {
      showToast(`Failed to mark all as read: ${err.message}`, 'error');
    }
  };

  const handleDeleteNotif = async (id) => {
    try {
      await api.deleteNotification(id);
      setNotifications((prev) => prev.filter((n) => n.id !== id));
    } catch (err) {
      console.error('Failed to delete notification:', err);
    }
  };

  const handleClearAllNotifs = async () => {
    try {
      await api.clearAllNotifications();
      setNotifications([]);
      showToast('All notifications cleared.');
    } catch (err) {
      showToast(`Failed to clear notifications: ${err.message}`, 'error');
    }
  };

  const handleGenerateDailyDigest = async () => {
    try {
      const res = await api.generateDailyDigest();
      const updated = await api.getNotifications();
      setNotifications(updated || []);
      showToast('Daily digest generated.');
      return res;
    } catch (err) {
      showToast(`Failed to generate digest: ${err.message}`, 'error');
      return null;
    }
  };

  const handleSelectJobFromNotif = (jobId) => {
    setCurrentTab('matches');
    handleViewJobDetail(jobId);
  };

  const handleCandidatePatch = useCallback(async (patch) => {
    await api.updateCandidate(patch);
    setCandidate((prev) => (prev ? { ...prev, ...patch } : prev));
  }, []);

  const navBadges = {
    eligible: dashboardData?.eligible_count ?? matches.length,
    ignored: dashboardData
      ? ((dashboardData.ignored_count || 0) + (dashboardData.insufficient_jd_count || 0))
      : ignoredMatches.length,
    overdue: dashboardData?.overdue_count ?? 0,
  };

  return (
    <div className="app-shell">
      <Sidebar
        currentTab={currentTab}
        onSelectTab={setCurrentTab}
        collapsed={sidebarCollapsed}
        onToggleCollapse={handleToggleSidebar}
        mobileOpen={mobileMenuOpen}
        onOpenMobile={() => setMobileMenuOpen(true)}
        onCloseMobile={() => setMobileMenuOpen(false)}
        badges={navBadges}
        candidate={candidate}
        onOpenUserModal={() => setIsUserModalOpen(true)}
        onUploadClick={() => setIsUploadOpen(true)}
        onImportClick={() => setIsImportOpen(true)}
      />

      <div className="app-main">
        <TopBar
          currentTab={currentTab}
          onOpenMobileMenu={() => setMobileMenuOpen(true)}
          candidate={candidate}
          candidates={candidates}
          activeCandidateId={activeCandidateId}
          onSwitchCandidate={handleSwitchCandidate}
          onOpenUserModal={() => setIsUserModalOpen(true)}
          onUploadClick={() => setIsUploadOpen(true)}
          onImportClick={() => setIsImportOpen(true)}
          notifications={notifications}
          onMarkNotifRead={handleMarkNotifRead}
          onMarkAllNotifsRead={handleMarkAllNotifsRead}
          onClearAllNotifs={handleClearAllNotifs}
          onDeleteNotif={handleDeleteNotif}
          onGenerateDigest={handleGenerateDailyDigest}
          onSelectJob={handleSelectJobFromNotif}
          isSyncing={isSyncing && !isInitialLoading}
        />

        <main className="content-wrap">
          <ErrorBoundary key={currentTab} onReset={() => setCurrentTab('dashboard')}>
            {currentTab === 'dashboard' && (
              <DashboardTab
                dashboardData={dashboardData}
                candidate={candidate}
                matches={matches}
                applications={applications}
                ignoredMatches={ignoredMatches}
                isLoading={isInitialLoading}
                onUploadClick={() => setIsUploadOpen(true)}
                onNavigateTab={handleNavigateWithFilter}
                onOpenImport={() => setIsImportOpen(true)}
                onTailorJob={handleTailorJob}
                onUpdateAppStatus={handleUpdateAppStatus}
                onViewJobDetail={handleViewJobDetail}
                onOpenAtsAudit={() => setIsAtsAuditOpen(true)}
                onOpenInterviewPrep={handleOpenInterviewPrep}
                onUpdateCandidate={handleCandidatePatch}
              />
            )}

            {currentTab === 'discovery' && (
              <DiscoveryTab
                searchConfig={searchConfig}
                setSearchConfig={setSearchConfig}
                onRunDiscovery={handleRunDiscovery}
                onNavigateTab={handleNavigateWithFilter}
                isScanning={isScanning}
                pipelineData={pipelineData}
                jobStream={jobStream}
                onOpenImport={() => setIsImportOpen(true)}
                onLaunchBrowser={handleLaunchBrowser}
                browserFeedback={browserFeedback}
                candidate={candidate}
                onUpdateCandidate={handleCandidatePatch}
                onViewJobDetail={handleViewJobDetail}
                onTailorJob={handleTailorJob}
                onUpdateAppStatus={handleUpdateAppStatus}
                historyRefreshKey={historyRefreshKey}
                requestedSubTab={discoverySubTabRequest}
              />
            )}

            {currentTab === 'matches' && (
              <MatchesTab
                matches={matches}
                ignoredMatches={ignoredMatches}
                onRunMatching={handleRunMatching}
                isMatching={isMatching}
                onTailorJob={handleTailorJob}
                onUpdateAppStatus={handleUpdateAppStatus}
                onViewJobDetail={handleViewJobDetail}
                onExcludeMatch={handleExcludeMatch}
                onRestoreMatch={handleRestoreMatch}
                onConfirmEmployer={handleConfirmEmployer}
                candidate={candidate}
                searchConfig={searchConfig}
                initialSourceFilter={matchesSourceFilter}
                onOpenInterviewPrep={handleOpenInterviewPrep}
              />
            )}

            {currentTab === 'ignored' && (
              <IgnoredTab
                ignoredMatches={ignoredMatches}
                isLoading={isIgnoredLoading && ignoredMatches.length === 0}
                onViewJobDetail={handleViewJobDetail}
                initialFilter={ignoredFilter}
                initialSourceFilter={ignoredSourceFilter}
                searchConfig={searchConfig}
              />
            )}

            {currentTab === 'tracker' && (
              <TrackerTab
                applications={applications}
                onRefresh={() => loadAllData()}
                onUpdateStatus={handleUpdateAppStatus}
                onTailorJob={handleTailorJob}
                onOpenInterviewPrep={handleOpenInterviewPrep}
                showToast={showToast}
                initialFilter={trackerFilter}
              />
            )}

            {currentTab === 'upskill' && (
              <UpskillTab
                candidate={candidate}
                showToast={showToast}
              />
            )}

            {currentTab === 'tailoring' && (
              <TailoringTab
                activeJobId={activeTailorJobId}
                tailoringPack={tailoringPack}
                isLoading={isTailoringLoading}
                onDownloadPdf={() => {
                  if (activeTailorJobId) {
                    window.open(api.getTailoredDownloadUrl(activeTailorJobId, 'pdf'));
                  }
                }}
                onDownloadDocx={() => {
                  if (activeTailorJobId) {
                    window.open(api.getTailoredDownloadUrl(activeTailorJobId, 'docx'));
                  }
                }}
                onDownloadMd={() => {
                  if (activeTailorJobId) {
                    window.open(api.getTailoredDownloadUrl(activeTailorJobId, 'markdown'));
                  }
                }}
                matches={matches}
                onSelectJob={handleTailorJob}
                onUpdateAppStatus={handleUpdateAppStatus}
                onOpenAtsAudit={() => setIsAtsAuditOpen(true)}
              />
            )}

            {currentTab === 'settings' && (
              <SettingsTab
                sources={sources}
                onToggleSource={handleToggleSource}
                onRefreshSources={async () => {
                  const updated = await api.getPortalsHealth();
                  setSources(updated?.portals || []);
                }}
                onShowToast={showToast}
                onNavigateTab={handleNavigateWithFilter}
                candidate={candidate}
                searchConfig={searchConfig}
                setSearchConfig={setSearchConfig}
                onSaveSearchConfig={handleSaveSearchConfig}
                dashboardData={dashboardData}
                requestedSubTab={settingsSubTabRequest}
              />
            )}
          </ErrorBoundary>
        </main>
      </div>

      {/* Modals & Dialogs */}
      <ResumeUploadModal
        isOpen={isUploadOpen}
        onClose={() => setIsUploadOpen(false)}
        onUpload={handleResumeUpload}
        isUploading={isUploading}
        candidate={candidate}
      />

      <UserManagementModal
        isOpen={isUserModalOpen}
        onClose={() => setIsUserModalOpen(false)}
        candidates={candidates}
        activeCandidateId={activeCandidateId}
        onSwitchCandidate={handleSwitchCandidate}
        onCreateCandidate={handleCreateCandidate}
        onDeleteCandidate={handleDeleteCandidate}
        onRestoreCandidate={handleRestoreCandidate}
        onUploadResumeNewUser={(file) => handleResumeUpload(file, true)}
        showToast={showToast}
      />

      <ImportModal
        isOpen={isImportOpen}
        onClose={() => setIsImportOpen(false)}
        onSubmitBulk={handleBulkImport}
        onSubmitSingle={handleSingleJobImport}
        isImporting={isImporting}
        onNavigateTab={handleNavigateWithFilter}
        onJobSaved={() => loadAllData({ refreshIgnored: true })}
        onViewJobDetail={handleViewJobDetail}
        showToast={showToast}
      />

      <JobModal
        job={inspectJob}
        onClose={() => setInspectJob(null)}
        onTailor={handleTailorJob}
        onExclude={handleExcludeMatch}
        onConfirmEmployer={handleConfirmEmployer}
      />

      <InterviewPrepModal
        isOpen={isInterviewModalOpen}
        onClose={() => setIsInterviewModalOpen(false)}
        job={interviewJob}
        candidate={candidate}
        showToast={showToast}
      />

      <AtsAuditModal
        isOpen={isAtsAuditOpen}
        onClose={() => setIsAtsAuditOpen(false)}
        showToast={showToast}
        candidate={candidate}
      />

      <Toast toast={toast} onClose={() => setToast(null)} />
    </div>
  );
}
