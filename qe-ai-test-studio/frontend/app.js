const $ = (selector, root = document) => root.querySelector(selector);
const state = { project: localStorage.getItem("qe-project") || "", projects: [], view: location.hash.slice(1) || "studio", source: null };

async function api(path, options = {}) {
  const response = await fetch(`/api${path}`, { headers: { "Content-Type": "application/json", ...(options.headers || {}) }, ...options });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `Request failed (${response.status})`);
  return body;
}
function showNotice(message, error = false) {
  const el = $("#notice"); el.textContent = message; el.hidden = !message; el.className = `notice ${error ? "error" : ""}`;
}
function escapeHtml(value = "") {
  return String(value).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;" }[c]));
}
function projectQuery() { return state.project ? `?project_id=${encodeURIComponent(state.project)}` : ""; }
function card(title, body, extra = "") { return `<article class="card"><div class="card-title"><h3>${title}</h3>${extra}</div>${body}</article>`; }
function table(items, columns) {
  if (!items?.length) return `<div class="empty">No records yet.</div>`;
  return `<div class="table-wrap"><table><thead><tr>${columns.map(c => `<th>${c.label}</th>`).join("")}</tr></thead><tbody>${items.map(item => `<tr>${columns.map(c => `<td>${escapeHtml(c.value(item))}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}
async function loadProjects() {
  try {
    const data = await api("/projects");
    state.projects = data.items || data;
    if (!state.project && state.projects[0]) state.project = state.projects[0].id;
    $("#project-select").innerHTML = state.projects.map(p => `<option value="${p.id}">${escapeHtml(p.name)}</option>`).join("");
    $("#project-select").value = state.project;
    localStorage.setItem("qe-project", state.project || "");
  } catch (e) { showNotice(e.message, true); }
}
async function render() {
  const view = state.view || "studio";
  document.querySelectorAll("[data-view]").forEach(a => a.classList.toggle("active", a.dataset.view === view));
  $("#page-title").textContent = ({ "studio": "AI Studio", "test-cases": "Test Cases" }[view] || view.replace("-", " ").replace(/\b\w/g, x => x.toUpperCase()));
  const content = $("#content"); content.innerHTML = `<div class="loading">Loading workspace…</div>`;
  try {
    if (view === "studio") return renderStudio();
    if (view === "projects") return renderProjects();
    if (view === "requirements") return renderRequirements();
    if (view === "knowledge") return renderKnowledge();
    if (view === "analytics") return renderAnalytics();
    content.innerHTML = card($("#page-title").textContent, `<p class="muted">This workspace is ready for project-scoped workflow data.</p><button class="button" data-action="workflow">Run offline workflow</button>`);
  } catch (e) { content.innerHTML = card("Unable to load", `<p class="error-text">${escapeHtml(e.message)}</p>`); }
}
async function renderStudio() {
  const health = await api("/health");
  $("#mode-label").textContent = health.demo_mode ? "Offline demo mode" : "Provider connected";
  $("#health-chip").textContent = health.status === "ok" ? "System healthy" : health.status;
  $("#content").innerHTML = `<div class="hero"><div><span class="chip accent">OFFLINE-FIRST</span><h2>Turn product intent into reliable tests.</h2><p>Analyze requirements, ground scenarios in project knowledge, and generate automation artifacts with transparent workflow events.</p><button class="button" data-action="workflow">Start requirement analysis</button></div><div class="hero-orb">✦</div></div>${card("Ask QE Studio", `<form id="chat-form" class="chat-form"><label for="prompt">What would you like to validate?</label><textarea id="prompt" rows="3" placeholder="e.g. Find gaps in checkout coverage"></textarea><button class="button" type="submit">Analyze request</button></form><div id="chat-result" class="result"></div>`)}`;
}
async function renderProjects() {
  $("#content").innerHTML = card("Projects", `<div class="toolbar"><button class="button" data-action="new-project">New project</button></div>${table(state.projects, [{ label: "Name", value: x => x.name }, { label: "Status", value: x => x.status || "active" }, { label: "ID", value: x => x.id }])}`);
}
async function renderRequirements() {
  const data = await api(`/requirements${projectQuery()}`); const items = data.items || data;
  $("#content").innerHTML = card("Requirements", `<div class="toolbar"><button class="button" data-action="new-requirement">Add requirement</button></div>${table(items, [{ label: "Title", value: x => x.title }, { label: "Status", value: x => x.status }, { label: "Quality", value: x => x.quality_score ?? "—" }])}`);
}
async function renderKnowledge() {
  const data = await api(`/knowledge${projectQuery()}`); const items = data.items || data;
  $("#content").innerHTML = card("Knowledge base", `<form id="upload-form" class="upload"><label for="file">Ingest TXT, MD, JSON or YAML</label><input id="file" name="file" type="file" accept=".txt,.md,.json,.yaml,.yml"><button class="button" type="submit">Upload document</button></form>${table(items, [{ label: "Document", value: x => x.name || x.filename }, { label: "Chunks", value: x => x.chunk_count ?? "—" }, { label: "Status", value: x => x.status || "indexed" }])}`);
}
async function renderAnalytics() {
  const data = await api(`/analytics${projectQuery()}`);
  $("#content").innerHTML = `<div class="metrics">${Object.entries(data).slice(0, 6).map(([k, v]) => `<div class="metric"><span>${escapeHtml(k.replaceAll("_", " "))}</span><strong>${escapeHtml(typeof v === "object" ? JSON.stringify(v) : v)}</strong></div>`).join("")}</div>${card("Analytics", `<p class="muted">Metrics are derived from persisted project data and deterministic evaluations.</p>`)}`;
}
function openDialog(title, html, submit) {
  $("#dialog-title").textContent = title; $("#dialog-body").innerHTML = html; $("#dialog").hidden = false;
  $("#dialog-body form")?.addEventListener("submit", async e => { e.preventDefault(); try { await submit(new FormData(e.target)); $("#dialog").hidden = true; showNotice("Saved"); await loadProjects(); render(); } catch (err) { showNotice(err.message, true); } });
}
async function startWorkflow() {
  if (!state.project) return showNotice("Select a project first.", true);
  try { await api(`/workflows`, { method: "POST", body: JSON.stringify({ project_id: state.project, kind: "requirement_analysis" }) }); showNotice("Workflow started"); connectEvents(); } catch (e) { showNotice(e.message, true); }
}
function connectEvents() {
  if (state.source) state.source.close();
  if (!state.project) return;
  state.source = new EventSource(`/api/workflows/events?project_id=${encodeURIComponent(state.project)}`);
  state.source.onmessage = e => { const log = $("#activity-log"); log.insertAdjacentHTML("afterbegin", `<p><span class="chip accent">EVENT</span> ${escapeHtml(e.data)}</p>`); };
}
document.addEventListener("click", e => {
  const action = e.target.dataset.action;
  if (action === "workflow") startWorkflow();
  if (action === "new-project") openDialog("New project", `<form><label>Name<input name="name" required></label><label>Description<textarea name="description"></textarea></label><button class="button">Create</button></form>`, async fd => api("/projects", { method: "POST", body: JSON.stringify({ name: fd.get("name"), description: fd.get("description") }) }));
  if (action === "new-requirement") openDialog("New requirement", `<form><label>Title<input name="title" required></label><label>Requirement<textarea name="text" required></textarea></label><button class="button">Save</button></form>`, async fd => api("/requirements", { method: "POST", body: JSON.stringify({ project_id: state.project, title: fd.get("title"), text: fd.get("text") }) }));
});
document.addEventListener("submit", async e => {
  if (e.target.id === "chat-form") { e.preventDefault(); $("#chat-result").textContent = "Offline analysis: request captured; deterministic quality and coverage checks are available from the workflow."; }
  if (e.target.id === "upload-form") { e.preventDefault(); const file = $("#file").files[0]; if (!file) return showNotice("Choose a file first.", true); const form = new FormData(); form.append("file", file); try { await fetch(`/api/knowledge/upload${projectQuery()}`, { method: "POST", body: form }); showNotice("Document ingested"); render(); } catch (err) { showNotice(err.message, true); } }
});
window.addEventListener("hashchange", () => { state.view = location.hash.slice(1) || "studio"; render(); });
$("#project-select").addEventListener("change", e => { state.project = e.target.value; localStorage.setItem("qe-project", state.project); connectEvents(); render(); });
$("#dialog-close").onclick = () => { $("#dialog").hidden = true; };
$("#activity-close").onclick = () => { $("#activity-panel").classList.toggle("closed"); };
$("#menu-button").onclick = () => $(".sidebar").classList.toggle("open");
$("#refresh-button").onclick = () => render();
await loadProjects(); connectEvents(); render();