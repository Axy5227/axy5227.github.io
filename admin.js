"use strict";

const grid = document.querySelector("#order-grid");
const status = document.querySelector("#queue-status");
const strings = JSON.parse(document.querySelector("#locale-data")?.textContent || "{}");
const t = key => strings[key] || key;
const initial = Array.from(grid.querySelectorAll("[data-ref]"), card => card.dataset.ref);
const seen = new Set(initial);
let previous;
let refreshing = false;

async function refreshQueue() {
  if (refreshing || document.hidden) return;
  refreshing = true;
  try {
    const response = await fetch("/admin/queue");
    if (response.status === 403) {
      location.replace("/admin/login");
      return;
    }
    if (!response.ok) throw new Error();
    const result = await response.json();
    const newlyArrived = result.new.filter(reference => !seen.has(reference));
    result.new.forEach(reference => seen.add(reference));
    if (previous !== result.html) {
      const focused = document.activeElement;
      const reference = focused.closest("[data-ref]")?.dataset.ref;
      const value = focused.value;
      grid.innerHTML = result.html;
      previous = result.html;
      if (reference) {
        const row = Array.from(grid.children).find(card => card.dataset.ref === reference);
        Array.from(row?.querySelectorAll("button") || []).find(button => button.value === value)?.focus();
      }
    }
    if (newlyArrived.length) status.textContent = t("New orders: {orders}").replace("{orders}", newlyArrived.map(id => "#" + id).join(", "));
    else if (status.dataset.offline) status.textContent = t("Updates automatically every 4 seconds.");
    delete status.dataset.offline;
  } catch {
    status.dataset.offline = "1";
    status.textContent = t("Could not refresh orders. Reconnecting…");
  } finally {
    refreshing = false;
  }
}

refreshQueue();
setInterval(refreshQueue, 4000);
document.addEventListener("visibilitychange", refreshQueue);
