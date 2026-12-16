"use strict";

(() => {
  const panel = document.querySelector("#order-tracking");
  const label = document.querySelector("#tracking-status");
  const clock = document.querySelector("#tracking-countdown");
  const timer = document.querySelector("#tracking-timer");
  const steps = panel.querySelector(".tracking-steps");
  const offline = document.querySelector("#tracking-offline");
  const receipt = new URLSearchParams(location.search).get("receipt");
  const state = { current: panel.dataset.status, due: Number(panel.dataset.readyMs),
    offset: Number(panel.dataset.serverMs) - Date.now() };
  let refreshing = false;

  function tick() {
    timer.hidden = !state.due || !["new", "accepted"].includes(state.current);
    if (timer.hidden) return;
    const seconds = Math.max(0, Math.ceil((state.due - Date.now() - state.offset) / 1000));
    const hours = Math.floor(seconds / 3600);
    const minutes = Math.floor(seconds / 60) % 60;
    const pieces = hours ? [hours, minutes, seconds % 60] : [minutes, seconds % 60];
    clock.textContent = pieces.map(piece => String(piece).padStart(2, "0")).join(":");
  }

  async function refresh() {
    if (refreshing || document.hidden) return;
    refreshing = true;
    try {
      const response = await fetch((document.documentElement.dataset.sitePrefix || "") + "/api/order-status?receipt=" + encodeURIComponent(receipt));
      if (!response.ok) throw new Error();
      const fresh = await response.json();
      if (fresh.status === "cancelled" && state.current !== "cancelled") {
        location.reload();
        return;
      }
      state.current = fresh.status;
      panel.dataset.status = fresh.status;
      state.due = fresh.ready_ms || 0;
      state.offset = fresh.server_ms - Date.now();
      if (label.textContent !== fresh.status_label) label.textContent = fresh.status_label;
      const all = [...steps.children];
      const current = all.findIndex(step => step.dataset.step === state.current);
      all.forEach((step, index) => {
        step.classList.toggle("done", index < current);
        if (index === current) step.setAttribute("aria-current", "step");
        else step.removeAttribute("aria-current");
      });
      offline.hidden = true;
      tick();
    } catch {
      offline.hidden = false;
    } finally {
      refreshing = false;
    }
  }

  tick();
  refresh();
  setInterval(tick, 1000);
  setInterval(refresh, 3000);
  document.addEventListener("visibilitychange", refresh);
})();

