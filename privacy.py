"""The privacy page, and the copy of their own data that customers can download."""

import club
import footer
import newsletter


SECTIONS = (
    ("What we save", (
        "Your account: name, email, language, the phone number from your latest order, and a coded form of your password. We use it to sign you in and fill in your order.",
        "Your orders: name, phone number, food, and the address for delivery. We use them to prepare and deliver your food.",
        "Your bookings and event enquiries: name, phone number, number of guests and what you write to us, and for events also your email and company. We use them to plan the evening and to write an offer.",
        "Your prize from the wheel, your points, and the discounts you have used.",
        "The day and month of your birthday, if you give them, to give you a free dessert. We never ask for the year.",
        "Your answer about the newsletter, with the words you saw and the time. We send the newsletter only if you say yes.",
    )),
    ("How long we keep it", (
        "Your account and your newsletter answers are kept until you delete the account, or until it has not been used for two years.",
        "Orders stay with the restaurant when you delete your account, but without a link to it.",
        "One year after an order, a booking or an event, we remove your name, contact details, address and what you wrote from it.",
        "After you delete an account that has spun the wheel, a coded form of your email is kept for up to 90 days from the spin, so that each email gets one prize.",
    )),
    ("Who handles it", (
        "The data is stored in a Supabase database, and the website runs on Streamlit Community Cloud.",
        "Questions you write in the chat are sent to Google Gemini. Do not write personal details there.",
    )),
    ("Your choices", (
        "On your account you can see and download your data, change your newsletter answer and delete the account.",
        "You can withdraw your consent at any time, and you keep your discounts.",
        "Do not write health details, such as an allergy, in your name or account. Call the restaurant about severe allergies.",
    )),
)


def page(*, short_retention=False):
    sections = "".join(f"<h2>{title}</h2><ul>" + "".join(f"<li>{line}</li>" for line in lines) + "</ul>"
                       for title, lines in SECTIONS)
    if short_retention:
        sections = sections.replace("used for two years", "used for 90 days")
    return f"""<article class="privacy"><h1>Privacy</h1>
      <p class="club-notice">Nordic Napels is a fictional restaurant. Food is not delivered and no money is charged.</p>
      {sections}
      <h2>Contact</h2><p><span>Write to us about your data:</span> <span data-user-content>{footer.EMAIL}</span></p>
      <p><a class="button" href="/club">My account</a></p></article>"""


def export(db, customer):
    """Everything saved about a customer, apart from the password's digest and keys that give access."""
    # Several people share the test customer, so its orders leave out who placed them.
    shared = customer["email_key"] == club.TEST_EMAIL
    contact = "" if shared else " name, phone, note,"
    address = "" if shared else " delivery_address,"
    def rows(query):
        return [dict(row) for row in db.execute(query, (customer["id"],))]

    return {
        "account": {key: customer[key] for key in ("name", "email", "phone", "language", "verified_at", "created")},
        "orders": rows(f"""SELECT reference, created,{contact} items, total, status, payment, pickup_at, fulfilment,
                         {address} delivery_fee, gift_amount, discount_amount, discount_label
                          FROM orders WHERE customer_id = ? ORDER BY id"""),
        "rewards": rows("""SELECT source, kind, value, item_id, minimum, maximum, expires, status, order_ref, created
                           FROM rewards WHERE customer_id = ? ORDER BY id"""),
        "points": customer["points"],
        "birthday": {"month": customer["birth_month"], "day": customer["birth_day"]},
        "point_events": rows("SELECT kind, change, balance, order_ref, created FROM point_events WHERE customer_id = ? ORDER BY id"),
        "wheel_spins": rows("SELECT created FROM wheel_spins WHERE customer_id = ?"),
        "newsletter_answers": rows("""SELECT granted, wording, language, source, created FROM consent_events
                                      WHERE customer_id = ? ORDER BY id"""),
        "newsletters": [{key: mail[key] for key in ("date", "subject", "body")}
                        for mail in newsletter.inbox(db, customer["id"], 1000)],
    }
