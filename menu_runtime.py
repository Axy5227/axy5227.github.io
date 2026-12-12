"""Streamlit access to the restaurant's shared database and checkout API."""

from hashlib import sha256
from http.client import HTTPConnection
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
from threading import Thread
from time import time
from urllib.parse import parse_qs, urlencode, urlsplit

from PIL import Image
import streamlit as st

from app import CLASSROOM_DB, ROOT, RestaurantServer, database, initialize, initialize_classroom, set_password
import localization


def setting(name, default=""):
    if name in os.environ:
        return os.environ[name]
    try:
        return st.secrets.get(name, default)
    except FileNotFoundError:
        return default


@st.cache_resource
def restaurant():
    classroom_demo = str(setting("NORDIC_CLASSROOM_DEMO")) == "1"
    if classroom_demo:
        path = CLASSROOM_DB
        initialize_classroom()
    else:
        path = Path(setting("NORDIC_DB_PATH", str(ROOT / "restaurant.sqlite3"))).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        initialize(path)
        password = setting("NORDIC_ADMIN_PASSWORD")
        if isinstance(password, str) and 12 <= len(password) <= 256:
            with database(path) as db:
                configured = db.execute("SELECT 1 FROM admin").fetchone()
            if not configured:
                set_password(path, password)
    server = RestaurantServer(("127.0.0.1", 0), path, False, True, classroom_demo=classroom_demo)
    # This version uses the classroom simulation. Stripe needs public callbacks.
    server.stripe = None
    Thread(target=server.serve_forever, name="nordic-streamlit-checkout", daemon=True).start()
    return server


def language():
    return st.session_state.get("language", "en")


def t(label):
    return localization.translate(label, language())


def request(path, *, data=None, form=None):
    cookies = st.session_state.setdefault("restaurant_cookies", {})
    jar = SimpleCookie(cookies | {"restaurant_language": language()})
    headers = {"Cookie": "; ".join(f"{key}={value.coded_value}" for key, value in jar.items())}
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    elif form is not None:
        body = urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    connection = HTTPConnection("127.0.0.1", restaurant().server_port, timeout=8)
    try:
        connection.request("POST" if body is not None else "GET", path, body=body, headers=headers)
        response = connection.getresponse()
        for key, value in response.getheaders():
            if key.lower() == "set-cookie":
                for name, item in SimpleCookie(value).items():
                    if item.value:
                        cookies[name] = item.value
                    else:
                        cookies.pop(name, None)
        raw = response.read()
        payload = json.loads(raw) if response.getheader("Content-Type", "").startswith("application/json") else raw
        return response.status, payload, response.getheader("Location", "")
    finally:
        connection.close()


def redirect_value(url, key):
    return parse_qs(urlsplit(url).query).get(key, [""])[0]


def staff_session():
    token = st.session_state.get("restaurant_cookies", {}).get("restaurant_admin")
    if not token:
        return None
    with database(restaurant().db_path) as db:
        return db.execute("SELECT csrf FROM sessions WHERE token = ? AND expires > ?",
                          (sha256(token.encode()).hexdigest(), int(time()))).fetchone()


def notify(message):
    st.session_state["notice"] = message


@st.cache_data
def stock_photo(key):
    layouts = {
        "menu-photos.webp": (("margherita", "diavola", "funghi", "prosciutto"),
                             ("focaccia", "buratta", "limonata", "vand")),
        "seasonal-photos.webp": (("garden", "salad"), ("tiramisu", "panna")),
    }
    if key in {"pizza-for-two", "family-pizza-box"}:
        return ROOT / "hero.webp"
    if key == "pizza-deal":
        key = "margherita"
    for filename, rows in layouts.items():
        for y, row in enumerate(rows):
            if key in row:
                with Image.open(ROOT / filename) as image:
                    x = row.index(key)
                    w, h = image.width // len(row), image.height // len(rows)
                    return image.crop((x * w, y * h, (x + 1) * w, (y + 1) * h))
    return None


def photo_for(item):
    if item.get("has_image"):
        with database(restaurant().db_path) as db:
            row = db.execute("SELECT image FROM menu_overrides WHERE item_id = ?", (item["id"],)).fetchone()
        return row["image"] if row else None
    path = ROOT / "dish-photos" / (item["id"] + ".webp")
    if item.get("generated_photo") and path.is_file():
        return path
    return stock_photo(item["id"]) if item.get("default_photo") else None
