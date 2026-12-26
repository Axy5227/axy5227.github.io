"""Contact fields shared by the forms for the pizza school and events."""

from html import escape
import secrets

import bookings


def contact(form):
    """The guest's name and phone number, checked the same way as for a table booking."""
    name, phone = (form.get(key, "").strip() for key in ("name", "phone"))
    if not 1 <= len(name) <= 80:
        raise ValueError("Enter your name.")
    if (len(phone) > 30 or any(character not in "0123456789+ ()-" for character in phone)
            or not 7 <= sum(character.isdigit() for character in phone) <= 15):
        raise ValueError("Enter a valid phone number.")
    return name, phone


def text(form, key, limit):
    value = form.get(key, "").replace("\r\n", "\n").strip()
    if len(value) > limit:
        raise ValueError("One of the fields is too long.")
    return value


def amount(value, minimum, maximum):
    """A whole number, such as a price in VND."""
    if not value.isascii() or not value.isdecimal() or len(value) > 9 or not minimum <= int(value) <= maximum:
        raise ValueError
    return int(value)


def request_id(form):
    """The key of one filled-in form, so sending it twice makes only one booking or enquiry."""
    value = form.get("request_id", "")
    if not bookings.identifier(value, 32):
        raise ValueError("Reload the page and fill in the form again.")
    return value


def request_field(form):
    value = form.get("request_id", "")
    value = value if bookings.identifier(value, 32) else secrets.token_hex(16)
    return f'<input type="hidden" name="request_id" value="{value}">'


def value(form, key):
    return escape(form.get(key, ""), quote=True)


def contact_fields(form):
    return f"""<label>Name<input name="name" autocomplete="name" maxlength="80" value="{value(form, "name")}" required></label>
        <label>Phone<input name="phone" type="tel" inputmode="tel" autocomplete="tel" maxlength="30" value="{value(form, "phone")}" required></label>"""


def options(choices, selected):
    return "".join(f'<option value="{key}"{" selected" if str(key) == str(selected) else ""}>{escape(str(label))}</option>'
                   for key, label in choices)


def day_label(value):
    """A date such as "Monday 11-01-2027", where the page translates the weekday."""
    return (f'<span>{bookings.date.fromisoformat(value[:10]):%A}</span> '
            f'<span data-user-content>{bookings.display_date(value)}</span>')


def alert(message):
    return f'<p role="alert" class="error">{escape(message)}</p>' if message else ""
