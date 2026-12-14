/**
 * utils.gs — Shared utility functions
 */

/**
 * Escapes HTML special characters for safe inclusion in HTML email bodies.
 */
function escapeHtml(str) {
  if (!str) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/**
 * Strips HTML tags from a string (for plain-text fallback).
 */
function stripHtml(str) {
  if (!str) return '';
  return str.replace(/<[^>]+>/g, ' ').replace(/\s{2,}/g, ' ').trim();
}

/**
 * Truncates a string to maxLen characters, appending '...' if cut.
 */
function truncate(str, maxLen) {
  if (!str) return '';
  str = String(str);
  if (str.length <= maxLen) return str;
  return str.slice(0, maxLen - 3) + '...';
}

/**
 * Formats a Date (or date string) as "Mon May 26, 10:30 AM".
 */
function formatDate(d) {
  try {
    var dt = (d instanceof Date) ? d : new Date(d);
    return Utilities.formatDate(dt, Session.getScriptTimeZone(), 'EEE MMM d, h:mm a');
  } catch (e) {
    return String(d);
  }
}

/**
 * Returns today's date formatted as "Monday, May 26".
 */
function formatToday() {
  return Utilities.formatDate(new Date(), Session.getScriptTimeZone(), 'EEEE, MMMM d');
}

/**
 * Extracts email address from a "Name <email>" string.
 * Returns the raw string if no angle-bracket pattern is found.
 */
function extractEmailAddress(fromStr) {
  if (!fromStr) return '';
  var match = fromStr.match(/<([^>]+)>/);
  return match ? match[1].toLowerCase() : fromStr.toLowerCase().trim();
}

/**
 * Extracts the display name from a "Name <email>" string.
 * Returns the email address if no name part found.
 */
function extractDisplayName(fromStr) {
  if (!fromStr) return '';
  var match = fromStr.match(/^([^<]+)<[^>]+>/);
  if (match) return match[1].trim();
  return extractEmailAddress(fromStr);
}

/**
 * Builds a direct link to a Gmail thread.
 */
function buildGmailUrl(threadId) {
  // authuser keeps the link on the right account when several are signed in
  // (the original hard-coded /u/0/).
  var account = '';
  try { account = Session.getActiveUser().getEmail(); } catch (e) { /* fall back below */ }
  if (!account) return 'https://mail.google.com/mail/u/0/#inbox/' + threadId;
  return 'https://mail.google.com/mail/?authuser=' + encodeURIComponent(account) + '#inbox/' + threadId;
}

/**
 * Builds a mailto: URL pre-filled with recipient, subject, and body.
 * Truncates body to 1500 chars to avoid browser/client limits.
 */
function buildMailtoLink(toEmail, subject, body) {
  var safeBody = truncate(body || '', 1500);
  // toEmail must NOT be encoded — encoding @ as %40 breaks the To: field in Gmail
  return 'mailto:' + toEmail +
    '?subject=' + encodeURIComponent(subject) +
    '&body=' + encodeURIComponent(safeBody);
}

/**
 * Extracts a Google Meet link from a CalendarEvent.
 * Checks the event description and location for meet.google.com URLs.
 *
 * @param {CalendarEvent} event  A CalendarApp event object
 * @returns {string|null}
 */
function extractMeetLink(event) {
  var sources = [
    event.getDescription() || '',
    event.getLocation() || '',
  ];

  for (var i = 0; i < sources.length; i++) {
    var match = sources[i].match(/https:\/\/meet\.google\.com\/[a-z\-]+/i);
    if (match) return match[0];
  }

  return null;
}

/**
 * Tries to parse JSON from a string that may include markdown fences or preamble.
 * Handles: bare JSON, ```json fences (with or without closing fence), leading prose.
 * Returns the parsed object, or null on failure.
 */
function safeJsonParse(text) {
  if (!text) return null;

  // Try direct parse first
  try {
    return JSON.parse(text.trim());
  } catch (e) { /* continue */ }

  // Strip opening fence and everything before it, then try parsing
  // Handles both complete fences (``` ... ```) and truncated responses (no closing ```)
  var afterFence = text.replace(/^[\s\S]*?```(?:json)?\s*/, '').replace(/```[\s\S]*$/, '');
  if (afterFence !== text) {
    try {
      return JSON.parse(afterFence.trim());
    } catch (e) { /* continue */ }
  }

  // Extract first {...} block (handles leading/trailing prose)
  var braceMatch = text.match(/\{[\s\S]*\}/);
  if (braceMatch) {
    try {
      return JSON.parse(braceMatch[0]);
    } catch (e) { /* continue */ }
  }

  // Last resort: find opening brace and parse as much as possible
  var start = text.indexOf('{');
  if (start !== -1) {
    try {
      return JSON.parse(text.slice(start));
    } catch (e) { /* continue */ }
  }

  return null;
}


// ---------------------------------------------------------------------------
// Added in the Python-project edition (see appsscript/README.md)
// ---------------------------------------------------------------------------

/**
 * Neutralises closing delimiter tags in untrusted text so an e-mail cannot
 * "close" the <email> block of the prompt and smuggle in instructions.
 */
function defangTags(text) {
  var tags = ['email', 'thread_context', 'recent_sent_mail'];
  var out = String(text || '');
  tags.forEach(function(tag) {
    out = out.replace(new RegExp('</' + tag, 'gi'), '<\\/' + tag);
  });
  return out;
}

/**
 * All e-mail addresses (lower-case) found in a To/Cc header value.
 * Exact extraction, so "notme@x.com.evil.org" can never match "me@x.com".
 */
function parseAddresses(header) {
  if (!header) return [];
  var found = String(header).match(/[A-Za-z0-9._%+\-']+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}/g) || [];
  return found.map(function(a) { return a.toLowerCase(); });
}

/**
 * True if the sender is a priority contact. An entry matches the exact address,
 * or a whole domain when written as "@domain.com". (The original matched by
 * substring in both directions, so "a@corp.co" matched "a@corp.com".)
 */
function isPriorityContact(senderEmail, contacts) {
  var s = String(senderEmail || '').toLowerCase();
  return (contacts || []).some(function(raw) {
    var c = String(raw).toLowerCase().trim();
    if (!c) return false;
    if (c.charAt(0) === '@') return s.length > c.length && s.slice(-c.length) === c;
    return s === c;
  });
}

// Back-off schedules (ms) for LLM calls. Gemini keeps the original 15/30/60 s.
var RETRY_DELAYS_DEFAULT = [2000, 6000, 15000];
var RETRY_DELAYS_GEMINI = [15000, 30000, 60000];
var RETRY_STATUSES = [429, 500, 502, 503, 504, 529];

/**
 * UrlFetchApp.fetch with retries for rate limits, overloads and network errors.
 * Returns the HTTPResponse on HTTP 200; throws "AI API error (provider): ..."
 * otherwise. The API key is redacted from any message.
 *
 * @param {string} url
 * @param {Object} options   UrlFetchApp options (muteHttpExceptions is forced on)
 * @param {number[]} delaysMs  One entry per retry
 * @param {string} provider  Name used in error messages
 * @param {string} apiKey    Redacted from error text
 */
function fetchWithRetry(url, options, delaysMs, provider, apiKey) {
  var opts = {};
  for (var k in options) opts[k] = options[k];
  opts.muteHttpExceptions = true;

  function redact(text) {
    text = String(text || '');
    return apiKey ? text.split(apiKey).join('***') : text;
  }

  var lastMessage = '';
  for (var attempt = 0; attempt <= delaysMs.length; attempt++) {
    var response = null;
    var waitMs = null;
    try {
      response = UrlFetchApp.fetch(url, opts);
    } catch (e) {
      lastMessage = 'network error — ' + truncate(redact(e && e.message), 200);
    }
    if (response) {
      var code = response.getResponseCode();
      if (code === 200) return response;
      lastMessage = 'HTTP ' + code + ' — ' + truncate(redact(response.getContentText()), 200);
      if (RETRY_STATUSES.indexOf(code) === -1) {
        throw new Error('AI API error (' + provider + '): ' + lastMessage);
      }
      try {
        var h = response.getHeaders() || {};
        var ra = parseFloat(h['Retry-After'] || h['retry-after']);
        if (!isNaN(ra) && ra >= 0) waitMs = Math.min(ra, 90) * 1000;
      } catch (e2) { /* headers unavailable */ }
    }
    if (attempt < delaysMs.length) {
      var delay = waitMs !== null ? waitMs : delaysMs[attempt];
      Logger.log(provider + ' — ' + lastMessage + '; retrying in ' + (delay / 1000) + 's (' + (attempt + 1) + '/' + delaysMs.length + ')');
      Utilities.sleep(delay);
    }
  }
  throw new Error('AI API error (' + provider + '): ' + lastMessage);
}
