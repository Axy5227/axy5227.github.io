"""Company details, contact, quick links and social icons at the bottom of every page."""

from html import escape
from urllib.parse import quote

import localization
import location
import showcase


# Fictional: the number fails the Danish CVR check digit, .example cannot be
# registered, and the phone number cannot be dialled.
COMPANY_NUMBER = "12345678"
EMAIL = "hello@nordicnapels.example"
DEMO_ADDRESS = "1 Example Street, Vietnam"
DEMO_PHONE = "+84 00 0000 0000"

ICONS = {
    "instagram": '<rect x="3" y="3" width="18" height="18" rx="5"></rect><circle cx="12" cy="12" r="4"></circle>'
                 '<circle class="dot" cx="17.2" cy="6.8" r="1.2"></circle>',
    "facebook": '<path d="M17 3h-2.5A4.5 4.5 0 0 0 10 7.5V21M6.5 12H15"></path>',
    "tiktok": '<path d="M13 3v12.5a3.75 3.75 0 1 1-3.75-3.75M13 3c.3 3 2.4 5 5.5 5.2"></path>',
    "youtube": '<rect x="2" y="5" width="20" height="14" rx="4"></rect><path class="dot" d="M10 9v6l5-3z"></path>',
}


def load(db):
    return {"contact": location.load(db), "socials": showcase.socials(db)}


def contact_lines(contact):
    address, url, phone = (contact[key] for key in ("address", "map_url", "phone"))
    yield f'<span data-user-content>{escape(address or DEMO_ADDRESS)}</span>'
    if url:
        yield f'<a href="{escape(url, quote=True)}" target="_blank" rel="noopener">Get directions</a>'
    if phone:
        yield f'<a href="tel:{location.dial(phone)}" data-user-content>{escape(phone)}</a>'
    else:
        yield f'<span data-user-content>{DEMO_PHONE}</span>'
    yield f'<span data-user-content>{EMAIL}</span>'


def directions(contact):
    """Link to the map from the top of the front page, or to the contact details below."""
    url = contact["map_url"]
    if not url and contact["address"]:
        url = "https://www.google.com/maps/search/?api=1&query=" + quote(contact["address"])
    if not url:
        return '<a class="text-link" href="#besoeg">Find us</a>'
    return f'<a class="text-link" href="{escape(url, quote=True)}" target="_blank" rel="noopener">Directions</a>'


def demo_contact():
    return (f'<div class="location-info"><h3>Contact and location</h3><address data-user-content>{DEMO_ADDRESS}</address>'
            f'<p data-user-content>{DEMO_PHONE}</p></div>')


def language_links():
    links = "".join(f'<a href="?lang={key}" lang="{key}" title="{name}" aria-label="{name}"></a>'
                    for key, name in localization.LANGUAGES.items())
    return f'<div class="drawer-languages" aria-label="Language" role="group">{links}</div>'


def social_icon(key, url):
    name = showcase.NETWORKS[key]
    icon = f'<svg viewBox="0 0 24 24" aria-hidden="true">{ICONS[key]}</svg>'
    if url:
        return f'<li><a href="{escape(url, quote=True)}" target="_blank" rel="noopener" aria-label="{name}" title="{name}">{icon}</a></li>'
    return f'<li><span role="img" aria-label="{name} (demo)" title="{name} (demo)">{icon}</span></li>'


def view(details, *, gift_cards=False, storefront=False):
    home = "" if storefront else "/"
    links = [(f"{home}#menu", "Menu & prices"), (f"{home}#om-os", "Our Dough"), ("/book", "Book a table"), ("/club", "Customer club")]
    if gift_cards:
        links.append(("/gift-cards", "Gift cards"))
    links += [(f"{home}#besoeg", "Pickup & contact"), (f"{home}#help", "Help"),
              (f"{home}#ordering-terms", "Ordering terms"), (f"{home}#saved-checkout", "Saved checkout details"), ("/privacy", "Privacy")]
    if storefront:
        links.append(("/admin", "Admin login"))
        languages = language_links()
    else:
        languages = ""
    quick = "".join(f'<li><a href="{href}">{escape(label)}</a></li>' for href, label in links)
    # The front page shows the address and phone number right above the footer.
    lines = [f"<span data-user-content>{EMAIL}</span>"] if storefront else contact_lines(details["contact"])
    contact = f'<section><h2>Contact</h2><ul>{"".join(f"<li>{line}</li>" for line in lines)}</ul></section>'
    social = "".join(social_icon(key, details["socials"].get(key)) for key in showcase.NETWORKS)
    return f'''<footer class="site-foot"><div class="wrap">
    <div class="foot-columns">
      <section><a class="brand" href="/">Nordic Napels</a>
        <p>Neapolitan dough and Nordic produce.</p>
        <p><span>Company no.</span> <span data-user-content>{COMPANY_NUMBER}</span></p></section>
      {contact}
      <nav aria-label="Footer navigation"><h2>Quick links</h2><ul>{quick}</ul></nav>
      <section><h2>Follow us</h2><ul class="foot-social">{social}</ul></section>
    </div>
    {languages}<p class="foot-note">Demo restaurant. The company details are fictional.</p>
  </div></footer>'''
