"""The Customer club page in admin: figures, the wheel's settings and the members."""

from html import escape

import club
import wheel


def masked(email):
    """Hide most of an address. The demo's admin login is public."""
    name, domain = email.rsplit("@", 1)
    return f"{name[0]}•••@{domain}"


def prize_name(prize):
    return f"{prize['value']}% off" if prize["kind"] == "percent" else f"Free {prize['item'] or prize['item_id']}"


def figures(db):
    count = lambda query: db.execute(query).fetchone()[0]
    buyers = [row["orders"] for row in db.execute("""SELECT COUNT(*) AS orders FROM orders
        WHERE customer_id IS NOT NULL AND status <> 'cancelled' AND (payment NOT IN ('demo', 'qr') OR paid = 1)
        GROUP BY customer_id""")]
    return (("Accounts", count("SELECT COUNT(*) FROM customers")),
            ("Spins", count("SELECT COUNT(*) FROM wheel_spins")),
            ("Discounts used", count("SELECT COUNT(*) FROM rewards WHERE status = 'used'")),
            ("Total discount", club.money(count(
                "SELECT COALESCE(SUM(o.discount_amount), 0) FROM orders o JOIN rewards r ON r.order_ref = o.reference WHERE r.status = 'used'"))),
            ("Customers with two or more orders",
             f"{100 * sum(orders > 1 for orders in buyers) // len(buyers)} %" if buyers else "–"))


def members(db):
    rows = db.execute("""SELECT c.email, c.name, c.created, c.verified_at, r.status, r.kind, r.value, r.item_id, m.name AS item
        FROM customers c LEFT JOIN rewards r ON r.customer_id = c.id AND r.source IN ('welcome', 'wheel')
        LEFT JOIN menu_items m ON m.id = r.item_id ORDER BY c.id DESC LIMIT 30""").fetchall()
    states = {"available": "Not used", "reserved": "On an open order", "used": "Used"}
    return "".join(f"""<li><div><strong data-user-content>{escape(masked(row["email"]))}</strong>
          <p class="field-help"><span data-user-content>{escape(row["name"])}</span> · {row["created"][:10]} ·
            <span>{"Email confirmed" if row["verified_at"] else "Email not confirmed"}</span></p></div>
        <p>{f'<span>{escape(prize_name(row))}</span> · <span>{states[row["status"]]}</span>' if row["status"] else "<span>No prize yet</span>"}</p></li>"""
                   for row in rows)


def view(db, csrf, *, saved=False, error="", form=None):
    config, prizes = wheel.settings(db), wheel.with_chances(wheel.every_prize(db))
    # After an error the form keeps what was typed; the chances are still the saved ones.
    value = lambda name, current: escape(str(form.get(name, "") if form else current), quote=True)
    checked = " checked" if (form.get("wheel") == "1" if form else config["wheel"]) else ""
    rows = "".join(f"""<tr><th scope="row" id="prize{prize["id"]}">{escape(prize_name(prize))}</th>
        <td><input name="weight{prize["id"]}" type="number" min="0" max="1000" value="{value(f"weight{prize['id']}", prize["weight"])}" aria-labelledby="prize{prize["id"]} weight-title" required></td>
        <td>{prize["chance"]:.1f} %</td></tr>""" for prize in prizes)
    note = '<p class="confirmation" role="status">Changes saved.</p>' if saved else ""
    alert = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    entries = members(db)
    return f"""<section class="club-admin"><div class="staff-heading"><h1>Customer club</h1></div>{note}{alert}
      <dl class="club-figures">{"".join(f"<div><dt>{label}</dt><dd>{number}</dd></div>" for label, number in figures(db))}</dl>
      <section class="panel availability" aria-labelledby="wheel-admin"><h2 id="wheel-admin">Wheel of prizes</h2>
        <p class="field-help">Changes apply to new spins only. A higher weight gives a higher chance, and 0 removes the prize from the wheel.</p>
        <form method="post" action="/admin/club"><input type="hidden" name="csrf" value="{escape(csrf, quote=True)}">
          <label class="admin-check"><input type="checkbox" name="wheel" value="1"{checked}> New customers can spin the wheel</label>
          <p class="field-help">When the wheel is off, new customers get 10% off their first order instead.</p>
          <table class="prize-table"><thead><tr><th scope="col">Prize</th><th scope="col" id="weight-title">Weight</th><th scope="col">Chance</th></tr></thead>
            <tbody>{rows}</tbody></table>
          <div class="service-fields">
            <label>Minimum order in VND <input name="minimum" type="number" min="0" max="5000000" step="1000" value="{value("minimum", config["minimum"])}" required></label>
            <label>Highest discount in VND <input name="maximum" type="number" min="1000" max="1000000" step="1000" value="{value("maximum", config["maximum"])}" required></label>
            <label>Days to use the prize <input name="days" type="number" min="1" max="90" value="{value("days", config["days"])}" required></label>
          </div>
          <button>Save customer club settings</button>
        </form></section>
      <section class="panel availability" aria-labelledby="members-title"><h2 id="members-title">Newest customers</h2>
        <p class="field-help">Emails are partly hidden, because the demo admin is open to everyone.</p>
        {f'<ul class="club-members">{entries}</ul>' if entries else "<p>No customers yet.</p>"}</section></section>"""
