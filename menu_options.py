"""Server-authoritative dish options and meal deals."""

PIZZAS = {"margherita", "diavola", "funghi", "prosciutto", "garden"}


def choice(key, label, price=0, component=None, allergens=()):
    return {"id": key, "label": label, "price": price, "component": component, "allergens": allergens}


def meal_groups(pizzas, drinks):
    pizza_choices = [
        choice("margherita", "Margherita", component="margherita"),
        choice("funghi", "Funghi", 30000, "funghi"),
        choice("diavola", "Diavola", 40000, "diavola"),
        choice("garden", "Nordic Garden", 40000, "garden"),
    ]
    drink_choices = [
        choice("water", "Sparkling water", component="vand"),
        choice("lemon", "Limonata", 14000, "limonata"),
    ]
    return [
        *({"label": label, "choices": pizza_choices} for label in pizzas),
        *({"label": label, "choices": drink_choices} for label in drinks),
    ]


def groups(dish):
    if dish in PIZZAS:
        return [
            {"label": "Size", "choices": [choice("regular", "Regular"), choice("large", "Large", 45000)]},
            {"label": "Extra topping", "choices": [choice("none", "No extra topping"),
                choice("mozzarella", "Extra mozzarella", 25000, allergens=("Milk",)), choice("mushrooms", "Extra mushrooms", 20000)]},
        ]
    if dish == "salad":
        return [{"label": "Dressing", "choices": [choice("mixed", "Mixed in"), choice("aside", "On the side"),
                                                 choice("without", "No dressing")]}]
    if dish == "focaccia":
        return [{"label": "Dip", "choices": [choice("none", "No dip"),
                choice("oil", "Rosemary olive oil", 15000), choice("tomato", "Tomato dip", 15000)]}]
    if dish == "pizza-deal":
        return meal_groups(["Pizza"], ["Drink"])
    if dish == "pizza-for-two":
        return meal_groups(["First pizza", "Second pizza"], ["First drink", "Second drink"])
    if dish == "family-pizza-box":
        return meal_groups(["First pizza", "Second pizza", "Third pizza"], ["First drink", "Second drink"])
    return []


def resolve(menu, variant, quantity):
    dish, *selections = variant.split(".")
    source = menu.get(dish)
    if not source:
        raise ValueError("Unknown dish")
    options = groups(dish)
    selections = selections or [group["choices"][0]["id"] for group in options]
    if len(selections) != len(options):
        raise ValueError("Invalid number of options")
    selected = []
    for key, group in zip(selections, options):
        match = next((option for option in group["choices"] if option["id"] == key), None)
        if match is None:
            raise ValueError("Unknown dish option")
        selected.append(match)
    return {
        "id": variant, "dish_id": dish, "name": source["name"],
        "price": source["price"] + sum(option["price"] for option in selected), "quantity": quantity,
        "options": [menu[option["component"]]["name"] if option["component"] else option["label"]
                    for option in selected],
        "components": [dish, *source.get("included", ()),
                       *(option["component"] for option in selected if option["component"])],
    }
