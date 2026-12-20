"use strict";
const views = Array.from(document.querySelectorAll("[data-view]"));
const navigation = Array.from(document.querySelectorAll("nav a"));
const contacts = Array.from(document.querySelectorAll("#run-results li[data-case-id]"));
const list = document.querySelector("#run-results");
const search = document.querySelector("#case-search");
const outcome = document.querySelector("#case-outcome");
const ordering = document.querySelector("#case-order");
const controls = document.querySelector("#case-controls");
const count = document.querySelector("#case-count");
const empty = document.querySelector("#no-matches");
const dialog = document.querySelector("#case-dialog");
const close = document.querySelector("#close-case");

function showView(moveFocus) {
  const target = document.getElementById(location.hash.slice(1));
  const selected = target?.closest("[data-view]") || views[0];
  for (const view of views) {
    view.hidden = view !== selected;
  }
  for (const link of navigation) {
    if (link.hash === "#" + selected.id) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (moveFocus) selected.focus();
}

function updateCases() {
  const query = search.value.trim().toLowerCase();
  let matches = 0;
  for (const row of contacts) {
    const included = (!outcome.value || outcome.value === row.dataset.status)
      && row.textContent.toLowerCase().includes(query);
    row.hidden = !included;
    if (included) matches += 1;
  }
  const sorted = contacts.slice().sort((a, b) => {
    if (ordering.value === "case-id") return a.dataset.caseId.localeCompare(b.dataset.caseId);
    if (ordering.value === "outcome") return a.dataset.status.localeCompare(b.dataset.status)
      || a.dataset.caseId.localeCompare(b.dataset.caseId);
    return Number(a.dataset.order) - Number(b.dataset.order);
  });
  list.append(...sorted);
  count.textContent = matches + " of " + contacts.length + " cases";
  empty.hidden = matches !== 0;
}

controls.hidden = false;
controls.addEventListener("submit", event => event.preventDefault());
controls.addEventListener("input", updateCases);
controls.addEventListener("reset", () => window.setTimeout(updateCases, 0));
empty.querySelector("button").addEventListener("click", () => controls.reset());

let opener;
let placeholder;
let activeDetail;
let savedScroll;
document.addEventListener("click", event => {
  const link = event.target.closest("a[data-case-link]");
  if (!link || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button !== 0) return;
  const detail = document.getElementById(link.hash.slice(1));
  if (!detail || typeof dialog.showModal !== "function") return;
  event.preventDefault();
  opener = link;
  activeDetail = detail;
  savedScroll = window.scrollY;
  placeholder = document.createComment("case detail");
  detail.before(placeholder);
  dialog.append(detail);
  dialog.setAttribute("aria-labelledby", detail.querySelector("h2").id);
  dialog.showModal();
  detail.querySelector("h2").focus();
});
close.addEventListener("click", () => dialog.close());
dialog.addEventListener("close", () => {
  placeholder.replaceWith(activeDetail);
  opener.focus({preventScroll: true});
  window.scrollTo(0, savedScroll);
});

function showMissing(target) {
  const notice = target.closest("figure")?.querySelector("[data-missing-media]");
  if (notice) {
    target.hidden = true;
    notice.hidden = false;
  }
}
document.addEventListener("error", event => {
  if (event.target instanceof HTMLElement) showMissing(event.target);
}, true);
for (const image of document.querySelectorAll("figure img")) {
  if (image.complete && !image.naturalWidth) showMissing(image);
}

document.addEventListener("change", event => {
  const selector = event.target.closest("[data-timing-zoom]");
  if (selector) selector.closest(".timeline").querySelector(".timing-grid")
    .style.setProperty("--timing-zoom", selector.value);
});
document.addEventListener("click", event => {
  const link = event.target.closest("[data-timing-link]");
  if (!link) return;
  const item = document.getElementById(link.hash.slice(1));
  if (!item) return;
  event.preventDefault();
  item.closest("details").open = true;
  item.focus();
});

addEventListener("hashchange", () => showView(true));
showView(false);
