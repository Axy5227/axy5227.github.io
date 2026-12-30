"""Start the original Nordic Napels app through Streamlit or the local CLI."""

from contextlib import asynccontextmanager
from http.client import HTTPConnection, HTTPException
import json
import re
import traceback
from threading import Event, Thread
from urllib.parse import parse_qs

import streamlit as st
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
from starlette.responses import HTMLResponse, PlainTextResponse, Response
from starlette.routing import Route

import localization
from app import (
    ASSETS, RestaurantServer, configure_supabase, initialize, main as local_main,
    maximum_form_size, provision_admin, restaurant_database, setting,
)


def log(message):
    print(f"[nordic-napels] {message}", flush=True)


def run_restaurant(url, state, stop):
    """Connect to Supabase and serve the restaurant until stop is set."""
    try:
        classroom_demo = str(setting("NORDIC_CLASSROOM_DEMO", "1")) == "1"
        demo_payments = str(setting("NORDIC_DEMO_PAYMENTS", "1" if classroom_demo else "0")) == "1"
        log("connecting to the database")
        with restaurant_database(url, classroom_demo) as target:
            initialize(target)
            configure_supabase(target, classroom_demo)
            provision_admin(target, setting("NORDIC_ADMIN_PASSWORD"), classroom_demo=classroom_demo)
            with RestaurantServer(("127.0.0.1", 0), target, True, demo_payments,
                                  trusted_local_proxy=True, classroom_demo=classroom_demo) as server:
                if demo_payments:
                    server.stripe = None
                thread = Thread(target=server.serve_forever, name="restaurant-http", daemon=True)
                thread.start()
                state["port"] = server.server_port
                log(f"restaurant server ready on port {server.server_port}")
                stop.wait()
                server.shutdown()
                thread.join()
    except Exception as error:
        state["error"] = f"{type(error).__name__}: {error}"
        log(f"restaurant server failed: {state['error']}")


@asynccontextmanager
async def restaurant_lifespan(_app):
    # Start the restaurant in the background so Streamlit itself starts at once,
    # even while the database connection is slow or failing.
    state = {"port": None, "error": None}
    url = setting("SUPABASE_DATABASE_URL")
    if not url:
        state["error"] = "Set SUPABASE_DATABASE_URL in Streamlit Secrets to run the restaurant."
        log(state["error"])
        yield {"restaurant": state}
        return
    stop = Event()
    worker = Thread(target=run_restaurant, args=(url, state, stop), name="restaurant", daemon=True)
    worker.start()
    try:
        yield {"restaurant": state}
    finally:
        stop.set()
        await run_in_threadpool(worker.join, 10)


REQUEST_HEADERS = (
    "Host", "Origin", "Sec-Fetch-Site", "Cookie", "Content-Type",
    "Stripe-Signature",
)


CLOUD_PREFIX = "/~/+"
# Streamlit keeps "/" for its own page, which Streamlit Cloud waits on before it
# shows the app. The restaurant's front page lives at /site inside that page.
SITE_HOME = "/site"
SITE_ATTRIBUTES = re.compile(r"""(\s(?:href|src|action)=["'])(/(?!/)[^"']*)""", re.IGNORECASE)
COOKIE_PATH = re.compile(r"(?<=; Path=)/")
# Streamlit Cloud's proxy drops almost all cookies, so the admin session travels
# in the address instead: /s/<token>/admin. The proxy turns it back into the
# cookie the restaurant server expects.
SESSION_COOKIE = "restaurant_admin"
SESSION_PATH = re.compile(rb"^/s/([A-Za-z0-9_-]{20,128})(/.*)$")
ADMIN_COOKIE = re.compile(r"^restaurant_admin=([^;]*)")
# The chosen language travels the same way: /l/da/book. English has no prefix.
LANGUAGE_COOKIE = "restaurant_language"
LANGUAGE_PATH = re.compile(rb"^/l/([a-z]{2})(/.*)$")


def site_prefix(base, token, language):
    if language in localization.LANGUAGES and language != "en":
        base += "/l/" + language
    return f"{base}/s/{token}" if token else base


def with_cookie(header, name, value):
    others = [part for part in header.split("; ") if part and not part.startswith(name + "=")]
    return "; ".join([*others, f"{name}={value}"])


def external_path(url, prefix):
    if not url.startswith("/") or url.startswith("//"):
        return url
    if url == "/" or url[1] in "?#":
        url = SITE_HOME + url[1:]
    return prefix + url


def prefixed_html(text, prefix):
    text = SITE_ATTRIBUTES.sub(lambda match: match[1] + external_path(match[2], prefix), text)
    return text.replace("<html ", f'<html data-site-prefix="{prefix}" ', 1)


def prefixed_json(payload, prefix):
    entries = payload if isinstance(payload, list) else [payload]
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        for key in ("checkout", "receipt_url", "image_url"):
            if isinstance(entry.get(key), str):
                entry[key] = external_path(entry[key], prefix)
        if isinstance(entry.get("html"), str):
            entry["html"] = prefixed_html(entry["html"], prefix)
    return payload


def restaurant_response(upstream, method, base, token, language):
    for key, value in upstream.getheaders():
        match = ADMIN_COOKIE.match(value) if key.lower() == "set-cookie" else None
        if match:
            token = match[1] if re.fullmatch(r"[A-Za-z0-9_-]{20,128}", match[1]) else ""
    prefix = site_prefix(base, token, language)
    content = upstream.read()
    mime = upstream.headers.get_content_type()
    if mime == "text/html" and content:
        content = prefixed_html(content.decode("utf-8"), prefix).encode("utf-8")
    if mime == "application/json" and content:
        content = json.dumps(prefixed_json(json.loads(content), prefix), ensure_ascii=False).encode("utf-8")

    status = upstream.status
    if base and mime == "text/html" and status >= 400:
        # Streamlit Cloud replaces error pages with "Internal server error.",
        # which would hide messages such as a wrong password.
        status = 200
    response = Response(b"" if method == "HEAD" else content, status)
    response.raw_headers = [(b"content-length", str(len(content)).encode("ascii"))]
    for key, value in upstream.getheaders():
        name = key.lower()
        if name in {"connection", "content-length", "date", "server", "transfer-encoding"}:
            continue
        if name == "location":
            value = external_path(value, prefix)
        if base and name == "set-cookie":
            value = COOKIE_PATH.sub(base + "/", value, count=1)
        if name == "content-security-policy":
            value = value.replace("frame-ancestors 'none'", "frame-ancestors 'self'")
        response.raw_headers.append((name.encode("ascii"), value.encode("latin-1")))
    return response


def serve_restaurant(port, method, target, headers, body, base, token, language):
    connection = HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        connection.request("GET" if method == "HEAD" else method, target, body, headers)
        return restaurant_response(connection.getresponse(), method, base, token, language)
    except (HTTPException, OSError):
        return PlainTextResponse("The restaurant server is temporarily unavailable.", 502)
    finally:
        connection.close()


STARTING_PAGE = """<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="3">
<title>Nordic Napels</title><p style="font-family:sans-serif;text-align:center;margin-top:20vh">
Nordic Napels is starting. This page reloads by itself.</p>"""


async def restaurant_route(request):
    try:
        return await proxy_restaurant(request)
    except Exception as error:
        log("proxy failed:\n" + traceback.format_exc())
        return PlainTextResponse(f"Restaurant proxy error: {type(error).__name__}", 500)


async def proxy_restaurant(request):
    state = app.state.get("restaurant") or {}
    port = state.get("port")
    if port is None:
        if state.get("error"):
            return PlainTextResponse(state["error"], 503)
        return HTMLResponse(STARTING_PAGE, 503, headers={"Retry-After": "3"})

    raw_path = request.scope["raw_path"]
    prefixed_request = raw_path.startswith(CLOUD_PREFIX.encode() + b"/")
    hostname = request.url.hostname or ""
    prefix = CLOUD_PREFIX if (prefixed_request or hostname.endswith(".streamlit.app")
                              or setting("NORDIC_STREAMLIT_PREFIX") == CLOUD_PREFIX) else ""
    if prefixed_request:
        raw_path = raw_path.removeprefix(CLOUD_PREFIX.encode())
    language = ""
    chosen = LANGUAGE_PATH.match(raw_path)
    if chosen:
        language, raw_path = chosen[1].decode("ascii"), chosen[2]
    token = ""
    session = SESSION_PATH.match(raw_path)
    if session:
        token, raw_path = session[1].decode("ascii"), session[2]
    if raw_path == SITE_HOME.encode():
        raw_path = b"/"
    query = request.scope["query_string"]
    target = (raw_path + (b"?" + query if query else b"")).decode("ascii")
    headers = {key: request.headers[key] for key in REQUEST_HEADERS if key in request.headers}
    # The client cannot set the internal header used for the login rate limit.
    if request.client:
        headers["X-Nordic-Client"] = request.client.host
    if token:
        headers["Cookie"] = with_cookie(headers.get("Cookie", ""), SESSION_COOKIE, token)
    if language:
        headers["Cookie"] = with_cookie(headers.get("Cookie", ""), LANGUAGE_COOKIE, language)
    # A language link asks for ?lang=da. From that page on, every address carries the choice.
    language = parse_qs(query.decode("latin-1")).get("lang", [language])[0]

    body = None
    if request.method == "POST":
        limit = maximum_form_size(raw_path.decode("ascii"))
        body = bytearray()
        try:
            async for chunk in request.stream():
                if len(body) + len(chunk) > limit:
                    return PlainTextResponse("The request is too large.", 413)
                body.extend(chunk)
        except ClientDisconnect:
            return PlainTextResponse("The upload was interrupted.", 400)

    return await run_in_threadpool(
        serve_restaurant, port, request.method, target, headers, body, prefix, token, language,
    )


RESTAURANT_PAGES = (
    "/book", "/booking-confirmation", "/club", "/privacy", "/unsubscribe", "/order-status", "/gift-cards",
    "/gift-card-confirmation", "/events", "/event-request", "/pizza-school", "/pizza-school-booking", "/dough-kit",
    "/payment", "/pay", "/betaling", "/gallery-image",
    "/menu-image", "/admin", "/admin/{path:path}", "/api/{path:path}",
    "/dish-photos/{path:path}",
)

app = st.App(
    __file__,
    lifespan=restaurant_lifespan,
    routes=[Route(prefix + path, restaurant_route, methods=["GET", "POST"])
            for base in ("", CLOUD_PREFIX)
            for prefix in (base, base + "/s/{session}", base + "/l/{language}", base + "/l/{language}/s/{session}")
            for path in (SITE_HOME if path == "/" else path for path in (*ASSETS, *RESTAURANT_PAGES))],
)


# The frame is fixed to the window: Streamlit reserves its own height for it, which
# otherwise leaves an empty dark band below the restaurant on low screens.
FULL_PAGE = """<style>
header[data-testid="stHeader"], footer { display: none; }
[data-testid="stMainBlockContainer"], .block-container { padding: 0; max-width: none; }
[data-testid="stIFrame"], iframe { position: fixed; inset: 0; width: 100%; height: 100%; border: 0; display: block; }
[data-testid="stMain"] { overflow: hidden; }
.stApp { background: #F7F5F0; }
</style>"""
# The frame's address is relative to the Streamlit page, so it also works under /~/+.
OPEN_SITE = '<script>location.replace(new URL("site", document.baseURI).href)</script>'


def show_restaurant():
    st.set_page_config(page_title="Nordic Napels", layout="wide")
    log("showing the restaurant page")
    st.html(FULL_PAGE)
    st.iframe(OPEN_SITE, height=800)


if __name__ == "__main__":
    if st.runtime.exists():
        show_restaurant()
    else:
        local_main()
