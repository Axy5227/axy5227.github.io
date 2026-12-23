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

  async function call(action, data) {
    const headers = session ? { "X-Customer-Session": session } : {};
    const response = await fetch(sitePrefix + "/api/club/" + action, data ? {
      method: "POST", headers: { ...headers, "Content-Type": "application/json" }, body: JSON.stringify(data)
    } : { headers });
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
  const prizeName = prize => prize.kind === "item" ? t("Free {item}", { item: prize.item })
    : t("{percent}% off", { percent: prize.value });

  if (prizes.length) {
    window.prizeWheel.draw(find("wheel"), prizes, t);
    const percent = new Intl.NumberFormat(document.documentElement.lang, { style: "percent", maximumFractionDigits: 1 });
    find("wheel-chances").append(...prizes.map(prize => {
      const row = document.createElement("li");
      const chance = document.createElement("strong");
      chance.textContent = percent.format(prize.chance / 100);
      row.append(prizeName(prize), " ", chance);
      return row;
    }));
  }

  // The wheel is shown to guests, and to customers who still have their spin.
  function showWheel(account) {
    find("club-mail").hidden = account.wheel !== "confirm";
    find("demo-mail").hidden = !account.confirm_link;
    if (account.confirm_link) find("confirm-link").href = sitePrefix + account.confirm_link;
    if (!wheelSection) return;
    wheelSection.hidden = account.signed_in && !account.wheel;
    find("wheel-spin").hidden = account.wheel !== "spin";
    find("wheel-text").textContent = t(account.wheel === "spin" ? "You have one spin. The prize is saved on your account."
      : account.wheel === "confirm" ? "Your spin is ready when your email is confirmed."
      : "Create an account to get your spin.");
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
    if (!account.signed_in) return;
    find("account-name").textContent = account.name;
    find("account-email").textContent = account.email;
    const reward = account.rewards[0];
    find("account-reward").hidden = !reward;
    find("account-no-reward").hidden = Boolean(reward);
    if (reward) {
      find("reward-title").textContent = reward.kind === "item" ? t("Free {item} with your first order", { item: reward.item })
        : t("{percent}% off your first order", { percent: reward.value });
      find("reward-terms").textContent = [t("For orders of at least {minimum} before delivery.", { minimum: money(reward.minimum) }),
        reward.kind === "item" ? t("Add {item} to your cart, and it is free.", { item: reward.item })
          : t("The discount is at most {maximum}.", { maximum: money(reward.maximum) })].join(" ");
      find("reward-expires").textContent = t("Use it before {date}.", {
        date: new Intl.DateTimeFormat(document.documentElement.lang, {
          timeZone: "Asia/Ho_Chi_Minh", day: "numeric", month: "long", year: "numeric"
        }).format(new Date(reward.expires * 1000))
      });
    }
    if (focus) find(account.wheel === "confirm" ? "mail-title" : "account-title").focus();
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
      say(t("A new link is in your simulated inbox."));
    } catch (problem) {
      error.textContent = problem.refusal || t("Could not reach the customer club. Try again.");
      error.hidden = false;
    } finally {
      event.target.disabled = false;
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
      find("wheel-result").textContent = index >= 0 ? t("You won: {prize}!", { prize: prizeName(prizes[index]) })
        : t("Your prize is saved on your account.");
      find("wheel-result").focus({ preventScroll: true });
    } catch (problem) {
      error.textContent = problem.refusal || t("Could not reach the customer club. Try again.");
      error.hidden = false;
    } finally {
      event.target.disabled = false;
    }
  });

  async function start() {
    const address = new URL(location.href);
    const token = address.searchParams.get("confirm");
    if (!token) return show();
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
