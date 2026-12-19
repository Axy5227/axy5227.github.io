"""Restaurant-owned photos, attributed reviews and official social links."""

from html import escape
from urllib.parse import urlsplit

import catalog
import supabase_api


NETWORKS = {"instagram": "Instagram", "facebook": "Facebook", "tiktok": "TikTok", "youtube": "YouTube"}


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS showcase_photos (
            id INTEGER PRIMARY KEY, alt TEXT NOT NULL, caption TEXT NOT NULL,
            image BLOB NOT NULL, mime TEXT NOT NULL, visible INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS showcase_reviews (
            id INTEGER PRIMARY KEY, author TEXT NOT NULL, quote TEXT NOT NULL,
            source_url TEXT NOT NULL, rating INTEGER, visible INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS showcase_social (
            platform TEXT PRIMARY KEY, url TEXT NOT NULL
        );
    """)
    if "image_path" not in db.columns("showcase_photos"):
        # With Supabase Storage the bytes live in the bucket and image stays empty.
        db.execute("ALTER TABLE showcase_photos ADD COLUMN image_path TEXT")


def image(db, key, staff=False):
    row = db.execute("SELECT image, mime, image_path FROM showcase_photos WHERE id = ? AND (visible = 1 OR ? = 1)",
                     (key, staff)).fetchone()
    if not row:
        return None
    data = supabase_api.read_image(row["image_path"]) if row["image_path"] else row["image"]
    return (data, row["mime"]) if data else None


def https_url(value):
    try:
        target = urlsplit(value)
        if (len(value) > 900 or target.scheme != "https" or not target.hostname or target.username is not None
                or any(c.isspace() or ord(c) < 32 or c == "\\" for c in value)):
            raise ValueError
    except ValueError:
        raise ValueError("Enter a complete HTTPS link.") from None
    return value


def identifier(value):
    return int(value) if value.isascii() and value.isdecimal() and 1 <= len(value) <= 12 else None


def field(form, name, limit, required=False):
    value = form.get(name, "").strip()
    if len(value) > limit or (required and not value):
        raise ValueError("Fill in the required fields and keep the text within the field limits.")
    return value


def update_photo(db, form):
    key = identifier(form.get("id", ""))
    old = db.execute("SELECT * FROM showcase_photos WHERE id = ?", (key,)).fetchone() if key is not None else None
    if form.get("id") and not old:
        raise ValueError("Photo not found.")
    alt = field(form, "alt", 140, True)
    caption = field(form, "caption", 250)
    visible = form.get("visible") == "1"
    image_data = form.get("image_data", "")
    if image_data:
        image, mime = catalog.decode_image(image_data)
        path = supabase_api.store_image("gallery", "photo", image, mime)
        if path:
            image = b""
    elif old:
        image, mime, path = old["image"], old["mime"], old["image_path"]
    else:
        raise ValueError("Choose a restaurant photo to upload.")
    if old:
        db.execute("""UPDATE showcase_photos SET alt = ?, caption = ?, image = ?, mime = ?, image_path = ?, visible = ?
                      WHERE id = ?""", (alt, caption, image, mime, path, visible, key))
        if image_data and old["image_path"]:
            supabase_api.remove_image(old["image_path"])
    else:
        db.execute("INSERT INTO showcase_photos (alt, caption, image, mime, image_path, visible) VALUES (?, ?, ?, ?, ?, ?)",
                   (alt, caption, image, mime, path, visible))


def update_review(db, form):
    key = identifier(form.get("id", ""))
    old = db.execute("SELECT * FROM showcase_reviews WHERE id = ?", (key,)).fetchone() if key is not None else None
    if form.get("id") and not old:
        raise ValueError("Review not found.")
    author = field(form, "author", 100, True)
    quote = field(form, "quote", 1000, True)
    url = https_url(form.get("source_url", "").strip())
    rating = form.get("rating", "")
    if rating not in {"", "1", "2", "3", "4", "5"}:
        raise ValueError("Choose a rating from one to five or leave it blank.")
    rating = int(rating) if rating else None
    visible = form.get("visible") == "1"
    content = (author, quote, url, rating)
    if (not old or content != tuple(old[name] for name in ("author", "quote", "source_url", "rating"))
            or (visible and not old["visible"])) and form.get("confirmed") != "1":
        raise ValueError("Confirm that the review is genuine and that you can share it.")
    if old:
        db.execute("UPDATE showcase_reviews SET author = ?, quote = ?, source_url = ?, rating = ?, visible = ? WHERE id = ?",
                   (*content, visible, key))
    else:
        db.execute("INSERT INTO showcase_reviews (author, quote, source_url, rating, visible) VALUES (?, ?, ?, ?, ?)",
                   (*content, visible))


def update_social(db, form):
    links = {key: form.get(key, "").strip() for key in NETWORKS}
    for url in links.values():
        if url:
            https_url(url)
    for key, url in links.items():
        if url:
            db.execute("""INSERT INTO showcase_social VALUES (?, ?)
                          ON CONFLICT (platform) DO UPDATE SET url = excluded.url""", (key, url))
        else:
            db.execute("DELETE FROM showcase_social WHERE platform = ?", (key,))


def public(db):
    photos = []
    for row in db.execute("SELECT id, alt, caption FROM showcase_photos WHERE visible = 1 ORDER BY id DESC"):
        caption = f'<figcaption data-user-content>{escape(row["caption"])}</figcaption>' if row["caption"] else ""
        photos.append(f"""<figure class="gallery-card"><img src="/gallery-image?id={row["id"]}"
          alt="{escape(row["alt"], quote=True)}" loading="lazy" decoding="async">{caption}</figure>""")
    reviews = []
    for row in db.execute("SELECT * FROM showcase_reviews WHERE visible = 1 ORDER BY id DESC"):
        rating = f'<p class="review-rating">{row["rating"]} / 5</p>' if row["rating"] is not None else ""
        reviews.append(f"""<figure class="guest-review panel">{rating}
          <blockquote data-user-content>{escape(row["quote"])}</blockquote>
          <figcaption><strong data-user-content>{escape(row["author"])}</strong>
          <a href="{escape(row["source_url"], quote=True)}">View original review</a></figcaption>
        </figure>""")
    socials = {row["platform"]: row["url"] for row in db.execute("SELECT * FROM showcase_social")}
    links = "".join(f'<a href="{escape(socials[key], quote=True)}">{label}</a>'
                    for key, label in NETWORKS.items() if key in socials)
    gallery = (f'<section class="wrap showcase-section" id="gallery"><h2>Restaurant photos</h2>'
               f'<div class="restaurant-gallery">{"".join(photos)}</div></section>') if photos else ""
    review_section = (f'<section class="wrap showcase-section" id="guest-reviews"><h2>Guest reviews</h2>'
                      f'<div class="guest-reviews">{"".join(reviews)}</div></section>') if reviews else ""
    nav = ('<a href="#gallery">Restaurant photos</a>' if photos else "") + (
           '<a href="#guest-reviews">Guest reviews</a>' if reviews else "")
    return gallery + review_section, nav, links


def toggle(visible):
    return (f'<label class="admin-check"><input type="checkbox" name="visible" value="1"'
            f'{" checked" if visible else ""}> Show on the website</label>')


def photo_form(row, csrf):
    key = row["id"] if row else ""
    alt = row["alt"] if row else ""
    caption = row["caption"] if row else ""
    preview = (f'<img class="menu-edit-image" src="/admin/gallery-image?id={key}" alt="">' if row else "")
    return f"""<form class="showcase-photo-form" method="post" action="/admin/showcase/photo">{csrf}
      <input name="id" type="hidden" value="{key}"><input name="image_data" type="hidden">
      <label>Photo description for screen readers<input name="alt" value="{escape(alt, quote=True)}" maxlength="140" required></label>
      <label>Caption <span class="optional">(optional)</span><input name="caption" value="{escape(caption, quote=True)}" maxlength="250"></label>
      {preview}<label>Restaurant photo<input class="menu-image-input" type="file" accept="image/jpeg,image/png,image/webp" {'required' if not row else ''}></label>
      <p class="field-help">JPEG, PNG or WebP. Large photos are resized when uploaded.</p>
      {toggle(row["visible"] if row else True)}
      <p class="menu-edit-error error" role="alert" hidden></p>
      <button>Save photo</button>
    </form>"""


def review_form(row, csrf):
    value = lambda name: escape(str(row[name]), quote=True) if row else ""
    key = row["id"] if row else ""
    options = "".join(f'<option value="{rating}"{" selected" if row and row["rating"] == rating else ""}>{rating} / 5</option>'
                      for rating in range(1, 6))
    return f"""<form method="post" action="/admin/showcase/review">{csrf}
      <input name="id" type="hidden" value="{key}">
      <label>Public reviewer name<input name="author" value="{value('author')}" maxlength="100" required></label>
      <label>Review text<textarea name="quote" rows="3" maxlength="1000" data-user-content required>{value('quote')}</textarea></label>
      <label>Original review link<input name="source_url" type="url" value="{value('source_url')}" maxlength="900" required></label>
      <label><span id="rating-{key}">Rating (optional)</span><select name="rating" aria-labelledby="rating-{key}">
        <option value="">No rating shown</option>{options}</select></label>
      <label class="admin-check"><input name="confirmed" type="checkbox" value="1"> I confirm this is a genuine review and we can share it.</label>
      {toggle(row["visible"] if row else True)}
      <button>Save review</button>
    </form>"""


def visibility(visible):
    return '<span class="pill">Published</span>' if visible else '<span class="pill">Hidden</span>'


def admin_view(db, token, saved=False, error=""):
    csrf = f'<input type="hidden" name="csrf" value="{escape(token, quote=True)}">'
    photos = "".join(
        f'<details class="menu-edit-card"><summary><span data-user-content>{escape(row["alt"])}</span> {visibility(row["visible"])}</summary>{photo_form(row, csrf)}</details>'
        for row in db.execute("SELECT * FROM showcase_photos ORDER BY id DESC"))
    reviews = "".join(
        f'<details class="menu-edit-card"><summary><span data-user-content>{escape(row["author"])}</span> {visibility(row["visible"])}</summary>{review_form(row, csrf)}</details>'
        for row in db.execute("SELECT * FROM showcase_reviews ORDER BY id DESC"))
    urls = {row["platform"]: row["url"] for row in db.execute("SELECT * FROM showcase_social")}
    fields = "".join(f'<label>{name}<input name="{key}" type="url" maxlength="900" value="{escape(urls.get(key, ""), quote=True)}"></label>'
                     for key, name in NETWORKS.items())
    note = '<p class="confirmation" role="status">Changes saved.</p>' if saved else ""
    problem = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    return f"""<section class="showcase-admin">
      <div class="staff-heading"><h1>Photos, reviews and social links</h1></div>
      <nav class="categories" aria-label="Content navigation">
        <a href="#manage-photos">Restaurant photos</a><a href="#manage-reviews">Guest reviews</a><a href="#manage-social">Social links</a>
      </nav>{note}{problem}
      <section class="panel availability" id="manage-photos"><h2>Restaurant photos</h2>
        <p class="field-help">Use your own photos of the restaurant and its food. Dish images can also be edited in the menu editor.</p>
        <details class="menu-edit-card"><summary>Add photo</summary>{photo_form(None, csrf)}</details>{photos}
      </section>
      <section class="panel availability" id="manage-reviews"><h2>Guest reviews</h2>
        <p class="field-help">Share the original guest wording and link directly to the review.</p>
        <details class="menu-edit-card"><summary>Add review</summary>{review_form(None, csrf)}</details>{reviews}
      </section>
      <section class="panel availability" id="manage-social"><h2>Social links</h2>
        <p class="field-help">Add the restaurant's official pages. Empty links stay hidden.</p>
        <form method="post" action="/admin/showcase/social">{csrf}{fields}<button>Save social links</button></form>
      </section>
      <script src="/image-upload.js" defer></script>
    </section>"""

