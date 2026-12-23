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

  async function show(focus = false) {
    let account = { signed_in: false };
    try {
      if (session) account = await call("me");
    } catch {
      say(t("Could not reach the customer club. Reload the page to try again."));
      return;
    }
    if (!account.signed_in) keep(null);
    find("club-guest").hidden = account.signed_in;
    find("club-account").hidden = !account.signed_in;
    if (!account.signed_in) return;
    find("account-name").textContent = account.name;
    find("account-email").textContent = account.email;
    const reward = account.rewards[0];
    find("account-reward").hidden = !reward;
    find("account-no-reward").hidden = Boolean(reward);
    if (reward) {
      find("reward-title").textContent = t("{percent}% off your first order", { percent: reward.value });
      find("reward-expires").textContent = t("Use it before {date}.", {
        date: new Intl.DateTimeFormat(document.documentElement.lang, {
          timeZone: "Asia/Ho_Chi_Minh", day: "numeric", month: "long", year: "numeric"
        }).format(new Date(reward.expires * 1000))
      });
    }
    if (focus) find("account-title").focus();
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
  show();
})();
