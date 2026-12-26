"use strict";

// The account link in the top bar: "Sign in" for guests, the customer's first name when signed in.
(() => {
  const link = document.querySelector("#account-link");
  if (!link) return;
  const label = link.querySelector(".account-label");
  const initial = link.querySelector(".account-initial");
  const sitePrefix = document.documentElement.dataset.sitePrefix || "";
  const strings = JSON.parse(document.querySelector("#locale-data")?.textContent || "{}");
  const t = key => strings[key] || key;
  const guest = { href: link.getAttribute("href"), text: label.textContent };
  let session = null;
  try { session = sessionStorage.getItem("nordic-club-session"); } catch {}

  function show(account) {
    const name = (account.name || "").trim();
    link.classList.toggle("signed-in", account.signed_in);
    link.href = account.signed_in ? sitePrefix + "/club#account-title" : guest.href;
    label.textContent = !account.signed_in ? guest.text : name.split(/\s+/)[0] || t("My account");
    initial.textContent = account.signed_in ? Array.from(name)[0]?.toLocaleUpperCase() || "" : "";
    if (account.signed_in) link.setAttribute("aria-label", name ? `${t("My account")}: ${name}` : t("My account"));
    else link.removeAttribute("aria-label");
  }

  // The front page and the club page ask for the account themselves and pass the answer on.
  document.addEventListener("club-account", event => show(event.detail));
  if (!session) return;
  show({ signed_in: true });
  if (document.querySelector('script[src$="/app.js"], script[src$="/club.js"]')) return;
  fetch(sitePrefix + "/api/club/me", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ session })
  }).then(response => response.ok ? response.json() : null).then(account => account && show(account)).catch(() => {});
})();
