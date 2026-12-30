"use strict";

// The checkout page: show the QR code and move on when the phone has paid.
(() => {
  const checkout = document.querySelector("#qr-checkout");
  if (!checkout) return;
  // An admin's session is part of the address (/s/...) and must never end up in the code.
  const prefix = (document.documentElement.dataset.sitePrefix || "").replace(/\/s\/[^/]+/, "");
  const order = checkout.dataset.order;
  const scan = checkout.querySelector("#qr-scan");
  const code = scan.querySelector("img");
  code.addEventListener("error", () => { scan.hidden = true; });
  code.src = prefix + "/api/payment-qr?" + new URLSearchParams({ order, site: location.origin + prefix });
  scan.hidden = false;
  let finished = false;
  let checking = false;

  async function check() {
    if (finished || checking || document.hidden) return;
    checking = true;
    try {
      const response = await fetch(prefix + "/api/payment-status?" + new URLSearchParams({ order }));
      const { state } = await response.json();
      if (finished || !["paid", "closed"].includes(state)) return;
      finished = true;
      if (state === "paid") {
        scan.hidden = true;
        checkout.querySelector(".payment-actions").hidden = true;
        checkout.querySelector(".payment-received span").hidden = false;
      }
      // The payment page itself leads on to the order, or back to the cart.
      setTimeout(() => location.reload(), state === "paid" ? 1200 : 0);
    } catch {
      // Offline for a moment: the next check tries again.
    } finally {
      checking = false;
    }
  }

  checkout.addEventListener("submit", () => { finished = true; });
  document.addEventListener("visibilitychange", check);
  setInterval(check, 2000);
})();

// The phone: drag the button all the way to the right to pay.
(() => {
  const swipe = document.querySelector("#swipe");
  if (!swipe) return;
  const form = document.querySelector("#swipe-form");
  const handle = swipe.querySelector(".swipe-handle");
  const busy = swipe.querySelector(".swipe-busy span");
  let start = null;
  let paying = false;
  swipe.hidden = false;

  const room = () => swipe.clientWidth - handle.offsetWidth - 2 * handle.offsetLeft;

  function move(distance) {
    swipe.style.setProperty("--moved", distance + "px");
    swipe.style.setProperty("--progress", room() ? distance / room() : 0);
  }

  function pay() {
    if (paying) return;
    paying = true;
    move(room());
    swipe.classList.add("paying");
    busy.hidden = false;
    form.submit();
  }

  function release(event, completed) {
    if (start === null) return;
    const distance = event.clientX - start;
    start = null;
    swipe.classList.remove("dragging");
    if (completed && distance >= room() * .9) pay();
    else move(0);
  }

  handle.addEventListener("pointerdown", event => {
    if (paying || !event.isPrimary || event.button !== 0) return;
    start = event.clientX;
    handle.setPointerCapture(event.pointerId);
    swipe.classList.add("dragging");
  });
  handle.addEventListener("pointermove", event => {
    if (start !== null) move(Math.min(room(), Math.max(0, event.clientX - start)));
  });
  handle.addEventListener("pointerup", event => release(event, true));
  handle.addEventListener("pointercancel", event => release(event, false));
  // A click without a pointer comes from the keyboard or a screen reader, which cannot swipe.
  handle.addEventListener("click", event => { if (event.detail === 0) pay(); });
  // Coming back with the browser's back button: ask the server whether the order is paid.
  window.addEventListener("pageshow", event => { if (event.persisted) location.reload(); });
})();
