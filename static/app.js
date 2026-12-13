const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const STATUS_COLORS = { Saved: "#3fb6f2", Applied: "#1d3fa6", Interview: "#d99a14", Offer: "#16a34a", Rejected: "#94a3b8" };
const LOGO_COLORS = [
  "linear-gradient(135deg,#8fdcff,#2a8fe0 50%,#1d3fa6)", "linear-gradient(135deg,#5b7be0,#1d3fa6 50%,#0f2460)",
  "linear-gradient(135deg,#fff1b8,#e8b93e 50%,#b8861b)", "linear-gradient(135deg,#b9e7ff,#3fb6f2 50%,#1f86c9)",
  "linear-gradient(135deg,#86efac,#16a34a 50%,#14532d)", "linear-gradient(135deg,#c4b5fd,#6d5ae6 50%,#3b2a9e)",
];
let resumeText = "";
let STATUSES = Object.keys(STATUS_COLORS);
let apps = [];

// ---------- helpers ----------
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function scoreColor(v) {
  if (v >= 70) return "#16a34a";
  if (v >= 50) return "#1d3fa6";
  if (v >= 25) return "#d99a14";
  return "#dc2626";
}
async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || "Something went wrong.");
  return data;
}
function toast(msg, error = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (error ? " error" : "");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.add("hidden"), error ? 6000 : 3000);
}
function loading(on, text = "Working…") {
  $("#loader").classList.toggle("hidden", !on);
  $("#loader-text").textContent = text;
}
async function busy(text, fn) {
  loading(true, text);
  try { return await fn(); }
  catch (e) { toast(e.message, true); }
  finally { loading(false); }
}
function md(text) {
  // Small, safe Markdown renderer: headings, bullets, bold, italics.
  const lines = esc(text).split(/\r?\n/);
  let out = "", inList = false;
  const inline = s => s.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/(^|\W)\*(?!\s)(.+?)\*(?=\W|$)/g, "$1<i>$2</i>");
  for (const line of lines) {
    const bullet = line.match(/^\s*[-*•]\s+(.*)/);
    if (bullet) { if (!inList) { out += "<ul>"; inList = true; } out += `<li>${inline(bullet[1])}</li>`; continue; }
    if (inList) { out += "</ul>"; inList = false; }
    const h = line.match(/^(#{1,3})\s+(.*)/);
    if (h) out += `<h${h[1].length}>${inline(h[2])}</h${h[1].length}>`;
    else if (line.trim()) out += `<p>${inline(line)}</p>`;
  }
  return out + (inList ? "</ul>" : "");
}
function download(name, content, type) {
  const blob = new Blob([content], { type });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
function wordDoc(title, bodyHtml) {
  return `<html xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:w="urn:schemas-microsoft-com:office:word"><head><meta charset="utf-8"><title>${esc(title)}</title>
<style>body{font-family:Calibri,Arial,sans-serif;font-size:11pt;line-height:1.4}h1{font-size:20pt;color:#0d4f86;margin:0}h2{font-size:12pt;color:#1f7cc0;text-transform:uppercase;border-bottom:1px solid #a6d8f7;margin-top:14pt}h3{font-size:11pt}</style></head><body>${bodyHtml}</body></html>`;
}
function fileBase(app) {
  return [app.company, app.title].filter(Boolean).join(" - ").replace(/[\\/:*?"<>|]/g, "").slice(0, 80) || "job";
}

// ---------- navigation ----------
function show(view) {
  $$(".nav-item[data-view]").forEach(t => t.classList.toggle("active", t.dataset.view === view));
  $$(".view").forEach(v => v.classList.toggle("active", v.id === "view-" + view));
  if (view === "dashboard") loadDashboard();
  if (view === "contacts") loadContacts();
  if (view === "memory") loadMemory();
  if (view === "resume") loadAts();
  window.scrollTo({ top: 0, behavior: "smooth" });
}
$$(".nav-item[data-view]").forEach(t => t.addEventListener("click", () => show(t.dataset.view)));
$("#avatar").addEventListener("click", () => show("resume"));
$("#status-nav").addEventListener("click", e => {
  const item = e.target.closest("[data-status]");
  if (!item) return;
  $("#filter-status").value = item.dataset.status;
  if (!$("#view-dashboard").classList.contains("active")) show("dashboard"); else renderApps();
});

function resumeName(text) {
  const first = (text || "").split(/\r?\n/).map(l => l.replace(/[#*]/g, "").trim()).find(Boolean) || "";
  const name = first.split(/[|·,•–-]/)[0].trim();
  return name && name.length <= 40 && !/\d|@/.test(name) && name.split(/\s+/).length <= 4 ? name : "";
}
function initials(name) {
  return name ? name.split(/\s+/).map(w => w[0]).slice(0, 2).join("").toUpperCase() : "JP";
}
function renderProfile() {
  const name = resumeName(resumeText);
  $("#hero-hello").textContent = name ? `Hi, ${name.split(/\s+/)[0]}!` : "Hi there!";
  $("#hero-date").textContent = "📅 " + new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
  $("#avatar").textContent = $("#profile-avatar").textContent = initials(name);
  $("#profile-name").textContent = name || "Your profile";
  $("#profile-sub").textContent = resumeText ? "Resume saved ✓" : "Add your resume to begin";
}
document.addEventListener("click", e => { const g = e.target.closest("[data-goto]"); if (g) show(g.dataset.goto); });

// ---------- dashboard ----------
async function loadDashboard() {
  try {
    const [stats, list] = await Promise.all([api("/api/stats"), api("/api/applications")]);
    apps = list;
    STATUSES = stats.statuses;
    renderStats(stats);
    renderApps();
    updateContactsCount();
  } catch (e) { toast(e.message, true); }
}

function renderStats(s) {
  $("#k-total").textContent = s.total;
  $("#k-sent").textContent = s.sent;
  $("#k-interviews").textContent = s.by_status.Interview + s.by_status.Offer;
  $("#k-rate").textContent = s.interview_rate == null ? "Interviews" : `Interviews · ${s.interview_rate}% rate`;
  $("#k-offers").textContent = s.by_status.Offer;
  $("#k-fit").textContent = s.avg_fit == null ? "–" : s.avg_fit + "%";
  $("#k-chance").textContent = s.avg_chance == null ? "–" : s.avg_chance + "%";
  $("#fit-bar").style.width = (s.avg_fit || 0) + "%";
  $("#chance-bar").style.width = (s.avg_chance || 0) + "%";

  const steps = [
    [!!resumeText, "Resume added"],
    [s.total > 0, "First job analysed"],
    [apps.some(a => a.has_documents), "Tailored CV created"],
    [s.sent > 0, "First application sent"],
    [s.by_status.Interview + s.by_status.Offer > 0, "Interview landed"],
  ];
  $("#checklist").innerHTML = steps.map(([done, label]) => `<li class="${done ? "done" : ""}">${label}</li>`).join("");

  $("#status-nav").innerHTML = STATUSES.map(st =>
    `<button class="nav-item" data-status="${st}" style="--c:${STATUS_COLORS[st]}"><span class="dot"></span>${st}<span class="count">${s.by_status[st]}</span></button>`).join("");

  const total = s.total || 1;
  $("#pipeline").innerHTML = s.total
    ? STATUSES.filter(st => s.by_status[st]).map(st =>
        `<div style="width:${100 * s.by_status[st] / total}%;background:${STATUS_COLORS[st]}" title="${st}: ${s.by_status[st]}">${s.by_status[st]}</div>`).join("")
    : "";
  $("#pipeline-legend").innerHTML = STATUSES.map(st =>
    `<span><i style="background:${STATUS_COLORS[st]}"></i>${st}<b>${s.by_status[st]}</b></span>`).join("");

  const max = Math.max(1, ...s.weeks.map(w => w.count));
  $("#weeks").innerHTML = s.weeks.map(w => {
    const d = new Date(w.week + "T00:00");
    const label = d.toLocaleDateString(undefined, { day: "numeric", month: "short" });
    return `<div class="wk"><span class="n">${w.count || ""}</span><div class="bar" style="height:${(w.count / max) * 100}%"></div><span class="lbl">${label}</span></div>`;
  }).join("");

  const sel = $("#filter-status");
  if (sel.options.length === 1) STATUSES.forEach(st => sel.add(new Option(st, st)));
}

function scoreBlock(label, v) {
  return `<div><label>${label}<b>${v == null ? "–" : v + "%"}</b></label><div class="mini-bar"><i style="width:${v || 0}%;background:${scoreColor(v || 0)}"></i></div></div>`;
}
function logoColor(text) {
  let h = 0;
  for (const c of text || "?") h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return LOGO_COLORS[h % LOGO_COLORS.length];
}
function ago(ts) {
  const days = Math.floor((Date.now() / 1000 - ts) / 86400);
  return days <= 0 ? "Added today" : days === 1 ? "Added yesterday" : `Added ${days} days ago`;
}
function statusSelect(app) {
  return `<select class="status-select" data-id="${app.id}" style="--c:${STATUS_COLORS[app.status]}">` +
    STATUSES.map(st => `<option ${st === app.status ? "selected" : ""}>${st}</option>`).join("") + "</select>";
}

function renderApps() {
  const q = $("#search").value.trim().toLowerCase();
  const st = $("#filter-status").value;
  const rows = apps.filter(a => (!st || a.status === st) &&
    (!q || (a.title + " " + a.company).toLowerCase().includes(q)));
  $("#apps-count").textContent = rows.length;
  $("#apps-grid").innerHTML = rows.map(a => `
    <article class="job" style="--c:${STATUS_COLORS[a.status]}">
      <div class="job-top" data-open="${a.id}">
        <div class="job-logo" style="background:${logoColor(a.company || a.title)}">${esc((a.company || a.title || "?").trim()[0] || "?").toUpperCase()}</div>
        <div>
          <div class="job-title">${esc(a.title || "Untitled role")}</div>
          <div class="job-co">${esc([a.company, a.location].filter(Boolean).join(" · ") || "Company not given")}</div>
        </div>
        <div class="job-actions">
          ${a.url ? `<a class="icon-btn" href="${esc(a.url)}" target="_blank" rel="noopener" title="Open job link">🔗</a>` : ""}
          <button class="icon-btn" data-delete="${a.id}" title="Delete">🗑️</button>
        </div>
      </div>
      <div class="job-tags">
        ${a.has_documents ? '<span class="tag">📝 CV & letter ready</span>' : '<span class="tag">No CV yet</span>'}
        ${a.applied_on ? `<span class="tag">📅 Applied ${esc(a.applied_on)}</span>` : ""}
        ${a.notes ? `<span class="tag" title="${esc(a.notes)}">🗒️ Note</span>` : ""}
        ${a.contacts?.length ? `<span class="tag" title="${esc(a.contacts.map(c => c.value).join(", "))}">📇 ${a.contacts.length} contact${a.contacts.length > 1 ? "s" : ""}</span>` : ""}
        ${a.contacted_on ? `<span class="tag">✅ Contacted</span>` : ""}
      </div>
      <div class="job-scores">${scoreBlock("Resume fit", a.fit_score)}${scoreBlock("Interview chance", a.interview_chance)}</div>
      <div class="job-foot"><span>${ago(a.created_at)}</span>${statusSelect(a)}</div>
    </article>`).join("");
  $("#apps-empty").classList.toggle("hidden", rows.length > 0);
  $("#apps-empty").textContent = apps.length ? "No applications match this filter." : "No jobs yet. Time to power up ⚡";
}
$("#search").addEventListener("input", () => {
  if ($("#view-contacts").classList.contains("active")) return renderContacts();
  if (!$("#view-dashboard").classList.contains("active")) show("dashboard"); else renderApps();
});
$("#filter-status").addEventListener("change", renderApps);

$("#apps-grid").addEventListener("change", async e => {
  const sel = e.target.closest(".status-select");
  if (!sel) return;
  try {
    await api(`/api/applications/${sel.dataset.id}`, { method: "PATCH", body: { status: sel.value } });
    toast(`Moved to ${sel.value}`);
    loadDashboard();
  } catch (err) { toast(err.message, true); }
});
$("#apps-grid").addEventListener("click", async e => {
  const del = e.target.closest("[data-delete]");
  const open = e.target.closest("[data-open]");
  if (open && !del && !e.target.closest("a")) return openApp(open.dataset.open);
  if (del) {
    const app = apps.find(a => a.id == del.dataset.delete);
    if (!confirm(`Delete "${app?.title || "this job"}" from your tracker? This can't be undone.`)) return;
    try { await api(`/api/applications/${del.dataset.delete}`, { method: "DELETE" }); toast("Deleted"); loadDashboard(); }
    catch (err) { toast(err.message, true); }
  }
});

// ---------- analysis rendering (shared by the Analyze tab and the modal) ----------
function gauge(value, label) {
  return `<div class="gauge" style="--v:${value};--col:${scoreColor(value)}"><div><b>${value}%</b><span>${label}</span></div></div>`;
}
const DOC_LABELS = { draft: ["Draft", "st-grey"], awaiting_approval: ["Awaiting approval", "st-amber"], approved: ["Approved", "st-green"] };
function badge(map, key, prefix = "") {
  const [text, cls] = map[key] || ["–", "st-grey"];
  return `<span class="status-badge ${cls}">${prefix}${esc(text)}</span>`;
}
const listHtml = items => `<ul>${(items || []).map(i => `<li>${esc(i)}</li>`).join("")}</ul>`;
function reqTable(rows, title) {
  if (!rows?.length) return "";
  const icon = { met: "✅", partial: "◐", missing: "❌", unclear: "❔" };
  return `<h3>${title}</h3><table class="req-table"><tr><th>Requirement</th><th>Status</th><th>Evidence in your resume</th></tr>
    ${rows.map(r => `<tr class="req-${esc(r.status)}"><td>${esc(r.requirement)}</td><td>${icon[r.status] || ""} ${esc(r.status)}</td><td>${esc(r.evidence)}</td></tr>`).join("")}</table>`;
}
function germanyHtml(g) {
  if (!g) return "";
  const row = (k, v) => v && v !== "not stated" ? `<div><span>${k}</span><b>${esc(v)}</b></div>` : `<div><span>${k}</span><b class="muted">not stated</b></div>`;
  return `<div class="de-box"><h3>🇩🇪 Germany check</h3>
    <div class="de-grid">${row("Job language", g.job_language)}${row("German required", g.german_required)}${row("Your German", g.candidate_german)}
      ${row("English required", g.english_required)}${row("Your English", g.candidate_english)}</div>
    ${g.work_authorization_note ? `<p><b>Work authorisation:</b> ${esc(g.work_authorization_note)}</p>` : ""}
    ${g.degree_recognition_note ? `<p><b>Degree recognition:</b> ${esc(g.degree_recognition_note)}</p>` : ""}
    ${g.notes?.length ? listHtml(g.notes) : ""}</div>`;
}

function analysisHtml(app) {
  const a = app.analysis;
  if (!a) return "<p class='muted'>No analysis stored.</p>";
  const sub = (label, v) => v == null ? "" : `<div class="sub"><label>${label}<span>${v}%</span></label><div class="track"><i style="width:${v}%;background:${scoreColor(v)}"></i></div></div>`;
  const list = (cls, title, items) => `<div class="list-box ${cls}"><h3>${title}</h3><ul>${(items || []).map(i => `<li>${esc(i)}</li>`).join("")}</ul></div>`;
  const chip = (cls, text, max = 42) => `<span class="chip ${cls}" title="${esc(text)}">${esc(text.length > max ? text.slice(0, max - 1) + "…" : text)}</span>`;
  const k = a.keyword_analysis || {}, g = a.germany_market_assessment, st = a.cv_tailoring_strategy;
  const kwTotal = (k.present?.length || 0) + (k.missing?.length || 0);
  const missingMust = (a.must_have_requirements || []).filter(r => r.status === "missing");
  return `
    <div class="agent-head">${app.analysis_provider === "Anthropic"
        ? `<span class="agent-tag claude">Analysed by Claude</span><span class="muted">saved before the switch to OpenAI analysis</span>`
        : `<span class="agent-tag openai">OpenAI · ${esc(app.analysis_model || "gpt-6.2-sol")}</span>`}
      ${app.memory_used?.length ? `<span class="muted"> · ${app.memory_used.length} approved fact${app.memory_used.length > 1 ? "s" : ""} used</span>` : ""}</div>
    <div class="result-head">
      ${gauge(a.fit_score, "resume fit")}
      ${gauge(a.interview_chance, "interview chance")}
      <div class="result-title">
        <h2>${esc(a.job_title || "Role")}</h2>
        <div class="company">${esc([a.company, a.location].filter(Boolean).join(" · "))} &nbsp;<span class="pill" style="background:${scoreColor(a.interview_chance)}">${esc(a.chance_label)} chance</span>
          ${a.confidence_level ? `<span class="pill conf">${esc(a.confidence_level)} confidence</span>` : ""}</div>
      </div>
    </div>
    <div class="subscores">
      ${sub("ATS keywords", a.ats_keyword_score)}${sub("Must-have coverage", a.requirement_coverage_score)}${sub("Skills", a.skill_match)}
      ${sub("Experience", a.experience_match)}${sub("Seniority", a.seniority_match_score)}${sub("Education", a.education_match)}
    </div>
    <div class="compact-grid">
      <div class="cbox"><h4>📌 Requirements</h4>${reqBar(a.must_have_requirements, "Must-have")}${reqBar(a.preferred_requirements, "Nice-to-have")}
        <div class="req-legend"><span><i class="met"></i>met</span><span><i class="part"></i>partly</span><span><i class="miss"></i>missing</span></div>
        ${missingMust.length ? `<div class="chips tight">${missingMust.map(r => chip("miss", "❌ " + r.requirement)).join("")}</div>` : ""}</div>
      <div class="cbox"><h4>🤖 ATS keywords ${kwTotal ? `<b style="color:${scoreColor(100 * k.present.length / kwTotal)}">${k.present.length}/${kwTotal}</b> <span class="muted">in your resume</span>` : ""}</h4>
        ${kwTotal ? `<div class="kw-meter">${k.present.map(x => `<i class="ok" title="${esc(x)}"></i>`).join("")}${k.missing.map(x => `<i class="miss" title="${esc(x)}"></i>`).join("")}</div>` : ""}
        <div class="chips tight">${(k.present || []).map(x => chip("ok", x, 30)).join("")}${(k.missing || []).map(x => chip("miss", x, 30)).join("")}</div>
        ${k.rephrase?.length ? `<p class="mini-label">Use the ad's wording:</p><div class="chips tight">${k.rephrase.map(r => `<span class="chip kw" title="Your resume: ${esc(r.resume_term)}">${esc(r.job_term)}</span>`).join("")}</div>` : ""}</div>
    </div>
    <div class="facts-line">
      ${st ? `<span>🎯 <b>${esc(st.target_title)}</b></span><span>📝 CV in <b>${esc(st.document_language)}</b></span>` : ""}
      ${g ? `<span>🇩🇪 German needed: <b>${esc(g.german_required || "not stated")}</b> · yours <b>${esc((g.candidate_german || "–").split(",")[0])}</b></span>` : ""}
    </div>
    <details class="full-report"><summary>Full report (reasons, evidence, strengths, gaps, CV strategy)</summary>
      <div class="verdict">${esc(a.verdict)}</div>
      ${a.interview_chance_reasoning ? `<p class="reasoning"><b>Why this interview estimate:</b> ${esc(a.interview_chance_reasoning)}</p>` : ""}
      ${reqTable(a.must_have_requirements, "📌 Must-have requirements")}
      ${reqTable(a.preferred_requirements, "➕ Nice-to-have requirements")}
      <h3>✅ Skills you match</h3>
      <div class="chips">${a.matched_skills.map(s => `<span class="chip ok">${esc(s)}</span>`).join("") || "<span class='muted'>None found</span>"}</div>
      ${a.partially_matched_skills?.length ? `<h3>◐ Partly shown</h3><div class="chips">${a.partially_matched_skills.map(s => `<span class="chip part">${esc(s)}</span>`).join("")}</div>` : ""}
      <h3>⚠️ Skills missing from your resume</h3>
      <div class="chips">${a.missing_skills.map(s => `<span class="chip miss">${esc(s)}</span>`).join("") || "<span class='muted'>Nothing major</span>"}</div>
      <div class="lists" style="margin-top:22px">
        ${list("lb-green", "💪 Strengths", a.strengths)}
        ${list("lb-rose", "🧩 Gaps", a.gaps)}
        ${list("lb-violet", "🚀 How to improve", a.improvements)}
      </div>
      ${a.recruiter_concerns?.length || a.ats_issues?.length ? `<div class="lists two" style="margin-top:16px">
        ${a.recruiter_concerns?.length ? list("lb-rose", "👀 What a recruiter may worry about", a.recruiter_concerns) : ""}
        ${a.ats_issues?.length ? list("lb-violet", "🤖 ATS wording issues", a.ats_issues) : ""}</div>` : ""}
      ${keywordHtml(a.keyword_analysis)}
      ${germanyHtml(g)}
      ${strategyHtml(st)}
      <p class="muted" style="margin-top:14px">The interview chance is a cautious AI estimate from your resume and this posting only, not a statistic.</p>
    </details>`;
}

// One stacked bar: met / partly / missing requirements, with counts.
function reqBar(rows, label) {
  if (!rows?.length) return "";
  const n = s => rows.filter(r => r.status === s).length;
  const met = n("met"), part = n("partial"), miss = n("missing"), other = rows.length - met - part - miss;
  const seg = (count, cls, name) => count ? `<i class="${cls}" style="flex:${count}" title="${count} ${name}">${count}</i>` : "";
  return `<div class="req-bar-row"><span>${label}</span><div class="req-bar">${seg(met, "met", "met")}${seg(part, "part", "partly shown")}${seg(miss, "miss", "missing")}${seg(other, "unk", "unclear")}</div></div>`;
}

function keywordHtml(k) {
  if (!k || !(k.present?.length || k.missing?.length || k.rephrase?.length)) return "";
  return `<div class="de-box"><h3>🔑 Keyword strategy</h3>
    ${k.present?.length ? `<p><b>Already in your resume:</b></p><div class="chips">${k.present.map(x => `<span class="chip ok">${esc(x)}</span>`).join("")}</div>` : ""}
    ${k.missing?.length ? `<p><b>Not shown in your resume</b> (only add them if they are true):</p><div class="chips">${k.missing.map(x => `<span class="chip miss">${esc(x)}</span>`).join("")}</div>` : ""}
    ${k.rephrase?.length ? `<p><b>Same skill, use the ad's wording:</b></p><ul>${k.rephrase.map(r => `<li>${esc(r.resume_term)} → <b>${esc(r.job_term)}</b></li>`).join("")}</ul>` : ""}</div>`;
}

function strategyHtml(s) {
  if (!s) return "";
  const row = (title, items) => items?.length ? `<p><b>${title}:</b></p>${listHtml(items)}` : "";
  return `<div class="de-box"><h3>🎯 CV strategy for this job <span class="muted">(Claude follows this when writing)</span></h3>
    <p><b>Headline:</b> ${esc(s.target_title)} · <b>Language:</b> ${esc(s.document_language)}</p>
    ${s.summary_focus ? `<p><b>Summary focus:</b> ${esc(s.summary_focus)}</p>` : ""}
    ${row("Experience to put first", s.experience_to_highlight)}${row("Projects to show", s.projects_to_highlight)}
    ${s.skills_order?.length ? `<p><b>Skills order:</b> ${esc(s.skills_order.join(" · "))}</p>` : ""}
    ${s.keywords_to_use?.length ? `<p><b>Keywords to use:</b> ${esc(s.keywords_to_use.join(", "))}</p>` : ""}
    ${row("Downplay", s.things_to_downplay)}</div>`;
}

function callsHtml(app) {
  if (!app.ai_calls?.length) return "";
  const t = ts => new Date(ts * 1000).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  return `<details class="calls"><summary>🧾 AI calls for this job (${app.ai_calls.length})</summary><table>
    <tr><th>When</th><th>Step</th><th>Provider</th><th>Model</th><th>Result</th></tr>
    ${app.ai_calls.map(c => `<tr><td>${t(c.started_at)}</td><td>${esc(c.stage.replace(/_/g, " "))}</td><td>${esc(c.provider)}</td><td>${esc(c.model || "–")}</td>
      <td>${esc(c.status)}${c.message ? ` · ${esc(c.message)}` : ""}</td></tr>`).join("")}</table></details>`;
}

function atsHtml(ats, title = "🤖 ATS check of your uploaded resume file") {
  if (!ats) return "";
  const cls = { good: "st-green", caution: "st-amber", issue: "st-red", not_assessed: "st-grey" };
  const label = { good: "Good", caution: "Caution", issue: "Issue", not_assessed: "Not assessed" };
  const f = ats.extracted_fields || {};
  const found = Object.keys(f).length ? `<div class="chips">${[["Name", !!f.name], ["Email", f.email], ["Phone", f.phone], ["Location", f.location],
      ["Title", f.professional_title], ["Job dates", f.employment_date_ranges > 0], ["Experience", f.sections?.experience], ["Education", f.sections?.education],
      ["Skills", f.sections?.skills], ["Languages", f.languages], ["Certifications", f.sections?.certifications], ["Projects", f.sections?.projects]]
      .map(([k, ok]) => `<span class="chip ${ok ? "ok" : "miss"}">${ok ? "✓" : "✗"} ${k}</span>`).join("")}</div>` : "";
  return `<div class="card ats-card"><div class="card-head"><h2>${title}</h2>
      <span class="status-badge ${cls[ats.ats_document_status]}">Document: ${label[ats.ats_document_status]}</span>
      <span class="status-badge ${cls[ats.parseability_status]}">Parsing: ${label[ats.parseability_status]}</span></div>
    ${ats.file_name ? `<p class="muted">File: ${esc(ats.file_name)}${ats.stats?.pages ? ` · ${ats.stats.pages} page(s)` : ""}</p>` : ""}
    ${found ? `<h3>What a parser could extract</h3>${found}` : ""}
    ${ats.formatting_issues?.length ? `<h3>Formatting</h3>${listHtml(ats.formatting_issues)}` : ""}
    ${ats.extraction_issues?.length ? `<h3>Extraction</h3>${listHtml(ats.extraction_issues)}` : ""}
    ${ats.missing_sections?.length ? `<p><b>Sections not found:</b> ${esc(ats.missing_sections.join(", "))}</p>` : ""}
    <h3>Recommendations</h3>${listHtml(ats.recommendations)}
    <p class="muted">${esc(ats.note || "")}</p></div>`;
}

function documentsHtml(app) {
  if (!app.cv) {
    return `<div class="card glass" style="text-align:center">
      <h2>📝 Tailored CV & cover letter</h2>
      <p class="hint"><span class="agent-tag claude">Claude · writing</span> writes a CV tailored to this role and a matching cover letter, following the analysis' CV strategy. Only facts from your resume and approved profile are used. Python then re-reads the exported file.</p>
      <button class="btn primary big" data-gen="${app.id}">✨ Create CV & cover letter</button></div>`;
  }
  return `<div class="card glass docs" data-app="${app.id}">
    <div class="card-head"><h2>📝 Tailored CV & cover letter</h2>
      <div class="badges"><span class="agent-tag claude">Claude · writing</span>${badge(DOC_LABELS, app.doc_status || "draft")}</div>
      <button class="btn small ghost" data-gen="${app.id}">🔄 Regenerate</button></div>
    ${app.doc_status === "approved" ? `<p class="hint">✅ Approved ${esc(app.approved_at.replace("T", " "))}. Regenerating or editing creates a new draft; the approved version is kept until you approve again.</p>` : ""}
    ${app.doc_checks?.length ? `<div class="notes-box warn"><b>⚠️ Python checks: confirm before sending</b>${listHtml(app.doc_checks)}</div>` : ""}
    <div class="doc-tabs">
      <button class="doc-tab active" data-doc="cv">📄 CV</button>
      <button class="doc-tab" data-doc="cover_letter">✉️ Cover letter</button>
    </div>
    <div class="ver-tabs">
      <button class="ver-tab active" data-ver="working">Working copy</button>
      <button class="ver-tab" data-ver="claude">Claude original</button>
      <button class="ver-tab" data-ver="changes">Your edits</button>
      ${app.approved_cv ? `<button class="ver-tab" data-ver="approved">Approved</button>` : ""}
    </div>
    <div class="doc-pane"></div>
    <div class="actions working-actions">
      <button class="btn small" data-act="edit">✏️ Edit</button>
      <button class="btn small" data-act="copy">📋 Copy</button>
      <button class="btn small" data-act="docx" title="Plain single-column Word file, re-checked for readable text">⬇️ Word (.docx)</button>
      <button class="btn small" data-act="word">⬇️ Word (styled)</button>
      <button class="btn small" data-act="txt">⬇️ Text</button>
      <button class="btn small" data-act="pdf">🖨️ Save as PDF</button>
      <button class="btn small primary" data-act="approve">✅ Approve final version</button>
    </div>
    ${app.doc_notes?.length ? `<div class="notes-box"><b>💡 Before you send</b><ul>${app.doc_notes.map(n => `<li>${esc(n)}</li>`).join("")}</ul></div>` : ""}
    ${cvCheckHtml(app)}
    ${app.export_check ? exportCheckHtml(app.export_check) : ""}
  </div>`;
}

// OpenAI's ATS check of Claude's tailored CV: a thin colour bar (before → after) and a heat strip per CV section.
function cvCheckHtml(app) {
  const st = app.cv_check_status, c = app.cv_check;
  const head = `<h3><span class="agent-tag openai">OpenAI · ATS check</span> How the tailored CV scores for this job</h3>`;
  const btn = label => `<button class="btn small ghost" data-cv-check>🔄 ${label}</button>`;
  if (st === "checking") return `<div class="cv-check">${head}<p class="hint">OpenAI is checking the new CV…</p></div>`;
  if (!c) return `<div class="cv-check">${head}<p class="${st === "failed" ? "error-text" : "hint"}">${esc(st === "failed" ? app.cv_check_error : "Not checked yet.")}</p>${btn(st === "failed" ? "Retry check" : "Check now")}</div>`;
  const before = c.ats_score_before, after = c.ats_score;
  const delta = before == null ? "" : ` <span class="${after >= before ? "up" : "down"}">${after >= before ? "▲" : "▼"} ${Math.abs(after - before)} vs your resume (${before})</span>`;
  const py = c.python || {}, pc = py.cv || {}, pr = py.resume || {};
  const n = (pc.found?.length || 0) + (pc.missing?.length || 0);
  return `<div class="cv-check">${head}
    ${st === "outdated" ? `<p class="hint">⚠️ You edited the CV after this check. ${btn("Re-check edited CV")}</p>` : ""}
    ${st === "failed" ? `<p class="error-text">Latest re-check failed: ${esc(app.cv_check_error)} The result below is from the earlier check.</p>` : ""}
    <div class="ats-line"><b class="ats-num" style="color:${scoreColor(after)}">${after}</b><span class="muted">/100 ATS score${delta}</span>
      <span class="muted"> · must-haves shown ${c.requirement_coverage_score}% · ${esc(c.confidence_level)} confidence</span></div>
    <div class="ats-bar" title="0 = poor match, 100 = strong match">
      ${before == null ? "" : `<i class="mk before" style="left:${before}%" title="Your original resume: ${before}"></i>`}
      <i class="mk after" style="left:${after}%" title="Tailored CV: ${after}"></i></div>
    ${c.sections?.length ? `<div class="heat" role="list">${c.sections.map(x => `<div class="heat-cell" role="listitem" title="${esc(x.name)}: ${x.score}. ${esc(x.note)}">
        <i style="background:${scoreColor(x.score)};opacity:${0.35 + x.score / 155}"></i><span>${esc(x.name)}</span></div>`).join("")}</div>` : ""}
    ${n ? `<p class="muted">Plain keyword count (Python, no AI): tailored CV ${pc.found.length}/${n}, original resume ${pr.found?.length ?? "–"}/${n}.</p>` : ""}
    <p>${esc(c.verdict)}</p>
    ${c.unsupported_claims?.length ? `<div class="notes-box warn"><b>🚩 Not supported by your resume: remove or confirm</b>${listHtml(c.unsupported_claims)}</div>` : ""}
    <div class="chips">${c.keywords_found.map(k => `<span class="chip ok">${esc(k)}</span>`).join("")}${c.keywords_missing.map(k => `<span class="chip miss">${esc(k)}</span>`).join("")}</div>
    ${c.issues?.length || c.improvements?.length ? `<details><summary>Issues and honest fixes</summary>${listHtml([...c.issues, ...c.improvements])}</details>` : ""}
    ${optimizeHtml(app)}
    <div class="actions">${st === "outdated" ? "" : btn("Re-check")}<span class="muted">Checked ${esc((c.checked_at || "").replace("T", " "))}. The score judges the CV text; the .docx check below covers the file.</span></div>
  </div>`;
}

// "Maximise ATS score": the candidate says, per missing keyword, whether it is true. Only ticked ones are added.
function optimizeHtml(app) {
  const c = app.cv_check, last = app.ats_optimize;
  const missing = c?.keywords_missing || [];
  const prev = k => last?.have?.includes(k) ? "have" : last?.learning?.includes(k) ? "learning" : "skip";
  const rows = missing.map((k, i) => `<tr><td>${esc(k)}</td>
    ${["have", "learning", "skip"].map(v => `<td><input type="radio" name="opt-${i}" value="${v}" data-kw="${esc(k)}" ${prev(k) === v ? "checked" : ""}></td>`).join("")}</tr>`).join("");
  const result = last ? `<div class="opt-result">
      <b>Last run:</b> job keywords in CV <b>${last.before.found.length} → <span style="color:${scoreColor(last.after.score ?? 0)}">${last.after.found.length}</span></b> of ${last.after.found.length + last.after.missing.length} (Python count)
      ${last.keywords_added?.length ? `<div class="chips tight">${last.keywords_added.map(k => `<span class="chip ok">+ ${esc(k)}</span>`).join("")}</div>` : ""}
      ${last.warnings?.length ? `<div class="notes-box warn">${listHtml(last.warnings)}</div>` : ""}
      ${last.changes?.length ? `<details><summary>What OpenAI changed</summary>${listHtml(last.changes)}</details>` : ""}
      ${app.cv_check_status === "outdated" ? `<p class="hint">Press <b>Re-check edited CV</b> above for the new OpenAI ATS score.</p>` : ""}</div>` : "";
  return `<div class="optimizer"><h4>⚡ Maximise ATS score</h4>
    <p class="hint">OpenAI rewrites the CV with the ad's wording and an ATS-safe layout. For each missing keyword, tell it the truth: only <b>I have this</b> is added as a skill; <b>Learning</b> goes on a "Currently learning" line.</p>
    ${missing.length ? `<table class="opt-table"><tr><th>Missing keyword</th><th>I have this</th><th>Learning</th><th>Leave out</th></tr>${rows}</table>` : `<p class="muted">No missing keywords. OpenAI will still improve wording and layout.</p>`}
    <div class="actions"><button class="btn small primary" data-optimize>⚡ Maximise ATS score</button><span class="muted">1 OpenAI call · your resume is sent redacted</span></div>
    ${result}</div>`;
}

function exportCheckHtml(c) {
  const cls = { good: "st-green", caution: "st-amber", issue: "st-red" }[c.status] || "st-grey";
  return `<div class="export-check"><h3>📤 Exported file re-check <span class="status-badge ${cls}">${esc(c.status)}</span></h3>
    <p class="muted">Python exported the CV to a plain .docx and read its text back: ${c.checks.lines_found}/${c.checks.lines_intended} lines,
      headings ${esc(c.checks.headings_found)}, ${c.checks.date_ranges_found}/${c.checks.date_ranges_intended} date ranges, email ${c.checks.email_found ? "✓" : "✗"}, phone ${c.checks.phone_found ? "✓" : "✗"}.</p>
    ${c.problems.length ? listHtml(c.problems) : ""}</div>`;
}

function lineDiff(a, b) {
  // Longest-common-subsequence diff on lines: [{type: "same"|"del"|"add", text}]
  const x = (a || "").split(/\r?\n/), y = (b || "").split(/\r?\n/);
  const n = x.length, m = y.length, dp = Array.from({ length: n + 1 }, () => new Int32Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--)
    dp[i][j] = x[i] === y[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
  const out = []; let i = 0, j = 0;
  while (i < n && j < m) {
    if (x[i] === y[j]) { out.push({ type: "same", text: x[i] }); i++; j++; }
    else if (dp[i + 1][j] >= dp[i][j + 1]) out.push({ type: "del", text: x[i++] });
    else out.push({ type: "add", text: y[j++] });
  }
  while (i < n) out.push({ type: "del", text: x[i++] });
  while (j < m) out.push({ type: "add", text: y[j++] });
  return out;
}

function docBody(text, kind) {
  return kind === "cv" ? md(text) : esc(text).split(/\n\s*\n/).map(p => `<p>${p.replace(/\n/g, "<br>")}</p>`).join("");
}

function wireDocuments(container, app, rerender = () => {}) {
  const box = $(".docs", container);
  if (!box) return;
  let current = "cv", version = "working", editing = false;
  const pane = $(".doc-pane", box);
  const versionText = () => ({
    working: app[current], claude: app[current === "cv" ? "claude_cv" : "claude_cover_letter"],
    approved: app[current === "cv" ? "approved_cv" : "approved_cover_letter"],
  })[version];
  const draw = () => {
    $(".working-actions", box).classList.toggle("hidden", version !== "working");
    if (version === "changes") {
      const diff = lineDiff(app[current === "cv" ? "claude_cv" : "claude_cover_letter"], app[current]);
      const changed = diff.some(d => d.type !== "same");
      pane.innerHTML = changed
        ? `<p class="hint">Your working copy compared with what Claude wrote: green lines are yours, struck-through lines were removed.</p>
           <div class="diff">${diff.map(d => `<div class="d-${d.type}">${d.type === "add" ? "+ " : d.type === "del" ? "− " : "  "}${esc(d.text) || "&nbsp;"}</div>`).join("")}</div>`
        : "<p class='muted'>No edits yet: the working copy is exactly what Claude wrote.</p>";
      return;
    }
    const text = versionText() || "";
    pane.innerHTML = editing
      ? `<textarea class="doc-edit">${esc(text)}</textarea><div class="actions"><button class="btn small" data-act="cancel">Cancel</button><button class="btn small primary" data-act="save">💾 Save changes</button></div>`
      : `<div class="doc">${text ? docBody(text, current) : "<p class='muted'>Nothing here yet.</p>"}</div>`;
  };
  draw();
  box.addEventListener("click", async e => {
    if (e.target.closest("[data-optimize]")) {
      const picks = { have: [], learning: [] };
      box.querySelectorAll(".opt-table input:checked").forEach(r => { if (r.value !== "skip") picks[r.value].push(r.dataset.kw); });
      if (picks.have.length && !confirm(`You're confirming you really have: ${picks.have.join(", ")}.\n\nThey will be added to the CV as your skills and saved in your profile. Continue?`)) return;
      return busy("OpenAI is optimising your CV for the ATS…", async () => {
        const updated = await api(`/api/applications/${app.id}/ats-optimize`, { method: "POST", body: picks });
        const o = updated.ats_optimize;
        toast(`CV optimised: keywords ${o.before.found.length} → ${o.after.found.length}. Press Re-check for the new ATS score.`);
        rerender(updated);
      });
    }
    if (e.target.closest("[data-cv-check]")) {
      return busy("OpenAI is checking your CV against the job…", async () => {
        const updated = await api(`/api/applications/${app.id}/cv-check`, { method: "POST" });
        if (updated.cv_check_status === "failed") toast(updated.cv_check_error, true); else toast(`ATS score: ${updated.cv_check.ats_score}/100`);
        rerender(updated);
      });
    }
    const t = e.target.closest("[data-doc]");
    if (t) { current = t.dataset.doc; editing = false; $$("[data-doc]", box).forEach(b => b.classList.toggle("active", b === t)); return draw(); }
    const v = e.target.closest("[data-ver], [data-ver-go]");
    if (v) {
      version = v.dataset.ver || v.dataset.verGo; editing = false;
      $$("[data-ver]", box).forEach(b => b.classList.toggle("active", b.dataset.ver === version));
      if (v.dataset.verGo) pane.scrollIntoView({ behavior: "smooth", block: "start" });
      return draw();
    }
    const act = e.target.closest("[data-act]")?.dataset.act;
    if (!act) return;
    const name = `${current === "cv" ? "CV" : "Cover Letter"} - ${fileBase(app)}`;
    const text = app[current];
    if (act === "edit") { editing = true; draw(); }
    if (act === "cancel") { editing = false; draw(); }
    if (act === "save") {
      const value = $(".doc-edit", pane).value;
      try {
        const updated = await api(`/api/applications/${app.id}`, { method: "PATCH", body: { [current]: value } });
        toast("Saved"); rerender(updated);
      } catch (err) { toast(err.message, true); }
    }
    if (act === "copy") { await navigator.clipboard.writeText(text); toast("Copied to clipboard"); }
    if (act === "txt") download(name + (current === "cv" ? ".md" : ".txt"), text, "text/plain;charset=utf-8");
    if (act === "word") download(name + ".doc", wordDoc(name, docBody(text, current)), "application/msword");
    if (act === "docx") {
      if (current !== "cv") return toast("The .docx export is for the CV. Use Word (styled) or Text for the letter.", true);
      window.location.href = `/api/applications/${app.id}/cv.docx`;
    }
    if (act === "approve") {
      if (!confirm("Approve the current working CV and cover letter as your final version?")) return;
      await busy("Approving and re-checking the exported file…", async () => {
        const updated = await api(`/api/applications/${app.id}/documents/approve`, { method: "POST" });
        toast(`Approved ✅ Export check: ${updated.export_check.status}`);
        rerender(updated);
      });
    }
    if (act === "pdf") {
      const doc = $(".doc", pane);
      if (!doc) return toast("Save or cancel your edit first.", true);
      doc.classList.add("print-area");
      const title = document.title; document.title = name;
      window.print();
      document.title = title; doc.classList.remove("print-area");
    }
  });
}

// ---------- HR contacts & outreach ----------
const today = () => new Date().toISOString().slice(0, 10);
function mailto(email, subject = "", body = "") {
  const q = [subject && "subject=" + encodeURIComponent(subject), body && "body=" + encodeURIComponent(body)].filter(Boolean).join("&");
  return `mailto:${email.replace(/[^\w.@+-]/g, "")}${q ? "?" + q : ""}`;  // emails are validated on the server
}
function telLink(phone) { return "tel:" + phone.replace(/[^\d+]/g, ""); }
function whatsappLink(phone, text = "") {
  // WhatsApp needs the full international number (country code, no +).
  return `https://wa.me/${phone.replace(/\D/g, "")}${text ? "?text=" + encodeURIComponent(text) : ""}`;
}
function contactActions(c, subject = "", body = "", short = "") {
  const v = esc(c.value);
  if (c.kind === "email") {
    return `<a class="btn small" href="${esc(mailto(c.value, subject, body))}">✉️ Email</a>
      <button class="btn small" data-copy="${v}">📋 Copy</button>`;
  }
  const intl = c.value.trim().startsWith("+");
  return `<a class="btn small" href="${esc(telLink(c.value))}">📞 Call</a>
    <a class="btn small" href="${esc(whatsappLink(c.value, short))}" target="_blank" rel="noopener"
       title="${intl ? "Open a WhatsApp chat" : "Add the country code (e.g. +91) to this number if WhatsApp can't find it"}">💬 WhatsApp</a>
    <button class="btn small" data-copy="${v}">📋 Copy</button>`;
}

function contactsHtml(app) {
  const o = app.outreach;
  const rows = app.contacts.map((c, i) => `
    <div class="contact" data-i="${i}">
      <span class="contact-ico">${c.kind === "email" ? "✉️" : "📞"}</span>
      <div class="contact-main">
        <input class="contact-name" data-i="${i}" value="${esc(c.name)}" placeholder="Add a name (e.g. Priya, HR)" maxlength="80">
        <span class="contact-value">${esc(c.value)}</span>
        <span class="contact-src">${c.source === "job" ? "found in job ad" : "added by you"}</span>
      </div>
      <div class="contact-btns">${contactActions(c, o?.subject, o?.email, o?.short_message)}
        <button class="icon-btn" data-remove="${i}" title="Remove contact">✕</button></div>
    </div>`).join("");
  return `<div class="card glass contacts-card">
    <div class="card-head"><h2>📇 HR contacts & outreach</h2>
      ${app.contacted_on ? `<span class="tag">✅ Contacted ${esc(app.contacted_on)}</span>` : ""}</div>
    ${rows || `<p class="muted">No email or phone number found in this job ad. Add one below if you have it (from LinkedIn, the careers page or a referral).</p>`}
    <form class="contact-add">
      <input name="name" placeholder="Name (optional)" maxlength="80">
      <input name="value" placeholder="Email or phone (+91 98765 43210)" required>
      <button class="btn small" type="submit">＋ Add contact</button>
    </form>
    <div class="outreach">
      ${o ? `
        <label>Subject<input class="o-subject" value="${esc(o.subject)}"></label>
        <label>Email<textarea class="o-email" rows="9">${esc(o.email)}</textarea></label>
        <label>Short message (LinkedIn / WhatsApp)<textarea class="o-short" rows="3">${esc(o.short_message)}</textarea></label>
        <label>Follow-up (about a week later, if no reply)<textarea class="o-follow" rows="3">${esc(o.follow_up || "")}</textarea></label>
        <div class="actions">
          <button class="btn small ghost" data-out="write">🔄 Rewrite</button>
          <button class="btn small" data-out="copy-email">📋 Copy email</button>
          <button class="btn small" data-out="copy-short">📋 Copy short message</button>
          <button class="btn small" data-out="copy-follow">📋 Copy follow-up</button>
          ${app.contacts.some(c => c.kind === "email") ? `<button class="btn small primary" data-out="send">✉️ Open in email app</button>` : ""}
          <button class="btn small" data-out="done">✅ Mark as contacted</button>
        </div>`
      : `<div class="outreach-empty">
          <p class="hint">Get a short, honest outreach email and a WhatsApp/LinkedIn message for this role, using only facts from your resume.</p>
          <button class="btn primary" data-out="write">✍️ Write outreach message</button>
        </div>`}
      ${app.outreach_checks?.length ? `<div class="notes-box warn"><b>⚠️ Quick checks (no AI used)</b>${listHtml(app.outreach_checks)}</div>` : ""}
      <p class="muted privacy-note"><span class="agent-tag claude">Claude · writing</span> ⚠️ Writing a message sends your resume and this job ad to Anthropic. Sending happens in your own email app or WhatsApp. This app never sends anything by itself.</p>
    </div>
  </div>`;
}

function wireContacts(container, app, rerender) {
  const box = $(".contacts-card", container);
  if (!box) return;
  const saveContacts = async (contacts, msg) => {
    try {
      const updated = await api(`/api/applications/${app.id}`, { method: "PATCH", body: { contacts } });
      Object.assign(app, { contacts: updated.contacts });
      if (msg) toast(msg);
      rerender(app);
    } catch (err) { toast(err.message, true); }
  };
  box.addEventListener("change", e => {
    const input = e.target.closest(".contact-name");
    if (!input) return;
    const contacts = app.contacts.map((c, i) => i == input.dataset.i ? { ...c, name: input.value } : c);
    saveContacts(contacts, "Name saved");
  });
  $(".contact-add", box).addEventListener("submit", e => {
    e.preventDefault();
    const f = e.target;
    const value = f.value.value.trim();
    const kind = value.includes("@") ? "email" : "phone";
    saveContacts([...app.contacts, { kind, value, name: f.name.value.trim(), source: "manual" }], "Contact added");
  });
  box.addEventListener("click", async e => {
    const copy = e.target.closest("[data-copy]");
    if (copy) { await navigator.clipboard.writeText(copy.dataset.copy); return toast("Copied"); }
    const rm = e.target.closest("[data-remove]");
    if (rm) {
      const c = app.contacts[rm.dataset.remove];
      if (!confirm(`Remove ${c.value} from this job's contacts?`)) return;
      return saveContacts(app.contacts.filter((_, i) => i != rm.dataset.remove), "Contact removed");
    }
    const act = e.target.closest("[data-out]")?.dataset.out;
    if (!act) return;
    const current = () => ({ subject: $(".o-subject", box).value, email: $(".o-email", box).value, short: $(".o-short", box).value });
    if (act === "write") {
      const name = app.contacts.find(c => c.name)?.name || "";
      await busy("Writing your outreach message…", async () => {
        const updated = await api(`/api/applications/${app.id}/outreach`, { method: "POST", body: { contact_name: name } });
        Object.assign(app, { outreach: updated.outreach, outreach_checks: updated.outreach_checks, ai_calls: updated.ai_calls });
        toast("Outreach message ready ✨");
        rerender(app);
      });
    }
    if (act === "copy-email") { const c = current(); await navigator.clipboard.writeText(`Subject: ${c.subject}\n\n${c.email}`); toast("Email copied"); }
    if (act === "copy-short") { await navigator.clipboard.writeText(current().short); toast("Message copied"); }
    if (act === "copy-follow") { await navigator.clipboard.writeText($(".o-follow", box).value); toast("Follow-up copied"); }
    if (act === "send") {
      const to = app.contacts.find(c => c.kind === "email");
      const c = current();
      window.location.href = mailto(to.value, c.subject, c.email);
      toast("Opening your email app… press Mark as contacted after you send it.");
    }
    if (act === "done") {
      try {
        const updated = await api(`/api/applications/${app.id}`, { method: "PATCH", body: { contacted_on: today() } });
        app.contacted_on = updated.contacted_on;
        toast("Marked as contacted ✅");
        rerender(app);
      } catch (err) { toast(err.message, true); }
    }
  });
  // Save edits to the drafted message when the user leaves a field.
  box.addEventListener("focusout", async e => {
    if (!app.outreach || !e.target.closest(".o-subject, .o-email, .o-short, .o-follow")) return;
    try { await api(`/api/applications/${app.id}`, { method: "PATCH", body: { outreach: app.outreach } }); }
    catch (err) { toast(err.message, true); }
  });
  // Keep the email and WhatsApp links in step with the edited message.
  box.addEventListener("input", e => {
    if (!app.outreach || !e.target.closest(".o-subject, .o-email, .o-short, .o-follow")) return;
    app.outreach = { subject: $(".o-subject", box).value, email: $(".o-email", box).value, short_message: $(".o-short", box).value,
      follow_up: $(".o-follow", box).value };
    $$(".contact", box).forEach(row => {
      const c = app.contacts[row.dataset.i];
      const mail = $('a[href^="mailto:"]', row), wa = $('a[href*="wa.me"]', row);
      if (mail) mail.href = mailto(c.value, app.outreach.subject, app.outreach.email);
      if (wa) wa.href = whatsappLink(c.value, app.outreach.short_message);
    });
  });
}

// ---------- contacts page ----------
async function loadContacts() {
  try { apps = await api("/api/applications"); renderContacts(); }
  catch (e) { toast(e.message, true); }
}
function renderContacts() {
  const filter = $("#contacts-filter").value;
  const q = $("#search").value.trim().toLowerCase();
  const rows = apps.flatMap(a => a.contacts.map(c => ({ c, a })))
    .filter(({ c, a }) => (!filter || (filter === "done") === !!a.contacted_on) &&
      (!q || `${c.name} ${c.value} ${a.title} ${a.company}`.toLowerCase().includes(q)));
  $("#contacts-total").textContent = rows.length;
  $("#contacts-list").innerHTML = rows.map(({ c, a }) => `
    <div class="contact">
      <span class="contact-ico">${c.kind === "email" ? "✉️" : "📞"}</span>
      <div class="contact-main">
        <b>${esc(c.name || (c.kind === "email" ? "Email" : "Phone"))}</b>
        <span class="contact-value">${esc(c.value)}</span>
        <span class="contact-job">${esc(a.title || "Untitled role")}${a.company ? " · " + esc(a.company) : ""}
          ${a.contacted_on ? `<span class="tag">✅ Contacted ${esc(a.contacted_on)}</span>` : `<span class="tag todo">Not contacted</span>`}</span>
      </div>
      <div class="contact-btns">${contactActions(c)}<button class="btn small primary" data-open-job="${a.id}">✍️ Open job</button></div>
    </div>`).join("");
  $("#contacts-empty").classList.toggle("hidden", rows.length > 0);
  if (rows.length === 0 && apps.some(a => a.contacts.length)) $("#contacts-empty").textContent = "No contacts match this filter.";
}
function updateContactsCount() {
  const n = apps.reduce((sum, a) => sum + a.contacts.length, 0);
  $("#contacts-count").textContent = n || "";
}
$("#contacts-filter").addEventListener("change", renderContacts);
$("#contacts-list").addEventListener("click", async e => {
  const copy = e.target.closest("[data-copy]");
  if (copy) { await navigator.clipboard.writeText(copy.dataset.copy); return toast("Copied"); }
  const open = e.target.closest("[data-open-job]");
  if (open) {
    await openApp(open.dataset.openJob);
    $(".contacts-card", $("#modal-body"))?.scrollIntoView({ block: "start" });
  }
});

const LOW_FIT = 40;  // below this fit score, a tailored CV can't honestly close the gap

// Ask before spending two AI calls on a job the resume covers poorly. Asked once per job (not on rewrites).
function lowFitOk(app) {
  const fit = app.fit_score ?? app.analysis?.fit_score;
  if (fit == null || fit >= LOW_FIT || app.cv) return true;
  const missing = (app.analysis?.must_have_requirements || []).filter(r => r.status === "missing").map(r => "• " + r.requirement);
  return confirm(`⚠️ Low fit: ${fit}/100 for this job.\n\n`
    + (missing.length ? `Must-haves your resume doesn't show:\n${missing.slice(0, 6).join("\n")}${missing.length > 6 ? `\n…and ${missing.length - 6} more` : ""}\n\n` : "")
    + "Claude only uses what your resume supports, so the tailored CV will likely still score low in ATS. "
    + "This uses one Claude call and one OpenAI check.\n\nWrite the CV and cover letter anyway?");
}

async function generateDocs(id, after, app) {
  if (app && !lowFitOk(app)) return;
  await busy("Claude is writing your CV and cover letter, then OpenAI checks the ATS score… (1-2 minutes)", async () => {
    const app = await api(`/api/applications/${id}/documents`, { method: "POST" });
    toast(app.cv_check_status === "completed" ? `CV ready ✨ ATS score ${app.cv_check.ats_score}/100` : `CV ready ✨ (ATS check: ${app.cv_check_error || "not run"})`, app.cv_check_status === "failed");
    after(app);
  });
}

// ---------- analyze tab ----------
const jdText = $("#job-text");
jdText.addEventListener("input", () => { $("#jd-count").textContent = `${jdText.value.length.toLocaleString()} characters`; });

$("#btn-fetch").addEventListener("click", async () => {
  const url = $("#job-url").value.trim();
  if (!url) return toast("Paste a job link first.", true);
  await busy("Reading the job page…", async () => {
    const res = await api("/api/fetch-job", { method: "POST", body: { url } });
    jdText.value = res.text;
    jdText.dispatchEvent(new Event("input"));
    toast("Job description loaded. Check it, then press Check my fit.");
  });
});

let lastAts = null;
function renderResult(app) {
  const box = $("#result");
  box.classList.remove("hidden");
  box.innerHTML = `<div class="card glass">${analysisHtml(app)}
      <div class="actions"><button class="btn" data-goto="dashboard">📊 See it in my tracker</button></div></div>
    ${lastAts && lastAts.ats_document_status !== "not_assessed" ? atsHtml(lastAts) : ""}
    ${documentsHtml(app)}
    ${callsHtml(app)}`;
  $$("[data-gen]", box).forEach(b => b.addEventListener("click", () => generateDocs(app.id, renderResult, app)));
  wireDocuments(box, app, renderResult);
}

$("#btn-analyze").addEventListener("click", async () => {
  const jd = jdText.value.trim();
  if (jd.length < 150) return toast("Paste the full job description first (or fetch it from the link).", true);
  if (!(await ensureOpenAI())) return;
  await busy("OpenAI is analysing the job against your resume…", async () => {
    const app = await api("/api/analyze", { method: "POST", body: { job_description: jd, url: $("#job-url").value.trim() } });
    lastAts = await api("/api/resume/ats").catch(() => null);
    renderResult(app);
    toast("Analysis saved to your tracker" + (app.suggested_facts ? ` · ${app.suggested_facts} fact(s) waiting for your approval in Memory` : ""));
    $("#result").scrollIntoView({ behavior: "smooth" });
  });
});

// OpenAI does the analysis: check it's set up and ask once for permission to send the redacted resume.
async function ensureOpenAI() {
  const a = await api("/api/settings/agents").catch(e => { toast(e.message, true); return null; });
  if (!a) return false;
  if (a.openai.ready) return true;
  if (!a.openai.consent && !config_problem(a.openai)) {
    if (!confirm("Job analysis is done by OpenAI (gpt-6.2-sol).\n\nThis sends your resume with your name, email, phone and links replaced by placeholders, plus the job ad, to OpenAI. Allow it? You can switch it off in Memory & settings.")) return false;
    const updated = await api("/api/settings/agents", { method: "PUT", body: { openai_consent: true } });
    if (updated.openai.ready) return true;
    toast(updated.openai.reason, true); return false;
  }
  toast(a.openai.reason, true);
  return false;
}
const config_problem = o => !o.key_set || o.model !== o.fixed_model;

// ---------- outcomes ----------
const OUTCOME_LABELS = { applied: "Applied", recruiter_contacted: "Recruiter contacted", interview_invited: "Interview invited",
  assessment_requested: "Assessment requested", rejected: "Rejected", offer_received: "Offer received", withdrawn: "Withdrawn", no_response: "No response" };
function outcomesHtml(app) {
  return `<div class="card outcomes-card"><div class="card-head"><h2>🏁 Outcomes</h2></div>
    ${app.outcomes?.length ? `<ul class="outcome-list">${app.outcomes.map(o => `<li><b>${esc(OUTCOME_LABELS[o.outcome] || o.outcome)}</b> · ${esc(o.date)}${o.notes ? ` · ${esc(o.notes)}` : ""}
      <button class="icon-btn" data-del-outcome="${o.id}" title="Delete">✕</button></li>`).join("")}</ul>` : `<p class="muted">Record what happens with this application. It feeds the insights in Memory.</p>`}
    <form class="outcome-add">
      <select name="outcome">${Object.entries(OUTCOME_LABELS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select>
      <input name="date" type="date" value="${today()}">
      <input name="notes" placeholder="Note (optional)" maxlength="500">
      <button class="btn small" type="submit">＋ Record</button>
    </form></div>`;
}
function wireOutcomes(container, app, rerender) {
  const box = $(".outcomes-card", container);
  if (!box) return;
  $(".outcome-add", box).addEventListener("submit", async e => {
    e.preventDefault();
    const f = e.target;
    try {
      const updated = await api(`/api/applications/${app.id}/outcomes`, { method: "POST", body: { outcome: f.outcome.value, date: f.date.value, notes: f.notes.value } });
      toast("Outcome recorded"); rerender(updated);
    } catch (err) { toast(err.message, true); }
  });
  box.addEventListener("click", async e => {
    const del = e.target.closest("[data-del-outcome]");
    if (!del || !confirm("Delete this outcome?")) return;
    try { await api(`/api/outcomes/${del.dataset.delOutcome}`, { method: "DELETE" }); rerender(await api(`/api/applications/${app.id}`)); }
    catch (err) { toast(err.message, true); }
  });
}

// ---------- application modal ----------
async function openApp(id) {
  try {
    const app = await api(`/api/applications/${id}`);
    renderModal(app);
    $("#modal").classList.remove("hidden");
  } catch (e) { toast(e.message, true); }
}
function renderModal(app) {
  const body = $("#modal-body");
  const scrollBox = $(".modal-box"), keepTop = scrollBox.scrollTop;
  requestAnimationFrame(() => { scrollBox.scrollTop = keepTop; });
  body.innerHTML = `
    <div class="track-row">
      <label>Status
        <select id="m-status">${STATUSES.map(s => `<option ${s === app.status ? "selected" : ""}>${s}</option>`).join("")}</select></label>
      <label>Applied on <input id="m-date" type="date" value="${esc(app.applied_on)}"></label>
      <label>Notes <input id="m-notes" type="text" value="${esc(app.notes)}" placeholder="Recruiter name, next step, salary…"></label>
    </div>
    <div class="card">${analysisHtml(app)}</div>
    ${documentsHtml(app)}
    ${outcomesHtml(app)}
    ${contactsHtml(app)}
    ${callsHtml(app)}
    <details class="jd"><summary>📋 Job description${app.url ? ` · <a href="${esc(app.url)}" target="_blank" rel="noopener">open link</a>` : ""}</summary><pre>${esc(app.job_description)}</pre></details>`;
  const save = async changes => {
    try { await api(`/api/applications/${app.id}`, { method: "PATCH", body: changes }); toast("Saved"); }
    catch (e) { toast(e.message, true); }
  };
  $("#m-status").addEventListener("change", e => save({ status: e.target.value }).then(() => openApp(app.id)));
  $("#m-date").addEventListener("change", e => save({ applied_on: e.target.value }));
  $("#m-notes").addEventListener("change", e => save({ notes: e.target.value }));
  $$("[data-gen]", body).forEach(b => b.addEventListener("click", () => generateDocs(app.id, renderModal, app)));
  wireDocuments(body, app, renderModal);
  wireOutcomes(body, app, renderModal);
  const redrawContacts = updated => {
    const scrollBox = $(".modal-box"), top = scrollBox.scrollTop;
    $(".contacts-card", body).outerHTML = contactsHtml(updated);
    wireContacts(body, updated, redrawContacts);
    scrollBox.scrollTop = top;
  };
  wireContacts(body, app, redrawContacts);
}
function closeModal() {
  $("#modal").classList.add("hidden");
  if ($("#view-contacts").classList.contains("active")) loadContacts(); else loadDashboard();
}
$("#modal-close").addEventListener("click", closeModal);
$("#modal").addEventListener("click", e => { if (e.target.id === "modal") closeModal(); });
document.addEventListener("keydown", e => { if (e.key === "Escape" && !$("#modal").classList.contains("hidden")) closeModal(); });

// ---------- resume tab ----------
async function loadResume() {
  try {
    const r = await api("/api/resume");
    $("#resume-text").value = r.text;
    resumeText = r.text;
    renderProfile();
    $("#resume-meta").textContent = r.updated_at ? `Last saved ${r.updated_at.replace("T", " ")}` : "No resume saved yet";
    if (!r.text) toast("Welcome! Start by adding your resume in the My Resume tab.");
  } catch (e) { toast(e.message, true); }
}
$("#resume-file").addEventListener("change", async e => {
  const file = e.target.files[0];
  if (!file) return;
  await busy("Reading your file…", async () => {
    const data = await new Promise((ok, fail) => {
      const reader = new FileReader();
      reader.onload = () => ok(reader.result.split(",")[1]);
      reader.onerror = fail;
      reader.readAsDataURL(file);
    });
    const res = await api("/api/resume/file", { method: "POST", body: { name: file.name, data } });
    $("#resume-text").value = res.text;
    if (res.ats) $("#ats-result").innerHTML = atsHtml(res.ats, "Result");
    toast("File read. Check the text, then press Save resume.");
  });
  e.target.value = "";
});
$("#btn-save-resume").addEventListener("click", async () => {
  const text = $("#resume-text").value.trim();
  if (text.length < 100) return toast("That resume looks too short.", true);
  await busy("Saving…", async () => {
    const res = await api("/api/resume", { method: "PUT", body: { text } });
    await loadResume();
    toast("Resume saved ✅");
    if (res.profile?.needs_refresh && res.profile.memory_enabled) setTimeout(() => offerProfileRefresh(), 400);
  });
});

// ---------- candidate profile (OpenAI extraction, Python verification, your approval) ----------
async function offerProfileRefresh() {
  if (!confirm("Your master resume is new or changed. Build your candidate profile from it now?\n\nOpenAI reads a redacted copy once and suggests facts (jobs, skills, languages…). Python checks each against your resume, and nothing is used until you approve it in Memory & settings.")) return;
  return refreshProfile();
}
async function refreshProfile() {
  if (!(await ensureOpenAI())) return;
  await busy("OpenAI is reading your resume to build your profile…", async () => {
    const r = await api("/api/profile/extract", { method: "POST" });
    toast(`Profile updated: ${r.added} new fact(s) to approve${r.skipped_unsupported ? `, ${r.skipped_unsupported} dropped (not found in your resume)` : ""}`);
    if (!$("#view-memory").classList.contains("hidden")) loadMemory();
    else loadMemoryCount();
  });
}
async function loadMemoryCount() {
  try { const m = await api("/api/memory"); $("#memory-count").textContent = m.facts.filter(f => f.status === "pending").length || ""; } catch { }
}

// ---------- resume ATS check ----------
async function loadAts() {
  try { $("#ats-result").innerHTML = atsHtml(await api("/api/resume/ats"), "Result"); }
  catch (e) { toast(e.message, true); }
}
$("#btn-ats").addEventListener("click", () => busy("Checking your file…", loadAts));
$("#btn-ats-delete").addEventListener("click", async () => {
  if (!confirm("Forget the stored resume file? Your saved resume text stays.")) return;
  try { await api("/api/resume/file", { method: "DELETE" }); toast("File removed"); loadAts(); } catch (e) { toast(e.message, true); }
});

// ---------- memory & settings ----------
const CATEGORY_LABELS = { skill: "Skill", experience: "Experience", education: "Education", certification: "Certification", language: "Language",
  project: "Project", achievement: "Achievement", portfolio: "Portfolio", target_role: "Target role", location: "Preferred location",
  work_preference: "Career preference", writing_style: "Writing style" };
const VERIFY_LABELS = { verified_in_resume: ["✓ found in resume", "st-green"], partly_found: ["◐ partly found", "st-amber"],
  not_found: ["✗ not found", "st-red"], candidate_confirmed: ["✓ confirmed by you", "st-blue"] };
const SOURCE_LABELS = { candidate_provided: "added by you", document_supported: "from your resume", ai_suggested: "AI suggestion" };

async function loadMemory() {
  try {
    const [agents, mem] = await Promise.all([api("/api/settings/agents"), api("/api/memory")]);
    renderAgents(agents);
    renderMemory(mem);
  } catch (e) { toast(e.message, true); }
}

function renderAgents(a) {
  const o = a.openai, c = a.anthropic, p = a.profile;
  const state = x => x.ready ? '<span class="status-badge st-green">Ready</span>' : '<span class="status-badge st-amber">Not ready</span>';
  $("#agents-card").innerHTML = `<h2>🤖 Two agents, two jobs</h2>
    <div class="agents">
      <div class="agent-box"><span class="agent-tag openai">Agent A · OpenAI</span> ${state(o)}
        <p><b>${esc(o.model)}</b> <span class="muted">(fixed)</span></p>
        <p>${esc(o.role)}.</p>
        <p class="muted">Receives your resume with your <b>name, email, phone and links replaced by placeholders</b>, the job ad and relevant approved facts. Requests use <code>store=false</code>; OpenAI's own API data retention rules still apply.</p>
        <p class="muted">OPENAI_API_KEY: ${o.key_set ? "✓ set" : "✗ missing"}</p>
        <label class="switch big"><input type="checkbox" id="openai-consent" ${o.consent ? "checked" : ""}> Allow sending the redacted data above to OpenAI</label>
        ${!o.ready && o.reason ? `<p class="hint">${esc(o.reason)}</p>` : ""}</div>
      <div class="agent-box"><span class="agent-tag claude">Agent B · Anthropic</span> ${state(c)}
        <p><b>${esc(c.model)}</b> <span class="muted">(fixed)</span></p>
        <p>${esc(c.role)}.</p>
        <p class="muted">Receives your full resume (the documents need your real contact details), the job ad, OpenAI's analysis and relevant approved facts. It never scores jobs.</p>
        <p class="muted">ANTHROPIC_API_KEY: ${c.key_set ? "✓ set" : "✗ missing"}</p>
        ${!c.ready && c.reason ? `<p class="hint">${esc(c.reason)}</p>` : ""}</div>
    </div>
    <div class="row tight" style="margin-top:12px"><span class="agent-tag openai">OpenAI</span>
      <span>Candidate profile: ${p.extracted_at ? `built ${esc(p.extracted_at.replace("T", " "))}` : "not built yet"}${p.needs_refresh ? " · <b>your resume changed since</b>" : ""}</span>
      <button class="btn small" id="btn-profile-refresh">🔄 ${p.extracted_at ? "Refresh profile from resume" : "Build profile from resume"}</button></div>`;
  $("#btn-profile-refresh").addEventListener("click", () => refreshProfile());
  $("#openai-consent").addEventListener("change", async e => {
    if (e.target.checked && !confirm("Allow OpenAI? Job analysis and profile building send a redacted copy of your resume (no name, email, phone or links) and each job ad to OpenAI. You can switch it off here at any time.")) {
      e.target.checked = false; return;
    }
    try { renderAgents(await api("/api/settings/agents", { method: "PUT", body: { openai_consent: e.target.checked } }));
      toast(e.target.checked ? "OpenAI allowed" : "OpenAI switched off: job analysis is paused"); }
    catch (err) { toast(err.message, true); }
  });
}

function factRow(f) {
  const actions = f.status === "pending"
    ? `<button class="btn small primary" data-fact-status="approved" data-id="${f.id}">✓ Approve</button><button class="btn small" data-fact-status="rejected" data-id="${f.id}">✗ Reject</button>`
    : f.status === "approved"
      ? `<button class="btn small" data-fact-edit="${f.id}">✏️ Edit</button><button class="btn small" data-fact-status="outdated" data-id="${f.id}">Mark outdated</button>`
      : `<button class="btn small" data-fact-status="approved" data-id="${f.id}">↩ Approve</button>`;
  return `<div class="fact"><span class="tag">${esc(CATEGORY_LABELS[f.category] || f.category)}</span>
    <div class="fact-main"><b>${esc(f.value)}</b><span class="muted">${VERIFY_LABELS[f.verification] ? `<span class="status-badge ${VERIFY_LABELS[f.verification][1]}">${VERIFY_LABELS[f.verification][0]}</span> ` : ""}${esc(SOURCE_LABELS[f.source] || f.source)}${f.evidence ? " · " + esc(f.evidence) : ""} · updated ${new Date(f.updated_at * 1000).toLocaleDateString()}</span></div>
    <div class="fact-btns">${actions}<button class="icon-btn" data-fact-del="${f.id}" title="Delete">✕</button></div></div>`;
}

function renderMemory(m) {
  $("#memory-enabled").checked = m.enabled;
  const sel = $(".fact-add select");
  if (!sel.options.length) m.categories.forEach(c => sel.add(new Option(CATEGORY_LABELS[c] || c, c)));
  const by = st => m.facts.filter(f => f.status === st);
  const pending = by("pending");
  $("#memory-count").textContent = pending.length || "";
  $("#facts-pending").innerHTML = pending.length ? `<h3>⏳ Awaiting your approval (${pending.length})</h3>${pending.map(factRow).join("")}` : "";
  $("#facts-approved").innerHTML = `<h3>✅ Approved (${by("approved").length})</h3>` + (by("approved").map(factRow).join("") || "<p class='muted'>No approved facts yet.</p>");
  const other = [...by("rejected"), ...by("outdated")];
  $("#facts-other").innerHTML = other.length ? `<details><summary>Rejected or outdated (${other.length}): never used</summary>${other.map(factRow).join("")}</details>` : "";
  $("#feedback-list").innerHTML = m.feedback.length ? m.feedback.map(f => `<div class="fact"><span class="tag">${esc(f.kind.replace(/_/g, " "))}</span>
      <div class="fact-main"><b>${esc(f.item)}</b><span class="muted">${f.reason ? "Reason: " + esc(f.reason) + " · " : ""}${new Date(f.created_at * 1000).toLocaleDateString()}</span></div>
      <div class="fact-btns"><label class="switch"><input type="checkbox" data-fb-keep="${f.id}" ${f.persistent ? "checked" : ""}> Keep as preference</label>
      <button class="icon-btn" data-fb-del="${f.id}" title="Delete">✕</button></div></div>`).join("") : "<p class='muted'>No feedback recorded yet.</p>";
  const i = m.insights;
  const table = rows => `<table class="score-table"><tr><th>Group</th><th>Applications</th><th>Interviews</th><th>Rate</th></tr>${rows.map(r =>
    `<tr><td>${esc(r.group)}</td><td>${r.applications}</td><td>${r.interviews}</td><td>${r.rate == null ? "–" : r.rate + "%"}</td></tr>`).join("")}</table>`;
  $("#insights").innerHTML = i.applications_with_outcomes
    ? `<div class="chips">${Object.entries(i.counts).filter(([, n]) => n).map(([k, n]) => `<span class="chip kw">${esc(OUTCOME_LABELS[k] || k)}: ${n}</span>`).join("")}</div>
       <h3>By resume fit (applications marked “Applied”)</h3>${table(i.by_fit)}<h3>By CV approval</h3>${table(i.by_review)}<p class="muted">${esc(i.note)}</p>`
    : `<p class="muted">Record outcomes in a job's details (Applied, Interview invited, Rejected…) to see insights here. ${esc(i.note)}</p>`;
}

$("#memory-enabled").addEventListener("change", async e => {
  try { await api("/api/settings/agents", { method: "PUT", body: { memory_enabled: e.target.checked } }); toast(e.target.checked ? "Memory on" : "Memory off: new analyses won't use or suggest facts"); }
  catch (err) { toast(err.message, true); }
});
$("#btn-memory-clear").addEventListener("click", async () => {
  if (!confirm("Delete ALL memory: facts, feedback and recorded outcomes? Your applications and resume stay. This can't be undone.")) return;
  try { await api("/api/memory", { method: "DELETE" }); toast("Memory deleted"); loadMemory(); } catch (e) { toast(e.message, true); }
});
$(".fact-add").addEventListener("submit", async e => {
  e.preventDefault();
  const f = e.target;
  try {
    await api("/api/memory/facts", { method: "POST", body: { category: f.category.value, value: f.value.value, evidence: f.evidence.value } });
    f.value.value = ""; f.evidence.value = ""; toast("Fact saved"); loadMemory();
  } catch (err) { toast(err.message, true); }
});
$("#view-memory").addEventListener("click", async e => {
  const st = e.target.closest("[data-fact-status]"), del = e.target.closest("[data-fact-del]"), edit = e.target.closest("[data-fact-edit]"),
    fbDel = e.target.closest("[data-fb-del]");
  try {
    if (st) { await api(`/api/memory/facts/${st.dataset.id}`, { method: "PATCH", body: { status: st.dataset.factStatus } }); loadMemory(); }
    if (del && confirm("Delete this fact?")) { await api(`/api/memory/facts/${del.dataset.factDel}`, { method: "DELETE" }); loadMemory(); }
    if (edit) {
      const current = edit.closest(".fact").querySelector("b").textContent;
      const value = prompt("Correct this fact:", current);
      if (value && value.trim() !== current) { await api(`/api/memory/facts/${edit.dataset.factEdit}`, { method: "PATCH", body: { value } }); toast("Fact updated"); loadMemory(); }
    }
    if (fbDel && confirm("Delete this feedback?")) { await api(`/api/memory/feedback/${fbDel.dataset.fbDel}`, { method: "DELETE" }); loadMemory(); }
  } catch (err) { toast(err.message, true); }
});
$("#view-memory").addEventListener("change", async e => {
  const keep = e.target.closest("[data-fb-keep]");
  if (!keep) return;
  try { await api(`/api/memory/feedback/${keep.dataset.fbKeep}`, { method: "PATCH", body: { persistent: keep.checked } }); toast(keep.checked ? "Saved as a preference for future CVs" : "No longer a preference"); }
  catch (err) { toast(err.message, true); }
});

renderProfile();
loadResume().then(loadDashboard);
loadMemoryCount();
