// Storefront chatbot. The server asks Google Gemini; this file only draws the chat.
(() => {
  const strings = JSON.parse(document.querySelector("#locale-data")?.textContent || "{}");
  const t = key => strings[key] || key;
  const prefix = document.documentElement.dataset.sitePrefix || "";
  const language = document.documentElement.lang || "en";
  const history = [];
  let busy = false;

  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "chat-toggle";
  toggle.setAttribute("aria-expanded", "false");
  toggle.setAttribute("aria-controls", "chat-panel");
  toggle.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h16v11H10l-5 4v-4H4z"></path></svg>';
  const toggleLabel = document.createElement("span");
  toggleLabel.className = "chat-toggle-label";
  toggleLabel.textContent = t("Ask us");
  toggle.append(toggleLabel);

  const panel = document.createElement("section");
  panel.id = "chat-panel";
  panel.className = "chat-panel";
  panel.hidden = true;
  panel.setAttribute("aria-labelledby", "chat-title");
  panel.innerHTML = `
    <header class="chat-header">
      <h2 id="chat-title"></h2>
      <button type="button" class="chat-close"><span aria-hidden="true">×</span></button>
    </header>
    <ol class="chat-log" aria-live="polite"></ol>
    <form class="chat-form">
      <label class="visually-hidden" for="chat-input"></label>
      <textarea id="chat-input" rows="2" maxlength="1000" required></textarea>
      <button type="submit"></button>
    </form>
    <p class="chat-note"></p>`;
  panel.querySelector("#chat-title").textContent = t("Chat with Nordic Napels");
  panel.querySelector(".chat-close").setAttribute("aria-label", t("Close chat"));
  panel.querySelector("label").textContent = t("Your question");
  panel.querySelector("textarea").placeholder = t("Ask about the menu, allergens or opening hours…");
  panel.querySelector("button[type=submit]").textContent = t("Send");
  panel.querySelector(".chat-note").textContent = t("Answers are written by AI and can contain mistakes.");

  const log = panel.querySelector(".chat-log");
  const form = panel.querySelector(".chat-form");
  const input = panel.querySelector("textarea");
  const send = panel.querySelector("button[type=submit]");

  function add(kind, text) {
    const entry = document.createElement("li");
    entry.className = `chat-message chat-${kind}`;
    entry.textContent = text;
    log.append(entry);
    log.scrollTop = log.scrollHeight;
    return entry;
  }

  function open(show) {
    panel.hidden = !show;
    toggle.setAttribute("aria-expanded", String(show));
    toggle.hidden = show;
    if (show) {
      if (!log.children.length) add("bot", t("Hi! Ask me about the menu, allergens, opening hours or booking a table."));
      input.focus();
    } else {
      toggle.focus();
    }
  }

  toggle.addEventListener("click", () => open(true));
  panel.querySelector(".chat-close").addEventListener("click", () => open(false));
  panel.addEventListener("keydown", event => { if (event.key === "Escape") open(false); });
  input.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      form.requestSubmit();
    }
  });

  form.addEventListener("submit", async event => {
    event.preventDefault();
    const message = input.value.trim();
    if (!message || busy) return;
    busy = true;
    send.disabled = true;
    add("user", message);
    input.value = "";
    const waiting = add("bot chat-waiting", t("Writing…"));
    try {
      const response = await fetch(`${prefix}/api/chat?lang=${encodeURIComponent(language)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message, history: history.slice(-10), language }),
      });
      const result = await response.json();
      waiting.remove();
      if (result.reply) {
        add("bot", result.reply);
        history.push({ role: "user", text: message }, { role: "model", text: result.reply });
      } else {
        add("error", result.error || t("The assistant could not answer right now. Try again shortly."));
      }
    } catch {
      waiting.remove();
      add("error", t("The assistant could not answer right now. Try again shortly."));
    } finally {
      busy = false;
      send.disabled = false;
      input.focus();
    }
  });

  document.body.append(toggle, panel);
})();
