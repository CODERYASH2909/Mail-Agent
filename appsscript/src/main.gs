/**
 * main.gs — Entry points
 *
 * Run these functions from the Apps Script editor or via clasp:
 *
 *   runBriefing()     — fetch, analyze, and send the briefing email (covers everything since the last run)
 *   testBriefing()    — last 4 hours, max 5 emails, SENDS a real email so you can preview it
 *   previewBriefing() — same window as the test, but saves the briefing as a Gmail DRAFT instead of sending
 *                       and touches nothing else (no labels, no watermark)
 *   installTrigger()  — set up the daily trigger at BRIEFING_HOUR
 *   removeTrigger()   — remove all project triggers
 *
 * All three briefing functions share one pipeline (executeBriefing). The original had two
 * hand-copied versions, so the test mode silently skipped the self-filter and priority ordering.
 */

var TEST_HOURS = 4;
var TEST_MAX_EMAILS = 5;

/**
 * Main entry point. Runs the full briefing pipeline and sends the email.
 * Called by the daily time-based trigger (or manually).
 */
function runBriefing() {
  executeBriefing('full');
}

/**
 * Test mode: last 4 hours, max 5 emails, sends a real briefing email.
 * Deliberately does NOT touch the last-run watermark — a test must never make
 * the next real briefing skip emails.
 */
function testBriefing() {
  executeBriefing('test');
}

/**
 * Preview mode: like the test, but the briefing is saved as a Gmail draft (open Drafts to see it)
 * instead of being sent. No labels are applied and the watermark is not touched.
 */
function previewBriefing() {
  executeBriefing('preview');
}

/**
 * The shared pipeline.
 *
 * @param {string} mode  'full' | 'test' | 'preview'
 * @returns {{ analyses: EmailAnalysis[], overallSummary: string }}
 */
function executeBriefing(mode) {
  // 1. Validate config — fail fast with a clear error
  var errors = validateConfig();
  if (errors.length > 0) {
    throw new Error('Aurora config errors:\n' + errors.join('\n'));
  }

  var cfg = getConfig();

  // The watermark is the START of this run, saved only if we get all the way to
  // a sent briefing. A run that throws leaves it alone, so the next run picks
  // up everything this one would have covered.
  var runEpoch = nowEpoch();
  var win, maxEmails;
  if (mode === 'full') {
    win = computeScanWindow(cfg, runEpoch);
    maxEmails = cfg.MAX_EMAILS;
  } else {
    win = { sinceEpoch: runEpoch - TEST_HOURS * 3600, hours: TEST_HOURS,
            label: 'the last ' + TEST_HOURS + ' hours', fromLastRun: false, capped: false };
    maxEmails = TEST_MAX_EMAILS;
    Logger.log('=== ' + mode.toUpperCase() + ' MODE: scanning last ' + TEST_HOURS + ' hours, max ' + TEST_MAX_EMAILS + ' emails ===');
  }
  Logger.log('Aurora starting. Provider: ' + cfg.AI_PROVIDER + ', scanning ' + win.label +
             ' (' + win.hours + 'h' + (win.fromLastRun ? ', from last run' : '') +
             (win.capped ? ', capped at MAX_LOOKBACK_HOURS' : '') + ')');

  // 2. Fetch emails in the window and today's calendar events
  var me = Session.getActiveUser().getEmail().toLowerCase();
  var emails = fetchRecentEmails(win, maxEmails, cfg.GMAIL_SEARCH);
  Logger.log('Fetched ' + emails.length + ' emails');

  // Filter out Aurora's own briefing emails (self-flagging prevention)
  var personaLower = cfg.PERSONA_NAME.toLowerCase();
  emails = emails.filter(function(e) {
    var isSelfEmail = e.senderEmail === me && e.subject.toLowerCase().indexOf(personaLower) !== -1;
    if (isSelfEmail) Logger.log('Filtered self-email: ' + e.subject);
    return !isSelfEmail;
  });
  Logger.log('After self-filter: ' + emails.length + ' emails');

  var calendarEvents = fetchTodayEvents();
  Logger.log('Calendar: ' + calendarEvents.length + ' events today');

  var sentContext = fetchSentContext(cfg.SENT_CONTEXT_DAYS, cfg.SENT_CONTEXT_MAX);
  Logger.log('Sent context: ' + sentContext.length + ' messages from last ' + cfg.SENT_CONTEXT_DAYS + 'd');

  if (emails.length === 0) {
    var otherCount = countNonPrimaryEmails(win);
    var emptyMsg = otherCount > 0
      ? 'Nothing important. ' + otherCount + ' other email' + (otherCount !== 1 ? 's' : '') + ' arrived (promotions, notifications) — nothing that needs you.'
      : 'Inbox is clear. Nothing new ' + win.label + '.';
    deliverBriefing(mode, emptyMsg, [], calendarEvents, cfg);
    if (mode === 'full') setLastRunEpoch(runEpoch);
    Logger.log('Empty inbox briefing delivered. (' + otherCount + ' non-primary skipped)');
    return { analyses: [], overallSummary: emptyMsg };
  }

  // 3. Classify into priority and other (priority senders are analysed and listed first)
  var classified = classifyEmails(emails, cfg.PRIORITY_CONTACTS);
  Logger.log('Priority: ' + classified.priority.length + ', Other: ' + classified.other.length);
  var ordered = classified.priority.concat(classified.other);

  // 4-6. Analyse -> summarise -> critic -> repair once -> final overview
  var result = runAgentPipeline(ordered, calendarEvents, sentContext);
  var analyses = result.analyses;
  var failed = analyses.filter(function(a) { return a.error; }).length;
  Logger.log('Pipeline done: ' + analyses.length + ' analysed, ' + result.repaired + ' repaired, ' + failed + ' still failing');

  // 7. Label skipped emails in Gmail (never the failed ones; never in preview)
  if (mode !== 'preview') labelSkippedEmails(analyses);

  // 8. Build and deliver the briefing email
  deliverBriefing(mode, result.overallSummary, analyses, calendarEvents, cfg);

  // 9. Only now is the window actually covered.
  if (mode === 'full') setLastRunEpoch(runEpoch);

  Logger.log('Briefing ' + (mode === 'preview' ? 'saved as a draft' : 'sent') + '. ' + analyses.length + ' emails processed.');
  return { analyses: analyses, overallSummary: result.overallSummary };
}

/**
 * Sends the briefing (full/test) or saves it as a draft (preview).
 */
function deliverBriefing(mode, overallSummary, analyses, calendarEvents, cfg) {
  if (mode === 'preview') {
    createBriefingDraft(overallSummary, analyses, calendarEvents, cfg);
  } else {
    sendBriefingEmail(overallSummary, analyses, calendarEvents, cfg);
  }
}

/**
 * Builds and sends the briefing email to the user's own address.
 *
 * @param {string}          overallSummary
 * @param {EmailAnalysis[]} analyses
 * @param {Object}          cfg
 */
function sendBriefingEmail(overallSummary, analyses, calendarEvents, cfg) {
  var me = Session.getActiveUser().getEmail();
  var subject = cfg.PERSONA_NAME + ' — ' + formatToday();

  var htmlBody = buildBriefingHTML(overallSummary, analyses, calendarEvents, cfg);
  var plainBody = buildBriefingPlainText(overallSummary, analyses, calendarEvents);

  GmailApp.sendEmail(me, subject, plainBody, {
    htmlBody: htmlBody,
    name: cfg.PERSONA_NAME,
  });
}

/**
 * Saves the briefing as a Gmail draft instead of sending it.
 */
function createBriefingDraft(overallSummary, analyses, calendarEvents, cfg) {
  var me = Session.getActiveUser().getEmail();
  var subject = cfg.PERSONA_NAME + ' — ' + formatToday() + ' (preview)';

  GmailApp.createDraft(me, subject,
    buildBriefingPlainText(overallSummary, analyses, calendarEvents), {
      htmlBody: buildBriefingHTML(overallSummary, analyses, calendarEvents, cfg),
      name: cfg.PERSONA_NAME,
    });
}

// ---------------------------------------------------------------------------
// Trigger management
// ---------------------------------------------------------------------------

/**
 * Installs a daily time-based trigger at BRIEFING_HOUR.
 * Run this once after deploying. Safe to run again — removes old triggers first.
 */
function installTrigger() {
  removeTrigger(); // clean up any existing triggers

  var cfg = getConfig();
  ScriptApp.newTrigger('runBriefing')
    .timeBased()
    .everyDays(1)
    .atHour(cfg.BRIEFING_HOUR)
    .create();

  Logger.log('Trigger installed: runBriefing will run daily at ' + cfg.BRIEFING_HOUR + ':00.');
}

/**
 * Removes all time-based triggers for this project.
 */
function removeTrigger() {
  var triggers = ScriptApp.getProjectTriggers();
  var removed = 0;
  for (var i = 0; i < triggers.length; i++) {
    if (triggers[i].getHandlerFunction() === 'runBriefing') {
      ScriptApp.deleteTrigger(triggers[i]);
      removed++;
    }
  }
  if (removed > 0) Logger.log('Removed ' + removed + ' existing trigger(s).');
}
