"""QR payment: the code on the checkout page and the page it opens on the guest's phone.

The guest scans the code, swipes on the phone, and the checkout page moves on by itself.
No money moves and no card details are asked for."""

from html import escape
from io import BytesIO
import re
from urllib.parse import urlencode, urlsplit

# The address the code may lead to: this site, with Streamlit Cloud's prefix and the chosen language.
SITE = re.compile(r"https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/~/\+)?(/l/[a-z]{2})?")
REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{8,120}")


def state(order):
    """Whether an order is waiting for payment, paid or closed (cancelled, too old or unknown)."""
    if order and order["paid"]:
        return "paid"
    return "waiting" if order and order["status"] != "cancelled" and not order["expired"] else "closed"


def image(site, request_id, host):
    """Return the QR code for an order as SVG, or None when the address is not this site's."""
    if not SITE.fullmatch(site) or not REQUEST_ID.fullmatch(request_id):
        return None
    address = urlsplit(site)
    if address.netloc != host and not address.netloc.endswith(".streamlit.app"):
        return None
    try:
        import segno
    except ImportError:
        # The checkout page still offers to pay on the same device.
        return None
    output = BytesIO()
    segno.make(f"{site}/pay?{urlencode({'order': request_id})}", error="m", micro=False).save(
        output, kind="svg", border=4, dark="#1c1b1a", light="#ffffff", omitsize=True)
    return output.getvalue()


def checkout(request_id, total):
    return f"""<section class="panel login payment-panel" id="qr-checkout" data-order="{request_id}"><h1>QR payment</h1>
      {total}
      <div id="qr-scan" hidden>
        <p>Scan the code with your phone’s camera, then swipe on your phone to pay.</p>
        <img class="payment-qr" alt="QR code that opens the payment on your phone" width="240" height="240">
        <p class="payment-waiting" role="status"><span>Waiting for your payment…</span></p>
      </div>
      <p class="payment-received" role="status"><span hidden>Payment received. Opening your order…</span></p>
      <div class="payment-actions">
        <a class="button" href="/pay?order={request_id}">Pay on this device</a>
        <form method="post" action="/payment">
          <input type="hidden" name="order" value="{request_id}">
          <button class="secondary" name="decision" value="cancel">Return to the cart</button>
        </form>
      </div></section><script src="/pay.js" defer></script>"""


def phone(order, current, total, receipt):
    if current == "closed":
        return """<section class="panel login payment-panel pay-phone"><h1>This payment is closed</h1>
          <p>The order was cancelled, or the time to pay ran out. You have not paid.</p>
          <p><a class="button" href="/">Back to menu</a></p></section>"""
    if current == "paid":
        return f"""<section class="panel login payment-panel pay-phone pay-done">
          <svg class="pay-check" viewBox="0 0 52 52" aria-hidden="true"><circle cx="26" cy="26" r="24"/><path d="M15 27l8 8 15-17"/></svg>
          <h1>Payment complete</h1>
          <p class="pay-amount">{total}</p>
          <p><span>Order number</span> <strong>#{order["reference"]}</strong></p>
          <p>Thank you. The kitchen has your order.</p>
          <p><a class="button" href="{receipt}">Track your order</a></p></section>"""
    return f"""<section class="panel login payment-panel pay-phone"><p class="pay-to">Nordic Napels</p>
      <h1>Confirm payment</h1>
      <p class="pay-amount">{total}</p>
      <p><span>Order number</span> <strong>#{order["reference"]}</strong></p>
      <form method="post" action="/payment" id="swipe-form">
        <input type="hidden" name="order" value="{escape(order["request_id"], quote=True)}">
        <input type="hidden" name="from" value="phone">
        <input type="hidden" name="decision" value="pay">
        <div class="swipe" id="swipe" hidden>
          <span class="swipe-label">Swipe to pay</span>
          <span class="swipe-busy" role="status"><span hidden>Paying…</span></span>
          <button type="button" class="swipe-handle" aria-label="Pay now"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg></button>
        </div>
        <noscript><button>Pay now</button></noscript>
      </form></section><script src="/pay.js" defer></script>"""
