"use strict";

const plan = document.querySelector("#booking-floor");
const grid = plan?.querySelector(".floor-tables");
const form = plan?.querySelector("#floor-drag-form");

if (grid && form && window.PointerEvent) {
  const status = plan.querySelector("#floor-drag-status");
  const words = JSON.parse(document.querySelector("#locale-data")?.textContent || "{}");
  const tell = message => {
    const booked = /^Booked from (\d\d:\d\d)$/.exec(message || "");
    status.textContent = booked ? (words["Booked from {time}"] || "Booked from {time}").replace("{time}", booked[1])
      : words[message] || message;
  };
  const tables = [...grid.querySelectorAll("[data-floor-table]")];
  let drag;
  let suppressClickUntil = 0;

  function hitTest(x, y) {
    const table = document.elementFromPoint(x, y)?.closest("[data-floor-table]");
    return grid.contains(table) ? table : null;
  }

  function updatePosition() {
    const { x, y, preview, previewWidth, previewHeight, choices } = drag;
    preview.style.left = Math.max(0, Math.min(x + 14, window.innerWidth - previewWidth - 4)) + "px";
    preview.style.top = Math.max(0, y - previewHeight - 12) + "px";
    const table = hitTest(x, y);
    if (drag.over === table) return;
    drag.over?.classList.remove("drop-hover");
    drag.over = table;
    if (!table) return;
    const [target, reason] = choices[table.dataset.floorTable];
    if (target) table.classList.add("drop-hover");
    // Explain at once why a table that looks free cannot take the booking.
    tell(target ? "Drop on a highlighted table." : reason);
  }

  function scrollNearEdge() {
    const bounds = grid.getBoundingClientRect();
    const viewport = window.innerHeight;
    const direction = drag.y < 100 && bounds.top < 90 ? -1 :
      drag.y > viewport - 52 && bounds.bottom > viewport - 45 ? 1 : 0;
    if (direction) {
      window.scrollBy({ top: direction * 9, behavior: "instant" });
      updatePosition();
    }
    // On a narrow screen the room scrolls sideways inside its frame.
    const room = grid.closest(".floor-scroll");
    if (room && room.scrollWidth > room.clientWidth) {
      const edges = room.getBoundingClientRect();
      const sideways = drag.x < edges.left + 40 ? -1 : drag.x > edges.right - 40 ? 1 : 0;
      if (sideways) {
        room.scrollLeft += sideways * 9;
        updatePosition();
      }
    }
    drag.frame = requestAnimationFrame(scrollNearEdge);
  }

  function start() {
    const { source, choices, pointer } = drag;
    grid.setPointerCapture(pointer);
    const preview = document.createElement("div");
    preview.className = "floor-drag-preview";
    preview.setAttribute("aria-hidden", "true");
    preview.textContent = source.closest("li").querySelector(".floor-table strong").textContent;
    document.body.append(preview);
    drag.preview = preview;
    drag.previewWidth = preview.offsetWidth;
    drag.previewHeight = preview.offsetHeight;
    grid.classList.add("floor-dragging");
    source.closest("li").classList.add("drop-source");
    for (const table of tables) {
      table.classList.toggle("drop-valid", Boolean(choices[table.dataset.floorTable][0]));
    }
    tell(tables.some(table => table.classList.contains("drop-valid"))
      ? "Drop on a highlighted table."
      : "No tables are available for the full reservation.");
    updatePosition();
    drag.frame = requestAnimationFrame(scrollNearEdge);
  }

  function finish(event, cancelled = false) {
    if (!drag || (event.type !== "keydown" && event.pointerId !== drag.pointer)) return;
    const { pointer, preview, choices, source, frame } = drag;
    drag = null;
    if (!preview) return;
    cancelAnimationFrame(frame);
    if (grid.hasPointerCapture(pointer)) grid.releasePointerCapture(pointer);
    preview.remove();
    grid.classList.remove("floor-dragging");
    for (const table of tables) table.classList.remove("drop-valid", "drop-hover", "drop-source");
    suppressClickUntil = performance.now() + 360;
    const destination = !cancelled && hitTest(event.clientX, event.clientY);
    const [target, reason] = destination ? choices[destination.dataset.floorTable] : [];
    if (!target) {
      tell(reason || "Booking move cancelled.");
      return;
    }
    form.elements.reference.value = source.dataset.bookingRef;
    form.elements.assigned.value = source.dataset.assigned;
    form.elements.tables.value = target;
    tell("Moving booking…");
    form.requestSubmit();
  }

  grid.addEventListener("pointerdown", event => {
    if (drag || !event.isPrimary || event.button !== 0) return;
    const tile = event.target.closest("[data-floor-table]");
    const source = event.target.closest(".floor-grip") || (event.pointerType === "mouse" && tile?.querySelector(".floor-grip"));
    if (!source) return;
    drag = { source, choices: JSON.parse(source.dataset.moveTargets), pointer: event.pointerId,
      startX: event.clientX, startY: event.clientY, x: event.clientX, y: event.clientY };
  });

  window.addEventListener("pointermove", event => {
    if (!drag || event.pointerId !== drag.pointer) return;
    drag.x = event.clientX;
    drag.y = event.clientY;
    if (drag.preview) updatePosition();
    else if (Math.hypot(drag.x - drag.startX, drag.y - drag.startY) >= 8) start();
  });
  window.addEventListener("pointerup", event => finish(event));
  window.addEventListener("pointercancel", event => finish(event, true));
  grid.addEventListener("lostpointercapture", event => {
    if (event.target === grid) finish(event, true);
  });
  window.addEventListener("keydown", event => { if (event.key === "Escape" && drag?.preview) finish(event, true); });
  grid.addEventListener("dragstart", event => { if (drag) event.preventDefault(); });
  grid.addEventListener("contextmenu", event => { if (event.target.closest(".floor-grip")) event.preventDefault(); });
  grid.addEventListener("click", event => {
    if (event.detail && performance.now() < suppressClickUntil) {
      event.preventDefault();
      suppressClickUntil = 0;
    }
  }, { capture: true });
}
