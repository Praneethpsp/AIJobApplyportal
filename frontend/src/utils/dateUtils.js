/**
 * Shared job timestamp parsing and formatting utilities.
 *
 * Handles:
 * - Unix epoch seconds/milliseconds strings or numbers (e.g. "1798072811" from RSS/JSON feeds)
 * - SQLite CURRENT_TIMESTAMP UTC strings without timezone suffix (e.g. "2026-12-24 09:53:24")
 * - ISO date-only strings (e.g. "2026-12-23") without timezone day-shift
 * - ISO timestamps with timezone offset (e.g. "2026-12-24T00:58:23-05:00" or "...Z")
 * - Relative labels (e.g. "2 days ago", "Today", "Yesterday")
 */

export function parseJobDate(value) {
  if (value == null) return null;
  const raw = String(value).trim();
  if (!raw) return null;

  // Unix epoch seconds (9-11 digits) or milliseconds (12-14 digits)
  if (/^\d{9,14}(?:\.\d+)?$/.test(raw)) {
    const num = Number(raw);
    const ms = num >= 1e12 ? num : num * 1000;
    const d = new Date(ms);
    if (!Number.isNaN(d.getTime())) {
      return { date: d, dateOnly: false, isRelative: false, raw };
    }
  }

  // Pure YYYY-MM-DD (avoid UTC-to-local shift for date-only values)
  const dateOnlyMatch = raw.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (dateOnlyMatch) {
    const y = Number(dateOnlyMatch[1]);
    const m = Number(dateOnlyMatch[2]);
    const day = Number(dateOnlyMatch[3]);
    const d = new Date(y, m - 1, day);
    if (!Number.isNaN(d.getTime())) {
      return { date: d, dateOnly: true, isRelative: false, raw };
    }
  }

  // SQLite UTC timestamp "YYYY-MM-DD HH:MM:SS" (no timezone suffix) -> treat as UTC
  const sqliteUtcMatch = raw.match(/^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2}(?:\.\d+)?)$/);
  if (sqliteUtcMatch) {
    const d = new Date(`${sqliteUtcMatch[1]}T${sqliteUtcMatch[2]}Z`);
    if (!Number.isNaN(d.getTime())) {
      return { date: d, dateOnly: false, isRelative: false, raw };
    }
  }

  // Standard ISO string with Z / offset
  const parsed = new Date(raw);
  if (!Number.isNaN(parsed.getTime())) {
    return { date: parsed, dateOnly: false, isRelative: false, raw };
  }

  // Relative human string (e.g. "3 days ago", "Today", "Yesterday")
  if (/(today|yesterday|just\s+now|just\s+posted|ago)\b/i.test(raw)) {
    return { date: null, dateOnly: true, isRelative: true, raw };
  }

  return null;
}

export function getJobTimestampMs(value) {
  const parsed = parseJobDate(value);
  return parsed?.date ? parsed.date.getTime() : 0;
}

export function getJobFoundRaw(item, { allowCreatedAt = false } = {}) {
  if (!item) return null;
  if (item.job_created_at) return item.job_created_at;
  if (item.job_fetched_at) return item.job_fetched_at;
  if (item.fetched_at) return item.fetched_at;
  if (allowCreatedAt && item.created_at) return item.created_at;
  return null;
}

export function getJobCheckedRaw(item) {
  if (!item) return null;
  return item.job_last_checked_at || item.last_checked_at || null;
}

export function formatRelativeAge(date, { dateOnly = false, now = new Date() } = {}) {
  if (!date) return '';
  if (dateOnly) {
    const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    const targetStart = new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
    const days = Math.round((todayStart - targetStart) / 86400000);
    if (days <= 0) return 'Today';
    if (days === 1) return 'Yesterday';
    if (days < 7) return `${days}d ago`;
    if (days < 30) return `${Math.floor(days / 7)}w ago`;
    if (days < 365) return `${Math.floor(days / 30)}mo ago`;
    return `${Math.floor(days / 365)}y ago`;
  }

  const diffMs = now.getTime() - date.getTime();
  if (diffMs < 0) return 'Just now';
  const mins = Math.floor(diffMs / 60000);
  if (mins < 2) return 'Just now';
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  const days = Math.floor(hrs / 24);
  if (days === 1) return 'Yesterday';
  if (days < 7) return `${days}d ago`;
  if (days < 30) return `${Math.floor(days / 7)}w ago`;
  if (days < 365) return `${Math.floor(days / 30)}mo ago`;
  return `${Math.floor(days / 365)}y ago`;
}

export function formatJobTimestamp(value, { includeTime = false, now = new Date() } = {}) {
  const parsed = parseJobDate(value);
  if (!parsed) return null;

  if (parsed.isRelative) {
    return {
      label: parsed.raw,
      shortDate: parsed.raw,
      relative: '',
      title: parsed.raw,
      timestamp: 0,
    };
  }

  const { date, dateOnly } = parsed;
  const shortDate = date.toLocaleDateString('en-IN', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  });
  const timeStr = dateOnly
    ? ''
    : date.toLocaleTimeString('en-IN', {
        hour: 'numeric',
        minute: '2-digit',
        hour12: true,
      });
  const label = includeTime && timeStr ? `${shortDate}, ${timeStr}` : shortDate;
  const relative = formatRelativeAge(date, { dateOnly, now });
  const title = dateOnly ? shortDate : date.toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' });

  return {
    label,
    shortDate,
    relative,
    title,
    timestamp: date.getTime(),
  };
}
