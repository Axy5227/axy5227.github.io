// Booking filters stay chosen while staff move around the admin pages. The page
// address holds them; this remembers the last set for this browser tab, so
// returning to the bookings page without filters brings them back.
(() => {
  const KEY = "nordic-booking-filters";
  const FILTERS = ["period", "from", "until", "filter", "table", "occupancy", "q", "special", "quick"];
  const params = new URLSearchParams(location.search);
  try {
    if (params.has("reset")) {
      sessionStorage.removeItem(KEY);
      params.delete("reset");
      history.replaceState(null, "", location.pathname + (params.size ? "?" + params : "") + location.hash);
    } else if (FILTERS.some(name => params.has(name))) {
      const chosen = new URLSearchParams();
      for (const name of FILTERS) if (params.has(name)) chosen.set(name, params.get(name));
      sessionStorage.setItem(KEY, chosen.toString());
    } else if (!params.has("move") && !params.has("saved") && !params.has("moved")) {
      const saved = sessionStorage.getItem(KEY);
      if (saved) {
        const restored = new URLSearchParams(saved);
        for (const [name, value] of params) if (!FILTERS.includes(name)) restored.set(name, value);
        location.replace(location.pathname + "?" + restored + location.hash);
        return;
      }
    }
  } catch {}

  // Choosing from a list applies it straight away; typed fields wait for Apply or Enter.
  const form = document.querySelector("#booking-filters");
  if (!form) return;
  for (const field of form.querySelectorAll("select, input[type=checkbox]")) {
    field.addEventListener("change", () => {
      if (field.name === "date" || field.name === "period") form.elements.time.value = "";
      form.requestSubmit();
    });
  }
  form.elements.date.addEventListener("change", () => {
    if (form.elements.period.value !== "week") form.elements.period.value = "day";
  });
})();
