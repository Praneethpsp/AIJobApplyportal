/**
 * API Client for AI Job Shortlist Agent Backend
 */

let currentCandidateId = localStorage.getItem('activeCandidateId') || null;

export function setActiveCandidateId(id) {
  currentCandidateId = id ? String(id) : null;
  if (currentCandidateId) {
    localStorage.setItem('activeCandidateId', currentCandidateId);
  } else {
    localStorage.removeItem('activeCandidateId');
  }
}

export function getActiveCandidateId() {
  return currentCandidateId;
}

function withCandidateParam(url) {
  if (!currentCandidateId) return url;
  const sep = url.includes('?') ? '&' : '?';
  return `${url}${sep}candidate_id=${encodeURIComponent(currentCandidateId)}`;
}

export async function request(endpoint, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (currentCandidateId) {
    headers['X-Candidate-Id'] = currentCandidateId;
  }
  const res = await fetch(endpoint, { ...options, headers });
  if (!res.ok) {
    let errorMsg = 'API request failed';
    try {
      const errData = await res.json();
      if (typeof errData.detail === 'string') {
        errorMsg = errData.detail;
      } else if (errData.detail && typeof errData.detail === 'object') {
        errorMsg = errData.detail.message || JSON.stringify(errData.detail);
      } else if (errData.message) {
        errorMsg = errData.message;
      }
    } catch {
      errorMsg = `Error ${res.status}: ${res.statusText}`;
    }
    throw new Error(errorMsg);
  }
  return await res.json();
}

export const api = {
  // Multi-User Management
  getCandidates: (includeDeleted = false) => request(`/api/candidates?include_deleted=${includeDeleted}`),
  createCandidate: (data) => request('/api/candidates', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  }),
  getCandidateById: (id) => request(`/api/candidates/${id}`),
  updateCandidateById: (id, data) => request(`/api/candidates/${id}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  }),
  deleteCandidate: (id) => request(`/api/candidates/${id}`, {
    method: 'DELETE',
  }),
  restoreCandidate: (id) => request(`/api/candidates/${id}/restore`, {
    method: 'POST',
  }),
  rematchCandidate: (id) => request(`/api/candidates/${id}/rematch`, {
    method: 'POST',
  }),
  uploadResumeForUser: (file, candidateId = null, isNewUser = false) => {
    const formData = new FormData();
    formData.append('file', file);
    const params = [];
    if (candidateId) params.push(`candidate_id=${candidateId}`);
    if (isNewUser) params.push('is_new_user=true');
    const qs = params.length ? `?${params.join('&')}` : '';
    return request(`/api/candidate/resume${qs}`, {
      method: 'POST',
      body: formData,
    });
  },

  // Dashboard & Metrics
  getDashboard: () => request('/api/dashboard'),
  
  // Candidate
  getCandidate: () => request('/api/candidate'),
  updateCandidate: (data) => request('/api/candidate', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  }),
  uploadResume: (file) => {
    const formData = new FormData();
    formData.append('file', file);
    return request('/api/candidate/resume', {
      method: 'POST',
      body: formData,
    });
  },

  // Search Config & Discovery
  getSearchConfig: () => request('/api/search/config'),
  saveSearchConfig: (config, { accumulateRoles = true } = {}) => request('/api/search/config', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...config, accumulate_roles: accumulateRoles }),
  }),
  runDiscovery: () => request('/api/search/run', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: '{}',
  }),

  // Matching
  runMatching: () => request('/api/match/run', { method: 'POST' }),
  getMatches: (eligibleOnly = true) => request(`/api/matches?eligible_only=${eligibleOnly}`),
  getIgnoredMatches: () => request('/api/matches/ignored'),
  getExcludedMatches: () => request('/api/matches/excluded'),
  excludeMatch: (jobId, reason = 'No longer exists / Not relevant') => request(`/api/matches/${jobId}/exclude`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ reason, notes: reason }),
  }),
  restoreMatch: (jobId) => request(`/api/matches/${jobId}/restore`, { method: 'POST' }),
  getMatchDetail: (jobId) => request(`/api/matches/${jobId}`),

  // Applications Tracker
  getApplications: () => request('/api/applications'),
  updateApplication: (jobId, payload) => request(`/api/applications/${jobId}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  }),
  deleteApplication: (jobId) => request(`/api/applications/${jobId}`, {
    method: 'DELETE',
  }),
  getApplicationEvents: (jobId) => request(`/api/applications/${jobId}/events`),
  getFunnelAnalytics: () => request('/api/applications/funnel'),

  // Tailoring Studio
  getTailoredPack: (jobId) => request(`/api/tailor/${jobId}`),
  getTailoredDownloadUrl: (jobId, format = 'pdf') =>
    withCandidateParam(`/api/tailor/${jobId}/download?format=${encodeURIComponent(format)}`),

  // Sources & Health (per-user via X-Candidate-Id header + optional query param)
  getSources: () => request('/api/sources'),
  enableSource: (sourceName) => request(withCandidateParam(`/api/sources/${sourceName}/enable`), { method: 'POST' }),
  disableSource: (sourceName) => request(withCandidateParam(`/api/sources/${sourceName}/disable`), { method: 'POST' }),
  getPortalsHealth: () => request(withCandidateParam('/api/portals/health')),
  getPortalHistory: (siteId, limit = 10) =>
    request(withCandidateParam(`/api/portals/${encodeURIComponent(siteId)}/history?limit=${encodeURIComponent(limit)}`)),
  togglePortal: (siteId, enabled) => request(withCandidateParam(`/api/portals/${encodeURIComponent(siteId)}/toggle`), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled: Boolean(enabled) }),
  }),
  getPortalTestStreamUrl: (siteId, persist = true) =>
    withCandidateParam(`/api/portals/${encodeURIComponent(siteId)}/test-stream?persist=${persist ? 'true' : 'false'}`),
  quickImportAlert: (portalId, content, subject = '', persist = true) => request(withCandidateParam('/api/ingestion/quick-import'), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ portal_id: portalId, content, subject, persist }),
  }),
  // Per-User Portal Integrations & Encrypted Credentials
  getIntegrations: () => request(withCandidateParam('/api/integrations')),
  saveIntegration: (integrationId, config, secrets) => request(withCandidateParam(`/api/integrations/${encodeURIComponent(integrationId)}`), {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ config: config || {}, secrets: secrets || {} }),
  }),
  deleteIntegration: (integrationId) => request(withCandidateParam(`/api/integrations/${encodeURIComponent(integrationId)}`), {
    method: 'DELETE',
  }),
  testIntegration: (integrationId) => request(withCandidateParam(`/api/integrations/${encodeURIComponent(integrationId)}/test`), {
    method: 'POST',
  }),
  saveCustomAtsBoards: (boards) => request(withCandidateParam('/api/integrations/ats-boards/custom'), {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ boards: boards || [] }),
  }),
  getScanHistory: (limit = 30, includeLegacy = true) =>
    request(withCandidateParam(`/api/scans/history?limit=${encodeURIComponent(limit)}&include_legacy=${includeLegacy}`)),
  getScanLogFile: (lines = 250) =>
    request(`/api/scans/log-file?lines=${encodeURIComponent(lines)}`),

  // Browser Session & Assisted Discovery
  launchBrowser: (url) => request('/api/browser/launch', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url }),
  }),
  getBrowserStatus: () => request('/api/browser/status'),
  getBrowserSearchUrls: () => request('/api/browser/search-urls'),
  runBrowserAssistedScan: (url, source) => request('/api/browser/assisted-scan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url, source }),
  }),

  // Import & Jobs
  getJobs: () => request('/api/jobs'),
  confirmAtEmployer: (jobId) => request(`/api/jobs/${jobId}/confirm-employer`, { method: 'POST' }),
  getJobIntelligence: (jobId) => request(`/api/jobs/${jobId}/intelligence`),
  getCalibrationAnalytics: () => request('/api/analytics/calibration'),
  importBrowserJobs: (content, source) => request('/api/jobs/import-browser', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ content, source }),
  }),
  createJob: (jobData) => request('/api/jobs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(jobData),
  }),
  analyzeJobLinks: (payload) => request('/api/jobs/analyze-links', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  }),
  saveAnalyzedJob: (job) => request('/api/jobs/save-analyzed', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ job }),
  }),

  // Zero-Paid-Cost LLM (Gemini Helium Free Tier + Local Ollama Fallback)
  getLlmStatus: () => request('/api/llm/status'),
  aiAnalyzeMatch: (jobId, deep = false) => request(`/api/matches/${jobId}/ai-analyze`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ deep }),
  }),
  aiAnalyzeBatch: (payload) => request('/api/matches/ai-batch', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  }),

  // Interview Prep
  getInterviewPrep: (jobId, stage = 'technical') => request(`/api/applications/${jobId}/interview-prep`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ stage }),
  }),
  evaluateMockAnswer: (question, answer) => request('/api/interview/mock-evaluate', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question, answer }),
  }),

  // Upskill Studio
  getUpskillHeatmap: () => request('/api/upskill/heatmap'),
  getUpskillRoadmap: (skills = []) => request('/api/upskill/roadmap', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ skills }),
  }),

  // Lifecycle & Follow-ups
  getQuietApplications: (thresholdDays = 10) => request(`/api/applications/quiet?threshold_days=${thresholdDays}`),
  draftFollowupNote: (jobId, channel = 'email') => request(`/api/applications/${jobId}/followup-draft`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ channel }),
  }),
  sweepStaleApplications: (thresholdDays = 60, execute = false) => request('/api/applications/stale-sweep', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ threshold_days: thresholdDays, execute }),
  }),

  // ATS Pre-Flight Verifier
  auditAtsPdf: (file = null) => {
    if (file) {
      const formData = new FormData();
      formData.append('file', file);
      return request('/api/resumes/ats-audit', {
        method: 'POST',
        body: formData,
      });
    }
    return request('/api/resumes/ats-audit', { method: 'POST' });
  },

  // Offline HTML Export
  getOfflineHtmlUrl: () => withCandidateParam('/api/export/offline-html'),
  getJob: (jobId) => request(`/api/jobs/${jobId}`),

  // Scheduler & Background Discovery
  getSchedulerStatus: () => request('/api/scheduler/status'),
  updateSchedulerConfig: (config) => request('/api/scheduler/config', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(config),
  }),
  runSchedulerNow: () => request('/api/scheduler/run-now', { method: 'POST' }),

  // Notifications & Daily Digest
  getNotifications: (unreadOnly = false) => request(`/api/notifications?unread_only=${unreadOnly}`),
  markNotificationRead: (id) => request(`/api/notifications/${id}/read`, { method: 'POST' }),
  markAllNotificationsRead: () => request('/api/notifications/read-all', { method: 'POST' }),
  deleteNotification: (id) => request(`/api/notifications/${id}`, { method: 'DELETE' }),
  clearAllNotifications: () => request('/api/notifications', { method: 'DELETE' }),
  generateDailyDigest: () => request('/api/notifications/digest', { method: 'POST' }),
  checkFollowups: () => request('/api/notifications/check-followups', { method: 'POST' }),
};

export default api;
