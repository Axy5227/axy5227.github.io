"""Render the storefront and staff interface in English, Danish or Vietnamese."""

from html import escape
from html.parser import HTMLParser
import json
from pathlib import Path
import re

LANGUAGES = {"en": "English", "da": "Dansk", "vi": "Tiếng Việt", "de": "Deutsch", "fr": "Français"}
STRINGS = {language: {} for language in LANGUAGES}
for line in Path(__file__).with_name("translations.txt").read_text(encoding="utf-8").splitlines():
    if line.strip() and not line.startswith("#"):
        english, *translations = line.split("|")
        for language, text in zip(("da", "vi", "de", "fr"), translations):
            if text:
                STRINGS[language][english] = text


# The pages' scripts translate their own texts. They get the strings they use, not the whole list.
SCRIPTS = "\n".join(path.read_text(encoding="utf-8") for path in sorted(Path(__file__).parent.glob("*.js")))
SCRIPT_STRINGS = {language: json.dumps({english: text for english, text in words.items() if f'"{english}"' in SCRIPTS},
                                       ensure_ascii=False).replace("<", "\\u003c")
                  for language, words in STRINGS.items()}


def translate(value, language):
    words = STRINGS[language]
    if value in words:
        return words[value]
    match = re.fullmatch(r"(.+) \| Nordic Napels", value)
    if match:
        # Page titles such as "Book a table | Nordic Napels" in the browser tab.
        return f"{translate(match[1], language)} | Nordic Napels"
    match = re.fullmatch(r"(Estimated pickup|Pickup) ([0-9:]+) Vietnam time(\.)?", value)
    if match:
        key = "Estimated pickup {time} Vietnam time." if match[1] == "Estimated pickup" else "Pickup {time} Vietnam time"
        return words.get(key, key).format(time=match[2])
    match = re.fullmatch(r"For ([0-9]+) or more guests, please call the restaurant\.", value)
    if match:
        key = "For {count} or more guests, please call the restaurant."
        return words.get(key, key).format(count=match[1])
    match = re.fullmatch(r"Delivery needs an order of at least (.+)\.", value)
    if match:
        key = "Delivery needs an order of at least {amount}."
        return words.get(key, key).replace("{amount}", match[1])
    match = re.fullmatch(r"([0-9]+)% off", value)
    if match:
        return words.get("{percent}% off", "{percent}% off").format(percent=match[1])
    match = re.fullmatch(r"Free (.+)", value)
    if match:
        return words.get("Free {item}", "Free {item}").replace("{item}", translate(match[1], language))
    match = re.fullmatch(r"Valid for ([0-9]+) days on orders of at least (.+) before delivery\. The discount is at most (.+)\.", value)
    if match:
        key = "Valid for {days} days on orders of at least {minimum} before delivery. The discount is at most {maximum}."
        return words.get(key, key).format(days=match[1], minimum=match[2], maximum=match[3])
    match = re.fullmatch(r"Booked from ([0-9:]+)", value)
    if match:
        return words.get("Booked from {time}", "Booked from {time}").format(time=match[1])
    match = re.fullmatch(r"Set a valid opening time and a later closing time for (\w+)\.", value)
    if match:
        key = "Set a valid opening time and a later closing time for {day}."
        return words.get(key, key).format(day=words.get(match[1], match[1]))
    return value


class LocalizedHTML(HTMLParser):
    def __init__(self, language):
        super().__init__()
        self.language = language
        self.parts = []
        self.raw_tag = None

    def handle_starttag(self, tag, attrs):
        markup = self.get_starttag_text()
        current = dict(attrs)
        for attribute in ("alt", "aria-label", "content", "label", "placeholder", "title"):
            value = current.get(attribute)
            if value:
                markup = markup.replace(f'{attribute}="{value}"', f'{attribute}="{escape(translate(value, self.language), quote=True)}"')
        if tag == "html":
            markup = f'<html lang="{self.language}">'
        if tag == "a" and current.get("href") == f"?lang={self.language}":
            markup = markup[:-1] + ' aria-current="true">'
        if tag == "script" or "data-user-content" in current:
            self.raw_tag = tag
        self.parts.append(markup)

    def handle_endtag(self, tag):
        if tag == self.raw_tag:
            self.raw_tag = None
        self.parts.append(f"</{tag}>")

    def handle_decl(self, decl):
        self.parts.append(f"<!{decl}>")

    def handle_data(self, data):
        if self.raw_tag == "script":
            self.parts.append(data)
        elif not data.strip() or self.raw_tag:
            self.parts.append(escape(data, quote=False))
        else:
            text = data.strip()
            self.parts.append(escape(data.replace(text, translate(text, self.language), 1), quote=False))


def html(value, language):
    parser = LocalizedHTML(language)
    parser.feed(value)
    parser.close()
    localized = "".join(parser.parts)
    if "</body>" in localized:
        localized = localized.replace(
            "</body>", f'<script type="application/json" id="locale-data">{SCRIPT_STRINGS[language]}</script></body>')
    return localized
