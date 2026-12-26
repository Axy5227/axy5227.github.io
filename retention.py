"""Storage limitation: personal details on old orders, bookings and event enquiries are removed.

The restaurant needs a guest's name, phone, note and address to prepare,
deliver and seat them. A year later only the amounts, food and times are
kept for the books and the statistics.
"""

from datetime import datetime, timedelta, timezone


PERSONAL_DATA_DAYS = 365


def cutoff(instant=None):
    """The first day whose orders and bookings still keep personal details, as YYYY-MM-DD.

    Stored times are ISO text, so comparing the date part as text works for both
    "2026-12-16 04:11:45" and "2026-12-16T11:45:00+07:00".
    """
    instant = instant or datetime.now(timezone.utc)
    return (instant - timedelta(days=PERSONAL_DATA_DAYS)).date().isoformat()


def purge(db, instant=None):
    """Blank the personal fields of orders and bookings older than a year. Returns the rows changed."""
    day = cutoff(instant)
    orders = db.execute("""UPDATE orders SET name = '', phone = '', note = '', delivery_address = NULL,
                               request_hash = NULL
                           WHERE created < ? AND (name <> '' OR phone <> '' OR note <> ''
                                                  OR delivery_address IS NOT NULL OR request_hash IS NOT NULL)""",
                        (day,)).rowcount
    bookings = db.execute("""UPDATE bookings SET name = '', phone = '', note = ''
                             WHERE ends_at < ? AND (name <> '' OR phone <> '' OR note <> '')""", (day,)).rowcount
    # Pizza school evenings and events are kept for the statistics, but without the guests.
    db.execute("""UPDATE class_bookings SET name = '', phone = '', note = '' WHERE name <> ''
                  AND evening_id IN (SELECT id FROM class_evenings WHERE ends_at < ?)""", (day,))
    db.execute("""UPDATE event_requests SET name = '', phone = '', email = '', company = '', message = '', offer = ''
                  WHERE event_date < ? AND name <> ''""", (day,))
    return orders, bookings
