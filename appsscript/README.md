# Mail Agent - Google Apps Script edition

The same morning-briefing agent, running **entirely inside your Google account** with no server, no hosting and no cost beyond your AI provider (Gemini has a free tier). Apps Script runs the code on Google's infrastructure on a daily trigger; it reads Gmail and Calendar with your own permissions and e-mails you the briefing.

This folder is **independent of the Python app** in the parent directory. Apps Script can only run JavaScript, so Python, FastAPI, LangGraph and PyTorch cannot run here. The two editions share the same design and prompts; each deploys on its own.

| | Apps Script edition (this folder) | Python edition (`../app`) |
|---|---|---|
| Hosting | Google (nothing to host) | Your machine, Docker, or Cloud Run |
| Cost | Free (plus AI provider) | Free locally; hosting may cost |
| Users | One (the script owner) | Many (Google sign-in) |
| UI | Gmail only (the briefing e-mail) | Web dashboard, history, settings |
| Agent workflow | Pipeline in `agent.gs` + critic → repair loop | LangGraph graph, same loop |
| Local PyTorch triage | No | Yes (optional) |
| Parallel AI calls | No (sequential) | Yes |
| Storage | Script Properties (`LAST_RUN_EPOCH`) | SQL database |

## What it does

Collects inbox threads since the last successful briefing → analyses each with your chosen AI (category, summary, **who owes the next step**, proposed reply) → writes an executive overview using your calendar → a rule-based critic reviews the result and sends failures back for one stricter retry → e-mails you one HTML briefing: today's schedule, overview, *Requires Your Attention*, *Waiting on Others*, *Worth Reading*, a skipped count, and *Could Not Analyze* for anything that still failed. Skipped threads get the Gmail label `Aurora/Skipped`. Proposed replies are `mailto:` drafts - Mail Agent never sends replies for you.

## Deploy (about 5 minutes)

### Option A - Apps Script editor (no tools needed)

1. Go to <https://script.google.com> → **New project**, name it *Mail Agent*.
2. **Project Settings** → tick *Show "appsscript.json" manifest file in editor*. Replace its contents with `src/appsscript.json` (change `timeZone` to yours, e.g. `Europe/Bucharest`).
3. Add every file from `src/` as a script file with the same name (File **+** → Script, paste the contents). Include the four files under `src/providers/` - name them `claude`, `openai`, `gemini`, `grok`.
4. Open `setup.gs`, paste your key into `GEMINI_KEY` (free at <https://aistudio.google.com>), choose `setupProperties` in the function dropdown and click **Run**. Approve the permissions (for "Google hasn't verified this app": *Advanced → Go to Mail Agent → Allow* - normal for personal scripts).
5. **Remove the key from `setup.gs`** once it has run - it now lives in *Project Settings → Script Properties*.
6. Run **`previewBriefing`** - it saves the briefing as a **Gmail draft** (nothing is sent). Check *Drafts* and the execution log.
7. Run **`installTrigger`** - the briefing now arrives daily at `BRIEFING_HOUR` (default 7, in the manifest's time zone).

### Option B - clasp (files from git)

```bash
npm install -g @google/clasp
clasp login
cd appsscript
clasp create --type standalone --title "Mail Agent" --rootDir src   # creates .clasp.json (git-ignored)
clasp push                                                      # answer Yes if asked to overwrite the manifest
clasp open                                                      # then do steps 4-7 above
```

You also need the **Google Apps Script API** switched on at <https://script.google.com/home/usersettings> for clasp to work. (`.clasp.json.example` shows the file clasp generates.)

> These deployment steps were **not executed** while building this repository - there was no Google account or clasp login available. The code itself is tested (below); do the first run yourself and read the execution log.

## Functions you can run

| Function | What it does |
|---|---|
| `setupProperties()` | One-time: stores provider and API key in Script Properties |
| `previewBriefing()` | Last 4 h, max 5 emails → saves the briefing as a **draft**; no e-mail sent, no labels, watermark untouched |
| `testBriefing()` | Same window, but **sends** the briefing (watermark untouched) |
| `runBriefing()` | The real run: everything since the last successful run; sends, labels, advances the watermark |
| `installTrigger()` / `removeTrigger()` | Create / delete the daily trigger |

## Configuration

Defaults live in `CONFIG` in `config.gs`; **Script Properties** (Project Settings) override them.

| Property | Default | Notes |
|---|---|---|
| `AI_PROVIDER` | `claude` in code (`setupProperties` sets `gemini`) | `claude`, `openai`, `gemini`, `grok` |
| `AI_MODEL` | provider default | `claude-haiku-4-5`, `gpt-4o`, `gemini-3.5-flash-lite`, `grok-3` |
| `CLAUDE_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `GROK_API_KEY` | - | or the generic `AI_API_KEY` |
| `HOURS_BACK` | 20 | first run only |
| `MAX_LOOKBACK_HOURS` | 96 | hard cap on the scan window |
| `MAX_EMAILS` | 25 | safe default for Gemini's free tier (8 s gap) within Apps Script's ~6 min limit |
| `MAX_BODY_CHARS` | 2000 | now settable here (was code-only) |
| `SENT_CONTEXT_DAYS` / `SENT_CONTEXT_MAX` | 5 / 40 | `0` days disables sent-mail context |
| `PRIORITY_CONTACTS` | none | comma-separated addresses, or `@domain.com` for a whole domain |
| `BRIEFING_HOUR` | 7 | re-run `installTrigger()` after changing |
| `PERSONA_NAME` | `Aurora` | also used to recognise (and ignore) its own briefings |
| `GMAIL_SEARCH` | none | full query override - **replaces the time window** |
| `AUGUR_STATUS_URL` | none | optional status block for the author's Augur forecaster |
| `LAST_RUN_EPOCH` | set automatically | delete it to re-scan `HOURS_BACK` on the next run |

## What changed from the original `.gs` files

Same structure and file names; the following were fixed or added (all covered by tests):

| Original behaviour | Now |
|---|---|
| A failed analysis became an ordinary *skip*, was counted under "Skipped" and **labelled `Aurora/Skipped`** | Flagged as an error: shown under *Could Not Analyze*, never labelled, retried once |
| Verification only patched text | A critic → **repair loop**: failed analyses are re-run (temperature 0, "valid JSON only"), then the overview is regenerated |
| `testBriefing` skipped the self-filter and priority ordering (and was documented as sending nothing) | `runBriefing`, `testBriefing` and the new `previewBriefing` share one pipeline |
| Priority contacts matched by substring in both directions | Exact address, or `@domain` |
| Recipient role searched the raw header for your address | Exact address parsing |
| Gemini key in the request URL; retries for Gemini only | Key in a header; retries (429/5xx/network, `Retry-After`) for every provider; key redacted from errors |
| No guard against instructions inside e-mails | E-mail text is delimited, delimiter look-alikes neutralised, prompt declares it untrusted data |
| URLs placed into HTML unescaped | Gmail, Meet and reply links are escaped |
| Drafts could be treated as the latest message | Drafts ignored |
| Gmail links hard-wired to `/u/0/` | `authuser=<your address>` |
| `MAX_BODY_CHARS` editable only in code | Script Property |
| OpenAI/Gemini JSON mode unused | JSON mode requested where supported; newer OpenAI models use `max_completion_tokens`; Gemini 2.5 Flash disables `thinkingBudget` while Gemini 3.5 Flash-Lite defaults to minimal thinking |

## Limits to know about

* **Run time.** Apps Script enforces a per-execution time limit (on the order of 6 minutes for consumer accounts at the time of writing - check Google's current quota page). Calls are sequential, and Gemini's free tier needs an 8 s gap, so 40 emails can approach the limit. Lower `MAX_EMAILS`, or use a paid provider (0.4 s gap).
* **Daily quotas** apply to mail reads, sends and external requests.
* **One user.** The script runs as you; there is no multi-user mode.
* **Privacy.** E-mail text (up to `MAX_BODY_CHARS` per message), thread context, your recent sent-mail snippets and calendar titles are sent to the AI provider you choose.
* `GMAIL_SEARCH` is a full override that ignores the time window (kept from the original); the Python edition *adds* terms to the window query instead.
* Prompt injection cannot be eliminated; the model only returns text and replies are drafts you send yourself.

## Tests

```bash
cd appsscript
node --test tests/aurora.test.js      # or: npm test      (Node 18+, no dependencies)
```

The 29 tests load the real `src/*.gs` files into a Node `vm` context and replace Google's services (`GmailApp`, `CalendarApp`, `UrlFetchApp`, `PropertiesService`, `ScriptApp`, ...) with in-memory stand-ins. They cover: every file compiles and the manifest is valid; exact priority/recipient matching; scan window and watermark; retry/back-off/`Retry-After`/key redaction; the four provider request shapes (Gemini key in header); failed-analysis handling; prompt-injection delimiting; the repair loop (repaired, and persistent failure); critic rules; HTML escaping; section rendering; labelling; draft handling; and the three entry points end-to-end (watermark advanced only for a full, sent run; preview creates only a draft; empty inbox; config errors; trigger management; Augur block).

**What this does not prove:** that Google's real services behave exactly like the stand-ins, or that the real AI APIs return what the stand-ins return. Run `previewBriefing()` first on your own account.

## Origin and attribution

These files are derived from the open-source **Aurora** Apps Script project by Eloquentix (<https://eloquentix.com>), published under the MIT License. The original `LICENSE` file is not included in this repository at the maintainer's request, but the MIT License requires that copies or substantial portions of the original software keep its copyright and permission notice - **keep this attribution (or restore the license file) if you redistribute this folder.**
