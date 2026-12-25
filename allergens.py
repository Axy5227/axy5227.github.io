"""Kitchen allergen reviews and approval of the selected recipe."""

from datetime import datetime, timezone
from hashlib import sha256
from html import escape
import json

import catalog
import menu_options
import migrations


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS allergen_reviews (
        item_id TEXT NOT NULL, option_key TEXT NOT NULL,
        names TEXT NOT NULL, fingerprint TEXT, reviewed_at TEXT,
        PRIMARY KEY (item_id, option_key)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS demo_allergen_reviews (
        item_id TEXT NOT NULL, option_key TEXT NOT NULL,
        names TEXT NOT NULL, fingerprint TEXT NOT NULL,
        PRIMARY KEY (item_id, option_key)
    )""")


def demo_reviews(db, reviews):
    return {(row["item_id"], row["option_key"]): row for row in db.execute("SELECT * FROM demo_allergen_reviews")
            if (row["item_id"], row["option_key"]) not in reviews}


def load(db):
    return {(row["item_id"], row["option_key"]): row for row in db.execute("SELECT * FROM allergen_reviews")}


def fingerprint(parts):
    return sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def base_fingerprint(item):
    return fingerprint([item["name"], item["description"], sorted(item.get("allergens", ())), item.get("included", ())])


def option_key(index, choice):
    return f'{index}:{choice["id"]}'


def option_fingerprint(group, option, names):
    return fingerprint([group["label"], option["label"], sorted(option["allergens"]), sorted(names)])


def own_recipe(item, reviews):
    row = reviews.get((item["id"], ""))
    verified = bool(row and row["fingerprint"] == base_fingerprint(item))
    return (set(json.loads(row["names"])) if verified else set(), verified)


def custom_option(item_id, index, group, option, reviews):
    row = reviews.get((item_id, option_key(index, option)))
    names = json.loads(row["names"]) if row else list(option["allergens"])
    verified = bool(row and row["fingerprint"] == option_fingerprint(group, option, names))
    return names, verified


def combine(parts):
    return set().union(*(names for names, _ in parts)), all(verified for _, verified in parts)


def base_status(item, menu, reviews):
    included = [component_status(menu[key], menu, reviews) for key in item.get("included", ())]
    return combine([own_recipe(item, reviews), *included])


def component_status(item, menu, reviews):
    defaults = [choice_status(item["id"], index, group, group["choices"][0], menu, reviews)
                for index, group in enumerate(menu_options.groups(item["id"]))]
    return combine([base_status(item, menu, reviews), *defaults])


def choice_status(item_id, index, group, option, menu, reviews):
    if option["component"]:
        return component_status(menu[option["component"]], menu, reviews)
    names, verified = custom_option(item_id, index, group, option, reviews)
    return set(names) if verified else set(), verified


def revision(digest, verified):
    return fingerprint([digest, verified])


def save(db, form):
    key = form.get("item", "")
    menu = catalog.load(db)
    if key not in menu:
        raise ValueError("Unknown menu item.")
    slot = form.get("option", "")
    action = form.get("action")
    if action not in {"draft", "approve"}:
        raise ValueError("Choose whether to save a draft or approve the entry.")
    if action == "approve" and form.get("reviewed") != "1":
        raise ValueError("Confirm that the kitchen has checked this entry first.")
    names = catalog.parse_allergens(form.get("allergens", ""))
    reviews = load(db)
    if slot:
        found = next(((group, option) for index, group in enumerate(menu_options.groups(key))
                      for option in group["choices"] if option_key(index, option) == slot and not option["component"]), None)
        if not found:
            raise ValueError("Unknown dish option.")
        index = int(slot.split(":", 1)[0])
        old_names, verified = custom_option(key, index, *found, reviews)
        current = revision(option_fingerprint(*found, old_names), verified)
        digest = option_fingerprint(*found, names)
    else:
        _, verified = own_recipe(menu[key], reviews)
        current = revision(base_fingerprint(menu[key]), verified)
        digest = base_fingerprint(menu[key] | {"allergens": names})
    if form.get("revision") != current:
        raise ValueError("The allergen information changed. Review the current entry again.")
    if not slot:
        catalog.set_allergens(db, key, names)
    reviewed_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S") if action == "approve" else None
    db.execute("""INSERT INTO allergen_reviews (item_id, option_key, names, fingerprint, reviewed_at)
                  VALUES (?, ?, ?, ?, ?)
                  ON CONFLICT(item_id, option_key) DO UPDATE SET names = excluded.names,
                  fingerprint = excluded.fingerprint, reviewed_at = excluded.reviewed_at""",
               (key, slot, json.dumps(names, ensure_ascii=False),
                digest if reviewed_at else None, reviewed_at))


def add_missing(db, original):
    """Once, add the allergens that the dishes in menu.json have gained to a menu that already exists.

    Nothing is removed. A dish that staff have rewritten is left alone. An entry that was
    approved stays approved with the longer list; any other entry stays a draft.
    """
    if not migrations.once(db, "2026-12-celery-soy-sulphites"):
        return
    menu, reviews = catalog.load(db), load(db)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    def store(key, slot, names, digest, verified):
        db.execute("""INSERT INTO allergen_reviews (item_id, option_key, names, fingerprint, reviewed_at)
                      VALUES (?, ?, ?, ?, ?)
                      ON CONFLICT(item_id, option_key) DO UPDATE SET names = excluded.names,
                      fingerprint = excluded.fingerprint, reviewed_at = excluded.reviewed_at""",
                   (key, slot, json.dumps(names, ensure_ascii=False),
                    digest if verified else None, now if verified else None))

    for key, seeded in original.items():
        item = menu.get(key)
        if not item or any(item[field] != seeded[field] for field in ("name", "description")):
            continue
        names = list(dict.fromkeys([*item["allergens"], *seeded.get("allergens", ())]))
        if len(names) > len(item["allergens"]):
            _, verified = own_recipe(item, reviews)
            catalog.set_allergens(db, key, names)
            store(key, "", names, base_fingerprint(item | {"allergens": names}), verified)
        for index, group in enumerate(menu_options.groups(key)):
            wanted = {choice["id"]: choice.get("allergens", ()) for entry in menu_options.SEED["groups"].get(key, ())
                      if entry["label"] == group["label"] for choice in entry["choices"]}
            for option in group["choices"]:
                if option["component"]:
                    continue
                current, verified = custom_option(key, index, group, option, reviews)
                names = list(dict.fromkeys([*current, *wanted.get(option["id"], ())]))
                if len(names) > len(current):
                    store(key, option_key(index, option), names, option_fingerprint(group, option, names), verified)


def describe(item, menu, reviews):
    """The approved allergens of a dish and its choices, as plain English for the chatbot."""
    names, verified = base_status(item, menu, reviews)
    unknown = "NOT CONFIRMED by the kitchen"
    groups = menu_options.groups(item["id"])
    if any(option["component"] for group in groups for option in group["choices"]):
        # A meal deal: its own list is empty or covers only the fixed part, such as the focaccia.
        fixed = f" plus {', '.join(sorted(names))} from the fixed items" if names else ""
        return "allergens: those of each dish the guest chooses" + (fixed if verified else f"; the rest is {unknown}")
    parts = ["allergens: " + ((", ".join(sorted(names)) or "none listed") if verified else unknown)]
    for index, group in enumerate(groups):
        for option in group["choices"]:
            extra, checked = choice_status(item["id"], index, group, option, menu, reviews)
            if extra or not checked:
                parts.append(f"{group['label']} \"{option['label']}\" adds allergens: "
                             + (", ".join(sorted(extra)) if checked else unknown))
    return "; ".join(parts)


def badge(verified):
    if verified:
        return '<span class="pill allergen-approved">Kitchen approved</span>'
    return '<span class="pill allergen-pending">Awaiting kitchen approval</span>'


def demo_badge(names):
    if names is None:
        return ""
    values = ", ".join(escape(name) for name in sorted(names))
    details = f'<span>Example allergen list</span> · {values}' if values else 'No allergens entered for this example.'
    return f'<span class="pill allergen-demo">Simulated review</span><p class="field-help">{details}</p>'


def form_html(item_id, slot, title, names, verified, csrf, version, demo_names=None):
    return f"""<section class="allergen-editor-entry" data-review="{slot or 'base'}">
      <header><h3>{escape(title)}</h3>{badge(verified)}</header>
      {demo_badge(demo_names)}
      <form method="post" action="/admin/allergens">
        <input type="hidden" name="csrf" value="{escape(csrf, quote=True)}">
        <input type="hidden" name="item" value="{item_id}">
        <input type="hidden" name="option" value="{slot}">
        <input type="hidden" name="revision" value="{version}">
        <label>Allergens (comma-separated)<input name="allergens" maxlength="820" value="{escape(', '.join(names), quote=True)}"></label>
        <label class="admin-check"><input type="checkbox" name="reviewed" value="1"> The kitchen has checked the ingredients and allergen information.</label>
        <div class="allergen-actions">
          <button name="action" value="approve">Approve allergens</button>
          <button class="secondary" name="action" value="draft">Save as draft</button>
        </div>
      </form>
    </section>"""


def admin_view(db, csrf, requested="", saved=False, error="", demo=False):
    menu, reviews = catalog.load(db), load(db)
    samples = demo_reviews(db, reviews) if demo else {}
    key = requested if requested in menu else next(iter(menu))
    item = menu[key]
    pick = "".join(f'<option value="{id_}"{" selected" if id_ == key else ""}>{escape(entry["name"])}</option>'
                   for id_, entry in menu.items())
    note = '<p class="confirmation" role="status">Changes saved.</p>' if saved else ""
    alert = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    _, verified = own_recipe(item, reviews)
    sample, sample_checked = own_recipe(item, samples)
    base = form_html(key, "", "Base recipe", item.get("allergens", ()), verified, csrf,
                     revision(base_fingerprint(item), verified), sample if sample_checked else None)
    inherited = []
    for component in item.get("included", ()):
        _, checked = component_status(menu[component], menu, reviews)
        sample, sample_checked = component_status(menu[component], menu, reviews | samples) if samples and not checked else ((), False)
        example = demo_badge(sample) if sample_checked else ""
        inherited.append(f'<li><a href="/admin/allergens?item={component}">{escape(menu[component]["name"])}</a> {badge(checked)}{example}</li>')
    group_cards = []
    for index, group in enumerate(menu_options.groups(key)):
        rows = []
        for option in group["choices"]:
            related = option["component"]
            if related:
                _, checked = component_status(menu[related], menu, reviews)
                sample, sample_checked = component_status(menu[related], menu, reviews | samples) if samples and not checked else ((), False)
                example = demo_badge(sample) if sample_checked else ""
                rows.append(f'<div><a href="/admin/allergens?item={related}">{escape(menu[related]["name"])}</a> {badge(checked)}{example}</div>')
            else:
                names, checked = custom_option(key, index, group, option, reviews)
                sample, sample_checked = custom_option(key, index, group, option, samples)
                rows.append(form_html(key, option_key(index, option), option["label"], names, checked, csrf,
                                      revision(option_fingerprint(group, option, names), checked),
                                      sample if sample_checked else None))
        group_cards.append(f'<details class="panel allergen-group" open><summary>{escape(group["label"])}</summary>{"".join(rows)}</details>')
    fixed = f'<div><h2>Included components</h2><ul>{"".join(inherited)}</ul></div>' if inherited else ""
    return f"""<section class="allergen-admin">
      <div class="staff-heading"><h1>Allergen approvals</h1></div>
      <p>Only kitchen-approved information appears as verified on the menu.</p>
      <form class="allergen-picker" method="get" action="/admin/allergens">
        <label><span id="allergen-item-label">Dish or meal deal</span><select name="item" aria-labelledby="allergen-item-label">{pick}</select></label>
        <button type="submit" class="secondary">Open allergen review</button>
      </form>
      {note}{alert}
      <h2 data-user-content>{escape(item["name"])}</h2>
      <p class="field-help">Leave the list empty only if the kitchen has checked the recipe and has no allergens to list.</p>
      {base}{fixed}
      <div class="allergen-configurations">{"".join(group_cards)}</div>
    </section>"""

