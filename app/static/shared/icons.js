// The icons of the buttons. A button names its icon with `data-icon`; its words become its hint and its
// label for a screen reader, and the drawing takes their place. Drawn on a 16 by 16 grid, in the colour of the text.
const LINE = 'fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"';
const FULL = 'fill="currentColor" stroke="currentColor" stroke-width="1" stroke-linejoin="round"';
const ICONS = {
  open: `<g ${LINE}><path d="M6.5 3H3v10h10V9.5"/><path d="M8 8l5-5M9.5 3H13v3.5"/></g>`,
  folder: `<g ${LINE}><path d="M2 4h4l1.5 1.5H14v7H2z"/></g>`,
  reveal: `<g ${LINE}><circle cx="7" cy="7" r="4"/><path d="M10 10l4 4"/></g>`,
  connect: `<g ${LINE}><path d="M8 2v6"/><path d="M4.6 4.4a5 5 0 1 0 6.8 0"/></g>`,
  preview: `<g ${LINE}><path d="M1.5 8S4 3.5 8 3.5 14.5 8 14.5 8 12 12.5 8 12.5 1.5 8 1.5 8z"/><circle cx="8" cy="8" r="2"/></g>`,
  scan: `<g ${FULL}><path d="M5 3.5l7.5 4.5L5 12.5z"/></g>`,
  stop: `<g ${FULL}><rect x="4.5" y="4.5" width="7" height="7"/></g>`,
  eject: `<g ${FULL}><path d="M8 3.5l4.5 5.5h-9z"/></g><g ${LINE}><path d="M3.5 12.5h9"/></g>`,
  calibrate: `<g ${LINE}><circle cx="8" cy="8" r="4.5"/><circle cx="8" cy="8" r="1"/><path d="M8 1.5v3M8 11.5v3M1.5 8h3M11.5 8h3"/></g>`,
  measure: `<g ${LINE}><rect x="2.5" y="3.5" width="11" height="9" rx="1"/><path d="M8 6v4M6 8h4"/></g>`,
  cut: `<g ${LINE}><path d="M4.5 1.5v10h10"/><path d="M1.5 4.5h10v10"/></g>`,
  check: `<g ${LINE}><path d="M3 8.5L6.5 12 13 4.5"/></g>`,
  close: `<g ${LINE}><path d="M4 4l8 8M12 4l-8 8"/></g>`,
  auto: `<g ${LINE}><path d="M2.5 13.5l7-7"/><path d="M11.5 1.5v2M11.5 6.5v2M8 5h2M13 5h2"/></g>`,
  left: `<g ${LINE}><path d="M3 8a5 5 0 1 0 1.6-3.6"/><path d="M3 2.5v3h3"/></g>`,
  right: `<g ${LINE}><path d="M13 8a5 5 0 1 1-1.6-3.6"/><path d="M13 2.5v3h-3"/></g>`,
  reset: `<g ${LINE}><path d="M3 6h6.5a3.5 3.5 0 0 1 0 7H6"/><path d="M5.5 3.5L3 6l2.5 2.5"/></g>`,
  copy: `<g ${LINE}><rect x="5.5" y="5.5" width="8" height="8" rx="1"/><path d="M3.5 10.5h-1v-8h8v1"/></g>`,
  settings: `<g ${LINE}><path d="M2 4.5h6.5M12.5 4.5H14M2 11.5h1.5M7.5 11.5H14"/><circle cx="10.5" cy="4.5" r="1.8"/><circle cx="5.5" cy="11.5" r="1.8"/></g>`,
  export: `<g ${LINE}><path d="M8 2v8M5 7l3 3 3-3"/><path d="M2.5 11v2.5h11V11"/></g>`,
  large: `<g ${LINE}><rect x="5" y="2.5" width="6" height="11"/><path d="M1.5 3h1M1.5 8h1M1.5 13h1M13.5 3h1M13.5 8h1M13.5 13h1" stroke-width="2.4"/></g>`,
  tiles: `<g ${LINE}><rect x="2.5" y="2.5" width="11" height="11"/><path d="M6.2 2.5v11M9.8 2.5v11M2.5 6.2h11M2.5 9.8h11"/></g>`,
  ring: `<g ${LINE}><circle cx="8" cy="8" r="5.5"/><circle cx="8" cy="8" r="2.3"/><path d="M8 2.5v3.2M8 10.3v3.2M2.5 8h3.2M10.3 8h3.2"/></g>`,
  fit: `<g ${LINE}><path d="M2.5 6V2.5H6M10 2.5h3.5V6M13.5 10v3.5H10M6 13.5H2.5V10"/></g>`,
};

export function icon(name) {
  return `<svg class="icon" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">${ICONS[name]}</svg>`;
}

for (const el of document.querySelectorAll("[data-icon]")) {
  const words = el.textContent.trim();
  if (!(el.dataset.icon in ICONS)) continue;
  if (words) el.setAttribute("aria-label", words);
  if (words && !el.title) el.title = words;
  el.innerHTML = icon(el.dataset.icon);
}
