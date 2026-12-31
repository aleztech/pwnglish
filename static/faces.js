// The coaches' portraits. Their mouth follows the voice and they blink on their own.
import { COACHES } from "./coaches.js";

export function face(voice, name = "") {
  const holder = document.createElement("div");
  holder.className = "face";
  holder.dataset.mouth = "shut";
  // The drawings are our own files; no user or model text goes through innerHTML
  holder.innerHTML = `<svg viewBox="110 20 760 850" preserveAspectRatio="xMidYMax meet" fill="none" aria-hidden="true">${COACHES[voice] ?? Object.values(COACHES)[0]}</svg>`;
  if (name) { holder.setAttribute("role", "img"); holder.setAttribute("aria-label", name); }
  return holder;
}

/** Moves the mouth of the coach on show: 0 is silence, 1 is as loud as it gets. */
export function speak(level) {
  const mouth = level < 0.22 ? "shut" : level < 0.62 ? "half" : "wide";
  for (const holder of document.querySelectorAll(".face.live")) {
    if (holder.dataset.mouth !== mouth) holder.dataset.mouth = mouth;
    holder.style.setProperty("--open", level.toFixed(2)); // a slight nod
  }
}
