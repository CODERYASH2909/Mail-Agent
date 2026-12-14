'use strict';
/**
 * Loads the real Apps Script sources (src/*.gs) into a Node `vm` context and provides in-memory stand-ins for
 * Google's services (GmailApp, CalendarApp, UrlFetchApp, PropertiesService, ...). The .gs files run unmodified.
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const SRC = path.join(__dirname, '..', 'src');
const FILES = ['utils', 'config', 'state', 'ai', 'agent', 'gmail', 'calendar', 'briefing', 'augur', 'main', 'setup',
  'providers/claude', 'providers/openai', 'providers/gemini', 'providers/grok'];

const ME = 'me@example.com';

function makeMessage({ from, to = ME, cc = '', subject = 'Subject', body = 'Hello', date = new Date(1.8e12), draft = false }) {
  return {
    getFrom: () => from, getTo: () => to, getSubject: () => subject, getDate: () => date,
    getPlainBody: () => body, getBody: () => `<p>${body}</p>`, isDraft: () => draft,
    getHeader: (h) => ({ To: to, Cc: cc }[h] || ''),
  };
}

function makeThread(id, messages, subject) {
  return {
    getId: () => id, getMessages: () => messages,
    getFirstMessageSubject: () => subject || messages[0].getSubject(),
    labels: [], addLabel(l) { this.labels.push(l); },
  };
}

function makeEnv(overrides = {}) {
  const props = Object.assign({ AI_PROVIDER: 'claude', CLAUDE_API_KEY: 'sk-test-key' }, overrides.props || {});
  const state = {
    props, sleeps: [], logs: [], sent: [], drafts: [], labelsCreated: [], searches: [], fetches: [],
    threads: overrides.threads || [], events: overrides.events || [],
    sentThreads: overrides.sentThreads || [], nonPrimary: overrides.nonPrimary || 0,
    fetchHandler: overrides.fetchHandler || (() => { throw new Error('no fetchHandler'); }),
    triggers: [],
  };
  const labelObj = { name: 'Aurora/Skipped' };
  const sandbox = {
    console, JSON, Date, Math, Array, Object, String, Number, RegExp, Error, parseInt, parseFloat, isNaN,
    Logger: { log: (m) => state.logs.push(String(m)) },
    Utilities: {
      sleep: (ms) => state.sleeps.push(ms),
      formatDate: (d, tz, fmt) => (fmt === 'EEEE, MMMM d' ? 'Monday, December 14' : 'Mon Dec 14, 7:00 AM'),
    },
    Session: { getScriptTimeZone: () => 'UTC', getActiveUser: () => ({ getEmail: () => ME }) },
    PropertiesService: {
      getScriptProperties: () => ({
        getProperties: () => Object.assign({}, props),
        getProperty: (k) => (k in props ? props[k] : null),
        setProperty: (k, v) => { props[k] = String(v); },
        setProperties: (o) => Object.assign(props, o),
      }),
    },
    GmailApp: {
      search(q, start, max) {
        state.searches.push(q);
        if (q.indexOf('in:sent') !== -1) return state.sentThreads.slice(0, max);
        if (q.indexOf('-category:primary') !== -1) return new Array(state.nonPrimary).fill(null).map((_, i) => makeThread('np' + i, [makeMessage({ from: 'x@x.com' })]));
        return state.threads.slice(0, max);
      },
      getMessagesForThreads: (threads) => threads.map((t) => t.getMessages()),
      sendEmail: (to, subject, plain, opts) => state.sent.push({ to, subject, plain, html: opts.htmlBody, name: opts.name }),
      createDraft: (to, subject, plain, opts) => state.drafts.push({ to, subject, plain, html: opts.htmlBody }),
      getUserLabelByName: () => (state.labelsCreated.length ? labelObj : null),
      createLabel: (n) => { state.labelsCreated.push(n); return labelObj; },
      getThreadById: (id) => state.threads.find((t) => t.getId() === id),
    },
    CalendarApp: { getDefaultCalendar: () => ({ getEvents: () => state.events }) },
    ScriptApp: {
      getProjectTriggers: () => state.triggers,
      deleteTrigger: (t) => { state.triggers.splice(state.triggers.indexOf(t), 1); },
      newTrigger: (fn) => ({ timeBased: () => ({ everyDays: () => ({ atHour: (h) => ({ create: () => state.triggers.push({ fn, hour: h, getHandlerFunction: () => fn }) }) }) }) }),
    },
    UrlFetchApp: {
      fetch(url, opts) {
        state.fetches.push({ url, opts });
        const r = state.fetchHandler(url, opts, state.fetches.length);
        return { getResponseCode: () => r.code, getContentText: () => r.body, getHeaders: () => r.headers || {} };
      },
    },
  };
  vm.createContext(sandbox);
  for (const f of FILES) {
    vm.runInContext(fs.readFileSync(path.join(SRC, f + '.gs'), 'utf8'), sandbox, { filename: f + '.gs' });
  }
  sandbox.__state = state;
  sandbox.run = (code) => vm.runInContext(code, sandbox);
  return sandbox;
}

/** A fetchHandler that answers Claude-shaped requests: `answer(prompt, system, payload)` returns model text or {code, body}. */
function claudeHandler(answer) {
  return (url, opts, n) => {
    const payload = JSON.parse(opts.payload);
    const out = answer(payload.messages[0].content, payload.system || '', payload, n);
    if (out && typeof out === 'object') return out;
    return { code: 200, body: JSON.stringify({ content: [{ type: 'text', text: out }] }) };
  };
}

const analysisJson = (category = 'fyi', extra = {}) => JSON.stringify(Object.assign({
  category, summary: 'A summary.', actionItems: [], proposedReply: null, skipReason: null,
  fyiCategory: 'other', owner: 'unclear', waitingOn: null }, extra));

module.exports = { makeEnv, makeMessage, makeThread, claudeHandler, analysisJson, ME, SRC, FILES };
