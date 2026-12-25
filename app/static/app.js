"use strict";
/* Mail Agent UI - plain JavaScript, no build step. All dynamic text is inserted with textContent. */

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const state = { me: null, settings: null, pollTimer: null, currentRun: null };

async function api(path, options = {}) {
  const opts = { credentials: "same-origin", headers: { "X-Requested-With": "aurora" }, ...options };
  if (opts.body && typeof opts.body !== "string") {
    opts.body = JSON.stringify(opts.body);
    opts.headers["Content-Type"] = "application/json";
  }
  const resp = await fetch(path, opts);
  if (resp.status === 401) { showLogin(); throw new Error("Not signed in"); }
  let data = null;
  try { data = await resp.json(); } catch (e) { /* no body */ }
  if (!resp.ok) {
    let detail = data && data.detail;
    if (Array.isArray(detail)) detail = detail.map((d) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("; ");
    throw new Error(detail || `Request failed (${resp.status})`);
  }
  return data;
}

function toast(message, isError = false) {
  const el = $("#toast");
  el.textContent = message;
  el.className = "toast" + (isError ? " error" : "");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => el.classList.add("hidden"), 5000);
}

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function show(id, visible = true) { $("#" + id).classList.toggle("hidden", !visible); }
function formatTime(iso) { return iso ? new Date(iso).toLocaleString() : ""; }

/* ------------------------------------------------------------------ navigation */
function showLogin() {
  show("app-layout", false);
  show("sidebar-toggle", false);
  show("login");
  const err = new URLSearchParams(location.search).get("error");
  if (err) { $("#login-error").textContent = err; show("login-error"); }
}

function showApp() {
  show("login", false);
  show("app-layout");
}

function selectTab(name) {
  $$("#tabs .nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  ["briefing", "history", "settings", "model", "account"].forEach((id) => show(id, id === name));
  if (name === "history") loadHistory();
  if (name === "settings") loadSettings();
  if (name === "model") loadModel();
  /* close sidebar on mobile after navigation */
  closeSidebar();
}

function toggleSidebar() {
  const sidebar = $("#sidebar");
  const main = $(".main");
  const isOpen = sidebar.classList.toggle("open");
  main.classList.toggle("has-sidebar-open", isOpen);
}

function closeSidebar() {
  const sidebar = $("#sidebar");
  const main = $(".main");
  sidebar.classList.remove("open");
  main.classList.remove("has-sidebar-open");
}

/* ------------------------------------------------------------------ running briefings */
function renderRun(run) {
  show("run-card");
  $("#run-title").textContent = `Run #${run.id} - ${run.mode}`;
  const pill = $("#run-status");
  pill.textContent = run.status;
  pill.className = "pill " + run.status;
  const list = $("#run-events");
  list.replaceChildren(...(run.events || []).map((e) => el("li", e.text)));
  const err = $("#run-error");
  err.textContent = run.error_message || "";
  err.classList.toggle("hidden", !run.error_message);
  const stats = $("#run-stats");
  stats.replaceChildren();
  if (run.status === "succeeded") {
    [["Emails", run.emails_fetched], ["LLM calls", run.llm_calls], ["Skipped locally", run.local_skips],
     ["Failed analyses", run.errors], ["Repair rounds", run.repair_rounds]].forEach(([k, v]) => {
      const box = el("div");
      box.append(el("div", k, "k"), el("div", String(v), "v"));
      stats.append(box);
    });
    $("#preview").src = `/api/runs/${run.id}/briefing.html`;
    show("preview-card");
  }
}

async function pollRun(runId) {
  clearTimeout(state.pollTimer);
  try {
    const run = await api(`/api/runs/${runId}`);
    renderRun(run);
    if (run.status === "queued" || run.status === "running") {
      state.pollTimer = setTimeout(() => pollRun(runId), 1500);
    } else {
      setRunButtons(false);
    }
  } catch (e) {
    setRunButtons(false);
  }
}

function setRunButtons(disabled) { $$("[data-run]").forEach((b) => { b.disabled = disabled; }); }

async function startRun(mode) {
  setRunButtons(true);
  show("preview-card", false);
  try {
    const res = await api("/api/runs", { method: "POST", body: { mode } });
    state.currentRun = res.run_id;
    pollRun(res.run_id);
  } catch (e) {
    toast(e.message, true);
    setRunButtons(false);
  }
}

/* ------------------------------------------------------------------ history */
async function loadHistory() {
  const runs = await api("/api/runs");
  const body = $("#runs-table tbody");
  body.replaceChildren();
  show("runs-empty", runs.length === 0);
  runs.forEach((r) => {
    const tr = el("tr", null, "clickable");
    tr.tabIndex = 0;
    [String(r.id), formatTime(r.created_at), `${r.mode} (${r.trigger})`, r.status, String(r.emails_fetched),
     String(r.llm_calls), String(r.local_skips)].forEach((t) => tr.append(el("td", t)));
    const open = () => openRunDetail(r.id);
    tr.addEventListener("click", open);
    tr.addEventListener("keydown", (ev) => { if (ev.key === "Enter") open(); });
    body.append(tr);
  });
}

async function openRunDetail(id) {
  const run = await api(`/api/runs/${id}`);
  show("history-detail");
  $("#hd-title").textContent = `Run #${run.id} - ${run.status} - ${run.window || ""}`;
  $("#hd-overview").textContent = run.error_message || run.overview || "";
  const body = $("#hd-table tbody");
  body.replaceChildren();
  run.analyses.forEach((a) => {
    const tr = el("tr");
    const subject = el("td");
    if (a.gmail_url && a.gmail_url.startsWith("https://mail.google.com/")) {
      const link = el("a", a.subject || "(no subject)");
      link.href = a.gmail_url; link.target = "_blank"; link.rel = "noopener noreferrer";
      subject.append(link);
    } else { subject.textContent = a.subject; }
    tr.append(subject, el("td", a.sender), el("td", a.error ? "error" : a.category), el("td", a.owner),
              el("td", a.source === "local_model" ? `local model (${Math.round((a.confidence || 0) * 100)}%)` : a.source));
    body.append(tr);
  });
  const frame = $("#hd-preview");
  if (run.has_briefing) { frame.src = `/api/runs/${run.id}/briefing.html`; frame.classList.remove("hidden"); }
  else { frame.removeAttribute("src"); frame.classList.add("hidden"); }
  $("#history-detail").scrollIntoView({ behavior: "smooth" });
}

/* ------------------------------------------------------------------ settings */
const NUMERIC = ["hours_back", "max_lookback_hours", "max_emails", "max_body_chars", "sent_context_days",
                 "sent_context_max", "briefing_hour", "max_workers"];

function fillSettings(s) {
  state.settings = s;
  const form = $("#settings-form");
  const sel = form.elements.provider;
  sel.replaceChildren(...s.providers.map((p) => { const o = el("option", p); o.value = p; return o; }));
  sel.value = s.provider;
  ["model", "persona_name", "timezone", "gmail_search", "augur_status_url"].forEach((k) => { form.elements[k].value = s[k] || ""; });
  NUMERIC.forEach((k) => { form.elements[k].value = s[k]; });
  form.elements.requests_per_minute.value = s.requests_per_minute || "";
  form.elements.schedule_enabled.checked = s.schedule_enabled;
  form.elements.priority_contacts.value = (s.priority_contacts || []).join("\n");
  form.elements.api_key.value = "";
  form.elements.model.placeholder = s.default_model || "provider default";
  updateKeyHint();
}

function updateKeyHint() {
  const s = state.settings, p = $("#settings-form").elements.provider.value;
  let hint = "No key stored for this provider.";
  if (s.has_key[p]) hint = "A key is stored (encrypted). Paste a new one to replace it.";
  else if (s.server_key_available[p]) hint = "No personal key stored; the server's shared key will be used.";
  $("#key-hint").textContent = hint;
}

async function loadSettings() { fillSettings(await api("/api/settings")); }

async function saveSettings(ev) {
  ev.preventDefault();
  const f = $("#settings-form").elements;
  const body = {
    provider: f.provider.value, model: f.model.value, persona_name: f.persona_name.value,
    timezone: f.timezone.value || null, gmail_search: f.gmail_search.value, augur_status_url: f.augur_status_url.value,
    schedule_enabled: f.schedule_enabled.checked,
    priority_contacts: f.priority_contacts.value.split(/[\n,]+/).map((x) => x.trim()).filter(Boolean),
    requests_per_minute: f.requests_per_minute.value ? Number(f.requests_per_minute.value) : null,
  };
  NUMERIC.forEach((k) => { body[k] = Number(f[k].value); });
  if (f.api_key.value.trim()) body.api_key = f.api_key.value.trim();
  try {
    fillSettings(await api("/api/settings", { method: "PUT", body }));
    toast("Settings saved");
  } catch (e) { toast(e.message, true); }
}

/* ------------------------------------------------------------------ local model */
async function loadModel() {
  const [st, s] = await Promise.all([api("/api/ml/status"), api("/api/settings")]);
  state.settings = s;
  const f = $("#model-form").elements;
  f.collect_training_data.checked = s.collect_training_data;
  f.use_local_triage.checked = s.use_local_triage;
  f.local_triage_threshold.value = s.local_triage_threshold;
  const box = $("#model-status");
  box.replaceChildren();
  const add = (k, v) => { const d = el("div"); d.append(el("div", k, "k"), el("div", String(v), "v")); box.append(d); };
  add("Training examples", `${st.examples} / ${st.min_examples} needed`);
  add("Collecting data", st.collecting ? "on" : "off");
  if (st.model) {
    add("Model accuracy", `${Math.round((st.model.metrics.accuracy || 0) * 100)}%`);
    add("Safe to auto-skip", st.model.auto_skip_safe ? "yes" : "no");
    add("Trained", formatTime(st.model.trained_at));
  } else { add("Model", "not trained"); }
}

async function saveModelSettings(ev) {
  ev.preventDefault();
  const f = $("#model-form").elements;
  try {
    await api("/api/settings", { method: "PUT", body: {
      collect_training_data: f.collect_training_data.checked, use_local_triage: f.use_local_triage.checked,
      local_triage_threshold: Number(f.local_triage_threshold.value) } });
    toast("Saved");
    loadModel();
  } catch (e) { toast(e.message, true); }
}

async function trainModel() {
  const btn = $("#train-btn");
  btn.disabled = true;
  try {
    const res = await api("/api/ml/train", { method: "POST" });
    const out = $("#train-result");
    out.textContent = JSON.stringify({ n_train: res.n_train, n_val: res.n_val, auto_skip_safe: res.auto_skip_safe,
                                       skip_threshold: res.skip_threshold, metrics: res.metrics }, null, 2);
    show("train-result");
    toast("Model trained");
    loadModel();
  } catch (e) { toast(e.message, true); } finally { btn.disabled = false; }
}

/* ------------------------------------------------------------------ account */
async function logout() {
  await api("/auth/logout", { method: "POST" });
  location.href = "/";
}

async function deleteAccount() {
  if (!confirm("Delete all your Mail Agent data and disconnect Google? This cannot be undone.")) return;
  try {
    await api("/api/account", { method: "DELETE" });
    location.href = "/";
  } catch (e) { toast(e.message, true); }
}

/* ------------------------------------------------------------------ boot */
async function boot() {
  $$("#tabs .nav-item").forEach((b) => b.addEventListener("click", () => selectTab(b.dataset.tab)));
  $$("[data-run]").forEach((b) => b.addEventListener("click", () => startRun(b.dataset.run)));
  $("#settings-form").addEventListener("submit", saveSettings);
  $("#settings-form").elements.provider.addEventListener("change", updateKeyHint);
  $("#model-form").addEventListener("submit", saveModelSettings);
  $("#train-btn").addEventListener("click", trainModel);
  $("#delete-model-btn").addEventListener("click", async () => {
    try { await api("/api/ml/model", { method: "DELETE" }); toast("Model deleted"); loadModel(); }
    catch (e) { toast(e.message, true); }
  });
  $("#logout-btn").addEventListener("click", logout);
  $("#delete-account-btn").addEventListener("click", deleteAccount);
  $("#sidebar-toggle").addEventListener("click", toggleSidebar);

  /* close sidebar when clicking the overlay on mobile */
  $(".main").addEventListener("click", (e) => {
    if (e.target.classList.contains("has-sidebar-open")) closeSidebar();
  });

  try {
    state.me = await api("/api/me");
  } catch (e) { return; }
  showApp();
  const email = state.me.email;
  $("#who-email").textContent = email;
  $("#who-avatar").textContent = email.charAt(0).toUpperCase();
  $("#account-info").textContent = `Signed in as ${email} (time zone ${state.me.timezone}).`;
  selectTab("briefing");
  const runs = await api("/api/runs?limit=1");
  if (runs.length) {
    state.currentRun = runs[0].id;
    pollRun(runs[0].id);
  }
}

boot();