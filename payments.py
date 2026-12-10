"""Optional Stripe-hosted card payment."""

from hashlib import sha256
import hmac
import json
import os
import time
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen

CURRENCY = "vnd"


def configuration():
    key = os.environ.get("RESTAURANT_STRIPE_KEY", "")
    secret = os.environ.get("RESTAURANT_STRIPE_WEBHOOK", "")
    base = os.environ.get("RESTAURANT_PUBLIC_URL", "").rstrip("/")
    if key and secret and base.startswith("https://") and urlsplit(base).netloc:
        return key, secret, base
    return None


def stripe_request(path, config, fields=None, reference=None):
    headers = {"Authorization": f"Bearer {config[0]}"}
    if reference:
        headers["Idempotency-Key"] = f"restaurant-{reference}"
    data = urlencode(fields).encode() if fields else None
    request = Request(f"https://api.stripe.com/v1/{path}", data=data, headers=headers)
    with urlopen(request, timeout=10) as response:
        return json.load(response)


def start_checkout(reference, items, config):
    base = config[2]
    fields = {
        "mode": "payment", "payment_method_types[0]": "card",
        "success_url": base + "/betaling?session_id={CHECKOUT_SESSION_ID}",
        "cancel_url": base + "/?betaling=afbrudt#bestilling",
        "metadata[order_reference]": reference, "client_reference_id": reference,
    }
    for index, item in enumerate(items):
        prefix = f"line_items[{index}]"
        fields[f"{prefix}[quantity]"] = item["quantity"]
        fields[f"{prefix}[price_data][currency]"] = CURRENCY
        fields[f"{prefix}[price_data][unit_amount]"] = item["price"]
        fields[f"{prefix}[price_data][product_data][name]"] = " · ".join([item["name"], *item.get("options", [])])
    url = stripe_request("checkout/sessions", config, fields, reference)["url"]
    target = urlsplit(url)
    if target.scheme != "https" or target.netloc != "checkout.stripe.com":
        raise ValueError("Invalid checkout URL")
    return url


def retrieve_checkout(session_id, config):
    return stripe_request("checkout/sessions/" + quote(session_id, safe=""), config)


def signed_event(payload, header, config):
    pairs = [part.split("=", 1) for part in header.split(",") if "=" in part]
    timestamp = next((value for name, value in pairs if name == "t"), "")
    if not timestamp.isascii() or not timestamp.isdigit() or abs(int(time.time()) - int(timestamp)) > 300:
        raise ValueError("Invalid webhook timestamp")
    expected = hmac.new(config[1].encode(), timestamp.encode() + b"." + payload, sha256).hexdigest()
    if not any(hmac.compare_digest(value.encode(), expected.encode()) for name, value in pairs if name == "v1"):
        raise ValueError("Invalid webhook signature")
    return json.loads(payload)


def record_payment(db, session):
    reference = (session.get("metadata") or {}).get("order_reference")
    if not reference or session.get("payment_status") != "paid" or session.get("currency") != CURRENCY:
        return None
    row = db.execute("SELECT reference, total, pickup_at, receipt_token FROM orders WHERE reference = ? AND payment = 'online'",
                     (reference,)).fetchone()
    if not row or row["total"] != session.get("amount_total"):
        return None
    db.execute("UPDATE orders SET paid = 1 WHERE reference = ?", (reference,))
    return row
