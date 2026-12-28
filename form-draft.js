"use strict";

// When the server refuses an admin form, the page comes back with the saved values.
// This puts back what the staff member typed, so only the mistake has to be corrected.
(() => {
  const KEY = "nordic-form-draft";
  const hidden = field => field.type === "hidden" || field.type === "file" || field.type === "password";
  // A confirmation is given again after an error.
  const confirming = field => ["reviewed", "confirm", "confirmed"].includes(field.name);
  const fields = form => [...form.elements].filter(field => field.name && field.matches("input, select, textarea")
    && !hidden(field) && !confirming(field));
  // The dish, photo or booking the form is about.
  const subject = form => [...form.querySelectorAll('input[type="hidden"]')]
    .filter(field => ["item", "id", "reference"].includes(field.name)).map(field => field.value).join(" ");

  document.addEventListener("submit", event => {
    const form = event.target;
    // Allergens are always reviewed again from the saved list.
    if (form.method !== "post" || form.querySelector('input[type="password"]')
      || form.getAttribute("action").endsWith("/admin/allergens")) return;
    try {
      sessionStorage.setItem(KEY, JSON.stringify({
        action: form.getAttribute("action"), subject: subject(form),
        values: fields(form).map(field => [field.name, field.value, Boolean(field.checked)])
      }));
    } catch {}
  });

  let draft = null;
  try {
    draft = JSON.parse(sessionStorage.getItem(KEY));
    sessionStorage.removeItem(KEY);
  } catch {}
  if (!draft || !document.querySelector('.error[role="alert"]:not([hidden])')) return;
  const form = [...document.forms].find(entry => entry.getAttribute("action") === draft.action && subject(entry) === draft.subject);
  if (!form) return;
  fields(form).forEach((field, index) => {
    const [name, value, checked] = draft.values[index] || [];
    if (name !== field.name) return;
    if (field.type === "checkbox" || field.type === "radio") field.checked = checked;
    else field.value = value;
  });
  for (let parent = form.closest("details"); parent; parent = parent.parentElement.closest("details")) parent.open = true;
})();
