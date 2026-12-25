/**
 * Salary and CTC extraction, formatting, and filtering utilities for Indian tech jobs.
 */

function parseCtcUpperBound(text) {
  if (!text || typeof text !== 'string') return 0;

  // Rupee range in lakhs e.g. "18 - 28 Lakhs", "₹28 LPA – ₹40 LPA", "20 to 35 Lacs", "28-40L"
  const rangeMatch = text.match(
    /(?:₹|INR|Rs\.?)?\s*(\d+(?:\.\d+)?)\s*(?:lakhs?|lacs?|lpa|l\.p\.a\.?|l)?\s*(?:-|–|—|to)\s*(?:₹|INR|Rs\.?)?\s*(\d+(?:\.\d+)?)\s*(?:lakhs?|lacs?|lpa|l\.p\.a\.?|l)(?![a-z])/i
  );
  if (rangeMatch && rangeMatch[2]) {
    const low = parseFloat(rangeMatch[1]);
    const high = parseFloat(rangeMatch[2]);
    const upper = Math.max(low, high);
    if (upper >= 1 && upper <= 250) return upper;
  }

  // Single LPA e.g. "Up to 35 LPA", "25 LPA", "₹40L"
  const singleMatch = text.match(
    /(?:₹|INR|Rs\.?)?\s*(\d+(?:\.\d+)?)\s*(?:lpa|l\.p\.a\.?|lakhs?|lacs?|l)(?![a-z])/i
  );
  if (singleMatch && singleMatch[1]) {
    const val = parseFloat(singleMatch[1]);
    if (val >= 1 && val <= 250) return val;
  }

  // Full Rupee numeric range e.g. 15,00,000 - 25,00,000
  const fullNums = text.match(/\d{1,3}(?:,\d{2,3})+/g);
  if (fullNums && fullNums.length >= 2) {
    const nums = fullNums.map(n => parseInt(n.replace(/,/g, ''), 10)).filter(n => n >= 100000);
    if (nums.length > 0) {
      return Math.max(...nums) / 100000;
    }
  }

  return 0;
}

/**
 * Returns the upper bound of a job's CTC range (in LPA) so min-CTC filters
 * include jobs whose stated or benchmark range can reach the user's threshold,
 * rather than filtering strictly by the single "best probability" landing estimate.
 */
export function getJobCtcValue(job) {
  if (!job) return 0;

  const ca = job.compensation_analysis;
  if (ca) {
    // 1. Prefer stated JD range upper bound when explicitly stated (even if review benchmark differs)
    if (ca.is_stated && ca.stated_package) {
      const statedUpper = parseCtcUpperBound(ca.stated_package);
      if (statedUpper > 0) return statedUpper;
    }

    // 2. Use the upper bound of the expected/benchmark/baseline range displayed on the card
    const expectedMax = typeof ca.expected_max_lakhs === 'number' && ca.expected_max_lakhs > 0 ? ca.expected_max_lakhs : 0;
    const bestLanding = typeof ca.max_possibility_lakhs === 'number' && ca.max_possibility_lakhs > 0 ? ca.max_possibility_lakhs : 0;
    if (expectedMax > 0) return Math.max(expectedMax, bestLanding);

    // 3. Fallback: parse expected_range text (e.g. "₹28 LPA – ₹40 LPA")
    if (ca.expected_range) {
      const rangeUpper = parseCtcUpperBound(ca.expected_range);
      if (rangeUpper > 0) return Math.max(rangeUpper, bestLanding);
    }

    // 4. Fallback: parse raw salary/description before landing estimate
    const fallbackTextUpper = parseCtcUpperBound(job.salary || job.description || '');
    if (fallbackTextUpper > 0) return Math.max(fallbackTextUpper, bestLanding);

    if (bestLanding > 0) return bestLanding;
  }

  // 5. No compensation_analysis object — parse stated compensation text from job.salary or job.description
  return parseCtcUpperBound(job.salary || job.description || '');
}

/**
 * Returns true if a job's stated or estimated max CTC meets minCtc.
 * When includeUndisclosed is true, jobs flagged is_unsure (no disclosed salary
 * and no curated benchmark) are kept even if their sector baseline is below minCtc.
 */
export function matchesMinCtc(job, minCtc, includeUndisclosed = false) {
  if (minCtc == null || minCtc <= 0) return true;
  if (includeUndisclosed && job?.compensation_analysis?.is_unsure) return true;
  return getJobCtcValue(job) >= minCtc;
}

export function formatJobCtcDisplay(job) {
  if (!job) return { label: 'Undisclosed', lpa: 0, isStated: false };

  const ca = job.compensation_analysis;
  if (ca?.is_stated && ca.stated_package) {
    return {
      label: ca.stated_package,
      lpa: ca.max_possibility_lakhs || ca.expected_max_lakhs || 0,
      isStated: true
    };
  }

  if (ca?.is_unsure) {
    return {
      label: 'Not Sure (Undisclosed)',
      range: ca.expected_range || 'Not Sure',
      lpa: ca.market_baseline_landing || ca.expected_max_lakhs || 0,
      isStated: false,
      isUnsure: true
    };
  }

  if (ca?.max_possibility_package) {
    return {
      label: `~${ca.max_possibility_package} (Est)`,
      range: ca.expected_range,
      lpa: ca.max_possibility_lakhs || ca.expected_max_lakhs || 0,
      isStated: false
    };
  }

  const lpa = getJobCtcValue(job);
  if (lpa > 0) {
    return {
      label: `₹${lpa} LPA`,
      lpa,
      isStated: false
    };
  }

  return { label: job.salary || 'Not Disclosed in JD', lpa: 0, isStated: false };
}
