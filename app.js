"use strict";

const menuItems = document.querySelector("#menu-items");
const categories = document.querySelector("#categories");
const menuStatus = document.querySelector("#menu-status");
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
const giftInput = document.querySelector("#checkout-gift-code");
let giftPayment = null;
const reviewOpen = document.querySelector("#review-open");
const shopDateFormat = new Intl.DateTimeFormat(document.documentElement.lang, {
  timeZone: "Asia/Ho_Chi_Minh", weekday: "short", month: "short", day: "numeric"
});
const nav = document.querySelector("#side-nav");
const navOpen = document.querySelector("#nav-open");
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
const shopTimezone = "Asia/Ho_Chi_Minh";
let cartMotion;
const photoObserver = "IntersectionObserver" in window ? new IntersectionObserver(entries => {
  for (const entry of entries) {
    if (entry.isIntersecting) {
      delete entry.target.dataset.deferred;
      photoObserver.unobserve(entry.target);
    }
  }
}, { rootMargin: "120px" }) : null;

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
  const selected = item.groups.map((group, index) =>
    options[index] ? group.choices.find(choice => choice.id === options[index]) : group.choices[0]);
  if (selected.some(choice => !choice)) return null;
  return { ...item, id: [id, ...options].join("."), available: item.available && selected.every(choice => choice.available),
    price: item.price + selected.reduce((sum, choice) => sum + choice.price, 0),
    detail: selected.map(choice => choice.label).join(" · "),
    allergens: [...new Set([...item.allergens, ...selected.flatMap(choice => choice.allergens)])],
    allergensVerified: item.allergens_verified && selected.every(choice => choice.allergens_verified) };
}

let activeDish;
function chooseDish(item) {
  if (!item.groups.length) {
    updateCart(variant(item.id, []), 1);
    return;
  }
  activeDish = item;
  document.querySelector("#dish-title").textContent = item.name;
  document.querySelector("#dish-description").textContent = [item.servings, item.description].filter(Boolean).join(" · ");
  dishOptions.replaceChildren(...item.groups.map(group => {
    const label = element("label", group.label);
    const select = element("select");
    select.setAttribute("aria-label", group.label);
    for (const choice of group.choices) {
      const supplement = choice.price ? " (+" + amount(choice.price) + ")" : "";
      const option = new Option(choice.label + supplement + (choice.available ? "" : " · " + t("Sold out")), choice.id);
      option.disabled = !choice.available;
      select.add(option);
    }
    select.value = group.choices.find(choice => choice.available).id;
    label.append(select);
    const field = element("div");
    field.append(label, element("p", "", "option-allergens"));
    return field;
  }));
  updateDishTotal();
  dishDialog.showModal();
}

function selectedDish() {
  return variant(activeDish.id, Array.from(dishOptions.querySelectorAll("select"), select => select.value));
}

function updateDishTotal() {
  const item = selectedDish();
  document.querySelector("#dish-total").textContent = amount(item.price);
  const disclosure = document.querySelector("#dish-allergens");
  disclosure.replaceChildren(allergenBadge(item.allergensVerified), document.createTextNode(allergenText(item.allergens, item.allergensVerified)));
  Array.from(dishOptions.querySelectorAll("select"), (select, index) => {
    const choice = activeDish.groups[index].choices.find(entry => entry.id === select.value);
    const detail = select.parentElement.nextElementSibling;
    detail.replaceChildren(allergenBadge(choice.allergens_verified), document.createTextNode(allergenText(choice.allergens, choice.allergens_verified)));
  });
  dishForm.querySelector("button").disabled = (state.cart.get(item.id) || 0) >= 20;
}

dishOptions.addEventListener("change", updateDishTotal);
document.querySelector("#dish-allergen-link").addEventListener("click", () => {
  dishDialog.close();
  document.querySelector(".allergen-guide").open = true;
});
dishForm.addEventListener("submit", event => {
  event.preventDefault();
  updateCart(selectedDish(), 1);
  dishDialog.close();
});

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
  const response = await fetch("/api/order-receipt", { headers: { "X-Order-Request": id } });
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
  giftPayment = null;
  submit.textContent = t("Place order");
  storeCart();
  confirmation.replaceChildren(
    element("h3", t("Thanks for your order!")),
    element("p", `${t("Order number")} #${result.reference} · ${amount(result.total)}`),
    element("p", result.pickup_at ? t("Pickup details: {time} Vietnam time", {
      time: shopDateFormat.format(new Date(result.pickup_at)) + " · " + pickupTime(result.pickup_at)
    }) : t("Your order has been sent to the restaurant."))
  );
  if (result.gift_amount) {
    confirmation.append(
      element("p", t("Gift card applied") + " · " + amount(result.gift_amount)),
      element("p", t("Amount due at pickup") + " · " + amount(result.total - result.gift_amount))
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
  confirmation.focus();
}

async function refreshWindow() {
  try {
    const response = await fetch("/api/order-window");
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
  if (orderingStatus.textContent !== headline) orderingStatus.textContent = headline;
  orderingStatus.dataset.available = String(state.window?.available === true);
  pickupEstimate.textContent = headline;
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

function updatePickupOptions(preferAvailable = false) {
  const scheduled = state.window?.scheduled_slots || [];
  const remembered = state.request?.pickupAt;
  const slots = remembered && !scheduled.includes(remembered) ? [...scheduled, remembered].sort() : scheduled;
  pickupMode.options[0].disabled = !state.window?.available && !state.request;
  pickupMode.options[1].disabled = !slots.length;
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
    ...slots.filter(value => value.startsWith(pickupDate.value)).map(value => new Option(pickupTime(value), value))
  ], previousSlot);
}

function canPlaceOrder() {
  if (pickupMode.value === "scheduled") return Boolean(pickupSlot.value);
  return Boolean(state.window?.available || state.request);
}

function updateCheckoutControls() {
  const canOpen = state.window?.available || state.window?.scheduled_slots?.length || state.request;
  checkoutOpen.disabled = state.busy || !canOpen;
  reviewOpen.disabled = submit.disabled = state.busy || !canPlaceOrder();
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
  document.querySelector("#review-payment").textContent = giftPayment && giftPayment.due === 0
    ? t("Paid with gift card") : orderForm.elements.payment.selectedOptions[0].textContent;
  document.querySelector("#review-gift").hidden = !giftPayment;
  if (giftPayment) {
    document.querySelector("#review-credit").textContent = amount(giftPayment.credit);
    document.querySelector("#review-due").textContent = amount(giftPayment.due);
  }
  const slot = pickupMode.value === "scheduled" ? pickupSlot.value : state.window?.pickup_at;
  const time = slot ? shopDateFormat.format(new Date(slot)) + " · " + pickupTime(slot) : "";
  document.querySelector("#review-pickup").textContent = time
    ? t("{time} Vietnam time", { time })
    : t(pickupMode.value === "scheduled" ? "This pickup time is no longer available. Choose another time." : "As soon as possible");
}

function showReview(show, focus = true) {
  checkoutFields.hidden = show;
  review.hidden = !show;
  document.querySelector("#bestilling").classList.toggle("reviewing", show);
  if (show) renderReview();
  else giftPayment = null;
  if (focus) (show ? document.querySelector("#review-title") : pickupMode).focus();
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
    else (row?.querySelector("button:not(:disabled)") || document.querySelector(".cart-link")).focus();
  }
}

function allergenBadge(verified, varies = false) {
  const label = verified ? "Kitchen approved" : varies ? "Some choices await approval" : "Awaiting kitchen approval";
  return element("span", t(label), "pill " + (verified ? "allergen-approved" : "allergen-pending"));
}

function allergenText(allergens, verified) {
  if (typeof verified !== "boolean") return "";
  if (allergens.length) {
    const list = new Intl.ListFormat(document.documentElement.lang).format(allergens);
    return " " + t("Approved allergen list: {allergens}", { allergens: list });
  }
  return verified ? " " + t("No allergens listed by the kitchen.") : "";
}

function menuAllergens(item, tag = "p") {
  const pendingChoices = item.groups.some(group => group.choices.some(choice => choice.available && !choice.allergens_verified));
  const row = element(tag, "", "dish-allergens");
  row.append(allergenBadge(item.allergens_verified && !pendingChoices, item.allergens_verified && pendingChoices));
  if (item.groups.length) {
    row.append(document.createTextNode(" " + t("Allergens depend on your choices. Review them before adding.")));
  } else {
    row.append(document.createTextNode(allergenText(item.allergens, item.allergens_verified)));
  }
  return row;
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
  const photo = element("div", "", "dish-photo");
  photo.dataset.dish = item.id;
  photo.setAttribute("aria-hidden", "true");
  if (item.image_url) {
    const image = element("img");
    image.src = item.image_url;
    image.alt = "";
    image.loading = "lazy";
    photo.append(image);
  } else if (photoObserver) {
    photo.dataset.deferred = "";
    photoObserver.observe(photo);
  }
  return photo;
}

function dishAction(item, primary = false) {
  const adding = item.groups.length ? "Choose options" : "Add";
  const add = action(t(item.available ? adding : "Sold out"), () => chooseDish(item), primary ? "" : "secondary");
  add.dataset.item = item.id;
  add.setAttribute("aria-label", t(item.available ? adding + (item.groups.length ? " for {item}" : " {item}") :
    "{item} is sold out", { item: item.name }));
  return add;
}

function renderHighlights() {
  const featured = state.menu.filter(item => item.feature);
  document.querySelector("#menu-highlights").hidden = !featured.length;
  document.querySelector("#featured-items").replaceChildren(...featured.map(item => {
    const card = element("article", "", "featured-card");
    const content = element("div", "", "featured-card-content");
    const controls = element("div", "", "dish-actions");
    controls.append(element("strong", menuPrice(item)), dishAction(item, true));
    content.append(element("p", item.feature, "featured-label"), element("h4", item.name),
      element("p", item.description, "featured-description"));
    if (item.servings) content.append(element("p", item.servings, "featured-servings"));
    content.append(controls);
    card.append(dishPhoto(item), content);
    return card;
  }));
}

function renderMenu() {
  photoObserver?.disconnect();
  renderHighlights();
  document.querySelector("#allergen-guide").replaceChildren(...state.menu.flatMap(item =>
    [element("dt", item.name), menuAllergens(item, "dd")]));
  menuItems.replaceChildren();
  categories.replaceChildren();
  const groups = new Map();
  for (const item of state.menu) {
    if (!groups.has(item.category)) groups.set(item.category, []);
    groups.get(item.category).push(item);
  }
  let index = 0;
  for (const [category, items] of groups) {
    const section = element("section", "", "menu-group");
    section.id = `kategori-${++index}`;
    const link = element("a", category);
    link.href = "#" + section.id;
    categories.append(link);
    section.append(element("h3", category));
    for (const item of items) {
      const row = element("article", "", "dish");
      const body = element("div");
      body.append(element("h4", item.name), element("p", item.description));
      if (item.servings) body.append(element("p", item.servings, "dish-servings"));
      body.append(menuAllergens(item));
      const controls = element("div", "", "dish-actions");
      controls.append(element("strong", menuPrice(item)), dishAction(item));
      row.append(dishPhoto(item), body, controls);
      section.append(row);
    }
    menuItems.append(section);
  }
  updateNavigation();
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
  document.querySelector("#cart-total").textContent = amount(total);
  mobileOrderTotal.textContent = amount(total);
  mobileOrder.hidden = !count;
  document.querySelector("#cart-empty").hidden = Boolean(count);
  checkout.hidden = !count;
  if (!count) {
    orderForm.hidden = true;
    checkoutOpen.hidden = false;
    showReview(false, false);
  } else if (!review.hidden) {
    if (giftPayment && giftPayment.credit + giftPayment.due !== total) showReview(false, false);
    else renderReview();
  }
  document.querySelectorAll(".dish-actions button").forEach(button => {
    const item = state.menu.find(entry => entry.id === button.dataset.item);
    if (item) button.disabled = state.busy || !item.available || state.cart.get(item.id) >= 20;
  });
  updateCheckoutControls();
}

async function loadMenu() {
  const response = await fetch("/api/menu");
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

navOpen.addEventListener("click", () => {
  updateNavigation();
  nav.showModal();
  navOpen.setAttribute("aria-expanded", "true");
});
nav.addEventListener("close", () => navOpen.setAttribute("aria-expanded", "false"));
nav.addEventListener("click", event => {
  if (event.target.closest("nav a") || event.target === nav) nav.close();
});

function updateNavigation() {
  const locationHash = window.location.hash || "#menu";
  const category = categories.querySelector(`a[href="#${CSS.escape(locationHash.slice(1))}"]`);
  for (const link of [...nav.querySelectorAll("nav a"), ...categories.querySelectorAll("a")]) {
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
  updateNavigation();
}
window.addEventListener("hashchange", revealAnchor);
revealAnchor();
mobileOrder.addEventListener("click", () => {
  document.querySelector("#bestilling").focus({ preventScroll: true });
});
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
orderForm.elements.payment.addEventListener("change", updateSubmit);

function checkoutMemory(action, data = {}) {
  return fetch("/api/customer-memory/" + action, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data)
  });
}

async function refreshCheckoutMemory() {
  try {
    const response = await fetch("/api/customer-memory");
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

let lookupTimer;
phoneInput.addEventListener("input", () => {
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
  const response = await fetch("/api/gift-preview", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code, total: state.cartTotal })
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
    const fields = Object.fromEntries(Array.from(new FormData(orderForm), ([key, value]) => [key, value.trim()]));
    const scheduled = pickupMode.value === "scheduled" ? pickupSlot.value : "";
    const payload = { ...fields, items, ...(scheduled ? { pickup_at: scheduled } : {}),
      ...(giftPayment ? { gift_code: giftPayment.code } : {}) };
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(JSON.stringify(payload)));
    const hex = bytes => Array.from(bytes, value => value.toString(16).padStart(2, "0")).join("");
    const fingerprint = hex(new Uint8Array(digest));
    if (!state.request) {
      rememberRequest({ fingerprint, id: hex(crypto.getRandomValues(new Uint8Array(16))), pickupAt: scheduled });
    }
    let remember = false;
    if (rememberCheckout.checked) {
      try { remember = (await checkoutMemory("prepare")).ok; } catch {}
    }
    renderCart();
    const response = await fetch("/api/orders", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...payload, request_id: state.request.id, expected_total: state.cartTotal,
        ...(remember ? { remember_checkout: true } : {}),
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
      if (response.status === 409) await Promise.all([loadMenu(), refreshWindow()]);
      showReview(false, false);
      orderError.focus();
      return;
    }
    if (result.checkout) {
      window.location.assign(result.checkout);
      return;
    }
    showConfirmation(result);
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
}
startOrdering().catch(() => { menuStatus.textContent = t("The menu could not load. Reload the page to try again."); });
refreshWindow();
setInterval(refreshWindow, 30000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshWindow(); });
fetch("/api/payment-options").then(response => response.json()).then(options => {
  giftDetails.hidden = !options.gift_cards;
  if (options.online) orderForm.elements.payment.add(new Option(t("Pay online by card"), "online"));
  if (options.demo) {
    orderForm.elements.payment.add(new Option(t("Online card (demo)"), "demo"));
    orderForm.elements.payment.add(new Option(t("QR payment (demo)"), "qr"));
  }
}).catch(() => {});
