"""Native Streamlit administration screens for Nordic Napels."""

import base64
from datetime import datetime, time, timedelta
import json
import secrets

import streamlit as st

import allergens
from app import MENU, ROOT, STATUS, classroom_login_card, database, kitchen_orders, money, pickup_label
import booking_floor
import bookings
import catalog
import gifts
import location
import localization
import menu_options
import operations
import showcase
from menu_runtime import language, notify, request, restaurant, staff_session, t


def drag_floor(assigned, choices):
    component = st.components.v2.component(
        "nordic_dining_room",
        html='<div class="dining-plan"></div><p class="move-status" role="status"></p>',
        css="""
        .dining-plan {display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:.55rem;}
        .dining-table {position:relative;display:flex;flex-direction:column;gap:.2rem;min-height:100px;
          background:#fbf5e3;color:#253122;border:1px solid #758479;border-radius:9px;padding:.6rem;overflow-wrap:anywhere;}
        .dining-table.confirmed {background:#fbe6a0;padding-bottom:48px;}
        .dining-table.seated {background:#253122;color:#fffcf4;padding-bottom:48px;}
        .dining-table.drop-valid {outline:3px dashed #253122;outline-offset:-4px;background:#dcead9;}
        .move-grip {position:absolute;bottom:3px;right:3px;width:44px;height:44px;touch-action:none;user-select:none;
          cursor:grab;background:#fffcf4;color:#253122;border:1px solid #758479;border-radius:6px;font-size:1.2rem;}
        .move-status {font-size:.85rem;margin:.5rem 0;color:var(--st-text-color,#253122);}
        """, js=(ROOT / "streamlit_floor.js").read_text(encoding="utf-8"))
    tiles = []
    for table, seats in booking_floor.SEATS.items():
        row = assigned.get(table)
        state = row["status"] if row else "free"
        label = t({"free": "Free", "confirmed": "Booked", "seated": "Seated"}[state])
        booking = None
        if row and (targets := choices.get(row["reference"])):
            booking = {"reference": row["reference"], "assigned": row["table_numbers"],
                       "targets": {number: ",".join(map(str, group)) for number, (group, _) in targets.items() if group},
                       "reasons": {number: t(reason) for number, (_, reason) in targets.items()}}
        tiles.append({"number": table, "label": f'{seats} {t("seats")} · {label}', "title": f'{t("Table")} {table:02d}',
                      "state": state, "booking": booking})
    result = component(data={"tables": tiles, "hint": t("Drag a booking using its handle."),
                             "moveLabel": t("Move booking"), "dropLabel": t("Drop on a highlighted table."),
                             "noTargets": t("No tables are available for the full reservation."),
                             "cancelLabel": t("Booking move cancelled."), "buttonLabel": t("Move a booking")},
                       key="streamlit_floor", on_drop_change=lambda: None)
    if isinstance(result.drop, dict) and result.drop.get("key") != st.session_state.get("floor_drop"):
        st.session_state["floor_drop"] = result.drop.get("key")
        fields = {name: result.drop.get(name, "") for name in ("reference", "assigned", "tables")}
        if all(isinstance(value, str) for value in fields.values()):
            save(bookings.move_booking, fields, message="Booking moved.")


def write(action, *args):
    if not staff_session():
        st.error(t("You do not have access to this action."))
        return
    try:
        with database(restaurant().db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            return True, action(db, *args)
    except ValueError as failure:
        st.error(t(str(failure)))
        return None


def save(action, *args, message="Changes saved."):
    if write(action, *args):
        notify(t(message))
        st.rerun()


def upload(value):
    return base64.b64encode(value.getvalue()).decode() if value else ""


@st.fragment(run_every="5s")
def orders():
    session = staff_session()
    if not session:
        st.rerun()
    with database(restaurant().db_path) as db:
        rows = kitchen_orders(db)
        paused = operations.settings(db)["paused"]
    if st.button(t("Resume orders" if paused else "Pause orders")):
        request("/admin/pause", form={"csrf": session["csrf"], "paused": str(int(not paused))})
        st.rerun()
    selected = st.selectbox(t("Show orders"), ("active", "all", *STATUS), format_func=lambda value: t(
        {"active": "Active orders", "all": "All orders"}.get(value, STATUS.get(value, (value,))[0])))
    search = st.text_input(t("Search orders")).casefold().strip()
    for row in rows:
        state = row["status"]
        if selected == "active" and state in {"completed", "cancelled"} or selected not in {"active", "all", state}:
            continue
        if search not in " ".join(str(row[key]) for key in ("reference", "name", "phone")).casefold():
            continue
        with st.container(border=True):
            st.text(f'#{row["reference"]} · {t(STATUS[state][0])} · {money(row["total"])}')
            st.text(f'{row["name"]} · {row["phone"]}')
            if row["pickup_at"]:
                st.text(pickup_label(row["pickup_at"]))
            for item in json.loads(row["items"]):
                st.text(f'{item["quantity"]} × {item["name"]}')
                if item.get("options"):
                    st.caption(" · ".join(item["options"]))
                if item.get("removals"):
                    st.warning(t("Ingredient removals") + " · " + ", ".join(item["removals"]))
            if row["note"]:
                st.text(row["note"])
            for code, label in STATUS[state][1].items():
                if code == "cancelled" and row["payment"] == "online" and row["paid"]:
                    continue
                if st.button(t(label), key=f'order-{row["id"]}-{code}'):
                    response, _, _ = request("/admin/status", form={"csrf": session["csrf"], "order": row["id"], "status": code})
                    if response == 303:
                        st.rerun()
                    st.error(t("The order status has changed. Reload the admin page."))
    if not rows:
        st.info(t("There are no orders yet."))


def menu_fields(categories, dish=None):
    dish = dish or {}
    names = categories
    category = st.selectbox(t("Category"), names, index=names.index(dish["category"]) if dish.get("category") in names else 0,
                            format_func=t)
    name = st.text_input(t("Dish name"), dish.get("name", ""), max_chars=80)
    description = st.text_area(t("Description"), dish.get("description", ""), max_chars=350)
    price = st.number_input(t("Price in VND"), min_value=0, max_value=99999999, value=dish.get("price", 0))
    return {"name": name, "description": description, "category": category, "price": str(price)}


def menu_editor():
    with database(restaurant().db_path) as db:
        categories = catalog.categories(db, MENU)
        menu = catalog.load(db, MENU)
        sold_out = {row[0] for row in db.execute("SELECT item_id FROM sold_out")}
    with st.expander(t("Add category")):
        with st.form("new_category"):
            name = st.text_input(t("Category name"), max_chars=50)
            if st.form_submit_button(t("Add category")):
                save(catalog.add_category, MENU, name)
    with st.expander(t("Add dish")):
        with st.form("new_dish"):
            values = menu_fields(categories)
            if st.form_submit_button(t("Add dish")):
                save(catalog.create_dish, MENU, values | {"create_id": secrets.token_hex(12)})
    category = st.selectbox(t("Category"), categories, format_func=t, key="edit_category")
    dishes = {key: item for key, item in menu.items() if item["category"] == category}
    if not dishes:
        st.info(t("No dishes in this category yet."))
        return
    key = st.selectbox(t("Dish name"), dishes.keys(), format_func=lambda item: dishes[item]["name"], key="edit_dish")
    item = dishes[key]
    with st.form(f"edit_menu_{key}"):
        values = menu_fields(categories, item)
        ingredient_list = ", ".join(label for _, label, _ in menu_options.removable_ingredients(item))
        values["removable_ingredients"] = st.text_input(t("Removable ingredients"), ingredient_list, max_chars=336)
        values["allergens"] = st.text_input(t("Allergens (comma-separated)"), ", ".join(item.get("allergens", ())), max_chars=820)
        photo = st.file_uploader(t("Replace image"), type=["jpg", "jpeg", "png", "webp"])
        restore = st.checkbox(t("Restore the original image")) if item.get("has_image") else False
        with st.expander(t("Optional translations")):
            for code, label in (("da", "Dansk"), ("vi", "Tiếng Việt"), ("de", "Deutsch"), ("fr", "Français")):
                current = item.get("translations", {}).get(code, {})
                values[f"name_{code}"] = st.text_input(f'{t("Dish name")} · {label}', current.get("name", ""), max_chars=80)
                values[f"description_{code}"] = st.text_area(f'{t("Description")} · {label}', current.get("description", ""), max_chars=350)
        if st.form_submit_button(t("Save dish"), type="primary"):
            if photo and photo.size > catalog.MAX_IMAGE_BYTES:
                st.error(t("Upload a JPEG, PNG or WebP image up to 2 MB."))
            else:
                save(catalog.update, MENU, values | {"item": key, "image_data": upload(photo),
                                                     "reset_image": str(int(restore)), "edit_removable_ingredients": "1"})
    if st.button(t("Make available" if key in sold_out else "Mark sold out")):
        status, _, _ = request("/admin/menu", form={"item": key, "available": "1" if key in sold_out else "0",
                                                    "csrf": staff_session()["csrf"]})
        if status == 303:
            st.rerun()


def reservation_admin():
    now = bookings.now()
    if selected_at := st.session_state.pop("show_demo_slot", None):
        st.session_state["floor_day"] = selected_at.date()
        st.session_state["floor_time"] = selected_at.time().replace(second=0, microsecond=0, tzinfo=None)
    a, b = st.columns(2)
    day = a.date_input(t("Date"), value=None if "floor_day" in st.session_state else now.date(), key="floor_day")
    clock = b.time_input(t("Floor plan time"), value=None if "floor_time" in st.session_state else time(18), step=1800, key="floor_time")
    if day is None or clock is None:
        return
    at = datetime.combine(day, clock, operations.LOCAL_ZONE)
    with database(restaurant().db_path) as db:
        active = booking_floor.active_between(db, at, at + timedelta(seconds=1))
        assigned = {int(value): row for row in active if row["starts_at"] <= at.isoformat()
                    for value in row["table_numbers"].split(",") if value}
        listed = db.execute("SELECT * FROM bookings WHERE starts_at >= ? AND starts_at < ? ORDER BY starts_at, id",
                            (day.isoformat(), (day + timedelta(days=1)).isoformat())).fetchall()
        config = bookings.settings(db)
        moving = bookings.movable_booking(db, st.session_state.get("floor_move", ""), now)
        targets = booking_floor.move_targets(db, moving) if moving else {}
        choices = {row["reference"]: booking_floor.move_targets(db, row) for row in active
                   if row["table_numbers"] and row["starts_at"] <= at.isoformat() and row["ends_at"] > now.isoformat()}
    st.subheader(t("Dining room floor plan"))
    drag_floor(assigned, choices)
    if moving:
        st.text(f'#{moving["reference"]} · {moving["guests"]} {t("Guests")}')
        st.caption(t("Choose a highlighted table. Availability is checked for the full reservation."))
        if st.button(t("Cancel move")):
            st.session_state.pop("floor_move", None)
            st.rerun()
    with st.expander(t("Move a booking"), expanded=bool(moving)), st.container(key="booking-floor"):
        for number in booking_floor.SEATS:
            row = assigned.get(number)
            state = "Seated" if row and row["status"] == "seated" else "Booked" if row else "Free"
            group, reason = targets.get(number, ((), ""))
            label = f'{t("Table")} {number:02d} · {booking_floor.SEATS[number]} {t("seats")} · {t(reason or state)}'
            if group and len(group) > 1:
                label += " · " + ", ".join(map(str, group))
            if st.button(label, key=f"floor-{number}", type="primary" if group else "secondary", width="stretch",
                             disabled=not group if moving else not (row and row["ends_at"] > now.isoformat())):
                if moving:
                    form = {"reference": moving["reference"], "assigned": moving["table_numbers"], "tables": ",".join(map(str, group))}
                    if write(bookings.move_booking, form):
                        st.session_state.pop("floor_move", None)
                        notify(t("Booking moved."))
                        st.rerun()
                else:
                    st.session_state["floor_move"] = row["reference"]
                    st.rerun()
    options = st.columns(2)
    if options[0].button(t("Load demo bookings")):
        result = write(bookings.seed_demo)
        if result:
            count, selected_at = result[1]
            st.session_state["show_demo_slot"] = selected_at
            notify(t("Demo bookings loaded." if count else "Demo bookings are already available."))
            st.rerun()
    if options[1].button(t("Clear demo bookings")):
        save(lambda db: db.execute("DELETE FROM bookings WHERE is_demo = 1"), message="Demo bookings cleared.")
    st.subheader(t("Reservations"))
    for row in listed:
        with st.expander(f'#{row["reference"]} · {bookings.display_time(row["starts_at"])} · {t(bookings.STATES[row["status"]])}'):
            st.text(f'{row["name"]} · {row["guests"]} {t("Guests")}')
            if row["phone"]:
                st.text(row["phone"])
            if row["is_demo"]:
                st.caption(t("Demo booking"))
            if row["table_numbers"]:
                st.caption(t("Tables") + " " + row["table_numbers"])
            for state, label in bookings.TRANSITIONS[row["status"]].items():
                if st.button(t(label), key=f'booking-{row["id"]}-{state}'):
                    save(bookings.change_status, {"reference": row["reference"], "status": state})
    with st.expander(t("Booking settings")):
        with st.form("booking_settings"):
            seats = st.number_input(t("Dining seats"), 1, booking_floor.CAPACITY, min(config["seats"], booking_floor.CAPACITY))
            max_party = st.number_input(t("Maximum party size"), 1, 20, config["max_party"])
            enabled = st.checkbox(t("Accept online table bookings"), value=bool(config["enabled"]))
            if st.form_submit_button(t("Save booking settings")):
                save(bookings.change_settings, {"seats": str(seats), "max_party": str(max_party), "enabled": str(int(enabled))})


def hours_and_location():
    with database(restaurant().db_path) as db:
        settings = operations.settings(db)
        contact = location.load(db)
    with st.form("hours"):
        lead = st.number_input(t("Preparation time (minutes)"), 5, 180, settings["lead"])
        pickup = st.number_input(t("Orders per 15 minutes"), 1, 60, settings["capacity"])
        fields = {"lead": str(lead), "capacity": str(pickup)}
        for index, (day, value) in enumerate(zip(operations.DAYS, settings["hours"])):
            a, b, c = st.columns(3)
            open_day = a.checkbox(t(day), value=value is not None)
            if open_day:
                fields[f"day{index}"] = "1"
            start, close = value or ("11:00", "22:00")
            fields[f"from{index}"] = b.time_input(t("From"), time.fromisoformat(start), key=f"opens_{index}").strftime("%H:%M")
            fields[f"to{index}"] = c.time_input(t("To"), time.fromisoformat(close), key=f"closes_{index}").strftime("%H:%M")
        if st.form_submit_button(t("Save regular hours and capacity")):
            save(operations.update_hours, fields)
    with st.expander(t("Special opening hours")):
        with st.form("special_hours"):
            day = st.date_input(t("Date"), value=bookings.now().date())
            closed = st.checkbox(t("Closed all day"))
            start = st.time_input(t("From"), time(11))
            end = st.time_input(t("To"), time(22))
            a, b = st.columns(2)
            set_exception = a.form_submit_button(t("Save special date"))
            remove = b.form_submit_button(t("Remove exception"))
            if set_exception or remove:
                save(operations.update_special_hours, {"date": day.isoformat(), "from": start.strftime("%H:%M"),
                                                       "to": end.strftime("%H:%M"), "closed": str(int(closed)), "remove": str(int(remove))})
        for day, value in settings["specials"].items():
            st.text(f'{day} · {"–".join(value) if value else t("Closed")}')
    with st.expander(t("Contact and location")):
        with st.form("contact_location"):
            fields = {key: st.text_input(t(label), contact[key], max_chars=limit) for key, (label, limit) in location.FIELDS.items()}
            if st.form_submit_button(t("Save contact details")):
                save(location.save, fields)


def allergen_reviews():
    with database(restaurant().db_path) as db:
        menu, reviews = catalog.load(db, MENU), allergens.load(db)
        samples = allergens.demo_reviews(db, reviews)
    if st.button(t("Load simulated reviews")):
        save(allergens.seed_demo, MENU)
    item_id = st.selectbox(t("Dish or meal deal"), menu.keys(), format_func=lambda key: menu[key]["name"])
    item = menu[item_id]
    slots = {"": ("Base recipe", None, None)}
    for index, group in enumerate(menu_options.groups(item_id)):
        for choice in group["choices"]:
            if not choice["component"]:
                slots[allergens.option_key(index, choice)] = (f'{t(group["label"])} · {t(choice["label"])}', group, choice)
    slot = st.selectbox(t("Open allergen review"), slots.keys(), format_func=lambda key: t(slots[key][0]))
    _, group, choice = slots[slot]
    if slot:
        index = int(slot.split(":", 1)[0])
        names, checked = allergens.custom_option(item_id, index, group, choice, reviews)
        example, demo = allergens.custom_option(item_id, index, group, choice, samples)
        revision = allergens.option_fingerprint(group, choice, names)
    else:
        _, checked = allergens.own_recipe(item, reviews)
        example, demo = allergens.own_recipe(item, samples)
        names = item.get("allergens", ())
        revision = allergens.base_fingerprint(item)
    st.caption(t("Kitchen approved" if checked else "Awaiting kitchen approval"))
    if demo:
        st.info(t("Simulated review") + " · " + ", ".join(sorted(example)))
    with st.form(f"allergens-{item_id}-{slot}"):
        values = st.text_input(t("Allergens (comma-separated)"), ", ".join(names), max_chars=820)
        reviewed = st.checkbox(t("The kitchen has checked the ingredients and allergen information."))
        a, b = st.columns(2)
        approve = a.form_submit_button(t("Approve allergens"))
        draft = b.form_submit_button(t("Save as draft"))
        if approve or draft:
            save(allergens.save, MENU, {"item": item_id, "option": slot, "allergens": values,
                                        "reviewed": str(int(reviewed)), "action": "approve" if approve else "draft",
                                        "revision": allergens.revision(revision, checked)})


def gift_admin():
    with st.form("redeem_gift"):
        code = st.text_input(t("Gift card code"), max_chars=32)
        amount = st.number_input(t("Amount in VND"), min_value=1, max_value=1000000)
        if st.form_submit_button(t("Record redemption")):
            save(gifts.redeem, {"code": code, "amount": str(amount), "request_key": secrets.token_hex(16)},
                 message="Gift card redemption recorded.")
    with database(restaurant().db_path) as db:
        cards = db.execute("SELECT * FROM gift_cards ORDER BY id DESC LIMIT 30").fetchall()
        for card in cards:
            with st.expander(f'{gifts.formatted(card["code"])} · {money(card["balance"])}'):
                for row in db.execute("SELECT * FROM gift_events WHERE card_id = ? ORDER BY id DESC", (card["id"],)):
                    st.text(f'{t(row["kind"])} · {money(row["amount"])} · {money(row["before_balance"])} → {money(row["after_balance"])}')


def content_admin():
    with database(restaurant().db_path) as db:
        photos = {row["id"]: dict(row) for row in db.execute("SELECT * FROM showcase_photos ORDER BY id DESC")}
        reviews = {row["id"]: dict(row) for row in db.execute("SELECT * FROM showcase_reviews ORDER BY id DESC")}
        social = {row["platform"]: row["url"] for row in db.execute("SELECT * FROM showcase_social")}
    with st.expander(t("Restaurant photos")):
        key = st.selectbox(t("Restaurant photo"), (None, *photos), format_func=lambda item: photos[item]["alt"] if item else t("Add photo"))
        current = photos.get(key, {})
        with st.form(f"showcase_photo_{key}"):
            alt = st.text_input(t("Photo description for screen readers"), current.get("alt", ""), max_chars=140)
            caption = st.text_input(t("Caption"), current.get("caption", ""), max_chars=250)
            visible = st.checkbox(t("Show on the website"), value=bool(current.get("visible", True)))
            img = st.file_uploader(t("Restaurant photo"), type=["jpg", "jpeg", "png", "webp"])
            if st.form_submit_button(t("Save photo")):
                if img and img.size > catalog.MAX_IMAGE_BYTES:
                    st.error(t("Upload a JPEG, PNG or WebP image up to 2 MB."))
                else:
                    save(showcase.update_photo, {"id": str(key or ""), "alt": alt, "caption": caption,
                                                 "visible": str(int(visible)), "image_data": upload(img)})
    with st.expander(t("Guest reviews")):
        key = st.selectbox(t("Guest reviews"), (None, *reviews), format_func=lambda item: reviews[item]["author"] if item else t("Add review"))
        current = reviews.get(key, {})
        with st.form(f"showcase_review_{key}"):
            author = st.text_input(t("Public reviewer name"), current.get("author", ""), max_chars=100)
            quote = st.text_area(t("Review text"), current.get("quote", ""), max_chars=1000)
            url = st.text_input(t("Original review link"), current.get("source_url", ""), max_chars=900)
            rating = st.selectbox(t("Rating (optional)"), range(6), index=current.get("rating") or 0,
                                  format_func=lambda value: f"{value}/5" if value else t("No rating shown"))
            confirmed = st.checkbox(t("I confirm this is a genuine review and we can share it."))
            visible = st.checkbox(t("Show on the website"), value=bool(current.get("visible", True)))
            if st.form_submit_button(t("Save review")):
                save(showcase.update_review, {"id": str(key or ""), "author": author, "quote": quote,
                                               "source_url": url, "rating": str(rating or ""),
                                               "confirmed": str(int(confirmed)), "visible": str(int(visible))})
    with st.expander(t("Social links")):
        with st.form("showcase_social"):
            fields = {name: st.text_input(label, social.get(name, ""), max_chars=900) for name, label in showcase.NETWORKS.items()}
            if st.form_submit_button(t("Save social links")):
                save(showcase.update_social, fields)


def administration():
    st.subheader(t("Admin"))
    session = staff_session()
    if not session:
        with database(restaurant().db_path) as db:
            if not db.execute("SELECT 1 FROM admin").fetchone():
                st.info("Set NORDIC_ADMIN_PASSWORD in Streamlit secrets or create the local account with python app.py --set-admin.")
                return
        with st.container(key="nn_staff_login"):
            if restaurant().classroom_demo:
                login, help_card = st.columns([1, .75], vertical_alignment="top")
                help_card.html(localization.html(classroom_login_card(), language()))
            else:
                login = st.container()
            login_form(login)
        return
    if st.button(t("Log out")):
        request("/admin/logout", form={"csrf": session["csrf"]})
        st.rerun()
    sections = {"Orders": orders, "Menu editor": menu_editor, "Table bookings": reservation_admin,
                "Hours and capacity": hours_and_location, "Allergen approvals": allergen_reviews,
                "Gift cards": gift_admin, "Photos, reviews and social links": content_admin}
    section = st.selectbox(t("Admin navigation"), sections.keys(), format_func=t)
    sections[section]()


def login_form(container):
    with container.form("staff_login"):
        username = st.text_input(t("Username"))
        password = st.text_input(t("Password"), type="password")
        if st.form_submit_button(t("Log in"), type="primary"):
            code, _, _ = request("/admin/login", form={"username": username, "password": password})
            if code == 303:
                st.rerun()
            st.error(t("Too many attempts. Try again shortly." if code == 429 else "Incorrect username or password."))
