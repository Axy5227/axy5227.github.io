"""Persist and display automatic pickup progress for demo payments."""

from datetime import datetime
import time


STAGES = {
    "new": "Received", "accepted": "Preparing", "ready": "Ready for pickup",
    "completed": "Picked up", "cancelled": "Cancelled",
}
DELIVERY_STAGES = STAGES | {"ready": "Out for delivery", "completed": "Delivered"}


def stages(row):
    return DELIVERY_STAGES if row["fulfilment"] == "delivery" else STAGES


def start_demo(db, row, preparation_minutes, now=None):
    instant = int(time.time()) if now is None else now
    if row["pickup_at"]:
        ready_at = int(datetime.fromisoformat(row["pickup_at"]).timestamp())
    else:
        ready_at = instant + preparation_minutes * 60
    remaining = max(0, ready_at - instant)
    intake = min(60, max(1, remaining // 5))
    preparing_at = min(ready_at, max(instant + intake, ready_at - preparation_minutes * 60))
    db.execute("UPDATE orders SET paid = 1, demo_prepare_at = ?, demo_ready_at = ? WHERE id = ?",
               (preparing_at, ready_at, row["id"]))


def advance(db, now=None, receipt=None):
    instant = int(time.time()) if now is None else now
    conditions = """paid = 1 AND demo_ready_at IS NOT NULL
                  AND ((status = 'new' AND demo_prepare_at <= ?) OR
                       (status = 'accepted' AND demo_ready_at <= ?))"""
    params = [instant, instant]
    if receipt:
        conditions += " AND receipt_token = ?"
        params.append(receipt)
    if db.execute("SELECT 1 FROM orders WHERE " + conditions + " LIMIT 1", params).fetchone():
        # The same predicate in the update protects manual changes made after the read.
        db.execute("""UPDATE orders SET status = CASE WHEN demo_ready_at <= ? THEN 'ready' ELSE 'accepted' END
                      WHERE """ + conditions, [instant, *params])


def snapshot(row):
    return {
        "status": row["status"],
        "status_label": stages(row)[row["status"]],
        "demo": row["demo_ready_at"] is not None,
        "server_ms": int(time.time() * 1000),
        "ready_ms": row["demo_ready_at"] * 1000 if row["demo_ready_at"] is not None else None,
    }


def panel(row):
    data = snapshot(row)
    current = data["status"]
    index = list(STAGES).index(current)
    steps = "".join(
        f'<li data-step="{key}" class="{"done" if position < index else ""}"'
        + (' aria-current="step"' if key == current else "") + f'><span>{label}</span></li>'
        for position, (key, label) in enumerate(stages(row).items()) if key != "cancelled"
    )
    has_timer = data["demo"] and current in {"new", "accepted"}
    demo_label = '<p class="tracking-demo">Demo order · Status advances automatically</p>' if data["demo"] else ""
    return f"""<section id="order-tracking" class="tracking-panel" aria-labelledby="tracking-title"
      data-status="{current}" data-ready-ms="{data["ready_ms"] or ''}" data-server-ms="{data["server_ms"]}">
      {demo_label}
      <h2 id="tracking-title">Track your order</h2>
      <p class="tracking-current" role="status"><span class="pill" id="tracking-status">{data["status_label"]}</span></p>
      <div id="tracking-timer" class="tracking-timer" {'' if has_timer else 'hidden'}>
        <span>{"Estimated time until it leaves the kitchen" if row["fulfilment"] == "delivery" else "Estimated time until pickup"}</span>
        <strong id="tracking-countdown" role="timer"></strong>
      </div>
      <ol class="tracking-steps" aria-label="Order progress" {'hidden' if current == "cancelled" else ''}>{steps}</ol>
      <p id="tracking-offline" class="field-help" role="status" hidden>Could not refresh the order. Trying again shortly.</p>
    </section>"""

