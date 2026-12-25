"""Consent to the newsletter, writing and sending it, and unsubscribing.

No email is sent: a newsletter lands in the simulated inbox on each customer's
account. Every yes and no is kept with the exact words the customer saw.
"""

from html import escape
import re
import secrets
import time


CONSENT = ("Yes, send me offers and news about food and drinks from Nordic Napels by email. "
           "I can withdraw my consent at any time.")
SUBJECT_LENGTH = 100
BODY_LENGTH = 1500


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS consent_events (
            id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
            granted INTEGER NOT NULL CHECK (granted IN (0, 1)), wording TEXT NOT NULL, language TEXT NOT NULL,
            source TEXT NOT NULL CHECK (source IN ('signup', 'account', 'link')),
            created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS consent_events_by_customer ON consent_events(customer_id);
        CREATE TABLE IF NOT EXISTS newsletters (
            id INTEGER PRIMARY KEY, request_key TEXT NOT NULL UNIQUE, subject TEXT NOT NULL, body TEXT NOT NULL,
            recipients INTEGER NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS newsletter_mail (
            newsletter_id INTEGER NOT NULL REFERENCES newsletters(id) ON DELETE CASCADE,
            customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
            token TEXT NOT NULL UNIQUE, PRIMARY KEY (newsletter_id, customer_id)
        );
        CREATE INDEX IF NOT EXISTS newsletter_mail_by_customer ON newsletter_mail(customer_id);
    """)


def record(db, customer_id, granted, wording, language, source):
    db.execute("INSERT INTO consent_events (customer_id, granted, wording, language, source) VALUES (?, ?, ?, ?, ?)",
               (customer_id, int(granted), wording, language, source))


def subscribed(db, customer_id):
    row = db.execute("SELECT granted FROM consent_events WHERE customer_id = ? ORDER BY id DESC LIMIT 1", (customer_id,)).fetchone()
    return bool(row and row["granted"])


def recipients(db):
    """Customers whose latest answer is yes and whose email is confirmed."""
    return [row["id"] for row in db.execute("""SELECT c.id FROM customers c JOIN consent_events e ON e.customer_id = c.id
        WHERE c.verified_at IS NOT NULL AND e.granted = 1
        AND e.id = (SELECT MAX(id) FROM consent_events WHERE customer_id = c.id) ORDER BY c.id""")]


def draft(form):
    subject = " ".join(form.get("subject", "").split())
    body = form.get("body", "").replace("\r\n", "\n").strip()
    if not 1 <= len(subject) <= SUBJECT_LENGTH:
        raise ValueError("Write a subject with up to 100 characters.")
    if not 1 <= len(body) <= BODY_LENGTH:
        raise ValueError("Write a message with up to 1500 characters.")
    return subject, body


def send(db, form):
    """Put the newsletter in the recipients' inboxes. Sending the same draft twice does nothing the second time."""
    subject, body = draft(form)
    key = form.get("request_key", "")
    if not re.fullmatch(r"[a-f0-9]{32}", key):
        raise ValueError("Invalid form.")
    if db.execute("SELECT 1 FROM newsletters WHERE request_key = ?", (key,)).fetchone():
        return
    customers = recipients(db)
    if not customers:
        raise ValueError("No customers receive the newsletter yet.")
    number = db.execute("INSERT INTO newsletters (request_key, subject, body, recipients) VALUES (?, ?, ?, ?) RETURNING id",
                        (key, subject, body, len(customers))).fetchone()["id"]
    db.executemany("INSERT INTO newsletter_mail (newsletter_id, customer_id, token) VALUES (?, ?, ?)",
                   [(number, customer, secrets.token_urlsafe(32)) for customer in customers])


def inbox(db, customer_id, limit=5):
    return [{"subject": row["subject"], "body": row["body"], "date": row["created"][:10],
             "unsubscribe": f"/unsubscribe?mail={row['token']}"}
            for row in db.execute("""SELECT n.subject, n.body, n.created, m.token FROM newsletter_mail m
                JOIN newsletters n ON n.id = m.newsletter_id WHERE m.customer_id = ? ORDER BY n.id DESC LIMIT ?""",
                                  (customer_id, limit))]


def owner(db, token):
    row = db.execute("SELECT customer_id FROM newsletter_mail WHERE token = ?", (token,)).fetchone()
    return row["customer_id"] if row else None


def unsubscribe_view(token="", *, valid=True, done=False):
    if not valid:
        body = "<h1>Unsubscribe</h1><p>This link is no longer valid. Sign in to your account to change your choice.</p>"
    elif done:
        body = ("<h1>You are unsubscribed</h1><p role=\"status\">You will not get more newsletters. "
                "Your account and your discounts are unchanged.</p>")
    else:
        # A button, so that a mail program that opens every link does not unsubscribe anyone.
        body = f"""<h1>Unsubscribe</h1><p>Stop getting offers and news from Nordic Napels by email?</p>
          <form method="post" action="/unsubscribe"><input type="hidden" name="mail" value="{escape(token, quote=True)}">
            <button>Unsubscribe</button></form>"""
    return f'<section class="panel login">{body}<p><a href="/club">Customer club</a></p></section>'


def admin_view(db, csrf, form=None, *, preview=False, sent=False, error=""):
    form = form or {}
    token = f'<input type="hidden" name="csrf" value="{escape(csrf, quote=True)}">'
    subject, body = (escape(form.get(name, ""), quote=True) for name in ("subject", "body"))
    count = len(recipients(db))
    note = '<p class="confirmation" role="status">The newsletter is in the simulated inboxes.</p>' if sent else ""
    alert = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    shown = ""
    if preview:
        title, text = draft(form)
        button = ('<button name="action" value="send">Send newsletter</button>' if count
                  else '<p class="field-help">No customers receive the newsletter yet.</p>')
        shown = f"""<section class="panel availability" aria-labelledby="preview-title"><h2 id="preview-title">Preview</h2>
          <article class="demo-mail"><p><strong data-user-content>[ADV] {escape(title)}</strong></p>
            <p class="mail-body" data-user-content>{escape(text)}</p>
            <p class="field-help">You get this email because you said yes to the newsletter.</p></article>
          <form method="post" action="/admin/newsletter">{token}
            <input type="hidden" name="request_key" value="{secrets.token_hex(16)}">
            <input type="hidden" name="subject" value="{escape(title, quote=True)}"><input type="hidden" name="body" value="{escape(text, quote=True)}">
            {button}</form></section>"""
    rows = "".join(f"""<li><div><strong data-user-content>{escape(row["subject"])}</strong>
        <p class="field-help">{row["created"][:16]} UTC</p></div><p><span>Recipients</span> {row["recipients"]}</p></li>"""
                   for row in db.execute("SELECT subject, created, recipients FROM newsletters ORDER BY id DESC LIMIT 20"))
    return f"""<section class="club-admin"><div class="staff-heading"><h1>Newsletter</h1></div>{note}{alert}
      <dl class="club-figures"><div><dt>Customers who get the newsletter</dt><dd>{count}</dd></div></dl>{shown}
      <section class="panel availability" aria-labelledby="write-title"><h2 id="write-title">Write a newsletter</h2>
        <p class="field-help">It goes to customers who said yes and confirmed their email. No real email is sent: it appears in the simulated inbox on their account.</p>
        <form method="post" action="/admin/newsletter">{token}
          <label>Subject<input name="subject" maxlength="{SUBJECT_LENGTH}" value="{subject}" required></label>
          <label>Message<textarea name="body" rows="8" maxlength="{BODY_LENGTH}" data-user-content required>{body}</textarea></label>
          <button class="secondary" name="action" value="preview">Preview</button></form></section>
      <section class="panel availability" aria-labelledby="sent-title"><h2 id="sent-title">Sent newsletters</h2>
        {f'<ul class="club-members">{rows}</ul>' if rows else "<p>No newsletters yet.</p>"}</section></section>"""
