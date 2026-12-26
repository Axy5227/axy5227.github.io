"use strict";

(() => {
  const SESSION = "nordic-club-session";
  const sitePrefix = document.documentElement.dataset.sitePrefix || "";
  const strings = JSON.parse(document.querySelector("#locale-data")?.textContent || "{}");
  const t = (key, values = {}) => (strings[key] || key).replace(/\{(\w+)\}/g, (_, name) => values[name]);
  const find = id => document.getElementById(id);
  const status = find("club-status");
  // Kept in memory too, for browsers that refuse sessionStorage.
  let session = null;
  try { session = sessionStorage.getItem(SESSION); } catch {}

  function keep(value) {
    session = value;
    try {
      if (value) sessionStorage.setItem(SESSION, value);
      else sessionStorage.removeItem(SESSION);
    } catch {}
  }

  // The session travels in the body: Streamlit Cloud's proxy drops the app's own headers.
  async function call(action, data = {}) {
    const response = await fetch(sitePrefix + "/api/club/" + action, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(session ? { ...data, session } : data)
    });
    if (!response.ok) throw new Error();
    return response.json();
  }

  function say(message) {
    status.textContent = message;
    status.hidden = !message;
  }

  const wheelSection = find("club-wheel");
  const prizes = JSON.parse(wheelSection?.dataset.prizes || "[]");
  const money = value => new Intl.NumberFormat("vi-VN").format(value) + " VND";

  if (prizes.length) {
    window.prizeWheel.draw(find("wheel"), prizes, t);
    window.prizeWheel.chances(find("wheel-chances"), prizes, t);
  }

  // The wheel is shown to guests, and to customers who still have their spin.
  function showWheel(account) {
    find("club-mail").hidden = !account.confirm;
    find("mail-reason").textContent = t(account.wheel === "confirm" ? "Confirm your email before you spin the wheel."
      : "Confirm your email to get the newsletter.");
    find("mail-view").hidden = !account.confirm_link;
    if (account.confirm_link) find("confirm-link").href = sitePrefix + account.confirm_link;
    if (!wheelSection) return;
    wheelSection.hidden = account.signed_in && !account.wheel;
    find("wheel-spin").hidden = account.wheel !== "spin";
    find("wheel-text").textContent = t(account.wheel === "spin" ? "You have one spin. The prize is saved on your account."
      : account.wheel === "confirm" ? "Your spin is ready when your email is confirmed."
      : "Create an account to get your spin.");
  }

  const day = value => new Intl.DateTimeFormat(document.documentElement.lang, {
    timeZone: "Asia/Ho_Chi_Minh", day: "numeric", month: "long", year: "numeric"
  }).format(value);

  function node(tag, text, className = "") {
    const element = document.createElement(tag);
    element.textContent = text;
    element.className = className;
    return element;
  }

  function rewardTitle(reward) {
    if (reward.source === "birthday") return t("Happy birthday: free {item}", { item: reward.item });
    if (reward.source === "points") return t("{amount} off from your points", { amount: money(reward.value) });
    return reward.kind === "item" ? t("Free {item} with your first order", { item: reward.item })
      : t("{percent}% off your first order", { percent: reward.value });
  }

  function rewardView(reward) {
    const view = node("div", "", "club-reward");
    const terms = [t("For orders of at least {minimum} before delivery.", { minimum: money(reward.minimum) })];
    if (reward.kind === "item") terms.push(t("Add {item} to your cart, and it is free.", { item: reward.item }));
    else if (reward.maximum) terms.push(t("The discount is at most {maximum}.", { maximum: money(reward.maximum) }));
    view.append(node("strong", rewardTitle(reward)),
      node("p", t("Use it before {date}.", { date: day(new Date(reward.expires * 1000)) })),
      node("p", terms.join(" "), "field-help"));
    if (reward.reserved) view.append(node("p", t("It is held for your unfinished payment."), "field-help"));
    return view;
  }

  let balance = 0;
  function showPoints(points) {
    balance = points.balance;
    find("points-balance").textContent = t("{count} points", { count: points.balance });
    find("points-progress").max = points.cost;
    find("points-progress").value = Math.min(points.balance, points.cost);
    find("points-terms").textContent = [t("You get 1 point for every {amount} of food when your order is picked up.", { amount: money(points.worth) }),
      t("{count} points give {amount} off an order of at least {minimum}.",
        { count: points.cost, amount: money(points.value), minimum: money(points.minimum) })].join(" ");
    const button = find("points-exchange");
    button.textContent = t("Exchange {count} points for {amount} off", { count: points.cost, amount: money(points.value) });
    button.disabled = points.balance < points.cost;
    find("points-history").hidden = !points.history.length;
    find("points-history").querySelector("ul").replaceChildren(...points.history.map(event => node("li",
      t(event.change > 0 ? "{date}: +{count} points for order #{reference}" : "{date}: {count} points exchanged for a discount", {
        date: day(new Date(event.created.replace(" ", "T") + "Z")), count: event.change, reference: event.order_ref || "–"
      }))));
  }

  function showOrders(orders) {
    find("club-orders").hidden = !orders.length;
    find("club-orders").querySelector("ul").replaceChildren(...orders.map(order => {
      const row = node("li", "");
      const button = node("button", t("Order again"), "secondary");
      button.type = "button";
      button.addEventListener("click", () => orderAgain(order));
      row.append(node("strong", `${day(new Date(order.date + "T12:00:00Z"))} · ${money(order.total)}`),
        node("span", order.items.map(item => `${item.quantity} × ${item.name}`).join(", ")), button);
      return row;
    }));
  }

  // The front page fills the cart, because it knows which dishes and options are still on the menu.
  function orderAgain(order) {
    try {
      sessionStorage.setItem("nordic-reorder", JSON.stringify(order.items.map(({ id, quantity, name }) => ({ id, quantity, name }))));
    } catch {
      say(t("Your browser cannot fill the cart. Add the dishes on the menu instead."));
      return;
    }
    location.assign(sitePrefix + "/site#bestilling");
  }

  function mailView(mail) {
    const view = document.createElement("article");
    view.className = "mail-view";
    const line = (text, className = "") => {
      const node = document.createElement("p");
      node.className = className;
      node.append(text);
      view.append(node);
      return node;
    };
    const subject = document.createElement("strong");
    subject.textContent = "[ADV] " + mail.subject;
    line(subject);
    line("Nordic Napels · " + mail.date, "field-help");
    line(mail.body, "mail-body");
    const link = document.createElement("a");
    link.href = sitePrefix + mail.unsubscribe;
    link.textContent = t("Unsubscribe");
    line(t("You get this email because you said yes to the newsletter."), "field-help").append(" ", link);
    return view;
  }

  function showNewsletter(account) {
    find("newsletter-state").textContent = t(account.newsletter ? "You get our newsletter." : "You do not get our newsletter.");
    find("newsletter-terms").hidden = account.newsletter;
    find("newsletter-toggle").textContent = t(account.newsletter ? "Unsubscribe" : "Yes, sign me up");
    find("newsletter-toggle").dataset.granted = account.newsletter ? "" : "1";
    find("club-inbox").hidden = !account.inbox.length;
    find("inbox-mails").replaceChildren(...account.inbox.map(mailView));
  }

  async function show(focus = false) {
    let account = { signed_in: false };
    try {
      if (session) account = await call("me");
    } catch {
      say(t("Could not reach the customer club. Reload the page to try again."));
      return;
    }
    if (!account.signed_in) keep(null);
    find("club-guest").hidden = find("club-intro").hidden = account.signed_in;
    showWheel(account);
    find("club-account").hidden = !account.signed_in;
    document.dispatchEvent(new CustomEvent("club-account", { detail: account }));
    if (!account.signed_in) return;
    find("account-name").textContent = account.name;
    find("account-email").textContent = account.email;
    showNewsletter(account);
    showPoints(account.points);
    showOrders(account.orders);
    for (const part of ["day", "month"]) find("club-birthday").elements[part].value = account.birthday[part] || "";
    find("account-rewards").replaceChildren(...account.rewards.map(rewardView));
    find("account-no-reward").hidden = Boolean(account.rewards.length);
    if (focus) find(account.confirm ? "mail-title" : "account-title").focus();
  }

  function handle(form, action, done) {
    form.addEventListener("submit", async event => {
      event.preventDefault();
      const button = form.querySelector("button");
      const error = form.querySelector(".error");
      error.hidden = button.disabled = true;
      say("");
      try {
        const result = await call(action, Object.fromEntries(new FormData(form)));
        if (result.error) {
          error.textContent = result.error;
          error.hidden = false;
          return;
        }
        form.reset();
        await done(result);
      } catch {
        error.textContent = t("Could not reach the customer club. Try again.");
        error.hidden = false;
      } finally {
        button.disabled = false;
      }
    });
  }

  handle(find("club-signup"), "signup", result => { keep(result.session); return show(true); });
  handle(find("club-login"), "login", result => { keep(result.session); return show(true); });
  handle(find("club-delete"), "delete", async () => {
    keep(null);
    await show();
    say(t("Your account is deleted."));
  });
  find("club-logout").addEventListener("click", async () => {
    try { await call("logout", {}); } catch {}
    keep(null);
    await show();
    say(t("You are signed out."));
  });

  find("mail-resend").addEventListener("click", async event => {
    const error = find("mail-error");
    event.target.disabled = true;
    error.hidden = true;
    try {
      const result = await call("resend", {});
      if (result.error) throw Object.assign(new Error(), { refusal: result.error });
      await show();
      say(t("A new link is ready below."));
    } catch (problem) {
      error.textContent = problem.refusal || t("Could not reach the customer club. Try again.");
      error.hidden = false;
    } finally {
      event.target.disabled = false;
    }
  });

  find("newsletter-toggle").addEventListener("click", async event => {
    const error = find("newsletter-error");
    const button = event.target;
    button.disabled = true;
    error.hidden = true;
    try {
      const result = await call("newsletter", { granted: Boolean(button.dataset.granted) });
      if (result.error) throw Object.assign(new Error(), { refusal: result.error });
      await show();
    } catch (problem) {
      error.textContent = problem.refusal || t("Could not reach the customer club. Try again.");
      error.hidden = false;
    } finally {
      button.disabled = false;
    }
  });

  find("club-data").addEventListener("click", async () => {
    const error = find("data-error");
    error.hidden = true;
    try {
      const result = await call("data", {});
      if (result.error) throw Object.assign(new Error(), { refusal: result.error });
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2)], { type: "application/json" }));
      link.download = "nordic-napels-my-data.json";
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 10000);
    } catch (problem) {
      error.textContent = problem.refusal || t("Could not reach the customer club. Try again.");
      error.hidden = false;
    }
  });

  find("points-exchange").addEventListener("click", async event => {
    const error = find("points-error");
    event.target.disabled = true;
    error.hidden = true;
    try {
      const result = await call("exchange", { points: balance });
      if (result.error) throw Object.assign(new Error(), { refusal: result.error });
      await show();
      say(t("Your discount is ready. Use it in the cart."));
      find("account-title").focus();
    } catch (problem) {
      await show();
      error.textContent = problem.refusal || t("Could not reach the customer club. Try again.");
      error.hidden = false;
    }
  });

  find("club-birthday").addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.target;
    const error = form.querySelector(".error");
    const button = form.querySelector("button");
    error.hidden = true;
    button.disabled = true;
    say("");
    try {
      const { day: date, month } = form.elements;
      const result = await call("birthday", { day: Number(date.value) || null, month: Number(month.value) || null });
      if (result.error) throw Object.assign(new Error(), { refusal: result.error });
      await show();
      say(t("Your birthday is updated."));
    } catch (problem) {
      error.textContent = problem.refusal || t("Could not reach the customer club. Try again.");
      error.hidden = false;
    } finally {
      button.disabled = false;
    }
  });

  find("wheel-spin")?.addEventListener("click", async event => {
    const error = find("wheel-error");
    event.target.disabled = true;
    error.hidden = true;
    say("");
    try {
      const result = await call("spin", {});
      if (result.error) throw Object.assign(new Error(), { refusal: result.error });
      const index = prizes.findIndex(prize => prize.id === result.prize);
      if (index >= 0) await window.prizeWheel.turn(find("wheel"), index, prizes.length);
      await show();
      // Keep the wheel on its prize until the customer leaves the page.
      wheelSection.hidden = false;
      find("wheel-text").textContent = "";
      find("wheel-result").textContent = index >= 0 ? t("You won: {prize}!", { prize: window.prizeWheel.name(prizes[index], t) })
        : t("Your prize is saved on your account.");
      find("wheel-result").focus({ preventScroll: true });
    } catch (problem) {
      error.textContent = problem.refusal || t("Could not reach the customer club. Try again.");
      error.hidden = false;
    } finally {
      event.target.disabled = false;
    }
  });

  const PLACES = ["signin-title", "signup-title", "account-title"];
  // False when that part is hidden, such as the sign-in form for a customer who is signed in.
  function open(title) {
    if (!PLACES.includes(title) || !find(title).offsetParent) return false;
    find(title).scrollIntoView();
    find(title).focus({ preventScroll: true });
    return true;
  }
  // The links also work when the address already ends with the same place.
  document.addEventListener("click", event => {
    const link = event.target.closest("a[href]");
    if (!link || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (link.pathname === location.pathname && open(link.hash.slice(1))) event.preventDefault();
  });

  async function start() {
    const address = new URL(location.href);
    const token = address.searchParams.get("confirm");
    if (!token) {
      await show();
      // The forms are hidden while the page loads, so the browser cannot go to them by itself.
      open(location.hash.slice(1));
      return;
    }
    // The link works once, so it is taken out of the address before the page can be reloaded.
    address.searchParams.delete("confirm");
    history.replaceState(null, "", address);
    let message;
    try {
      const result = await call("confirm", { token });
      message = result.error || t(session ? "Your email is confirmed." : "Your email is confirmed. Sign in to continue.");
    } catch {
      message = t("Could not reach the customer club. Try again.");
    }
    await show();
    say(message);
  }
  start();
})();
