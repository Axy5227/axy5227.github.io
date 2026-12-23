"use strict";

// Draws the wheel of prizes and turns it. The server picks the prize before the wheel moves.
window.prizeWheel = (() => {
  const SVG = "http://www.w3.org/2000/svg";
  const RADIUS = 112;
  const FIELDS = ["blue", "yellow", "green"];

  function shape(name, attributes, text) {
    const node = document.createElementNS(SVG, name);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
    if (text) node.textContent = text;
    return node;
  }

  function point(degrees) {
    const angle = (degrees - 90) * Math.PI / 180;
    return `${(RADIUS * Math.cos(angle)).toFixed(2)} ${(RADIUS * Math.sin(angle)).toFixed(2)}`;
  }

  function name(prize, t) {
    return prize.kind === "item" ? t("Free {item}", { item: prize.item }) : t("{percent}% off", { percent: prize.value });
  }

  function chances(list, prizes, t) {
    const percent = new Intl.NumberFormat(document.documentElement.lang, { style: "percent", maximumFractionDigits: 1 });
    list.replaceChildren(...prizes.map(prize => {
      const row = document.createElement("li");
      const chance = document.createElement("strong");
      chance.textContent = percent.format(prize.chance / 100);
      row.append(name(prize, t), " ", chance);
      return row;
    }));
  }

  function draw(svg, prizes, t) {
    const size = 360 / prizes.length;
    const turning = shape("g", { class: "wheel-turning" });
    // The smallest chance is the grand prize, and gets the orange field.
    const grand = prizes.reduce((best, prize, index) => prize.chance < prizes[best].chance ? index : best, 0);
    prizes.forEach((prize, index) => {
      const field = shape("g", { class: "wheel-field " + (index === grand ? "orange" : FIELDS[index % FIELDS.length]) });
      field.append(prizes.length === 1 ? shape("circle", { r: RADIUS })
        : shape("path", { d: `M0 0 L${point(index * size)} A${RADIUS} ${RADIUS} 0 ${size > 180 ? 1 : 0} 1 ${point((index + 1) * size)} Z` }));
      const label = shape("g", { transform: `rotate(${(index + .5) * size})` });
      if (prize.kind === "percent") {
        label.append(shape("text", { y: -72, class: "wheel-percent" }, prize.value + "%"));
      } else {
        label.append(shape("text", { y: -80, class: "wheel-free" }, t("On the house")),
          shape("text", { y: -64, "font-size": Math.min(15, 125 / prize.item.length) }, prize.item));
      }
      field.append(label);
      turning.append(field);
    });
    svg.replaceChildren(turning, shape("circle", { r: RADIUS, class: "wheel-rim" }), shape("circle", { r: 13, class: "wheel-hub" }),
      shape("path", { d: "M-11 -119 L11 -119 L0 -97 Z", class: "wheel-pointer" }));
  }

  function turn(svg, index, count) {
    const turning = svg.querySelector(".wheel-turning");
    const angle = 5 * 360 - (index + .5) * 360 / count;
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) {
      turning.style.transform = `rotate(${angle}deg)`;
      return Promise.resolve();
    }
    return turning.animate([{ transform: "rotate(0deg)" }, { transform: `rotate(${angle}deg)` }],
      { duration: 4200, easing: "cubic-bezier(.15, .75, .2, 1)", fill: "forwards" }).finished;
  }

  return { name, chances, draw, turn };
})();
