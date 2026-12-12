"""Nordic Napels classroom app. Start with streamlit run streamlit_app.py."""

from hashlib import sha256
import json
import secrets
from urllib.parse import urlencode

from PIL import Image, ImageDraw
import streamlit as st

from app import ROOT, database, money, pickup_label
import bookings
import gifts
import localization
import operations
import showcase
import location
from menu_runtime import language, notify, photo_for, redirect_value, request, restaurant, t
from streamlit_staff import administration


PAGES = ("Menu", "Cart", "Book a table", "Order status", "Gift cards", "About us", "Admin")
PAYMENTS = {"card": "Card at pickup", "cash": "Cash at pickup", "demo": "Online card (demo)", "qr": "QR payment (demo)"}


def go(page):
    st.session_state["pending_page"] = page
    st.rerun()


def open_receipt(kind, token):
    for other in ("receipt", "booking", "gift"):
        if other != kind and other in st.query_params:
            del st.query_params[other]
    st.query_params[kind] = token
    go("Gift cards" if kind == "gift" else "Order status")


def address(details):
    if details.get("address"):
        st.text(details["address"])
    if details.get("phone"):
        st.text(details["phone"])
    if details.get("map_url"):
        st.link_button(t("Get directions"), details["map_url"])


def variant(item, choices):
    standard = [group for group in item["groups"] if not group.get("removal")]
    removals = {group["choices"][1]["id"]: group["choices"][1] for group in item["groups"] if group.get("removal")}
    options = []
    for index, group in enumerate(standard):
        value = choices[index] if index < len(choices) else group["choices"][0]["id"]
        options.append(next((option for option in group["choices"] if option["id"] == value), None))
    options.extend(removals.get(key) for key in choices[len(standard):])
    if not item["available"] or any(option is None or not option["available"] for option in options):
        return None
    return options, item["price"] + sum(option["price"] for option in options)


def dish_tile(item):
    dish = item["id"]
    with st.expander(f'{item["name"]} · {money(item["price"])}'):
        photo = photo_for(item)
        if photo:
            st.image(photo, width=220)
        st.text(item["description"])
        if item.get("feature"):
            st.caption(item["feature"])
        if not item["available"]:
            st.info(t("Sold out"))
            return
        choices = []
        for index, group in enumerate(item["groups"]):
            if group.get("removal"):
                continue
            available = {option["id"]: option for option in group["choices"] if option["available"]}
            choices.append(st.selectbox(group["label"], available.keys(), key=f"option-{dish}-{index}",
                                        format_func=lambda key, options=available: options[key]["label"] + (
                                            f' (+{money(options[key]["price"])})' if options[key]["price"] else "")))
        removals = {group["choices"][1]["id"]: group["label"] for group in item["groups"] if group.get("removal")}
        if removals:
            choices.extend(st.multiselect(t("Leave out"), removals.keys(), format_func=removals.get, key=f"remove-{dish}"))
        options, price = variant(item, choices)
        if st.toggle(t("Allergy information"), key=f"allergen-info-{dish}"):
            names = sorted(set(item["allergens"]).union(*(choice["allergens"] for choice in options)))
            samples = [sample for entry in (item, *options) if (sample := entry.get("demo_allergens")) is not None]
            if names:
                st.text(t("Approved allergen list: {allergens}").format(allergens=", ".join(names)))
            if not item["allergens_verified"] or not all(choice["allergens_verified"] for choice in options):
                st.caption(t("The kitchen has not completed its allergen review."))
            if samples:
                listed = sorted(set().union(*samples))
                st.caption(t("Example allergen list: {allergens}").format(allergens=", ".join(listed))
                           if listed else t("No allergens entered for this example."))
            st.caption(t("Contact the kitchen before ordering if you have a food allergy."))
        key = ".".join([dish, *choices])
        cart = st.session_state["cart"]
        if st.button(f'{t("Add to cart")} · {money(price)}', key=f"add-{dish}", disabled=cart.get(key, 0) >= 20):
            cart[key] = cart.get(key, 0) + 1
            notify(t("{item}: {count} in the cart.").format(item=item["name"], count=cart[key]))
            st.rerun()


def menu():
    st.image(ROOT / "hero.webp", width="stretch")
    st.subheader(t("Nordic pizza, Naples technique."))
    st.caption(t("Neapolitan-style pizza with produce that follows the Nordic seasons."))
    _, items, _ = request("/api/menu")
    search = st.text_input(t("Search the menu")).casefold().strip()
    groups = {}
    for item in items:
        if not search or search in " ".join(item[key] for key in ("name", "description", "category")).casefold():
            groups.setdefault(item["category"], []).append(item)
    if not groups:
        st.info(t("No dishes match your search."))
        return
    category = st.selectbox(t("Category"), groups.keys(), key="menu_category")
    for item in groups[category]:
        dish_tile(item)


def cart_lines():
    _, items, _ = request("/api/menu")
    current = {item["id"]: item for item in items}
    cart = st.session_state["cart"]
    total = 0
    for key, quantity in tuple(cart.items()):
        dish, *options = key.split(".")
        item = current.get(dish)
        resolved = variant(item, options) if item else None
        if not resolved:
            del cart[key]
            st.warning(t("An item sold out. Review your updated cart."))
            continue
        choices, price = resolved
        with st.container(border=True):
            st.text(f'{quantity} × {item["name"]} · {money(price * quantity)}')
            labels = [choice["label"] for choice in choices if choice["label"]]
            if labels:
                st.caption(" · ".join(labels))
            if st.button(t("Remove one {item}").format(item=item["name"]), key="remove-line-" + key):
                if quantity == 1:
                    del cart[key]
                else:
                    cart[key] -= 1
                st.rerun()
        total += price * quantity
    return total


def complete_order(token):
    if not bookings.identifier(token, 48):
        st.error(t("Order not found"))
        return
    st.session_state["cart"] = {}
    st.session_state.pop("order_review", None)
    st.session_state.pop("demo_order", None)
    open_receipt("receipt", token)


def fake_qr(value):
    image = Image.new("RGB", (174, 174), "white")
    draw = ImageDraw.Draw(image)
    cells = sha256(value.encode()).digest()
    for y in range(21):
        for x in range(21):
            corner = next(((x - left, y - top) for left, top in ((0, 0), (14, 0), (0, 14))
                           if left <= x < left + 7 and top <= y < top + 7), None)
            filled = (corner[0] in (0, 6) or corner[1] in (0, 6) or all(2 <= n <= 4 for n in corner)) if corner else (
                x != 7 and y != 7 and bool(cells[(x + y * 21) % 32] & (1 << (x % 8))))
            if filled:
                draw.rectangle((24 + x * 6, 24 + y * 6, 29 + x * 6, 29 + y * 6), fill="black")
    return image


def demo_payment(draft):
    st.subheader(t("QR payment demo" if draft["payment"] == "qr" else "Online card demo"))
    st.info(t("This is a simulation. No money will be transferred."))
    if draft["payment"] == "qr":
        st.image(fake_qr(draft["request_id"]), width=174, caption=t("Demo only"))
    st.text(money(draft["expected_total"]))
    if st.button(t("Simulate payment"), type="primary"):
        code, _, redirect = request("/demo-payment", form={"order": draft["request_id"], "decision": "pay"})
        if code == 303:
            complete_order(redirect_value(redirect, "receipt"))
        else:
            st.error(t("We could not verify payment"))
    if st.button(t("Return to the cart")):
        request("/demo-payment", form={"order": draft["request_id"], "decision": "cancel"})
        st.session_state.pop("demo_order", None)
        st.session_state.pop("order_review", None)
        st.rerun()


def checkout():
    if draft := st.session_state.get("demo_order"):
        demo_payment(draft)
        return
    st.subheader(t("Your order"))
    total = cart_lines()
    if not st.session_state["cart"]:
        st.info(t("Add an item from the menu."))
        return
    st.metric(t("Order total"), money(total))
    draft = st.session_state.get("order_review")
    if draft and (draft["items"] != st.session_state["cart"] or draft["expected_total"] != total):
        st.session_state.pop("order_review", None)
        draft = None
    if draft:
        st.subheader(t("Review your order"))
        st.text(draft["name"])
        st.text(t(PAYMENTS[draft["payment"]]))
        if draft["pickup_at"]:
            st.text(pickup_label(draft["pickup_at"]))
        if "expected_gift" in draft:
            st.metric(t("Gift card applied"), money(draft["expected_gift"]))
            st.metric(t("Amount due at pickup"), money(total - draft["expected_gift"]))
        if st.button(t("Place order"), type="primary"):
            if draft.get("remember_checkout"):
                request("/api/customer-memory/prepare", data={})
            code, result, _ = request("/api/orders", data=draft)
            if code in (200, 201):
                if result.get("checkout"):
                    st.session_state["demo_order"] = draft
                    st.rerun()
                complete_order(redirect_value(result["receipt_url"], "receipt"))
            st.error(result.get("error", t("We could not confirm the order. Try again.")))
        if st.button(t("Edit order")):
            st.session_state.pop("order_review", None)
            st.rerun()
        return

    _, window, _ = request("/api/order-window")
    slots = window["scheduled_slots"]
    if not window["available"] and not slots:
        st.info(window["message"])
        return
    options = ([""] if window["available"] else []) + slots
    phone = st.text_input(t("Phone"), max_chars=30, key="checkout_phone")
    if st.session_state.get("checkout_lookup_phone") != phone:
        st.session_state["checkout_lookup_phone"] = phone
        _, saved, _ = request("/api/customer-memory/lookup", data={"phone": phone})
        if saved.get("name") and not st.session_state.get("checkout_name"):
            st.session_state["checkout_name"] = saved["name"]
    with st.form("review_order"):
        name = st.text_input(t("Name"), key="checkout_name", max_chars=80)
        note = st.text_area(t("Note for the kitchen"), max_chars=300)
        pickup = st.selectbox(t("Pickup time"), options, format_func=lambda value: pickup_label(value) if value else t("As soon as possible"))
        payment = st.selectbox(t("Payment method"), PAYMENTS.keys(), format_func=lambda value: t(PAYMENTS[value]))
        gift = st.text_input(t("Gift card code"), max_chars=32)
        remember = st.checkbox(t("Remember my checkout details"), help="This Streamlit session only.")
        if st.form_submit_button(t("Review order"), type="primary"):
            if not name.strip() or not phone.strip():
                st.error(t("Enter your name and a valid phone number."))
                return
            info = {"request_id": secrets.token_hex(16), "items": dict(st.session_state["cart"]), "expected_total": total,
                    "name": name, "phone": phone, "note": note, "pickup_at": pickup, "payment": payment, "remember_checkout": remember}
            if gift.strip():
                if payment not in {"cash", "card"}:
                    st.error(t("Gift cards can be combined with cash or card at pickup."))
                    return
                code, credit, _ = request("/api/gift-preview", data={"total": total, "code": gift})
                if code != 200:
                    st.error(credit["error"])
                    return
                info.update(gift_code=gift, expected_gift=credit["credit"])
            st.session_state["order_review"] = info
            st.rerun()


@st.fragment(run_every="3s")
def tracking(token):
    code, progress, _ = request("/api/order-status?" + urlencode({"receipt": token}))
    if code != 200:
        st.error(t("Order not found"))
        return
    with database(restaurant().db_path) as db:
        order = db.execute("SELECT * FROM orders WHERE receipt_token = ?", (token,)).fetchone()
        details = location.summary(db)
    st.success(progress["status_label"])
    st.text(f'{t("Order number")} #{order["reference"]}')
    steps = ["new", "accepted", "ready", "completed"]
    if progress["status"] in steps:
        st.progress((steps.index(progress["status"]) + 1) / len(steps))
    if progress["demo"] and progress["status"] in {"new", "accepted"}:
        seconds = max(0, (progress["ready_ms"] - progress["server_ms"] + 999) // 1000)
        st.metric(t("Estimated time until pickup"), f"{seconds // 60:02}:{seconds % 60:02}")
    if order["pickup_at"]:
        st.text(pickup_label(order["pickup_at"]))
    for item in json.loads(order["items"]):
        st.text(f'{item["quantity"]} × {item["name"]} · {money(item["price"] * item["quantity"])}')
        if item.get("options"):
            st.caption(" · ".join(item["options"]))
    st.metric(t("Total"), money(order["total"]))
    if order["gift_amount"]:
        label = "Gift credit returned" if order["status"] == "cancelled" else "Gift card applied"
        st.caption(f'{t(label)} · {money(order["gift_amount"])}')
    address(details)
    st.caption(t("Save this link to check your order status later."))


def reserve():
    st.subheader(t("Book a table"))
    instant = bookings.now()
    earliest, latest = bookings.day_bounds(instant)
    with database(restaurant().db_path) as db:
        config = bookings.settings(db)
        service = operations.settings(db)
        if not config["enabled"]:
            st.info(t("Online table bookings are paused."))
            return
        day = st.date_input(t("Date"), value=earliest, min_value=earliest, max_value=latest)
        guests = st.number_input(t("Guests"), min_value=1, max_value=config["max_party"], value=min(config["max_party"], 2))
        slots = bookings.open_times(db, day, guests, instant, service, config)
    if not slots:
        st.info(t("No tables are available for this date and party size. Try another date."))
        return
    with st.form("reserve_table"):
        st.caption(t("Vietnam local time · 90-minute table booking"))
        slot = st.selectbox(t("Table time"), slots, format_func=bookings.display_time)
        name = st.text_input(t("Name"), max_chars=80)
        phone = st.text_input(t("Phone"), max_chars=30)
        if st.form_submit_button(t("Confirm booking"), type="primary"):
            key = st.session_state.setdefault("booking_key", secrets.token_hex(16))
            with database(restaurant().db_path) as db:
                db.execute("BEGIN IMMEDIATE")
                token, message, _ = bookings.book(db, {"date": day.isoformat(), "time": slot, "guests": str(guests),
                                                         "name": name, "phone": phone, "request_id": key})
            if token:
                st.session_state.pop("booking_key", None)
                open_receipt("booking", token)
            st.error(t(message))


def booking_status(token):
    with database(restaurant().db_path) as db:
        booking = db.execute("SELECT * FROM bookings WHERE token = ?", (token,)).fetchone() if bookings.identifier(token, 48) else None
        details = location.summary(db)
    if not booking:
        st.error(t("Booking not found"))
        return
    st.success(t(bookings.STATES[booking["status"]]))
    st.text(f'{t("Booking reference")} #{booking["reference"]}')
    st.text(f'{pickup_label(booking["starts_at"])} · {booking["guests"]} {t("Guests")}')
    address(details)
    st.caption(t("Save this link to check your booking status later."))


def gift_cards():
    st.subheader(t("Gift cards"))
    token = st.query_params.get("gift", "")
    if bookings.identifier(token, 48):
        with database(restaurant().db_path) as db:
            card = db.execute("SELECT * FROM gift_cards WHERE token = ?", (token,)).fetchone()
        if card:
            st.success(t("Gift card ready"))
            st.code(gifts.formatted(card["code"]))
            st.caption(t("Write down this code."))
            st.metric(t("Remaining gift balance"), money(card["balance"]))
    st.caption(t("This purchase is simulated. No money is charged."))
    with st.form("purchase_gift"):
        amount = st.selectbox(t("Gift card amount"), gifts.VALUES, format_func=money)
        if st.form_submit_button(t("Simulate gift card purchase"), type="primary"):
            nonce = st.session_state.setdefault("gift_key", secrets.token_hex(16))
            with database(restaurant().db_path) as db:
                db.execute("BEGIN IMMEDIATE")
                token = gifts.purchase(db, {"amount": str(amount), "request_key": nonce})
            st.session_state.pop("gift_key", None)
            open_receipt("gift", token)


def about():
    st.subheader(t("About Nordic Napels"))
    st.write(t("Nordic Napels is a Nordic-inspired pizzeria about two things: Neapolitan dough and Nordic produce. Familiar pizzas sit alongside seasonal choices such as Nordic Garden and Berry Panna Cotta."))
    for title, text in [("Our mission", "Make seasonal Nordic produce the first thing you taste on a Neapolitan pizza."),
                        ("Our vision", "Become a neighbourhood pizzeria people return to as the seasons change.")]:
        st.markdown(f"**{t(title)}**")
        st.write(t(text))
    with database(restaurant().db_path) as db:
        details = location.load(db)
        service = operations.settings(db)
        photos = db.execute("SELECT * FROM showcase_photos WHERE visible = 1 ORDER BY id DESC").fetchall()
        reviews = db.execute("SELECT * FROM showcase_reviews WHERE visible = 1 ORDER BY id DESC").fetchall()
        links = db.execute("SELECT * FROM showcase_social ORDER BY platform").fetchall()
    st.subheader(t("Opening hours and pickup"))
    for day, entry in zip(operations.DAYS, service["hours"]):
        st.text(f'{t(day)} · {"–".join(entry) if entry else t("Closed")}')
    if service["specials"]:
        with st.expander(t("Special opening hours")):
            for day, entry in service["specials"].items():
                st.text(f'{day} · {"–".join(entry) if entry else t("Closed")}')
    address(details)
    for key, label in (("parking", "Parking"), ("transport", "Public transport")):
        if value := details.get(f"{key}_{language()}") or details[key]:
            st.text(f"{t(label)} · {value}")
    if photos:
        st.subheader(t("Restaurant photos"))
        for photo in photos:
            st.image(photo["image"], caption=photo["caption"] or photo["alt"], width="content")
    if reviews:
        st.subheader(t("Guest reviews"))
        for review in reviews:
            with st.container(border=True):
                st.text(review["author"] + (f' · {review["rating"]}/5' if review["rating"] else ""))
                st.text(review["quote"])
                st.link_button(t("View original review"), review["source_url"])
    for link in links:
        st.link_button(showcase.NETWORKS.get(link["platform"], link["platform"]), link["url"])
    for question, response in (("How do I book a table?", "Choose a date, number of guests and an available time. Save the confirmation link to see your booking status."),
                               ("Can I change or cancel an order?", "Before confirming, you can edit your order. After confirming, contact the restaurant with your order number.")):
        with st.expander(t(question)):
            st.write(t(response))


def main():
    st.set_page_config(page_title="Nordic Napels", page_icon="🍕", layout="centered")
    st.html("""<style>
      h1,h2,h3 {font-family: Georgia, serif; letter-spacing: -.025em;}
      [data-testid='stImage'] img {border-radius: 12px;}
      .st-key-booking-floor [data-testid='stHorizontalBlock'] {display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .45rem;}
      .st-key-booking-floor [data-testid='stColumn'] {width: auto !important; min-width: 0 !important;}
      .st-key-booking-floor button {min-height: 64px; overflow-wrap: anywhere;}
    </style>""")
    st.title("Nordic Napels")
    st.sidebar.selectbox("Language", localization.LANGUAGES, format_func=localization.LANGUAGES.get, key="language")
    st.session_state.setdefault("cart", {})
    initial = "Gift cards" if st.query_params.get("gift") else "Order status" if (
        st.query_params.get("receipt") or st.query_params.get("booking")) else "Menu"
    page = st.session_state.pop("pending_page", None)
    if page or "navigation" not in st.session_state:
        st.session_state["navigation"] = page or initial
    navigation = st.radio(t("Site navigation"), PAGES, key="navigation", format_func=t, horizontal=True, label_visibility="collapsed")
    for kind, target in (("receipt", "Order status"), ("booking", "Order status"), ("gift", "Gift cards")):
        if token := st.query_params.get(kind):
            if bookings.identifier(token, 48):
                st.session_state[f"latest_{target}"] = (kind, token)
            if navigation != target:
                del st.query_params[kind]
    if navigation in {"Order status", "Gift cards"} and not any(kind in st.query_params for kind in ("receipt", "booking", "gift")):
        saved = st.session_state.get(f"latest_{navigation}")
        if saved:
            st.query_params[saved[0]] = saved[1]
    if notice := st.session_state.pop("notice", None):
        st.success(notice)
    if navigation == "Order status":
        if token := st.query_params.get("receipt", ""):
            tracking(token)
        if token := st.query_params.get("booking", ""):
            booking_status(token)
        if not st.query_params.get("receipt") and not st.query_params.get("booking"):
            st.info(t("Save this link to check your order status later."))
    else:
        {"Menu": menu, "Cart": checkout, "Book a table": reserve, "Gift cards": gift_cards,
         "About us": about, "Admin": administration}[navigation]()


if __name__ == "__main__":
    main()
