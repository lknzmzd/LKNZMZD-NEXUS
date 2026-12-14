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
  const permitted = action => window.nexusRole === "admin" ||
    (window.nexusRole === "operator" && ["create","request","start","cancel","close"].includes(action)) ||
    (window.nexusRole === "reviewer" && ["approve","cancel"].includes(action));
  form.hidden = !permitted("create");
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
    const actions = (t.status === "pending_approval" ? ["approve","cancel"] : t.status === "approved" ? ["close","cancel"] : []).filter(permitted);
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
    await loadRun(t);
    await loadDispatch(t);
    detail.append(text("h3","Audit trail"));
    for (const event of data.audit) detail.append(text("p", event.created_at + " · " + event.actor + " · " + event.action + " → " + event.to_status + (event.note ? " · " + event.note : ""), "audit-event"));
  }
  async function loadRun(task) {
    const path = "/api/tasks/" + encodeURIComponent(task.id) + "/run";
    const data = await api(path);
    detail.append(text("h3","Deterministic run control"),
      text("p","Fixed metadata check only. No AI, code execution or GitHub writes.", "muted"));
    const r = data.run;
    if (r) {
      detail.append(text("p",r.status.replaceAll("_"," "), "state"));
      if (r.result) detail.append(text("pre",JSON.stringify(r.result,null,2)));
      for (const event of data.events) detail.append(text("p",event.created_at + " · " + event.actor + " · " + event.action + " → " + event.status + " · " + event.note,"audit-event"));
    }
    const actions = (!r && task.status === "approved" ? ["request"] :
      r?.status === "pending_approval" ? ["approve","cancel"] :
      r?.status === "ready" ? ["start","cancel"] : r?.status === "running" ? ["cancel"] : []).filter(permitted);
    if (!actions.length) return;
    const note = document.createElement("textarea");
    note.maxLength=500; note.placeholder="Required run decision note"; note.setAttribute("aria-label","Run decision note");
    const buttons = document.createElement("div"); buttons.className="task-actions";
    for (const action of actions) {
      const button=text("button", {request:"Request plan check",approve:"Approve run",start:"Start fixed check",cancel:"Cancel run"}[action]);
      button.type="button";
      button.addEventListener("click", () => {
        if (!note.value.trim()) {status.textContent="Enter a run decision note."; return;}
        guard(async () => {
          if (action === "request") await api(path,{operation:"plan_check",note:note.value.trim()});
          else await api(path+"/transition",{action,note:note.value.trim()});
          await loadList(); await loadDetail(task.id);
        });
      });
      buttons.append(button);
    }
    detail.append(note,buttons);
  }
  async function loadDispatch(task) {
    const path="/api/tasks/"+encodeURIComponent(task.id)+"/dispatch";
    const data=await api(path);
    detail.append(text("h3","Independent worker dispatch"),
      text("p","Trusted fixed check only. Requires different proposer and approver accounts. Worker report is not an attestation.","muted"));
    const j=data.job;
    if (!data.enabled) detail.append(text("p","Worker disabled: local token and reviewed image ID must be configured.","muted"));
    if(j){
      detail.append(text("p",j.status.replaceAll("_"," "), "state"),
        text("p","Proposer: "+j.proposer+" · Approver: "+(j.approver||"pending")),
        text("p","Approved job digest: "+j.envelope_hash,"audit-event"),
        text("pre",JSON.stringify(j.envelope,null,2)));
      if(j.report) detail.append(text("pre",JSON.stringify(j.report,null,2)));
      for(const event of data.events) detail.append(text("p",event.created_at+" · "+event.actor+" · "+event.action+" → "+event.status+" · "+event.note,"audit-event"));
    }
    const actions=[];
    if(!j && data.enabled && task.status==="approved" && permitted("request")) actions.push("request");
    if(j && ["pending_approval","queued","leased"].includes(j.status) && permitted("cancel")) actions.push("cancel");
    if(j && data.enabled && j.status==="pending_approval" && permitted("approve") && j.proposer!==window.nexusActor) actions.push("approve");
    if(!actions.length) return;
    const note=document.createElement("textarea"); note.maxLength=500; note.placeholder="Dispatch decision note"; note.setAttribute("aria-label","Dispatch decision note");
    const controls=document.createElement("div"); controls.className="task-actions";
    for(const action of actions){
      const button=text("button",{request:"Request isolated dispatch",approve:"Approve exact job digest",cancel:"Cancel dispatch"}[action]);button.type="button";
      button.addEventListener("click",()=>{if(!note.value.trim()){status.textContent="Enter a dispatch decision note.";return;}
        guard(async()=>{if(action==="request")await api(path,{note:note.value.trim()});else await api(path+"/decision",{action,note:note.value.trim(),envelope_hash:j.envelope_hash});await loadList();await loadDetail(task.id);});
      });controls.append(button);
    }
    detail.append(note,controls);
  }
  async function guard(fn) {
    if (busy) return;
    busy = true;
    try { await fn(); status.textContent = "Local task store ready. AI execution disabled; fixed plan check available."; }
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
    el("task-submit").disabled = !permitted("create");
  });
})();
