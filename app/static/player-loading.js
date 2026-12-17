import { initializeMetrics } from "./player-metrics.js";
import { seasonFetch } from "./season.js";
import { initPlayerContent } from "./workbench.js";
const content = document.querySelector("#player-content");
const loading = document.querySelector("#player-loading");
const status = document.querySelector("#player-load-status");
const retry = document.querySelector("#player-load-retry");
const scopedContentUrl = content.dataset.contentUrl;

function initGameLog(pager) {
  const rows = [...pager.closest("article").querySelectorAll("tbody tr")];
  const size = pager.querySelector("[data-page-size]");
  const range = pager.querySelector("[data-page-range]");
  const previous = pager.querySelector("[data-prev-page]");
  const next = pager.querySelector("[data-next-page]");
  let page = 0;
  function render() {
    const count = Number(size.value);
    const start = page * count;
    const end = Math.min(start + count, rows.length);
    rows.forEach((row, index) => { row.hidden = index < start || index >= end; });
    range.textContent = `${start + 1}–${end} of ${rows.length} games`;
    previous.disabled = page === 0;
    next.disabled = end === rows.length;
  }
  previous.addEventListener("click", () => { page--; render(); });
  next.addEventListener("click", () => { page++; render(); });
  size.addEventListener("change", () => { page = 0; render(); });
  render();
  pager.hidden = false;
}

function fetchBio(playerId, season) {
  return fetch(`/api/players/${playerId}/bio?${new URLSearchParams({ season })}`, {
    signal: AbortSignal.timeout(30000),
  }).catch(() => null);
}

function fetchMatches(playerId, season) {
  const params = new URLSearchParams({ season });
  return fetch(`/api/players/${playerId}/matches?${params}`, {
    signal: AbortSignal.timeout(30000),
  }).catch(() => null);
}

async function loadBio(panel, pending) {
  const { playerId, season } = panel.dataset;
  const status = panel.querySelector("[data-bio-status]");
  try {
    const response = await (pending || fetchBio(playerId, season));
    if (!response?.ok) throw new Error("Bio unavailable");
    const bio = await response.json();
    if (String(bio.player_id) !== playerId) throw new Error("Unexpected player");
    for (const field of panel.querySelectorAll("[data-bio-field]")) {
      field.textContent = bio[field.dataset.bioField] ?? "—";
    }
    panel.querySelector("dl").hidden = false;
    status.hidden = true;
  } catch {
    status.textContent = "NBA bio unavailable.";
  }
}

function matchCard(match) {
  const item = document.createElement("li");
  const portrait = document.createElement("div");
  portrait.className = "player-avatar";
  portrait.setAttribute("aria-hidden", "true");
  const initials = document.createElement("span");
  initials.className = "player-avatar-fallback";
  initials.textContent = match.player_initials || "";
  if (match.headshot_url) {
    const image = document.createElement("img");
    image.alt = "";
    image.hidden = true;
    image.onload = () => { image.hidden = false; };
    image.src = match.headshot_url;
    portrait.append(image);
  }
  portrait.append(initials);
  const body = document.createElement("div");
  const name = document.createElement("a");
  name.href = `/players/${encodeURIComponent(match.player_id)}`;
  name.textContent = match.player_name;
  body.append(name);
  for (const text of [match.team_abbr,
    match.shared_traits?.length && "Similar in " + match.shared_traits.slice(0, 2).join(" and "),
    match.contrasting_traits?.length && "Differs in " + match.contrasting_traits.slice(0, 2).join(" and "),
  ]) {
    if (!text) continue;
    const line = document.createElement("span");
    line.textContent = text;
    body.append(line);
  }
  item.append(portrait, body);
  return item;
}

async function loadSimilarPlayers(panel, pending) {
  const { playerId, season, previousSeason } = panel.dataset;
  const status = panel.querySelector("[data-comps-status]");
  const list = panel.querySelector("[data-comps-list]");
  const retry = panel.querySelector("[data-comps-retry]");
  retry.hidden = true;
  status.textContent = "Loading player comparisons…";
  try {
    for (const modelSeason of [season, previousSeason].filter(Boolean)) {
      const response = await ((modelSeason === season && pending) || fetchMatches(playerId, modelSeason));
      if (!response?.ok) throw new Error("Similarity service unavailable");
      const result = await response.json();
      if (String(result.player_id) !== playerId || !Array.isArray(result.neighbors)) {
        throw new Error("Invalid similarity response");
      }
      if (!result.neighbors.length) continue;

      list.replaceChildren(...result.neighbors.map(matchCard));
      list.hidden = false;
      const model = result.is_legacy_profile ? "statistical profile (legacy model)" : "playing-style model";
      status.textContent = modelSeason === season
        ? `${season} · ${model}`
        : `No ${season} matches available. Showing ${modelSeason} · ${model}.`;
      return;
    }
    status.textContent = `No player comparisons available for ${[season, previousSeason].filter(Boolean).join(" or ")}.`;
  } catch {
    status.textContent = "Player matches could not be loaded.";
    retry.hidden = false;
    retry.onclick = () => loadSimilarPlayers(panel);
  }
}

async function load() {
  retry.hidden = true;
  content.setAttribute("aria-busy", "true");
  status.textContent = scopedContentUrl
    ? "Loading published player evidence…"
    : "Loading profile, game logs, and statistical context…";
  const controller = new AbortController();
  const { playerId, prefetchSeason } = content.dataset;
  const timeout = setTimeout(() => controller.abort(), scopedContentUrl || prefetchSeason ? 90000 : 45000);
  const bioRead = prefetchSeason && fetchBio(playerId, prefetchSeason);
  const matchesRead = prefetchSeason && fetchMatches(playerId, prefetchSeason);
  try {
    const options = { signal: controller.signal };
    const response = scopedContentUrl
      ? await fetch(scopedContentUrl, options)
      : await seasonFetch(`/players/${content.dataset.playerId}/content`, options);
    if (!response.ok) {
      if (scopedContentUrl) {
        status.textContent = "Profile unavailable for this scope. The requested evidence could not be loaded from this publication.";
        retry.hidden = response.status === 404;
        return;
      }
      if (response.status === 404) {
        status.textContent = "Player not found for this season. Search for another player.";
        return;
      }
      throw new Error("Profile could not be loaded. Please try again.");
    }
    const html = await response.text();
    // Only our same-origin, Jinja-escaped profile fragment is inserted here.
    content.innerHTML = html;
    content.querySelectorAll("script[type='module']").forEach(script => script.remove());
    initPlayerContent();
    initializeMetrics(document.querySelector("[data-metric-explorer]"));
    const pager = content.querySelector("[data-game-log-pager]");
    if (pager) initGameLog(pager);
    const bio = content.querySelector("[data-player-bio]");
    if (bio) void loadBio(bio, bio.dataset.season === prefetchSeason && bioRead);
    const comps = content.querySelector("[data-profile-comps]");
    if (comps) void loadSimilarPlayers(comps, comps.dataset.season === prefetchSeason && matchesRead);
    document.title = content.querySelector("h1")?.textContent || "Player profile";
    loading.hidden = true;
    const research = content.querySelector("[data-lazy-research]");
    research?.addEventListener("toggle", async () => {
      if (!research.open) return;
      try {
        const { initialize } = await import("./research.js");
        await initialize(research.querySelector("[data-research-root]"));
      } catch {
        research.querySelector("[data-research-status]").textContent = "Research could not load. Reload the page to retry.";
      }
    });
  } catch (error) {
    status.textContent = error.name === "AbortError" ? "The data connection is taking too long. Please try again." : "Profile could not be loaded. Please try again.";
    retry.hidden = false;
  } finally {
    clearTimeout(timeout);
    content.setAttribute("aria-busy", "false");
  }
}
retry.addEventListener("click", load);
load();
