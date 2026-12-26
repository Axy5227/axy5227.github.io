"""Storefront labels: the tomato and white pizzas, and tags guests can filter by."""

import monthly

# Suggested from the ingredient lists in menu.json. They are not a kitchen approval.
TAGS = {
    "vegetarian": {"margherita", "garden", "marinara", "potato-leek", "focaccia", "buratta", "warm-olives",
                   "broccoli", "penne-arrabbiata", "ricotta-ravioli", "dough-ball"},
    "spicy": {"diavola", "penne-arrabbiata", "broccoli"},
    "sourdough": {"focaccia", "dough-kit", "dough-ball"},
}


def labels(item, original):
    """The pizza group and tags for a dish. original is its menu.json entry, if it has one.

    Once staff rewrite a dish, its vegetarian and spicy tags may be wrong, so they are dropped.
    """
    unchanged = original is not None and item["description"] == original["description"]
    pizza = item["category"] == "Pizza"
    base = ""
    if pizza:
        base = "rosse" if "tomato" in item["description"].lower() else "bianche"
    tags = [tag for tag, dishes in TAGS.items() if unchanged and item["id"] in dishes]
    if pizza or item["category"] == monthly.CATEGORY:
        tags.append("sourdough")
    return {"base": base, "tags": tags}
