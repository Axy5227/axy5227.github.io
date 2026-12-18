"""Server-authoritative dish options and meal deals."""

from hashlib import blake2s


PIZZAS = {
    "margherita", "diavola", "funghi", "prosciutto", "garden",
    "marinara", "potato-leek", "salsiccia", "four-cheese", "smoked-chicken",
}


def choice(key, label, price=0, component=None, allergens=(), parts=None):
    option = {"id": key, "label": label, "price": price, "component": component, "allergens": allergens}
    if parts is not None:
        # The storefront shows these choices as check boxes: one per single
        # topping, and the combined choice when the guest ticks several.
        option["parts"] = parts
    return option


def meal_groups(pizzas, drinks):
    pizza_choices = [
        choice("margherita", "Margherita", component="margherita"),
        choice("funghi", "Funghi", 30000, "funghi"),
        choice("diavola", "Diavola", 40000, "diavola"),
        choice("garden", "Nordic Garden", 40000, "garden"),
        choice("marinara", "Marinara", component="marinara"),
        choice("salsiccia", "Salsiccia & Fennel", 50000, "salsiccia"),
    ]
    drink_choices = [
        choice("water", "Sparkling water", component="vand"),
        choice("lemon", "Limonata", 14000, "limonata"),
        choice("peach", "Peach Lemongrass Iced Tea", 20000, "peach-tea"),
    ]
    return [
        *({"label": label, "choices": pizza_choices} for label in pizzas),
        *({"label": label, "choices": drink_choices} for label in drinks),
    ]


def groups(dish):
    if dish in PIZZAS:
        return [
            {"label": "Size", "choices": [choice("regular", "Regular"), choice("large", "Large", 45000)]},
            {"label": "Extra topping", "choices": [
                choice("none", "No extra topping", parts=[]),
                choice("mozzarella", "Extra mozzarella", 25000, allergens=("Milk",), parts=["mozzarella"]),
                choice("mushrooms", "Extra mushrooms", 20000, parts=["mushrooms"]),
                choice("mozzarella-mushrooms", "Extra mozzarella and mushrooms", 45000, allergens=("Milk",),
                       parts=["mozzarella", "mushrooms"]),
            ]},
        ]
    if dish in {"salad", "chicken-caesar"}:
        return [{"label": "Dressing", "choices": [choice("mixed", "Mixed in"), choice("aside", "On the side"),
                                                 choice("without", "No dressing")]}]
    if dish == "focaccia":
        return [{"label": "Dip", "choices": [choice("none", "No dip"),
                choice("oil", "Rosemary olive oil", 15000), choice("tomato", "Tomato dip", 15000)]}]
    if dish == "penne-arrabbiata":
        return [{"label": "Parmesan", "choices": [
            choice("none", "No Parmesan"), choice("extra", "Add Parmesan", 15000, allergens=("Milk",)),
        ]}]
    if dish == "cola":
        return [{"label": "Flavour", "choices": [
            choice("cola", "Cola"), choice("cola-zero", "Cola Zero"),
            choice("orange", "Orange soda"), choice("lemon-lime", "Lemon-lime soda"),
        ]}]
    if dish == "gelato":
        return [{"label": "Flavour", "choices": [
            choice("vanilla", "Vanilla"), choice("dark-chocolate", "Dark chocolate"),
        ]}]
    if dish == "pizza-deal":
        return meal_groups(["Pizza"], ["Drink"])
    if dish == "pizza-for-two":
        return meal_groups(["First pizza", "Second pizza"], ["First drink", "Second drink"])
    if dish == "family-pizza-box":
        return meal_groups(["First pizza", "Second pizza", "Third pizza"], ["First drink", "Second drink"])
    return []


REMOVABLE_INGREDIENTS = {
    "margherita": [("basil", "Basil", "No basil")],
    "prosciutto": [("rocket", "Rocket", "No rocket"), ("parmesan", "Parmesan", "No Parmesan")],
    "buratta": [("tomatoes", "Cherry tomatoes", "No cherry tomatoes"), ("basil", "Basil", "No basil")],
    "salad": [("tomatoes", "Cherry tomatoes", "No cherry tomatoes"), ("rocket", "Rocket", "No rocket"),
              ("cucumber", "Cucumber", "No cucumber")],
    "chicken-caesar": [("lettuce", "Romaine lettuce", "No romaine lettuce"),
                       ("parmesan", "Parmesan", "No Parmesan"), ("croutons", "Croutons", "No croutons")],
    "beef-ragu": [("parmesan", "Parmesan", "No Parmesan")],
}


def removable_ingredients(item):
    defaults = REMOVABLE_INGREDIENTS.get(item["id"], ())
    if "removable_ingredients" not in item:
        return defaults
    known = {label.casefold(): (key, label, omission) for key, label, omission in defaults}
    ingredients = []
    for label in item["removable_ingredients"]:
        normalized = label.casefold()
        if normalized in known:
            ingredients.append(known[normalized])
        else:
            key = blake2s(normalized.encode(), digest_size=8).hexdigest()
            ingredients.append((key, label, f"No {label}"))
    return ingredients


def removal_groups(item):
    return [{"label": label, "choices": [choice("keep", ""), choice("no-" + key, omission)]}
            for key, label, omission in removable_ingredients(item)]


class UnavailableRemoval(ValueError):
    pass


def resolve(menu, variant, quantity):
    dish, *selections = variant.split(".")
    source = menu.get(dish)
    if not source:
        raise ValueError("Unknown dish")
    standard = groups(dish)
    if selections and len(selections) < len(standard):
        raise ValueError("Invalid number of options")
    standard_keys = selections[:len(standard)] or [group["choices"][0]["id"] for group in standard]
    # Older carts include a positional "keep" value for every ingredient left in.
    removal_keys = [key for key in selections[len(standard):] if key != "keep"]
    allowed_removals = {f"no-{key}": omission for key, _, omission in removable_ingredients(source)}
    if not set(removal_keys) <= allowed_removals.keys() or len(set(removal_keys)) != len(removal_keys):
        raise UnavailableRemoval
    omissions = [allowed_removals[key] for key in removal_keys]
    selected = []
    for key, group in zip(standard_keys, standard):
        match = next((option for option in group["choices"] if option["id"] == key), None)
        if match is None:
            raise ValueError("Unknown dish option")
        selected.append(match)
    return {
        "id": variant, "dish_id": dish, "name": source["name"],
        "price": source["price"] + sum(option["price"] for option in selected), "quantity": quantity,
        "options": [menu[option["component"]]["name"] if option["component"] else option["label"]
                    for option in selected if option["label"]] + omissions,
        "removals": omissions,
        "components": [dish, *source.get("included", ()),
                       *(option["component"] for option in selected if option["component"])],
    }
