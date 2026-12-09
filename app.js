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
  const selected = item.groups.map((group, index) =>
    options[index] ? group.choices.find(choice => choice.id === options[index]) : group.choices[0]);
  if (selected.some(choice => !choice)) return null;
  return { ...item, id: [id, ...options].join("."), available: item.available && selected.every(choice => choice.available),
    price: item.price + selected.reduce((sum, choice) => sum + choice.price, 0),
    detail: selected.map(choice => choice.label).join(" · ") };
}

let activeDish;
function chooseDish(item) {
  if (!item.groups.length) {
    updateCart(variant(item.id, []), 1);
    return;
  }
  activeDish = item;
  document.querySelector("#dish-title").textContent = item.name;
  dishOptions.replaceChildren(...item.groups.map(group => {
    const label = element("label", group.label);
    const select = element("select");
    select.setAttribute("aria-label", group.label);
    for (const choice of group.choices) {
      const option = new Option(choice.label + (choice.price ? " (+" + amount(choice.price) + ")" : ""), choice.id);
      option.disabled = !choice.available;
      select.add(option);
    }
    select.value = group.choices.find(choice => choice.available).id;
    label.append(select);
    return label;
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
  dishForm.querySelector("button").disabled = (state.cart.get(item.id) || 0) >= 20;
}

dishOptions.addEventListener("change", updateDishTotal);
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
    timeZone: "Asia/Ho_Chi_Minh", hour: "2-digit", minute: "2-digit", hourCycle: "h23"
  }).format(new Date(value));
}

function showConfirmation(result) {
  state.cart.clear();
  rememberRequest(null);
  orderForm.reset();
  submit.textContent = t("Place order");
  storeCart();
  confirmation.replaceChildren(
    element("h3", t("Thanks for your order!")),
    element("p", `${t("Order number")} #${result.reference} · ${amount(result.total)}`),
    element("p", result.pickup_at ? t("Estimated pickup {time} Vietnam time.", { time: pickupTime(result.pickup_at) }) :
      t("Your order has been sent to the restaurant."))
  );
  confirmation.hidden = false;
  confirmation.focus();
  renderCart();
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
    document.querySelector("#pickup-estimate").textContent = state.window.message;
  } catch {
    state.window = null;
    document.querySelector("#pickup-estimate").textContent = t("Could not check ordering hours. Trying again shortly.");
  }
  updateCheckoutControls();
}

function updateCheckoutControls() {
  const allowed = state.window?.available || Boolean(state.request);
  checkoutOpen.disabled = submit.disabled = state.busy || !allowed;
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

function renderMenu() {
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
      const photo = element("div", "", "dish-photo");
      photo.dataset.dish = item.id;
      photo.setAttribute("aria-hidden", "true");
      const body = element("div");
      body.append(element("h4", item.name), element("p", item.description));
      const controls = element("div", "", "dish-actions");
      const adding = item.groups.length ? "Choose options" : "Add";
      const add = action(t(item.available ? adding : "Sold out"), () => chooseDish(item));
      add.dataset.item = item.id;
      add.setAttribute("aria-label", t(item.available ? adding + (item.groups.length ? " for {item}" : " {item}") :
        "{item} is sold out", { item: item.name }));
      add.disabled = state.busy || !item.available || state.cart.get(item.id) >= 20;
      controls.append(element("strong", amount(item.price)), add);
      row.append(photo, body, controls);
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
    more.disabled = state.busy || quantity >= 20;
    quantityControls.append(less, element("span", String(quantity)), more);
    row.append(label, quantityControls);
    cartItems.append(row);
  }
  cartCount.textContent = count;
  document.querySelector("#cart-total").textContent = amount(total);
  document.querySelector("#cart-empty").hidden = Boolean(count);
  checkout.hidden = !count;
  if (!count) {
    orderForm.hidden = true;
    checkoutOpen.hidden = false;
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
window.addEventListener("hashchange", updateNavigation);
reducedMotion.addEventListener("change", () => {
  if (reducedMotion.matches) cartMotion?.cancel();
});
checkoutOpen.addEventListener("click", () => {
  checkoutOpen.hidden = true;
  orderForm.hidden = false;
  orderForm.elements.name.focus();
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

orderForm.addEventListener("submit", async event => {
  event.preventDefault();
  if (state.busy || !state.cart.size) return;
  state.busy = submit.disabled = true;
  updateSubmit();
  orderError.hidden = true;
  try {
    const items = Object.fromEntries(Array.from(state.cart).sort(([a], [b]) => a.localeCompare(b)));
    const fields = Object.fromEntries(Array.from(new FormData(orderForm), ([key, value]) => [key, value.trim()]));
    const payload = { ...fields, items };
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(JSON.stringify(payload)));
    const hex = bytes => Array.from(bytes, value => value.toString(16).padStart(2, "0")).join("");
    const fingerprint = hex(new Uint8Array(digest));
    if (state.request?.fingerprint !== fingerprint) {
      rememberRequest({ fingerprint, id: hex(crypto.getRandomValues(new Uint8Array(16))) });
    }
    renderCart();
    const response = await fetch("/api/orders", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...payload, request_id: state.request.id })
    });
    const result = await response.json();
    if (!response.ok) {
      orderError.textContent = result.error;
      orderError.hidden = false;
      if (response.status === 409) await Promise.all([loadMenu(), refreshWindow()]);
      if (response.status === 400 || response.status === 409) rememberRequest(null);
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
  if (pending?.id && pending?.fingerprint) state.request = pending;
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
      const receipt = await fetch("/api/order-receipt", { headers: { "X-Order-Request": state.request.id } });
      if (receipt.ok) showConfirmation(await receipt.json());
    } catch {}
  }
  await loadMenu();
}
startOrdering().catch(() => { menuStatus.textContent = t("The menu could not load. Reload the page to try again."); });
refreshWindow();
setInterval(refreshWindow, 30000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshWindow(); });
fetch("/api/payment-options").then(response => response.json()).then(options => {
  if (options.online) orderForm.elements.payment.add(new Option(t("Pay online by card"), "online"));
  if (options.demo) {
    orderForm.elements.payment.add(new Option(t("Online card (demo)"), "demo"));
    orderForm.elements.payment.add(new Option(t("QR payment (demo)"), "qr"));
  }
}).catch(() => {});
