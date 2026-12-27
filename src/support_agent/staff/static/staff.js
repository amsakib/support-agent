// Keeps the open page up to date. Every 3 seconds it asks the server for the parts of
// this page that can change, and replaces those that did. Such a part never holds a
// form, so a half-written reason stays. Without this script every page still works.

const SECONDS = 3;
const main = document.querySelector("main[data-address]");
const light = document.getElementById("live");
const shown = new Map(); // the last HTML of each part, as the server sent it
let timer;

function formsOf(root) {
  return root.querySelector("#forms")?.dataset.forms;
}

// Finds the same link or the same opened detail again in the new part. The id comes
// first, because several links on the dashboard have the same address
function nameOf(element) {
  return element.closest("details")?.id || element.id || element.getAttribute("href");
}

function replace(part) {
  const html = part.outerHTML;
  const old = document.getElementById(part.id);
  if (!old || shown.get(part.id) === html) return;
  shown.set(part.id, html);
  for (const detail of part.querySelectorAll("details")) {
    const before = document.getElementById(detail.id);
    if (before) detail.open = before.open;
  }
  const focused = old.contains(document.activeElement) && nameOf(document.activeElement);
  old.replaceWith(part);
  if (focused) {
    // A link of the menu is a part itself
    const links = [part, ...part.querySelectorAll("a, summary")];
    links.find((one) => nameOf(one) === focused)?.focus();
  }
}

function say(text, lost) {
  if (light.textContent !== text) light.textContent = text;
  light.classList.toggle("lost", lost);
}

async function update() {
  clearTimeout(timer);
  if (document.hidden) return; // asks again when somebody looks at it
  const address = main.dataset.address;
  try {
    const live = address + (address.includes("?") ? "&" : "?") + "live=1";
    const answer = await fetch(live, { signal: AbortSignal.timeout(10000) });
    if (answer.redirected || answer.status === 404) {
      // Logged out, or not this person's brand any more. The page itself says it
      location.assign(address);
      return;
    }
    if (!answer.ok) throw new Error(answer.status);
    const page = new DOMParser().parseFromString(await answer.text(), "text/html");
    page.querySelectorAll("[data-live]").forEach(replace);
    if (formsOf(document) !== forms) document.getElementById("changed").hidden = false;
    say("Live", false);
  } catch {
    say("Not live. Trying again", true);
  }
  clearTimeout(timer);
  timer = setTimeout(update, SECONDS * 1000);
}

const forms = formsOf(document);
if (main) {
  for (const part of document.querySelectorAll("[data-live]")) {
    shown.set(part.id, part.outerHTML);
  }
  document.addEventListener("visibilitychange", update);
  timer = setTimeout(update, SECONDS * 1000);
}
