// "This week" strip on the Ask homepage: trending players and the biggest
// weekly role change. Clicking a card drafts an Ask question about the player.
import { seasonFetch } from "./season.js";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export function formatThrough(value) {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}/.test(value)) {
    return "";
  }
  const [, month, day] = value.slice(0, 10).split("-").map(Number);
  return "Games through " + MONTHS[month - 1] + " " + day;
}

export function cardLabel(item) {
  return item.kind === "role_change" ? "Role change" : "Trending up";
}

export function safeCardHref(item) {
  const href = item?.href;
  if (typeof href !== "string") {
    return null;
  }
  return /^\/(players\/\d+|comps\?player=\d+)$/.test(href) ? href : null;
}

export function cardLinkLabel(item) {
  return item.kind === "role_change" ? "Comps →" : "Profile →";
}

function avatar(item) {
  const wrap = document.createElement("span");
  wrap.className = "player-avatar ask-highlight-avatar";
  wrap.setAttribute("aria-hidden", "true");
  const fallback = document.createElement("span");
  fallback.className = "player-avatar-fallback";
  fallback.textContent = item.player_initials || "NBA";
  if (item.headshot_url) {
    const img = document.createElement("img");
    img.src = item.headshot_url;
    img.alt = "";
    img.loading = "lazy";
    img.addEventListener("error", () => {
      img.hidden = true;
    });
    wrap.appendChild(img);
  }
  wrap.appendChild(fallback);
  return wrap;
}

let draftHighlightTimer = null;

function draftQuestion(text) {
  const input = document.querySelector("[data-agent-question]");
  if (!(input instanceof HTMLTextAreaElement)) {
    return;
  }
  input.value = text;
  input.dispatchEvent(new Event("input", { bubbles: true }));
  const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  input.scrollIntoView?.({ behavior: reduced ? "auto" : "smooth", block: "center" });
  input.focus();
  input.classList.add("is-drafted");
  window.clearTimeout(draftHighlightTimer);
  draftHighlightTimer = window.setTimeout(() => {
    input.classList.remove("is-drafted");
  }, 900);
}

export function renderHighlights(root, payload) {
  root.classList.remove("is-loading");
  const items = Array.isArray(payload?.items) ? payload.items : [];
  if (!items.length) {
    root.hidden = true;
    return;
  }
  root.innerHTML = "";
  const head = document.createElement("div");
  head.className = "ask-highlights-head";
  const title = document.createElement("h2");
  title.textContent = "This week";
  const through = document.createElement("span");
  through.className = "meta";
  through.textContent = formatThrough(payload.data_through);
  head.append(title, through);

  const list = document.createElement("div");
  list.className = "ask-highlight-list";
  items.forEach((item) => {
    const card = document.createElement("article");
    card.className = "ask-highlight" + (item.kind === "role_change" ? " is-role" : "");

    const action = document.createElement("button");
    action.type = "button";
    action.className = "ask-highlight-action";
    action.title = "Ask: " + item.question;
    const text = document.createElement("span");
    text.className = "ask-highlight-text";
    const kind = document.createElement("span");
    kind.className = "ask-highlight-kind";
    kind.textContent = cardLabel(item);
    const name = document.createElement("strong");
    name.textContent = item.player_name || "Player";
    const headline = document.createElement("span");
    headline.className = "ask-highlight-headline";
    headline.textContent = (item.kind === "trending" ? "▲ " : "") + item.headline;
    const detail = document.createElement("span");
    detail.className = "meta";
    detail.textContent = [item.team_abbr, item.note || item.detail].filter(Boolean).join(" · ");
    text.append(kind, name, headline, detail);
    action.append(avatar(item), text);
    action.addEventListener("click", () => draftQuestion(item.question));
    card.appendChild(action);

    const href = safeCardHref(item);
    if (href) {
      const link = document.createElement("a");
      link.className = "ask-highlight-link";
      link.href = href;
      link.textContent = cardLinkLabel(item);
      link.setAttribute(
        "aria-label",
        (item.kind === "role_change" ? "Open Comp Orbit for " : "Open profile for ") +
          (item.player_name || "player"),
      );
      card.appendChild(link);
    }
    list.appendChild(card);
  });
  root.append(head, list);
  root.hidden = false;
}

function init() {
  const root = document.querySelector("[data-ask-highlights]");
  if (!root) {
    return;
  }
  seasonFetch("/api/ask/highlights")
    .then((response) => (response.ok ? response.json() : null))
    .then((payload) => renderHighlights(root, payload))
    .catch(() => {
      root.classList.remove("is-loading");
      root.hidden = true;
    });
}

if (typeof document !== "undefined") {
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
}
