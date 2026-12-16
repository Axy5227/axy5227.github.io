"use strict";

const grid = document.querySelector("#order-grid");
const status = document.querySelector("#queue-status");
const queueFilter = document.querySelector("#queue-filter");
const queueSearch = document.querySelector("#queue-search");
const queueCount = document.querySelector("#queue-count");
const strings = JSON.parse(document.querySelector("#locale-data")?.textContent || "{}");
const t = key => strings[key] || key;
const initial = Array.from(grid.querySelectorAll("[data-ref]"), card => card.dataset.ref);
const seen = new Set(initial);
let previous;
let refreshing = false;

function filterQueue() {
  const search = queueSearch.value.trim().toLocaleLowerCase();
  const filter = queueFilter.value;
  let count = 0;
  for (const card of grid.querySelectorAll("[data-ref]")) {
    const state = card.dataset.status;
    const matches = filter === "all" || filter === state ||
      (filter === "active" && !["completed", "cancelled"].includes(state));
    card.hidden = !matches || !card.textContent.toLocaleLowerCase().includes(search);
    if (!card.hidden) count++;
  }
  const message = count ? t("Matching orders: {count}").replace("{count}", count) : t("No orders match.");
  if (queueCount.textContent !== message) queueCount.textContent = message;
}

queueSearch.addEventListener("input", filterQueue);
queueFilter.addEventListener("change", filterQueue);
filterQueue();

async function refreshQueue() {
  if (refreshing || document.hidden) return;
  refreshing = true;
  try {
    const response = await fetch((document.documentElement.dataset.sitePrefix || "") + "/admin/queue");
    if (response.status === 403) {
      location.replace((document.documentElement.dataset.sitePrefix || "") + "/admin/login");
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
      filterQueue();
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
