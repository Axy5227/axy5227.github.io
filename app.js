const sitePrefix = document.documentElement.dataset.sitePrefix || "";
"use strict";

const menuItems = document.querySelector("#menu-items");
const categories = document.querySelector("#categories");
const menuStatus = document.querySelector("#menu-status");
const menuSearch = document.querySelector("#menu-search");
const menuSearchStatus = document.querySelector("#menu-search-status");
const cartItems = document.querySelector("#cart-items");
const orderForm = document.querySelector("#order-form");
const submit = document.querySelector("#place-order");
const confirmation = document.querySelector("#confirmation");
const orderError = document.querySelector("#order-error");
const checkout = document.querySelector("#checkout");
const checkoutOpen = document.querySelector("#checkout-open");
const pickupMode = document.querySelector("#pickup-mode");
const pickupDate = document.querySelector("#pickup-date");
const pickupSlot = document.querySelector("#pickup-time");
const pickupLimit = document.querySelector("#pickup-limit");
const pickupSlots = document.querySelector("#pickup-slots");
const checkoutFields = document.querySelector(".checkout-fields");
const review = document.querySelector("#order-review");
const phoneInput = orderForm.elements.phone;
const nameInput = orderForm.elements.name;
const rememberCheckout = document.querySelector("#remember-checkout");
const savedNameNotice = document.querySelector("#saved-name-notice");
let savedCheckout = false;
let matchedName = "";
let lookupSequence = 0;
const giftDetails = document.querySelector("#gift-details");
const useReward = document.querySelector("#use-reward");
const rewardSelect = document.querySelector("#reward-select");
const giftInput = document.querySelector("#checkout-gift-code");
let giftPayment = null;
const reviewOpen = document.querySelector("#review-open");
const shopDateFormat = new Intl.DateTimeFormat(document.documentElement.lang, {
  timeZone: "Asia/Ho_Chi_Minh", weekday: "short", month: "short", day: "numeric"
});
const nav = document.querySelector(".mast nav");
const monthlyBand = document.querySelector("#monthly");
const menuFilters = document.querySelector("#menu-filters");
const cart = document.querySelector("#bestilling");
const dishDialog = document.querySelector("#dish-dialog");
const dishForm = document.querySelector("#dish-form");
const dishOptions = document.querySelector("#dish-options");
const strings = JSON.parse(document.querySelector("#locale-data")?.textContent || "{}");
const t = (key, values = {}) => (strings[key] || key).replace(/\{(\w+)\}/g, (_, name) => values[name]);
const state = { menu: [], cart: new Map(), busy: false, request: null, window: null };
const REQUEST_KEY = "ovn-bord-pending-order";
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
const cartCount = document.querySelector("#cart-count");
const mobileOrder = document.querySelector("#mobile-order");
const mobileOrderTotal = document.querySelector("#mobile-order-total");
const orderingStatus = document.querySelector("#ordering-status");
const pickupEstimate = document.querySelector("#pickup-estimate");
const fulfilment = document.querySelector("#fulfilment");
const deliveryAddress = orderForm.elements.delivery_address;
const shopTimezone = "Asia/Ho_Chi_Minh";
let cartMotion;
function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function amount(cents) {
  return new Intl.NumberFormat("vi-VN").format(cents) + " VND";
}

function variant(id, options) {
  const item = state.menu.find(entry => entry.id === id);
  if (!item) return null;
  const standard = item.groups.filter(group => !group.removal);
  const removals = item.groups.filter(group => group.removal);
  const selected = standard.map((group, index) =>
    options[index] ? group.choices.find(choice => choice.id === options[index]) : group.choices[0]);
  const requested = options.slice(standard.length).filter(id => id !== "keep");
  if (new Set(requested).size !== requested.length) return null;
  selected.push(...requested.map(id => removals.find(group => group.choices[1].id === id)?.choices[1]));
  if (selected.some(choice => !choice)) return null;
  return { ...item, id: [id, ...options].join("."), available: item.available && selected.every(choice => choice.available),
    price: item.price + selected.reduce((sum, choice) => sum + choice.price, 0),
    detail: selected.map(choice => choice.label).filter(Boolean).join(" · "),
    allergens: [...new Set([...item.allergens, ...selected.flatMap(choice => choice.allergens)])],
    allergensVerified: item.allergens_verified && selected.every(choice => choice.allergens_verified) };
}

let activeDish;
let activeTrigger;
let groupValues = [];
const dishQuantity = document.querySelector("#dish-quantity");
const dishPhotoSlot = document.querySelector("#dish-photo");
let radioGroupCount = 0;

function choiceText(choice) {
  return choice.label + (choice.price ? " (+" + amount(choice.price) + ")" : "") + (choice.available ? "" : " · " + t("Sold out"));
}

// Short lists (size, dressing, dip …) become buttons the guest sees at once;
// long lists such as the pizzas in a meal deal stay drop-down menus.
function choiceField(group) {
  const fallback = (group.choices.find(choice => choice.available) || group.choices[0]).id;
  if (group.choices.some(choice => Array.isArray(choice.parts))) {
    const fieldset = element("fieldset", "", "dish-choices dish-toppings");
    fieldset.append(element("legend", group.label));
    const boxes = [];
    for (const choice of group.choices.filter(option => option.parts?.length === 1)) {
      const input = element("input");
      input.type = "checkbox";
      input.value = choice.parts[0];
      input.disabled = !choice.available;
      const label = element("label", "", "dish-choice");
      label.append(input, element("span", choiceText(choice)));
      fieldset.append(label);
      boxes.push(input);
    }
    return [fieldset, () => {
      const picked = boxes.filter(box => box.checked).map(box => box.value).sort().join(" ");
      return group.choices.find(choice => [...choice.parts].sort().join(" ") === picked)?.id || fallback;
    }];
  }
  if (group.choices.length <= 4) {
    const fieldset = element("fieldset", "", "dish-choices");
    fieldset.append(element("legend", group.label));
    const name = "dish-choice-" + ++radioGroupCount;
    const radios = group.choices.map(choice => {
      const input = element("input");
      input.type = "radio";
      input.name = name;
      input.value = choice.id;
      input.disabled = !choice.available;
      input.checked = choice.id === fallback;
      const label = element("label", "", "dish-choice");
      label.append(input, element("span", choiceText(choice)));
      fieldset.append(label);
      return input;
    });
    return [fieldset, () => radios.find(radio => radio.checked)?.value || fallback];
  }
  const label = element("label", group.label);
  const select = element("select");
  for (const choice of group.choices) {
    const option = new Option(choiceText(choice), choice.id);
    option.disabled = !choice.available;
    select.add(option);
  }
  select.value = fallback;
  label.append(select);
  const field = element("div");
  field.append(label);
  return [field, () => select.value];
}

function chooseDish(item, showDetails = false, trigger = null) {
  if (!item.groups.length && !showDetails) {
    updateCart(variant(item.id, []), 1);
    flashAdded(trigger);
    return;
  }
  activeDish = item;
  activeTrigger = trigger;
  document.querySelector("#dish-title").textContent = item.name;
  document.querySelector("#dish-description").textContent = [item.servings, item.description].filter(Boolean).join(" · ");
  document.querySelector(".dish-allergen-panel").open = !item.groups.length;
  const photo = dishPhoto(item);
  if (photo) photo.classList.add("dish-dialog-photo");
  dishPhotoSlot.replaceChildren(...(photo ? [photo] : []));
  dishPhotoSlot.hidden = !photo;
  const removals = element("fieldset", "", "dish-choices ingredient-removals");
  removals.append(element("legend", t("Leave out")));
  groupValues = [];
  const fields = item.groups.map(group => {
    if (group.removal) {
      const input = element("input");
      input.type = "checkbox";
      input.value = group.choices[1].id;
      const label = element("label", "", "dish-choice");
      label.append(input, element("span", group.label));
      removals.append(label);
      return null;
    }
    const [field, value] = choiceField(group);
    groupValues.push(value);
    return field;
  }).filter(Boolean);
  if (removals.querySelector("input")) fields.push(removals);
  dishOptions.replaceChildren(...fields);
  dishQuantity.value = "1";
  updateDishTotal();
  dishDialog.showModal();
}

function selectedDish() {
  const removed = [...dishOptions.querySelectorAll(".ingredient-removals input:checked")].map(control => control.value);
  return variant(activeDish.id, [...groupValues.map(value => value()), ...removed]);
}

function dishRoom(item) {
  return Math.max(0, 20 - (state.cart.get(item.id) || 0));
}

function setDishQuantity(value) {
  const item = selectedDish();
  dishQuantity.value = String(Math.min(Math.max(1, value), Math.max(1, dishRoom(item))));
  updateDishTotal();
}

function updateDishTotal() {
  const item = selectedDish();
  const room = dishRoom(item);
  if (Number(dishQuantity.value) > Math.max(1, room)) dishQuantity.value = String(Math.max(1, room));
  const quantity = Number(dishQuantity.value);
  document.querySelector("#dish-total").textContent = amount(item.price * quantity);
  document.querySelector("#dish-less").disabled = quantity <= 1;
  document.querySelector("#dish-more").disabled = quantity >= room;
  const disclosure = document.querySelector("#dish-allergens");
  disclosure.textContent = item.allergensVerified || item.allergens.length
    ? allergenText(item.allergens, item.allergensVerified) : "";
  if (!item.allergensVerified) {
    if (disclosure.textContent) disclosure.append(" ");
    disclosure.append(element("span", t("The kitchen has not completed its allergen review.")));
  }
  dishForm.querySelector("#dish-add").disabled = !item.available || room < 1;
}

dishOptions.addEventListener("change", updateDishTotal);
document.querySelector("#dish-less").addEventListener("click", () => setDishQuantity(Number(dishQuantity.value) - 1));
document.querySelector("#dish-more").addEventListener("click", () => setDishQuantity(Number(dishQuantity.value) + 1));
document.querySelector("#dish-contact-link").addEventListener("click", () => dishDialog.close());
dishForm.addEventListener("submit", event => {
  event.preventDefault();
  const item = selectedDish();
  updateCart(item, Math.min(Number(dishQuantity.value), dishRoom(item)));
  dishDialog.close();
  flashAdded(activeTrigger);
});

// A short "Added" on the button the guest pressed, so the addition is visible
// even when the cart is out of view on a phone.
function flashAdded(button) {
  const label = button?.querySelector(".dish-action-label");
  if (!label) return;
  clearTimeout(button.addedTimer);
  if (!button.dataset.label) button.dataset.label = label.textContent;
  label.textContent = t("Added");
  button.classList.add("added");
  button.addedTimer = setTimeout(() => {
    label.textContent = button.dataset.label;
    delete button.dataset.label;
    button.classList.remove("added");
  }, 1400);
}

function action(label, callback, className = "secondary") {
  const button = element("button", label, className);
  button.type = "button";
  button.addEventListener("click", callback);
  return button;
}

function storeCart() {
  try { sessionStorage.setItem("ovn-bord-cart", JSON.stringify(Object.fromEntries(state.cart))); } catch {}
}

function rememberRequest(request) {
  state.request = request;
  try {
    if (request) sessionStorage.setItem(REQUEST_KEY, JSON.stringify(request));
    else sessionStorage.removeItem(REQUEST_KEY);
  } catch {}
}

function pickupTime(value) {
  return new Intl.DateTimeFormat(document.documentElement.lang, {
    timeZone: shopTimezone, hour: "2-digit", minute: "2-digit", hourCycle: "h23"
  }).format(new Date(value));
}

async function findReceipt(id) {
  const response = await fetch(sitePrefix + "/api/order-receipt", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ request_id: id })
  });
  return response.ok ? response.json() : null;
}

function showConfirmation(result, restoredAfterEdit = false) {
  state.cart.clear();
  rememberRequest(null);
  orderForm.reset();
  lookupSequence++;
  matchedName = "";
  savedNameNotice.hidden = true;
  refreshCheckoutMemory();
  refreshClub();
  giftPayment = null;
  submit.textContent = t("Place order");
  storeCart();
  confirmation.replaceChildren(
    element("h3", t("Thanks for your order!")),
    element("p", `${t("Order number")} #${result.reference} · ${amount(result.total)}`),
    result.arrives_at ? element("p", t("Estimated delivery: {time} Vietnam time", {
      time: shopDateFormat.format(new Date(result.arrives_at)) + " · " + pickupTime(result.arrives_at)
    })) : element("p", result.pickup_at ? t("Pickup details: {time} Vietnam time", {
      time: shopDateFormat.format(new Date(result.pickup_at)) + " · " + pickupTime(result.pickup_at)
    }) : t("Your order has been sent to the restaurant."))
  );
  if (result.discount_amount) {
    confirmation.append(element("p", t("Discount") + " · −" + amount(result.discount_amount)));
  }
  if (result.gift_amount) {
    confirmation.append(
      element("p", t("Gift card applied") + " · " + amount(result.gift_amount)),
      element("p", t(result.fulfilment === "delivery" ? "Amount due on delivery" : "Amount due at pickup") + " · " + amount(result.total - result.gift_amount))
    );
  }
  const details = result.location;
  if (details?.address || details?.map_url || details?.phone) {
    const place = element("div", "", "location-info");
    place.append(element("h4", t("Contact and location")));
    if (details.address) place.append(element("address", details.address));
    const links = element("div", "", "location-links");
    if (details.map_url) {
      const map = element("a", t("Get directions"));
      map.href = details.map_url;
      map.target = "_blank";
      map.rel = "noopener";
      links.append(map);
    }
    if (details.phone) {
      const call = element("a", t("Call") + " " + details.phone);
      call.href = "tel:" + details.dial;
      links.append(call);
    }
    if (links.childElementCount) place.append(links);
    confirmation.append(place);
  }
  if (result.receipt_url) {
    const link = element("a", t("View receipt and track order"), "button receipt-link");
    link.href = result.receipt_url;
    confirmation.append(link);
  }
  if (restoredAfterEdit) confirmation.append(element("p",
    t("We restored your previous order. Your latest changes were not sent.")));
  confirmation.hidden = false;
  renderCart();
  openCart();
  confirmation.focus();
}

// Today's closing time in Vietnam, where the restaurant is.
function closingTime() {
  const today = new Intl.DateTimeFormat("en-CA", { timeZone: shopTimezone }).format(new Date());
  const weekday = (new Date(today + "T12:00:00Z").getUTCDay() + 6) % 7;
  const special = state.window.special_hours || {};
  const hours = today in special ? special[today] : state.window.hours[weekday];
  return hours?.[1];
}

async function refreshWindow() {
  try {
    const response = await fetch(sitePrefix + "/api/order-window");
    if (!response.ok) throw new Error();
    state.window = await response.json();
    const days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
    const hoursList = document.querySelector("#shop-hours");
    hoursList.replaceChildren(...state.window.hours.flatMap((hours, index) => [
      element("dt", t(days[index])), element("dd", hours ? hours.join("–") : t("Closed"))
    ]));
    const special = Object.entries(state.window.special_hours || {});
    document.querySelector("#special-hours").hidden = !special.length;
    document.querySelector("#special-hours-list").replaceChildren(...special.flatMap(([day, hours]) => [
      element("dt", shopDateFormat.format(new Date(day + "T12:00:00+07:00"))),
      element("dd", hours ? hours.join("–") : t("Closed"))
    ]));
  } catch {
    state.window = null;
  }
  const message = state.window?.message || t("Could not check ordering hours. Trying again shortly.");
  const nextOpening = state.window?.next_opening_at;
  const nextDay = nextOpening && new Intl.DateTimeFormat(document.documentElement.lang, {
    timeZone: shopTimezone, weekday: "long"
  }).format(new Date(nextOpening));
  const headline = !state.window?.available && state.window?.reason !== "pickup_full" && state.window?.scheduled_slots?.length
    ? t("Kitchen closed now. You can schedule a pickup.") : nextDay
    ? t("Online ordering reopens {day} at {time} Vietnam time.", {
    day: nextDay, time: pickupTime(nextOpening)
  }) : message;
  const closing = state.window?.available && closingTime();
  const status = closing ? t("Open now, until {time}", { time: closing }) : headline;
  if (orderingStatus.textContent !== status) orderingStatus.textContent = status;
  orderingStatus.dataset.available = String(state.window?.available === true);
  state.headline = headline;
  updateFulfilment();
  updatePickupOptions();
  updateCheckoutControls();
  if (!review.hidden) renderReview();
}

function replaceOptions(select, options, previous) {
  if (options.length !== select.options.length || options.some((option, index) =>
      option.value !== select.options[index].value || option.textContent !== select.options[index].textContent)) {
    select.replaceChildren(...options);
  }
  if (options.some(option => option.value === previous)) select.value = previous;
}

// Dishes in the cart that must be ordered ahead, such as the dough kit, with their number.
function preordered() {
  const chosen = new Map();
  for (const [id, quantity] of state.cart) {
    const item = state.menu.find(dish => dish.id === id.split(".")[0]);
    if (!item?.preorder) continue;
    chosen.set(item.id, { name: item.name, rule: item.preorder, quantity: quantity + (chosen.get(item.id)?.quantity || 0) });
  }
  return [...chosen.values()];
}

function readyToday() {
  return Boolean(state.window?.available) && !preordered().length;
}

function updatePickupOptions(preferAvailable = false) {
  // The pizza of the month must also be collected in its own month.
  const lastDay = [...state.cart.keys()].map(id => state.menu.find(item => item.id === id.split(".")[0])?.monthly?.until)
    .filter(Boolean).sort()[0];
  const ahead = preordered();
  const scheduled = (state.window?.scheduled_slots || []).filter(value => (!lastDay || value.slice(0, 10) <= lastDay) &&
    ahead.every(({ rule, quantity }) => value.slice(0, 10) >= rule.first && (rule.left[value.slice(0, 10)] ?? 0) >= quantity));
  pickupLimit.hidden = !lastDay && !ahead.length;
  if (lastDay) pickupLimit.textContent = t("The pizza of the month can be collected until {date}.", {
    date: calendarText(lastDay, { day: "numeric", month: "long" })
  });
  if (ahead.length) {
    const first = scheduled[0] || ahead.map(({ rule }) => rule.first).sort().at(-1);
    pickupLimit.textContent = scheduled.length
      ? t("{dish} is ordered ahead. The whole order can be collected from {date}.", {
        dish: ahead[0].name, date: calendarText(first.slice(0, 10), { day: "numeric", month: "long" }) })
      : t("There are not enough left of {dish} for the coming days. Choose a smaller number.", { dish: ahead[0].name });
    pickupEstimate.textContent = pickupLimit.textContent;
  }
  const remembered = state.request?.pickupAt;
  const slots = remembered && !scheduled.includes(remembered) ? [...scheduled, remembered].sort() : scheduled;
  pickupMode.options[0].disabled = !readyToday() && !state.request;
  pickupMode.options[1].disabled = !slots.length;
  if (ahead.length && !state.request) pickupMode.value = "scheduled";
  if (preferAvailable && pickupMode.selectedOptions[0]?.disabled) {
    if (pickupMode.options[0].disabled !== pickupMode.options[1].disabled) {
      pickupMode.value = pickupMode.options[0].disabled ? "scheduled" : "asap";
    }
  }
  pickupSlots.hidden = pickupMode.value !== "scheduled";
  const previousSlot = pickupSlot.value || remembered || "";
  const dates = [...new Map(slots.map(value => [value.slice(0, 10), value]))];
  replaceOptions(pickupDate, dates.map(([date, value]) => new Option(shopDateFormat.format(new Date(value)), date)),
    pickupDate.value || previousSlot.slice(0, 10));
  replaceOptions(pickupSlot, [
    new Option(t("Choose a time"), ""),
    ...slots.filter(value => value.startsWith(pickupDate.value)).map(value => new Option(pickupTime(arrivalTime(value)), value))
  ], previousSlot);
  syncSegments();
}

// Pickup option and payment method show as buttons. The select elements stay
// in the form, hidden, and remain the source of truth for the checkout code.
const segmentSyncs = [];
function segmented(select) {
  const label = select.closest("label");
  const fieldset = element("fieldset", "", "dish-choices checkout-choices");
  const legend = element("legend", label.firstChild.textContent.trim());
  label.after(fieldset);
  label.hidden = true;
  const name = "ui-" + (select.id || select.name);
  let signature = "";
  const sync = () => {
    const options = [...select.options];
    const next = options.map(option => [option.value, option.textContent].join("=")).join("|");
    if (next !== signature) {
      signature = next;
      fieldset.replaceChildren(legend, ...options.map(option => {
        const input = element("input");
        input.type = "radio";
        input.name = name;
        input.value = option.value;
        input.addEventListener("change", () => {
          select.value = input.value;
          select.dispatchEvent(new Event("change"));
        });
        const choice = element("label", "", "dish-choice");
        choice.append(input, element("span", option.textContent));
        return choice;
      }));
    }
    for (const input of fieldset.querySelectorAll("input")) {
      input.disabled = Boolean([...select.options].find(option => option.value === input.value)?.disabled);
      input.checked = select.value === input.value;
    }
  };
  segmentSyncs.push(sync);
  sync();
}
function syncSegments() {
  for (const sync of segmentSyncs) sync();
}
segmented(fulfilment);
segmented(pickupMode);
segmented(orderForm.elements.payment);

function canPlaceOrder() {
  if (belowMinimum()) return false;
  if (pickupMode.value === "scheduled") return Boolean(pickupSlot.value);
  return Boolean(readyToday() || state.request);
}

function updateCheckoutControls() {
  const canOpen = state.window?.available || state.window?.scheduled_slots?.length || state.request;
  checkoutOpen.disabled = state.busy || !canOpen;
  reviewOpen.disabled = submit.disabled = state.busy || !canPlaceOrder();
  syncSegments();
}

function renderReview() {
  document.querySelector("#review-items").replaceChildren(...Array.from(cartItems.children, row => {
    const line = element("li");
    const details = row.firstElementChild.cloneNode(true);
    const price = details.lastElementChild.textContent;
    details.lastElementChild.remove();
    details.firstElementChild.prepend(row.querySelector(".quantity span").textContent + " × ");
    line.append(details, element("strong", price));
    return line;
  }));
  document.querySelector("#review-total").textContent = document.querySelector("#cart-total").textContent;
  const delivery = delivering();
  document.querySelector("#review-address-row").hidden = !delivery;
  document.querySelector("#review-address").textContent = deliveryAddress.value.trim();
  document.querySelector("#review-discount-row").hidden = !discount();
  document.querySelector("#review-discount").textContent = "−" + amount(discount());
  document.querySelector("#review-fee-row").hidden = !delivery;
  document.querySelector("#review-fee").textContent = amount(deliveryFee());
  document.querySelector("#review-time-label").textContent = t(delivery ? "Estimated delivery" : "Pickup time");
  document.querySelector("#review-due-label").textContent = t(delivery ? "Amount due on delivery" : "Amount due at pickup");
  document.querySelector("#review-payment").textContent = giftPayment && giftPayment.due === 0
    ? t("Paid with gift card") : orderForm.elements.payment.selectedOptions[0].textContent;
  document.querySelector("#review-gift").hidden = !giftPayment;
  if (giftPayment) {
    document.querySelector("#review-credit").textContent = amount(giftPayment.credit);
    document.querySelector("#review-due").textContent = amount(giftPayment.due);
  }
  const slot = pickupMode.value === "scheduled" ? pickupSlot.value : state.window?.pickup_at;
  const shown = arrivalTime(slot);
  const time = shown ? shopDateFormat.format(new Date(shown)) + " · " + pickupTime(shown) : "";
  document.querySelector("#review-pickup").textContent = time
    ? t("{time} Vietnam time", { time })
    : t(pickupMode.value === "scheduled" ? "This pickup time is no longer available. Choose another time." : "As soon as possible");
}

function showReview(show, focus = true) {
  checkoutFields.hidden = show;
  review.hidden = !show;
  cart.classList.toggle("reviewing", show);
  if (show) renderReview();
  else giftPayment = null;
  if (focus) (show ? document.querySelector("#review-title")
    : orderForm.querySelector('input[name="ui-pickup-mode"]:checked:not(:disabled), input[name="ui-pickup-mode"]:not(:disabled)') || pickupMode).focus();
}

function updateCart(item, delta, focusDirection) {
  const quantity = (state.cart.get(item.id) || 0) + delta;
  if (quantity < 0 || quantity > 20 || (delta > 0 && !item.available) || state.busy) return;
  if (quantity) state.cart.set(item.id, quantity);
  else state.cart.delete(item.id);
  confirmation.hidden = true;
  orderError.hidden = true;
  document.querySelector("#cart-feedback").textContent = t(quantity ? "{item}: {count} in the cart." : "{item} removed.",
    { item: item.name, count: quantity });
  storeCart();
  renderCart();
  if (!reducedMotion.matches && typeof cartCount.animate === "function") {
    cartMotion?.cancel();
    cartMotion = cartCount.animate(
      [{ transform: "scale(1)" }, { transform: "scale(1.22)" }, { transform: "scale(1)" }],
      { duration: 270, easing: "ease-out" }
    );
  }
  if (focusDirection) {
    const row = Array.from(cartItems.children).find(node => node.dataset.item === item.id);
    const replacement = row?.querySelector(focusDirection);
    if (replacement && !replacement.disabled) replacement.focus();
    else (row?.querySelector("button:not(:disabled)") || document.querySelector("#cart-close")).focus();
  }
}

function allergenText(allergens, verified) {
  if (allergens.length) {
    const list = new Intl.ListFormat(document.documentElement.lang).format(allergens);
    return t("Approved allergen list: {allergens}", { allergens: list }) + " ";
  }
  return verified ? t("No allergens listed by the kitchen.") : "";
}

function menuPrice(item) {
  let minimum = item.price;
  let varies = false;
  for (const group of item.groups) {
    const prices = group.choices.filter(choice => choice.available).map(choice => choice.price);
    if (!prices.length) return amount(item.price);
    const lowest = Math.min(...prices);
    minimum += lowest;
    varies ||= prices.some(price => price !== lowest);
  }
  return varies ? t("From {price}", { price: amount(minimum) }) : amount(minimum);
}

function dishPhoto(item) {
  if (!item.image_url && !item.default_photo) return null;
  const photo = element("div", "", "dish-photo");
  photo.dataset.dish = item.id;
  photo.setAttribute("aria-hidden", "true");
  if (item.image_url) {
    const image = element("img");
    // Set before the address, so photos further down the page wait until the guest scrolls to them.
    image.loading = "lazy";
    image.alt = "";
    image.src = item.image_url;
    image.decoding = "async";
    photo.append(image);
  }
  return photo;
}

function dishAction(item) {
  const options = item.groups.length > 0;
  const add = action("", () => chooseDish(item, false, add), "secondary dish-add");
  add.append(element("span", t(!item.available ? "Sold out" : options ? "Choose options" : "Add"), "dish-action-label"));
  add.dataset.item = item.id;
  if (!item.available) add.classList.add("sold-out");
  add.setAttribute("aria-label", t(!item.available ? "{item} is sold out"
    : options ? "Choose options for {item}" : "Add {item}", { item: item.name }));
  return add;
}

const TAG_LABELS = { vegetarian: "Vegetarian", spicy: "Spicy" };

function dishRow(item) {
  const row = element("article", "", "dish");
  row.dataset.item = item.id;
  row.dataset.search = [item.name, item.category, item.description].join(" ");
  row.dataset.tags = item.tags.join(" ");
  const body = element("div");
  const heading = element("h4");
  heading.append(action(item.name, () => chooseDish(item, true, row.querySelector(".dish-add")), "dish-details-button"));
  body.append(heading, element("p", item.description));
  const notes = [item.feature, item.servings, ...item.tags.map(tag => TAG_LABELS[tag] && t(TAG_LABELS[tag]))].filter(Boolean);
  if (notes.length) body.append(element("p", [...new Set(notes)].join(" · "), "dish-notes"));
  const controls = element("div", "", "dish-actions");
  controls.append(element("strong", menuPrice(item)), dishAction(item));
  row.append(body, controls);
  // The whole row opens the dish on touch screens; the name button and the
  // add button stay the keyboard and screen reader targets.
  row.addEventListener("click", event => {
    if (!event.target.closest("button, a") && item.available) chooseDish(item, true, row.querySelector(".dish-add"));
  });
  return row;
}

// "31 January" for a plain date such as 2027-01-31.
function calendarText(day, options) {
  return new Intl.DateTimeFormat(document.documentElement.lang, { timeZone: "UTC", ...options }).format(new Date(day + "T00:00:00Z"));
}

// The pizza of the month has its own place above the menu.
function renderMonthly(item) {
  monthlyBand.replaceChildren();
  if (!item) return;
  const { active, starts, until, next, next_starts } = item.monthly;
  const dayMonth = { day: "numeric", month: "long" };
  const add = dishAction(item);
  if (item.available) add.querySelector(".dish-action-label").textContent = t("Add to cart");
  monthlyBand.dataset.item = item.id;
  monthlyBand.dataset.search = [item.name, item.category, item.description].join(" ");
  monthlyBand.dataset.tags = item.tags.join(" ");
  const heading = element("h3");
  heading.id = "monthly-title";
  heading.append(action(item.name, () => chooseDish(item, true, add), "dish-details-button"));
  const dates = [t(active ? "On the menu until {date}." : "On the menu from {date}.", { date: calendarText(active ? until : starts, dayMonth) })];
  if (next) dates.push(t("From {date}: {dish}.", { date: calendarText(next_starts, dayMonth), dish: next }));
  const body = element("div");
  body.append(element("p", t("Pizza of the month") + " · " + calendarText(starts, { month: "long" }), "monthly-label"),
  heading, element("p", item.description), element("p", dates.join(" "), "monthly-label"));
  const controls = element("div", "", "dish-actions");
  controls.append(element("strong", menuPrice(item)));
  if (active) controls.append(add);
  body.append(controls);
  const photo = dishPhoto(item);
  monthlyBand.classList.toggle("without-photo", !photo);
  monthlyBand.append(...(photo ? [photo] : []), body);
}

function renderMenu() {
  renderMonthly(state.menu.find(item => item.monthly));
  menuItems.replaceChildren();
  categories.replaceChildren();
  const groups = new Map();
  for (const item of state.menu) {
    if (item.monthly) continue;
    if (!groups.has(item.category_key)) groups.set(item.category_key, []);
    groups.get(item.category_key).push(item);
  }
  let index = 0;
  for (const items of groups.values()) {
    const category = items[0].category;
    const section = element("section", "", "menu-group");
    section.id = `kategori-${++index}`;
    const link = element("a", category);
    link.href = "#" + section.id;
    categories.append(link);
    // Pizzas are split into tomato and white pizzas. Other categories are one list.
    const parts = items.some(item => item.base)
      ? [["Rosse", t("With tomato"), items.filter(item => item.base === "rosse")],
        ["Bianche", t("Without tomato"), items.filter(item => item.base === "bianche")]]
      : [[category, "", items]];
    if (parts.length > 1) section.append(element("h3", category, "visually-hidden"));
    for (const [title, note, dishes] of parts) {
      if (!dishes.length) continue;
      const part = element("div", "", "menu-part");
      const head = element("div", "", "menu-part-title");
      head.append(element("h3", title));
      if (note) head.append(element("p", note));
      // One photo per part gives the long list some warmth. It shows the first dish with a photo.
      const pictured = dishes.find(item => item.image_url || item.default_photo);
      if (pictured) head.append(dishPhoto(pictured));
      const list = element("div");
      list.append(...dishes.map(dishRow));
      part.append(head, list);
      section.append(part);
    }
    menuItems.append(section);
  }
  updateNavigation();
  filterMenu();
  watchCategories();
}

// Mark the category the guest is reading in the sticky category bar.
let categoryWatcher;
function watchCategories() {
  categoryWatcher?.disconnect();
  if (!("IntersectionObserver" in window)) return;
  categoryWatcher = new IntersectionObserver(entries => {
    const visible = entries.filter(entry => entry.isIntersecting)
      .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0];
    if (visible) setActiveCategory(visible.target.id);
  }, { rootMargin: "-150px 0px -55% 0px" });
  for (const section of menuItems.children) categoryWatcher.observe(section);
}

function setActiveCategory(id) {
  for (const link of categories.querySelectorAll("a")) {
    const active = link.getAttribute("href") === "#" + id;
    if (active) {
      link.setAttribute("aria-current", "location");
      if (categories.scrollWidth > categories.clientWidth) {
        categories.scrollTo({ left: link.offsetLeft - categories.offsetLeft - 16, behavior: reducedMotion.matches ? "auto" : "smooth" });
      }
    } else {
      link.removeAttribute("aria-current");
    }
  }
}

function searchable(value) {
  return value.toLocaleLowerCase().normalize("NFD").replace(/\p{M}/gu, "").replaceAll("đ", "d");
}

function filterMenu() {
  const words = searchable(menuSearch.value.trim()).split(/\s+/).filter(Boolean);
  const filters = [...menuFilters.querySelectorAll('[aria-pressed="true"]')].map(button => button.dataset.filter);
  const filtering = words.length > 0 || filters.length > 0;
  const matches = row => {
    const text = searchable(row.dataset.search);
    const tags = row.dataset.tags.split(" ");
    return words.every(word => text.includes(word)) && filters.every(tag => tags.includes(tag));
  };
  monthlyBand.hidden = !monthlyBand.firstChild || !matches(monthlyBand);
  let count = monthlyBand.hidden ? 0 : 1;
  for (const section of menuItems.children) {
    let shown = 0;
    for (const part of section.querySelectorAll(".menu-part")) {
      let inPart = 0;
      for (const row of part.querySelectorAll(".dish")) {
        row.hidden = !matches(row);
        if (!row.hidden) inPart++;
      }
      part.hidden = !inPart;
      shown += inPart;
    }
    section.hidden = !shown;
    const link = categories.querySelector('a[href="#' + section.id + '"]');
    if (link) link.hidden = !shown;
    count += shown;
  }
  menuSearchStatus.hidden = !filtering;
  menuSearchStatus.textContent = !filtering ? "" : count ? t("Matching dishes: {count}", { count })
    : t(filters.length ? "No dishes match your choices." : "No dishes match your search.");
}
menuSearch.addEventListener("input", filterMenu);
menuFilters.addEventListener("click", event => {
  const button = event.target.closest("[data-filter]");
  if (!button) return;
  button.setAttribute("aria-pressed", String(button.getAttribute("aria-pressed") !== "true"));
  filterMenu();
});

// Delivery adds a fee and a driving time to the kitchen's pickup time.
function deliveryConfig() {
  return state.window?.delivery || { enabled: false, fee: 0, minimum: 0, minutes: 0 };
}
function delivering() {
  return fulfilment.value === "delivery" && deliveryConfig().enabled;
}
function deliveryFee() {
  return delivering() ? deliveryConfig().fee : 0;
}
function belowMinimum() {
  return delivering() && state.cartTotal < deliveryConfig().minimum;
}
function arrivalTime(value) {
  if (!value || !delivering()) return value;
  return new Date(new Date(value).getTime() + deliveryConfig().minutes * 60000).toISOString();
}
// The customer club session lasts as long as the tab: Streamlit Cloud drops cookies.
function clubSession() {
  let session = null;
  try { session = sessionStorage.getItem("nordic-club-session"); } catch {}
  return session ? { session } : {};
}
async function refreshClub() {
  let account = { signed_in: false };
  let answered = true;
  try {
    const session = clubSession();
    if (session.session) {
      const response = await fetch(sitePrefix + "/api/club/me", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(session)
      });
      answered = response.ok;
      if (response.ok) account = await response.json();
    }
  } catch { answered = false; }
  if (answered) document.dispatchEvent(new CustomEvent("club-account", { detail: account }));
  state.club = account;
  showRewards();
  const reward = account.rewards?.[0];
  const waiting = Boolean(account.wheel);
  document.querySelector("#club-offer").hidden = account.signed_in && !reward && !waiting;
  // Guests who are not signed in see the offer the server wrote.
  if (reward || waiting) {
    document.querySelector("#club-offer-title").textContent = reward ? rewardTitle(reward) : t("Your spin is waiting");
    document.querySelector("#club-offer-text").textContent = t(reward ? "It is taken off in the cart when you order."
      : "Spin the wheel before you order, and use the prize right away.");
    document.querySelector("#club-offer-link").textContent = t(reward ? "My account" : "Spin the wheel");
  }
  if (account.signed_in) {
    if (!phoneInput.value) phoneInput.value = account.phone;
    if (!nameInput.value) nameInput.value = account.name;
  }
  renderCart();
}
// A customer can have several rewards, and uses one per order.
function chosenReward() {
  const rewards = state.club?.rewards || [];
  const picked = rewards.find(reward => String(reward.id) === rewardSelect.value);
  return picked || rewards.find(rewardAmount) || rewards[0];
}
function showRewards() {
  const rewards = state.club?.rewards || [];
  const previous = rewardSelect.value;
  rewardSelect.replaceChildren(new Option(t("Best for this cart"), ""),
    ...rewards.map(reward => new Option(rewardLabel(reward), reward.id)));
  rewardSelect.value = rewards.some(reward => String(reward.id) === previous) ? previous : "";
  document.querySelector("#reward-pick").hidden = rewards.length < 2;
}
function rewardLabel(reward) {
  if (reward.source === "birthday") return t("Birthday gift: free {item}", { item: reward.item });
  if (reward.source === "points") return t("{amount} off from your points", { amount: amount(reward.value) });
  return reward.kind === "item" ? t("Free {item}", { item: reward.item }) : t("{percent}% off", { percent: reward.value });
}
function rewardTitle(reward) {
  if (reward.source === "birthday" || reward.source === "points") return rewardLabel(reward);
  return reward.kind === "item" ? t("Your free {item} is ready", { item: reward.item })
    : t("Your {percent}% discount is ready", { percent: reward.value });
}
function rewardAmount(reward) {
  // The same rule as club.discount on the server, which checks the amount again.
  if (state.cartTotal < reward.minimum) return 0;
  if (reward.kind === "item") {
    const prices = Array.from(state.cart.keys()).map(id => id.split("."))
      .filter(([dish]) => dish === reward.item_id).map(([dish, ...options]) => variant(dish, options)?.price).filter(Boolean);
    return prices.length ? Math.min(...prices) : 0;
  }
  const value = reward.kind === "percent" ? Math.floor(state.cartTotal * reward.value / 100) : reward.value;
  return Math.min(value, reward.maximum || value, state.cartTotal);
}
function activeReward() {
  const reward = chosenReward();
  return reward && useReward.checked && orderForm.elements.payment.value !== "online" && rewardAmount(reward) ? reward : null;
}
function discount() {
  const reward = activeReward();
  return reward ? rewardAmount(reward) : 0;
}
function payable() {
  return state.cartTotal - discount() + deliveryFee();
}
function updateReward() {
  const reward = chosenReward();
  document.querySelector("#cart-club-link").hidden = !state.club || state.club.signed_in;
  document.querySelector("#cart-reward").hidden = !reward;
  document.querySelector("#cart-discount").hidden = !discount();
  document.querySelector("#cart-discount-amount").textContent = "−" + amount(discount());
  if (!reward) return;
  document.querySelector("#reward-name").textContent = reward.source === "points" || reward.source === "birthday"
    ? t("Use: {reward}", { reward: rewardLabel(reward) })
    : reward.kind === "item" ? t("Use my free {item}", { item: reward.item })
    : t("Use my {percent}% discount", { percent: reward.value });
  const missing = reward.minimum - state.cartTotal;
  const help = document.querySelector("#reward-help");
  help.textContent = missing > 0 ? t("Add {amount} more to use your discount.", { amount: amount(missing) })
    : orderForm.elements.payment.value === "online" ? t("Discounts cannot be used with online payment.")
    : !rewardAmount(reward) ? t("Add {item} to your cart, and it is free.", { item: reward.item }) : "";
  help.hidden = !help.textContent;
}
const PAYMENT_LABELS = {
  pickup: { card: "Card at pickup", cash: "Cash at pickup" },
  delivery: { card: "Card on delivery", cash: "Cash on delivery" }
};
function updateFulfilment() {
  const config = deliveryConfig();
  fulfilment.options[1].disabled = !config.enabled;
  if (!config.enabled && fulfilment.value === "delivery") fulfilment.value = "pickup";
  const delivery = delivering();
  const mode = delivery ? "delivery" : "pickup";
  for (const option of orderForm.elements.payment.options) {
    if (PAYMENT_LABELS[mode][option.value]) option.textContent = t(PAYMENT_LABELS[mode][option.value]);
  }
  pickupMode.options[1].textContent = t(delivery ? "Schedule delivery" : "Schedule pickup");
  document.querySelector("#delivery-address-field").hidden = !delivery;
  document.querySelector("#delivery-address-help").hidden = !delivery;
  deliveryAddress.required = delivery;
  const help = document.querySelector("#delivery-help");
  help.hidden = !delivery;
  help.textContent = t("Delivery fee {fee} · minimum order {minimum} · about {minutes} minutes on the road.", {
    fee: amount(config.fee), minimum: amount(config.minimum), minutes: config.minutes
  });
  help.classList.toggle("error-text", belowMinimum());
  if (belowMinimum()) help.textContent += " " + t("Add {amount} more to order delivery.", {
    amount: amount(config.minimum - state.cartTotal)
  });
  const leaves = state.window?.available && state.window.pickup_at;
  if (state.headline !== undefined) {
    pickupEstimate.textContent = delivery && leaves ? t("Estimated delivery: {time} Vietnam time", {
      time: pickupTime(arrivalTime(leaves))
    }) : state.headline;
  }
  document.querySelector("#cart-mode").textContent = t(delivery ? "Delivery" : "Pickup");
  const fee = deliveryFee();
  document.querySelector("#cart-delivery").hidden = !delivery;
  document.querySelector("#cart-delivery-fee").textContent = amount(fee);
  updateReward();
  document.querySelector("#cart-total").textContent = amount(payable());
  mobileOrderTotal.textContent = amount(payable());
}

function renderCart() {
  let count = 0;
  let total = 0;
  cartItems.replaceChildren();
  for (const [id, quantity] of state.cart) {
    const [dish, ...options] = id.split(".");
    const item = variant(dish, options);
    if (!item) continue;
    count += quantity;
    total += item.price * quantity;
    const row = element("li");
    row.dataset.item = id;
    const label = element("div");
    label.append(element("strong", item.name));
    if (item.detail) label.append(element("small", item.detail));
    label.append(element("small", amount(item.price * quantity)));
    const quantityControls = element("div", "", "quantity");
    const less = action("−", () => updateCart(item, -1, ".less"), "secondary less");
    const more = action("+", () => updateCart(item, 1, ".more"), "secondary more");
    less.setAttribute("aria-label", t("Remove one {item}", { item: item.name }));
    more.setAttribute("aria-label", t("Add one {item}", { item: item.name }));
    less.disabled = state.busy;
    more.disabled = state.busy || !item.available || quantity >= 20;
    quantityControls.append(less, element("span", String(quantity)), more);
    row.append(label, quantityControls);
    cartItems.append(row);
  }
  cartCount.textContent = count;
  state.cartTotal = total;
  updateFulfilment();
  updatePickupOptions();
  mobileOrder.hidden = !count;
  document.querySelector("#dock-order").hidden = Boolean(count);
  document.querySelector("#cart-empty").hidden = Boolean(count);
  checkout.hidden = !count;
  if (!count) {
    orderForm.hidden = true;
    checkoutOpen.hidden = false;
    showReview(false, false);
  } else if (!review.hidden) {
    if (giftPayment && giftPayment.credit + giftPayment.due !== payable()) showReview(false, false);
    else renderReview();
  }
  document.querySelectorAll(".dish-actions button").forEach(button => {
    const item = state.menu.find(entry => entry.id === button.dataset.item);
    if (item) button.disabled = state.busy || !item.available || state.cart.get(item.id) >= 20;
  });
  updateCheckoutControls();
}

async function loadMenu() {
  const response = await fetch(sitePrefix + "/api/menu");
  if (!response.ok) throw new Error();
  state.menu = await response.json();
  for (const id of state.cart.keys()) {
    const [dish, ...options] = id.split(".");
    if (!variant(dish, options)?.available) state.cart.delete(id);
  }
  storeCart();
  renderMenu();
  renderCart();
  menuStatus.textContent = "";
}

// The cart and checkout slide in over the page.
function openCart() {
  if (!cart.open) cart.showModal();
}
mobileOrder.addEventListener("click", openCart);
document.querySelector("#cart-close").addEventListener("click", () => cart.close());
cart.addEventListener("click", event => {
  if (event.target === cart) cart.close();
});

function updateNavigation() {
  const locationHash = window.location.hash || "#";
  const category = categories.querySelector(`a[href="#${CSS.escape(locationHash.slice(1))}"]`);
  for (const link of [...nav.querySelectorAll("a"), ...categories.querySelectorAll("a")]) {
    if (link.getAttribute("href") === locationHash || (category && link.getAttribute("href") === "#menu")) {
      link.setAttribute("aria-current", "location");
    } else {
      link.removeAttribute("aria-current");
    }
  }
}
function revealAnchor() {
  if (["#ordering-terms", "#saved-checkout"].includes(location.hash)) {
    document.querySelector(location.hash).open = true;
  }
  if (location.hash === "#bestilling") openCart();
  updateNavigation();
}
window.addEventListener("hashchange", revealAnchor);
// A second click on the same link gives no hashchange, but must open the section again.
document.addEventListener("click", event => {
  const link = event.target.closest('a[href^="#"]');
  if (link && link.getAttribute("href") === location.hash) revealAnchor();
});
revealAnchor();
reducedMotion.addEventListener("change", () => {
  if (reducedMotion.matches) cartMotion?.cancel();
});
checkoutOpen.addEventListener("click", () => {
  checkoutOpen.hidden = true;
  orderForm.hidden = false;
  updatePickupOptions(true);
  showReview(false);
});
pickupMode.addEventListener("change", () => {
  updatePickupOptions();
  updateCheckoutControls();
});
pickupDate.addEventListener("change", () => {
  updatePickupOptions();
  updateCheckoutControls();
});
pickupSlot.addEventListener("change", updateCheckoutControls);
fulfilment.addEventListener("change", () => {
  updateFulfilment();
  updatePickupOptions();
  updateCheckoutControls();
});
document.querySelector("#review-back").addEventListener("click", () => {
  orderError.hidden = true;
  showReview(false);
});
function updateSubmit() {
  const payment = orderForm.elements.payment.value;
  const online = ["online", "demo", "qr"].includes(payment);
  submit.textContent = t(state.busy ? (online ? "Opening payment…" : "Sending order…") :
    (online ? "Continue to payment" : "Place order"));
  if (state.busy) submit.setAttribute("aria-busy", "true");
  else submit.removeAttribute("aria-busy");
}
orderForm.elements.payment.addEventListener("change", () => {
  updateSubmit();
  updateFulfilment();
});
useReward.addEventListener("change", updateFulfilment);
rewardSelect.addEventListener("change", updateFulfilment);

// The key to the saved details. It is kept here, because Streamlit Cloud drops the app's cookies.
const CHECKOUT_KEY = "nordic-checkout";
function checkoutKey() {
  try { return { browser: localStorage.getItem(CHECKOUT_KEY) || "" }; } catch { return {}; }
}

function checkoutMemory(action, data = {}) {
  return fetch(sitePrefix + "/api/customer-memory/" + action, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...data, ...checkoutKey() })
  });
}

async function prepareCheckoutMemory() {
  const response = await checkoutMemory("prepare");
  if (!response.ok) return false;
  localStorage.setItem(CHECKOUT_KEY, (await response.json()).browser);
  return true;
}

async function refreshCheckoutMemory() {
  try {
    const response = await checkoutMemory("status");
    if (!response.ok) return;
    const memory = await response.json();
    savedCheckout = memory.saved;
    orderForm.querySelector("[data-forget-checkout]").hidden = !memory.can_forget;
  } catch {}
}

function clearMatchedName() {
  lookupSequence++;
  if (matchedName && nameInput.value === matchedName) nameInput.value = "";
  matchedName = "";
  savedNameNotice.hidden = true;
}

async function fillSavedName() {
  if (!savedCheckout || nameInput.value.trim() || phoneInput.value.replace(/[^0-9]/g, "").length < 7) return;
  const sequence = ++lookupSequence;
  try {
    const response = await checkoutMemory("lookup", { phone: phoneInput.value });
    if (!response.ok || sequence !== lookupSequence || nameInput.value.trim()) return;
    const details = await response.json();
    if (details.name && sequence === lookupSequence && !nameInput.value.trim() && !checkoutFields.hidden) {
      nameInput.value = matchedName = details.name;
      savedNameNotice.textContent = t("Name filled in from your saved checkout details.");
      savedNameNotice.hidden = false;
    }
  } catch {}
}

// The same rule as the server's, so a wrong number is caught at the field and not after the review.
function checkPhone() {
  const phone = phoneInput.value.trim();
  const digits = phone.replace(/[^0-9]/g, "").length;
  phoneInput.setCustomValidity(phone && (/[^0-9+ ()-]/.test(phone) || digits < 7 || digits > 15)
    ? t("Enter a valid phone number.") : "");
}
reviewOpen.addEventListener("click", checkPhone);

let lookupTimer;
phoneInput.addEventListener("input", () => {
  checkPhone();
  clearMatchedName();
  clearTimeout(lookupTimer);
  lookupTimer = setTimeout(fillSavedName, 450);
});
phoneInput.addEventListener("blur", () => {
  clearTimeout(lookupTimer);
  fillSavedName();
});
nameInput.addEventListener("input", () => {
  matchedName = "";
  savedNameNotice.hidden = true;
});
for (const forget of document.querySelectorAll("[data-forget-checkout]")) {
  forget.addEventListener("click", async () => {
    const status = forget.closest("form") ? savedNameNotice : document.querySelector("#forget-checkout-status");
    forget.disabled = true;
    try {
      const response = await checkoutMemory("forget");
      if (!response.ok) throw new Error();
      try { localStorage.removeItem(CHECKOUT_KEY); } catch {}
      clearMatchedName();
      savedCheckout = false;
      rememberCheckout.checked = false;
      orderForm.querySelector("[data-forget-checkout]").hidden = true;
      status.textContent = t("Saved checkout details removed.");
    } catch {
      status.textContent = t("Could not remove saved details. Try again.");
    } finally {
      status.hidden = false;
      forget.disabled = false;
    }
  });
}
refreshCheckoutMemory();

async function previewGiftCard() {
  const code = giftDetails.hidden ? "" : giftInput.value.trim().toUpperCase().replace(/[- ]/g, "");
  if (!code) return null;
  if (!["card", "cash"].includes(orderForm.elements.payment.value)) {
    throw new Error(t("Gift cards can be combined with cash or card at pickup."));
  }
  const total = payable();
  const response = await fetch(sitePrefix + "/api/gift-preview", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code, total })
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return { ...result, code };
}

orderForm.addEventListener("submit", async event => {
  event.preventDefault();
  if (state.busy || !state.cart.size || !canPlaceOrder()) return;
  if (review.hidden) {
    orderError.hidden = true;
    state.busy = true;
    updateCheckoutControls();
    try {
      giftPayment = await previewGiftCard();
      showReview(true);
    } catch (error) {
      orderError.textContent = error instanceof SyntaxError || error instanceof TypeError
        ? t("Could not check the gift card. Try again.") : error.message;
      orderError.hidden = false;
      orderError.focus();
    } finally {
      state.busy = false;
      updateCheckoutControls();
    }
    return;
  }
  state.busy = submit.disabled = true;
  updateSubmit();
  orderError.hidden = true;
  try {
    const items = Object.fromEntries(Array.from(state.cart).sort(([a], [b]) => a.localeCompare(b)));
    const fields = Object.fromEntries(Array.from(new FormData(orderForm))
      .filter(([key]) => !key.startsWith("ui-")).map(([key, value]) => [key, value.trim()]));
    if (!delivering()) {
      fields.fulfilment = "pickup";
      delete fields.delivery_address;
    }
    const scheduled = pickupMode.value === "scheduled" ? pickupSlot.value : "";
    const reward = activeReward();
    const payload = { ...fields, items, ...(reward ? { reward_id: reward.id } : {}), ...(scheduled ? { pickup_at: scheduled } : {}),
      ...(giftPayment ? { gift_code: giftPayment.code } : {}) };
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(JSON.stringify(payload)));
    const hex = bytes => Array.from(bytes, value => value.toString(16).padStart(2, "0")).join("");
    const fingerprint = hex(new Uint8Array(digest));
    if (!state.request) {
      rememberRequest({ fingerprint, id: hex(crypto.getRandomValues(new Uint8Array(16))), pickupAt: scheduled });
    }
    let remember = false;
    if (rememberCheckout.checked) {
      try { remember = await prepareCheckoutMemory(); } catch {}
    }
    renderCart();
    const response = await fetch(sitePrefix + "/api/orders", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...payload, ...clubSession(), request_id: state.request.id, expected_total: state.cartTotal,
        ...(reward ? { expected_discount: rewardAmount(reward) } : {}),
        ...(remember ? { remember_checkout: true, ...checkoutKey() } : {}),
        ...(giftPayment ? { expected_gift: giftPayment.credit } : {}) })
    });
    const result = await response.json();
    if (!response.ok) {
      if (result.code === "existing_order") {
        const receipt = await findReceipt(state.request.id);
        if (receipt) {
          showConfirmation(receipt, state.request.fingerprint !== fingerprint);
        } else {
          orderError.textContent = result.error;
          orderError.hidden = false;
        }
        return;
      }
      orderError.textContent = result.error;
      orderError.hidden = false;
      if (response.status === 400 || response.status === 409) rememberRequest(null);
      if (response.status === 409) await Promise.all([loadMenu(), refreshWindow(), refreshClub()]);
      showReview(false, false);
      orderError.focus();
      return;
    }
    if (result.checkout) {
      window.location.assign(result.checkout);
      return;
    }
    showConfirmation(result);
    if (result.receipt_url && result.gift_amount && result.gift_amount === result.total) {
      window.location.assign(result.receipt_url);
    }
  } catch {
    orderError.textContent = t("We could not confirm the order. Try again.");
    orderError.hidden = false;
  } finally {
    state.busy = submit.disabled = false;
    updateSubmit();
    renderCart();
  }
});

const params = new URLSearchParams(location.search);
try {
  if (params.get("bestilt") === "1") {
    sessionStorage.removeItem("ovn-bord-cart");
    rememberRequest(null);
  }
  const pending = JSON.parse(sessionStorage.getItem(REQUEST_KEY) || "null");
  if (pending?.id && pending?.fingerprint) {
    state.request = pending;
    if (pending.pickupAt) pickupMode.value = "scheduled";
  }
  if (state.request?.id === params.get("cancelled_order")) rememberRequest(null);
  const saved = JSON.parse(sessionStorage.getItem("ovn-bord-cart") || "{}");
  state.cart = new Map(Object.entries(saved).filter(([, quantity]) => Number.isInteger(quantity) && quantity > 0 && quantity <= 20));
} catch {}
if (params.get("betaling") === "afbrudt") {
  orderError.textContent = t("Payment was cancelled. Your cart is ready for another attempt.");
  orderError.hidden = false;
}
async function startOrdering() {
  if (state.request) {
    try {
      const receipt = await findReceipt(state.request.id);
      if (receipt) showConfirmation(receipt);
    } catch {}
  }
  await loadMenu();
  orderAgain();
  // A link such as /#dough-kit shows that dish, which is not on the page until the menu has loaded.
  const linked = state.menu.find(item => "#" + item.id === location.hash);
  if (linked) menuItems.querySelector(`[data-item="${CSS.escape(linked.id)}"]`)?.scrollIntoView({ block: "center" });
}
// "Order again" on the club page. Dishes or options that are gone are left out, and named.
function orderAgain() {
  let lines = [];
  try {
    lines = JSON.parse(sessionStorage.getItem("nordic-reorder") || "[]");
    sessionStorage.removeItem("nordic-reorder");
  } catch {}
  if (!lines.length || state.request) return;
  state.cart.clear();
  const missing = [];
  for (const { id, quantity, name } of lines) {
    const [dish, ...options] = String(id).split(".");
    if (variant(dish, options)?.available && Number.isInteger(quantity) && quantity > 0) state.cart.set(id, Math.min(quantity, 20));
    else missing.push(name);
  }
  storeCart();
  renderCart();
  const notice = document.querySelector("#reorder-notice");
  notice.textContent = [state.cart.size ? t("Your earlier order is in the cart. Check it before you order.") : "",
    missing.length ? t("Left out, because it is sold out or has changed: {items}", { items: missing.join(", ") }) : ""].join(" ").trim();
  notice.hidden = false;
  openCart();
}
refreshClub();
startOrdering().catch(() => { menuStatus.textContent = t("The menu could not load. Reload the page to try again."); });
refreshWindow();
setInterval(refreshWindow, 30000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshWindow(); });
fetch(sitePrefix + "/api/payment-options").then(response => response.json()).then(options => {
  giftDetails.hidden = !options.gift_cards;
  if (options.online) orderForm.elements.payment.add(new Option(t("Pay online by card"), "online"));
  if (options.demo) {
    orderForm.elements.payment.add(new Option(t("Online card payment"), "demo"));
    orderForm.elements.payment.add(new Option(t("QR payment"), "qr"));
  }
  syncSegments();
}).catch(() => {});
