"""Start the original Nordic Napels app through Streamlit or the local CLI."""

from contextlib import asynccontextmanager
from http.client import HTTPConnection, HTTPException
from threading import Thread
import os

import streamlit as st
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

from app import (
    ASSETS, RestaurantServer, initialize, main as local_main,
    maximum_form_size, provision_admin, restaurant_database,
)


def setting(key, default=""):
    if key in os.environ:
        return os.environ[key]
    try:
        return st.secrets.get(key, default)
    except FileNotFoundError:
        return default


@asynccontextmanager
async def restaurant_lifespan(_app):
    classroom_demo = str(setting("NORDIC_CLASSROOM_DEMO", "1")) == "1"
    demo_payments = str(setting("NORDIC_DEMO_PAYMENTS", "1" if classroom_demo else "0")) == "1"
    with restaurant_database(setting("SUPABASE_DATABASE_URL"), classroom_demo) as target:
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


def serve_restaurant(port, method, target, headers, body):
    connection = HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        connection.request("GET" if method == "HEAD" else method, target, body, headers)
        upstream = connection.getresponse()
        content = upstream.read()
        response = Response(b"" if method == "HEAD" else content, upstream.status)
        response.raw_headers = [
            (key.lower().encode("ascii"), value.encode("latin-1"))
            for key, value in upstream.getheaders()
            if key.lower() not in {"connection", "date", "server", "transfer-encoding"}
        ]
        return response
    except (HTTPException, OSError):
        return PlainTextResponse("The restaurant server is temporarily unavailable.", 502)
    finally:
        connection.close()


async def restaurant_route(request):
    raw_path = request.scope["raw_path"]
    query = request.scope["query_string"]
    target = (raw_path + (b"?" + query if query else b"")).decode("ascii")
    headers = {key: request.headers[key] for key in REQUEST_HEADERS if key in request.headers}
    # The client cannot set the internal header used for the login rate limit.
    if request.client:
        headers["X-Nordic-Client"] = request.client.host

    body = None
    if request.method == "POST":
        limit = maximum_form_size(request.url.path)
        body = bytearray()
        try:
            async for chunk in request.stream():
                if len(body) + len(chunk) > limit:
                    return PlainTextResponse("The request is too large.", 413)
                body.extend(chunk)
        except ClientDisconnect:
            return PlainTextResponse("The upload was interrupted.", 400)

    return await run_in_threadpool(
        serve_restaurant, app.state["restaurant_port"],
        request.method, target, headers, body,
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
    routes=[Route(path, restaurant_route, methods=["GET", "POST"])
            for path in (*ASSETS, *RESTAURANT_PAGES)],
)


if __name__ == "__main__" and not st.runtime.exists():
    local_main()
