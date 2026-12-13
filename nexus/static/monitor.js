"use strict";
(() => {
  const panel = document.getElementById("server-metrics");
  const status = document.getElementById("server-status");
  const button = document.getElementById("server-refresh");
  let busy = false;
  function node(tag, value, cls) {
    const n = document.createElement(tag);
    n.textContent = value;
    if (cls) n.className = cls;
    return n;
  }
  const bytes = n => Number.isFinite(n) ? (n / 1073741824).toFixed(2) + " GiB" : "Unavailable";
  function duration(n) {
    if (!Number.isFinite(n)) return "Unavailable";
    return Math.floor(n / 86400) + "d " + Math.floor(n % 86400 / 3600) + "h " + Math.floor(n % 3600 / 60) + "m";
  }
  function card(title, value, detail, percent) {
    const box = document.createElement("article");
    box.className = "metric-card";
    box.append(node("h3", title), node("strong", value), node("small", detail));
    if (Number.isFinite(percent)) {
      const meter = document.createElement("progress");
      meter.max = 100;
      meter.value = Math.max(0, Math.min(100, percent));
      meter.setAttribute("aria-label", title + " utilization");
      box.append(meter);
    }
    return box;
  }
  function show(data) {
    const m = data.metrics;
    const container = data.scope === "container";
    status.textContent = (data.role === "deployment" ? "Deployment role (configured locally)" : "Development runtime") +
      " · " + (container ? "Container / cgroup v2" : "OS-visible metrics") +
      " · " + data.state + " / " + data.coverage + " · Sampled " + data.sampled_at;
    const cpu = m.cpu;
    const cpuValue = cpu.state !== "available" ? "Unavailable" : container ?
      (cpu.core_percent == null ? "Sampling…" : cpu.core_percent + "%") : cpu.percent + "%";
    const mem = m.memory;
    const disk = m.disk;
    const proc = m.process;
    panel.replaceChildren(
      card("CPU", cpuValue, container ? "CPU usage relative to one core; may exceed 100%" : "OS-visible CPU utilization", container ? null : cpu.percent),
      card("Memory", mem.state !== "available" ? "Unavailable" : mem.percent == null ? bytes(mem.used_bytes) : mem.percent + "%",
           mem.state !== "available" ? "Measurement not available" : bytes(mem.used_bytes) + " used / " + (mem.total_bytes == null ? "No finite limit" : bytes(mem.total_bytes)), mem.percent),
      card("Storage", disk.state !== "available" ? "Unavailable" : disk.percent + "%",
           disk.state !== "available" ? "Measurement not available" : "NEXUS filesystem · " + bytes(disk.used_bytes) + " / " + bytes(disk.total_bytes), disk.percent),
      card("System uptime", duration(m.uptime.seconds), container ? "Not reported inside containers" : "OS-visible boot time"),
      card("NEXUS process", proc.state === "available" ? "Responding" : "Metrics unavailable",
           proc.state === "available" ? bytes(proc.rss_bytes) + " RSS · " + duration(proc.uptime_seconds) : "Process metrics not available")
    );
  }
  async function refresh() {
    if (busy) return;
    busy = true;
    button.disabled = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 7000);
    try {
      const response = await fetch("/api/server/metrics", {cache: "no-store", signal: controller.signal});
      if (!response.ok) throw new Error("Unavailable");
      show(await response.json());
    } catch {
      status.textContent = "Local metrics unavailable. Retrying automatically.";
      panel.replaceChildren(node("p", "No current measurements.", "muted"));
    } finally {
      clearTimeout(timeout);
      busy = false;
      button.disabled = false;
    }
  }
  button.addEventListener("click", refresh);
  setInterval(() => { if (!document.hidden) refresh(); }, 6000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
  refresh();
})();
