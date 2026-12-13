"use strict";
const byId = (id) => document.getElementById(id);
async function getJSON(path) {
  const response = await fetch(path, {cache: "no-store"});
  if (!response.ok) throw new Error("Request failed");
  return response.json();
}
async function refresh() {
  const button = byId("refresh");
  button.disabled = true;
  try {
    const [health, registry] = await Promise.all([
      getJSON("/api/health"), getJSON("/api/projects")
    ]);
    byId("health").textContent = health.status === "ok" ? "Online" : "Unknown";
    byId("version").textContent = health.version;
    byId("count").textContent = String(registry.projects.length);
    const rows = registry.projects.map((project) => {
      const row = document.createElement("div");
      row.className = "project";
      const link = document.createElement("a");
      link.textContent = project.name;
      if (/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(project.repository)) {
        link.href = "https://github.com/" + project.repository;
      }
      const category = document.createElement("span");
      category.className = "muted";
      category.textContent = project.category;
      row.append(link, category);
      return row;
    });
    byId("projects").replaceChildren(...rows);
    if (!rows.length) byId("projects").textContent = "No projects registered.";
  } catch {
    byId("health").textContent = "Unavailable";
    byId("version").textContent = "—";
    byId("count").textContent = "—";
    byId("projects").textContent = "Unable to load platform data. Retry using Refresh.";
  } finally {
    button.disabled = false;
  }
}
byId("refresh").addEventListener("click", refresh);
refresh();
