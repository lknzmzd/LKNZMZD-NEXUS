"use strict";
const byId = (id) => document.getElementById(id);
function element(tag, value, cls) {
  const node = document.createElement(tag);
  if (value !== undefined) node.textContent = String(value);
  if (cls) node.className = cls;
  return node;
}
async function getJSON(path) {
  const response = await fetch(path, {cache: "no-store"});
  if (!response.ok) throw new Error("Request failed");
  return response.json();
}
function renderSnapshot(target, data) {
  target.replaceChildren();
  target.append(element("p", "GitHub: " + data.state + (data.coverage ? " · " + data.coverage : ""), "state " + data.state));
  if (data.fetched_at) target.append(element("p", "Fetched: " + data.fetched_at, "muted"));
  if (data.error) target.append(element("p", data.error, "muted"));
  if (!data.metadata) return;
  const meta = data.metadata;
  target.append(element("p", [meta.default_branch, meta.language, meta.archived ? "Archived" : null].filter(Boolean).join(" · "), "muted"));
  if (meta.pushed_at) target.append(element("p", "Last push: " + meta.pushed_at, "muted"));
  const grid = element("div", undefined, "intel-grid");
  const names = {commits:"Recent commits",issues:"Open issues",pull_requests:"Open pull requests",workflows:"Default branch CI",releases:"Recent releases"};
  for (const [key, title] of Object.entries(names)) {
    const card = element("section", undefined, "intel-card");
    card.append(element("h3", title));
    const section = data.sections[key];
    if (!section || section.state !== "available") {
      card.append(element("p", "Unavailable" + (section?.error ? " · " + section.error : ""), "muted"));
    } else if (!section.items.length) {
      card.append(element("p", "No items in returned preview", "muted"));
    } else {
      for (const item of section.items) {
        let label, date;
        if (key === "commits") { label = String(item.sha || "").slice(0,7) + " · " + item.message; date = item.date; }
        else if (key === "workflows") { label = item.name + " · " + (item.conclusion || item.status); date = item.updated_at; }
        else if (key === "releases") { label = item.tag_name + (item.prerelease ? " · prerelease" : ""); date = item.published_at; }
        else { label = "#" + item.number + " · " + item.title; date = item.updated_at; }
        const line = element("div", undefined, "intel-item");
        line.append(element("div", label), element("small", date || "Date unavailable"));
        card.append(line);
      }
    }
    grid.append(card);
  }
  target.append(grid);
}
async function refresh() {
  const button = byId("refresh");
  button.disabled = true;
  try {
    const [health, registry] = await Promise.all([getJSON("/api/health"), getJSON("/api/projects")]);
    byId("health").textContent = health.status === "ok" ? "Online" : "Unknown";
    byId("version").textContent = health.version;
    byId("count").textContent = String(registry.projects.length);
    const jobs = [];
    const rows = registry.projects.map((project) => {
      const row = element("article", undefined, "project-detail");
      const heading = element("div", undefined, "heading");
      const link = element("a", project.name);
      const valid = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(project.repository);
      if (valid) link.href = "https://github.com/" + project.repository;
      heading.append(link, element("span", project.category, "muted"));
      const details = element("div", "Loading GitHub data…", "snapshot");
      row.append(heading, details);
      if (valid) jobs.push(async () => {
        try {
          const path = project.repository.split("/").map(encodeURIComponent).join("/");
          renderSnapshot(details, await getJSON("/api/github/" + path));
        } catch { details.textContent = "GitHub data unavailable. Retry using Refresh."; }
      });
      else details.textContent = "Invalid registry entry.";
      return row;
    });
    byId("projects").replaceChildren(...rows);
    if (!rows.length) byId("projects").textContent = "No projects registered.";
    await Promise.all(jobs.map(job => job()));
  } catch {
    byId("health").textContent = "Unavailable";
    byId("version").textContent = "—";
    byId("count").textContent = "—";
    byId("projects").textContent = "Unable to load platform data. Retry using Refresh.";
  } finally { button.disabled = false; }
}
byId("refresh").addEventListener("click", refresh);
refresh();
