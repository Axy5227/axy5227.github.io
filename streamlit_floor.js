export default function ({ parentElement, data, setTriggerValue }) {
  const plan = parentElement.querySelector(".dining-plan");
  const status = parentElement.querySelector(".move-status");
  const tiles = new Map();
  let drag;

  for (const table of data.tables) {
    const tile = document.createElement("div");
    tile.className = "dining-table " + table.state;
    const title = document.createElement("strong");
    title.textContent = table.title;
    const description = document.createElement("span");
    description.textContent = table.label;
    tile.append(title, description);
    if (table.booking) {
      const grip = document.createElement("button");
      grip.type = "button";
      grip.className = "move-grip";
      grip.textContent = "⠿";
      grip.setAttribute("aria-label", data.moveLabel + " · " + table.title);
      grip.addEventListener("pointerdown", event => {
        if (drag || !event.isPrimary || event.button !== 0) return;
        drag = { pointer: event.pointerId, x: event.clientX, y: event.clientY, grip, table, active: false };
        grip.setPointerCapture(event.pointerId);
      });
      grip.addEventListener("pointermove", event => {
        if (!drag || event.pointerId !== drag.pointer) return;
        if (!drag.active && Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 8) return;
        drag.active = true;
        status.textContent = Object.keys(table.booking.targets).length ? data.dropLabel : data.noTargets;
        for (const [number, target] of tiles) {
          target.classList.toggle("drop-valid", Boolean(table.booking.targets[number]));
        }
      });
      grip.addEventListener("pointerup", event => {
        if (!drag || event.pointerId !== drag.pointer) return;
        const target = [...tiles].find(([, node]) => {
          const bounds = node.getBoundingClientRect();
          return event.clientX >= bounds.left && event.clientX <= bounds.right && event.clientY >= bounds.top && event.clientY <= bounds.bottom;
        });
        if (drag.active && target) {
          const value = table.booking.targets[target[0]];
          if (value) setTriggerValue("drop", { reference: table.booking.reference, assigned: table.booking.assigned,
            tables: value, key: `${Date.now()}-${event.pointerId}` });
          else status.textContent = table.booking.reasons[target[0]] || data.cancelLabel;
        } else if (drag.active) status.textContent = data.cancelLabel;
        finish();
      });
      grip.addEventListener("pointercancel", () => finish());
      grip.addEventListener("lostpointercapture", () => finish());
      grip.addEventListener("click", event => {
        if (!event.detail) status.textContent = data.buttonLabel;
      });
      tile.append(grip);
    }
    tiles.set(String(table.number), tile);
  }

  function finish() {
    const preceding = drag;
    drag = null;
    if (preceding?.grip.hasPointerCapture(preceding.pointer)) preceding.grip.releasePointerCapture(preceding.pointer);
    for (const tile of tiles.values()) tile.classList.remove("drop-valid");
  }

  plan.replaceChildren(...tiles.values());
  status.textContent = data.hint;
  return finish;
}
