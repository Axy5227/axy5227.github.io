"""Start the original Nordic Napels app through Streamlit or the local CLI."""

from contextlib import asynccontextmanager
from http.client import HTTPConnection, HTTPException
import json
import re
from threading import Thread

import streamlit as st
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

from app import (
    ASSETS, RestaurantServer, initialize, main as local_main,
    maximum_form_size, provision_admin, restaurant_database, setting,
)


@asynccontextmanager
async def restaurant_lifespan(_app):
    url = setting("SUPABASE_DATABASE_URL")
    if not url:
        yield {"restaurant_port": None}
        return
    classroom_demo = str(setting("NORDIC_CLASSROOM_DEMO", "1")) == "1"
    demo_payments = str(setting("NORDIC_DEMO_PAYMENTS", "1" if classroom_demo else "0")) == "1"
    with restaurant_database(url, classroom_demo) as target:
        initialize(target)
        provision_admin(target, setting("NORDIC_ADMIN_PASSWORD"), classroom_demo=classroom_demo)
        with RestaurantServer(("127.0.0.1", 0), target, True, demo_payments,
                              trusted_local_proxy=True, classroom_demo=classroom_demo) as server:
            if demo_payments:
                server.stripe = None
            thread = Thread(target=server.serve_forever, name="restaurant-http", daemon=True)
            thread.start()
            try:
                yield {"restaurant_port": server.server_port}
            finally:
                await run_in_threadpool(server.shutdown)
                thread.join()


REQUEST_HEADERS = (
    "Host", "Origin", "Sec-Fetch-Site", "Cookie", "Content-Type",
    "Stripe-Signature", "X-Order-Request",
)


CLOUD_PREFIX = "/~/+"
SITE_ATTRIBUTES = re.compile(r"""(\s(?:href|src|action)=["'])(/(?!/))""", re.IGNORECASE)
COOKIE_PATH = re.compile(r"(?<=; Path=)/")


def external_path(url, prefix):
    return prefix + url if url.startswith("/") and not url.startswith("//") else url


def prefixed_html(text, prefix):
    text = SITE_ATTRIBUTES.sub(lambda match: match[1] + prefix + match[2], text)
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


def restaurant_response(upstream, method, prefix):
    content = upstream.read()
    if prefix:
        mime = upstream.headers.get_content_type()
        if mime == "text/html" and content:
            content = prefixed_html(content.decode("utf-8"), prefix).encode("utf-8")
        if mime == "application/json" and content:
            content = json.dumps(prefixed_json(json.loads(content), prefix), ensure_ascii=False).encode("utf-8")

    response = Response(b"" if method == "HEAD" else content, upstream.status)
    response.raw_headers = [(b"content-length", str(len(content)).encode("ascii"))]
    for key, value in upstream.getheaders():
        name = key.lower()
        if name in {"connection", "content-length", "date", "server", "transfer-encoding"}:
            continue
        if prefix and name == "location":
            value = external_path(value, prefix)
        if prefix and name == "set-cookie":
            value = COOKIE_PATH.sub(prefix + "/", value, count=1)
        if prefix and name == "content-security-policy":
            value = value.replace("frame-ancestors 'none'", "frame-ancestors 'self'")
        response.raw_headers.append((name.encode("ascii"), value.encode("latin-1")))
    return response


def serve_restaurant(port, method, target, headers, body, prefix):
    connection = HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        connection.request("GET" if method == "HEAD" else method, target, body, headers)
        return restaurant_response(connection.getresponse(), method, prefix)
    except (HTTPException, OSError):
        return PlainTextResponse("The restaurant server is temporarily unavailable.", 502)
    finally:
        connection.close()


async def restaurant_route(request):
    port = app.state.get("restaurant_port")
    if port is None:
        return PlainTextResponse("Set SUPABASE_DATABASE_URL in Streamlit Secrets to run the restaurant demo.", 503)

    raw_path = request.scope["raw_path"]
    prefixed_request = raw_path.startswith(CLOUD_PREFIX.encode() + b"/")
    hostname = request.url.hostname or ""
    prefix = CLOUD_PREFIX if (prefixed_request or hostname.endswith(".streamlit.app")
                              or setting("NORDIC_STREAMLIT_PREFIX") == CLOUD_PREFIX) else ""
    if prefixed_request:
        raw_path = raw_path.removeprefix(CLOUD_PREFIX.encode())
    query = request.scope["query_string"]
    target = (raw_path + (b"?" + query if query else b"")).decode("ascii")
    headers = {key: request.headers[key] for key in REQUEST_HEADERS if key in request.headers}
    # The client cannot set the internal header used for the login rate limit.
    if request.client:
        headers["X-Nordic-Client"] = request.client.host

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
        serve_restaurant, port, request.method, target, headers, body, prefix,
    )


RESTAURANT_PAGES = (
    "/book", "/booking-confirmation", "/order-status", "/gift-cards",
    "/gift-card-confirmation", "/demo-payment", "/betaling", "/gallery-image",
    "/menu-image", "/admin", "/admin/{path:path}", "/api/{path:path}",
    "/dish-photos/{path:path}",
)

app = st.App(
    __file__,
    lifespan=restaurant_lifespan,
    routes=[Route(prefix + path, restaurant_route, methods=["GET", "POST"])
            for prefix in ("", CLOUD_PREFIX) for path in (*ASSETS, *RESTAURANT_PAGES)],
)


if __name__ == "__main__" and not st.runtime.exists():
    local_main()
