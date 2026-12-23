"use strict";

// Invites guests on the front page to join the club and spin the wheel.
(() => {
  const popup = document.querySelector("#club-popup");
  if (!popup) return;
  const CLOSED = "nordic-club-popup-closed";
  const DELAY = 3000;
  const PAUSE = 7 * 24 * 3600 * 1000;
  const strings = JSON.parse(document.querySelector("#locale-data")?.textContent || "{}");
  const t = (key, values = {}) => (strings[key] || key).replace(/\{(\w+)\}/g, (_, name) => values[name]);

  function wanted() {
    try {
      if (sessionStorage.getItem("nordic-club-session")) return false;
      if (Date.now() - Number(localStorage.getItem(CLOSED)) < PAUSE) return false;
    } catch {}
    // Never in the way of an order, another dialog, the chat or a link to a place on the page.
    return !location.hash && !location.search.includes("betaling") && !document.querySelector("dialog[open]")
      && document.querySelector("#cart-count").textContent === "0"
      && document.querySelector("#confirmation").hidden && document.querySelector("#chat-panel")?.hidden !== false;
  }

  popup.addEventListener("close", () => {
    try { localStorage.setItem(CLOSED, String(Date.now())); } catch {}
  });
  popup.addEventListener("click", event => {
    if (event.target === popup) popup.close();
  });
  popup.querySelector("a.button").addEventListener("click", () => {
    try { localStorage.setItem(CLOSED, String(Date.now())); } catch {}
  });
  setTimeout(() => {
    if (!wanted()) return;
    const prizes = JSON.parse(popup.dataset.prizes);
    window.prizeWheel.draw(popup.querySelector("svg"), prizes, t);
    window.prizeWheel.chances(popup.querySelector("ul"), prizes, t);
    popup.showModal();
  }, DELAY);
})();
