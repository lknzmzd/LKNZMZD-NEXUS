"use strict";
(() => {
  const el = id => document.getElementById(id);
  const form = el("task-form");
  const list = el("task-list");
  const status = el("task-status");
  const selection = el("task-repository");
  const detail = el("task-detail");
  let offset = 0, selected = null, busy = false;
  const limit = 20;
  const text = (tag, value, cls) => {
    const n = document.createElement(tag); n.textContent = value;
    if (cls) n.className = cls;
    return n;
  };
  async function api(path, body) {
    const options = {cache:"no-store"};
    if (body !== undefined) Object.assign(options, {method:"POST", headers:{"Content-Type":"application/json","X-Nexus-Local":"1"}, body:JSON.stringify(body)});
    const response = await fetch(path, options);
    if (!response.ok) throw new Error("Request failed (" + response.status + ")");
    return response.json();
  }
  async function loadList() {
    const data = await api("/api/tasks?limit=" + limit + "&offset=" + offset);
    list.replaceChildren();
    for (const task of data.items) {
      const row = document.createElement("button");
      row.type = "button"; row.className = "task-row";
      row.append(text("strong", task.title), text("small", task.repository + " · " + task.status.replaceAll("_"," ")));
      row.addEventListener("click", () => guard(async () => loadDetail(task.id)));
      list.append(row);
    }
    if (!data.items.length) list.append(text("p", "No tasks on this page.", "muted"));
    el("task-page").textContent = data.total ? (offset+1) + "–" + Math.min(offset+limit,data.total) + " of " + data.total : "0 tasks";
    el("task-prev").disabled = offset === 0;
    el("task-next").disabled = offset + limit >= data.total;
  }
  async function loadDetail(id) {
    const data = await api("/api/tasks/" + encodeURIComponent(id));
    selected = id;
    const t = data.task;
    detail.replaceChildren(text("h3", t.title), text("p", t.status.replaceAll("_"," "), "state"),
      text("p", t.description || "No description"),
      text("p", "Proposed limits: " + t.max_tokens + " tokens · " + t.max_seconds + " seconds · " + t.max_cost_cents + " USD cents. Not spent or enforced by a worker.", "muted"));
    const actions = t.status === "pending_approval" ? ["approve","cancel"] : t.status === "approved" ? ["close","cancel"] : [];
    if (actions.length) {
      const note = document.createElement("textarea");
      note.maxLength = 500; note.placeholder = "Required operator note"; note.setAttribute("aria-label","Operator note");
      const controls = document.createElement("div"); controls.className = "task-actions";
      for (const action of actions) {
        const button = text("button", action === "close" ? "Close manually" : action === "approve" ? "Approve plan" : "Cancel");
        button.type = "button";
        button.addEventListener("click", () => {
          if (!note.value.trim()) { status.textContent = "Enter an operator note first."; return; }
          guard(async () => {
            await api("/api/tasks/" + encodeURIComponent(id) + "/transition", {action, note:note.value.trim()});
            await loadList(); await loadDetail(id);
          });
        });
        controls.append(button);
      }
      detail.append(note, controls);
    }
    detail.append(text("h3","Audit trail"));
    for (const event of data.audit) detail.append(text("p", event.created_at + " · " + event.action + " → " + event.to_status + (event.note ? " · " + event.note : ""), "audit-event"));
  }
  async function guard(fn) {
    if (busy) return;
    busy = true;
    try { await fn(); status.textContent = "Local task store ready. Execution disabled."; }
    catch (error) { status.textContent = error.message + ". Refresh to check current state."; }
    finally { busy = false; }
  }
  form.addEventListener("submit", event => {
    event.preventDefault();
    guard(async () => {
      const body = Object.fromEntries(new FormData(form));
      for (const key of ["max_tokens","max_seconds","max_cost_cents"]) body[key] = Number(body[key]);
      const task = await api("/api/tasks", body);
      form.reset(); offset = 0; await loadList(); await loadDetail(task.id);
    });
  });
  el("task-prev").addEventListener("click", () => guard(async () => {offset=Math.max(0,offset-limit);await loadList();}));
  el("task-next").addEventListener("click", () => guard(async () => {offset+=limit;await loadList();}));
  el("task-refresh").addEventListener("click", () => guard(async () => {await loadList();if(selected)await loadDetail(selected);}));
  guard(async () => {
    const [agents, projects] = await Promise.all([api("/api/agents"),api("/api/projects")]);
    for (const role of agents.roles) el("agent-roles").append(text("p",role.name + " · " + role.responsibility + " · " + role.execution));
    for (const project of projects.projects) {
      const option = text("option",project.name); option.value=project.repository; selection.append(option);
    }
    await loadList();
    el("task-submit").disabled = false;
  });
})();
