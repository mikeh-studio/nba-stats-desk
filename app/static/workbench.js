import {createAskAccount} from "./ask_account.js";
import { playerSearchHref, seasonFetch, withSeason } from "./season.js";
function escHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export {
  TRACKING_KEY, TRACKING_VERSION, TRACKING_CAP, normalizeTrackedPayload,
  parseTrackedPayload, serializeTrackedPayload, loadTrackedPlayers,
  saveTrackedPlayers, addTrackedPlayer, removeTrackedPlayer,
} from "./following.js";

export function buildCompareHref(playerAId, playerBId, window, focus = "balanced") {
  return `/compare?player_a_id=${playerAId}&player_b_id=${playerBId}&window=${encodeURIComponent(window)}&focus=${encodeURIComponent(focus)}`;
}

export function formatTimeAgo(value) {
  if (!value) {
    return "unavailable";
  }
  const parsed = Date.parse(value);
  if (!Number.isFinite(parsed)) {
    return String(value);
  }
  const seconds = Math.max(0, Math.floor((Date.now() - parsed) / 1000));
  if (seconds < 60) {
    return "just now";
  }
  if (seconds < 3600) {
    const minutes = Math.floor(seconds / 60);
    return `${minutes} minute${minutes === 1 ? "" : "s"} ago`;
  }
  if (seconds < 86400) {
    const hours = Math.floor(seconds / 3600);
    return `${hours} hour${hours === 1 ? "" : "s"} ago`;
  }
  const days = Math.floor(seconds / 86400);
  return `${days} day${days === 1 ? "" : "s"} ago`;
}

export function formatSeasonCoverage(coverage) {
  if (!coverage || typeof coverage !== "object") {
    return "";
  }
  const season = String(coverage.season || "").trim();
  if (!season) {
    return "";
  }
  if (coverage.is_full_season === true) {
    return `${season} full season`;
  }
  const seasonTypes = Array.isArray(coverage.season_types)
    ? coverage.season_types.filter(Boolean)
    : [];
  if (seasonTypes.length > 0) {
    return `${season} ${seasonTypes.join(" + ")}`;
  }
  return `${season} season`;
}

export function formatHealthStatusText(payload, format = "default") {
  const status = payload?.status || "unavailable";
  const lastRefresh = payload?.last_successful_finished_at_utc || "";
  const includeCoverage = format === "season-coverage";
  const coverage = includeCoverage ? formatSeasonCoverage(payload?.season_coverage) : "";

  let text = "Data status unavailable";
  if (status === "partially_updated") {
    text = "Partially updated — check data sources";
  } else if (status === "historical") {
    text = "Historical season archive";
  } else if (status === "offseason") {
    text = "Offseason — waiting for regular-season games";
  } else if (status === "awaiting_refresh") {
    text = "Regular season started — awaiting first refresh";
  } else if (status === "stale") {
    text = "Data update overdue";
  } else if (includeCoverage && lastRefresh) {
    text = `Last refresh ${formatTimeAgo(lastRefresh)}`;
  } else if (status === "fresh") {
    text = "Data fresh";
  } else if (lastRefresh) {
    text = `Last refresh ${formatTimeAgo(lastRefresh)}`;
  }

  return coverage ? `${text} - ${coverage}` : text;
}

function formatPublicationDate(value, includeTime = false) {
  if (!value) return "unknown";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "unknown";
  return new Intl.DateTimeFormat("en-US", {
    dateStyle: "medium", timeStyle: includeTime ? "short" : undefined, timeZone: "UTC",
  }).format(date) + (includeTime ? " UTC" : "");
}

export function formatAssetHealthText(asset) {
  const state = {
    historical: "Historical archive", fresh: "Current", stale: "Update overdue", offseason: "Offseason archive",
    awaiting_refresh: "Awaiting first refresh", missing: "No publication recorded",
    unavailable: "Status unavailable", refresh_failed: "Refresh failed",
  }[asset?.status] || "Status unknown";
  const retained = asset?.serving_previous_version ? " — serving previous version" : "";
  const published = `Last successful refresh: ${formatPublicationDate(asset?.last_successful_finished_at_utc, true)}`;
  const source = `Latest source data: ${formatPublicationDate(asset?.latest_source_date)}`;
  return `${asset?.label || "Data"}: ${state}${retained}. ${published}. ${source}.`;
}

function formatSeasonCoverageTitle(coverage) {
  if (!coverage || typeof coverage !== "object") {
    return "";
  }
  const dates = [coverage.first_game_date, coverage.latest_game_date].filter(Boolean);
  const gameCount = Number(coverage.game_count);
  const gameText = Number.isFinite(gameCount) && gameCount > 0 ? `${gameCount} games` : "";
  const dateText = dates.join(" to ");
  return [dateText, gameText].filter(Boolean).join(" - ");
}

function renderHealthStatus(node, payload) {
  const status = payload?.status || "unavailable";
  const lastRefresh = payload?.last_successful_finished_at_utc || "";
  node.classList.toggle("loading", false);
  node.dataset.healthState = status;
  const title = [
    lastRefresh,
    formatSeasonCoverageTitle(payload?.season_coverage),
  ].filter(Boolean);
  if (title.length > 0) {
    node.title = title.join(" | ");
  }
  node.textContent = formatHealthStatusText(payload, node.dataset.healthFormat);
}

let healthStatusStarted = false;

async function setupHealthStatus() {
  if (document.querySelector("#player-content")) {
    const disclosure = document.querySelector("details[data-publication-health]");
    if (disclosure && !disclosure.open) {
      disclosure.addEventListener("toggle", setupHealthStatus, { once: true });
      return;
    }
  }
  if (healthStatusStarted) {
    return;
  }
  healthStatusStarted = true;
  const nodes = Array.from(document.querySelectorAll("[data-health-status]"));
  if (nodes.length === 0) {
    return;
  }
  nodes.forEach((node) => {
    node.classList.add("loading");
  });
  try {
    const response = await seasonFetch("/api/health", { cache: "default" });
    if (!response.ok) {
      throw new Error("health unavailable");
    }
    const payload = await response.json();
    nodes.forEach((node) => renderHealthStatus(node, payload));
    document.querySelectorAll("[data-publication-health]").forEach((panel) => {
      const seasonNode = panel.querySelector("[data-health-season]");
      seasonNode.textContent = payload.season_phase === "historical"
        ? `Archived ${payload.season} season. Missing source data remains unavailable; no daily updates are expected.`
        : payload.season_phase === "offseason"
        ? `No new data is expected until the regular season starts on ${formatPublicationDate(payload.next_regular_season_start)}. Preseason and Summer League are excluded.`
        : `Showing season ${payload.season}. Freshness tracks publication time and source data separately.`;
      const list = panel.querySelector("[data-health-assets]");
      list.replaceChildren();
      Object.values(payload.assets || {}).forEach((asset) => {
        const item = document.createElement("li");
        item.textContent = formatAssetHealthText(asset);
        list.appendChild(item);
      });
    });
  } catch {
    nodes.forEach((node) => {
      node.classList.toggle("loading", false);
      node.dataset.healthState = "unavailable";
      node.textContent = "Data status unavailable";
    });
  }
}

function renderHeadshot(player) {
  const initials = escHtml(player.player_initials || "NBA");
  const imageMarkup = player.headshot_url
    ? `<img src="${escHtml(player.headshot_url)}" alt="" loading="lazy" onerror="this.hidden=true; this.nextElementSibling.hidden=false;" />`
    : "";
  const fallbackHidden = player.headshot_url ? " hidden" : "";
  return `
    <div class="player-avatar" aria-hidden="true">
      ${imageMarkup}
      <span class="player-avatar-fallback"${fallbackHidden}>${initials}</span>
    </div>
  `;
}

function setupCompareSearch() {
  document.querySelectorAll("[data-compare-search-form]").forEach((formNode) => {
    if (!(formNode instanceof HTMLFormElement)) {
      return;
    }
    formNode.addEventListener("submit", async (event) => {
      event.preventDefault();
      const playerAId = Number(formNode.dataset.playerAId);
      const input = formNode.querySelector('input[name="q"]');
      const windowSelect = formNode.querySelector('select[name="window"]');
      const focusSelect = formNode.querySelector('select[name="focus"]');
      const message = formNode.querySelector("[data-compare-search-message]");
      if (
        !Number.isInteger(playerAId) ||
        !(input instanceof HTMLInputElement) ||
        !(windowSelect instanceof HTMLSelectElement) ||
        !(focusSelect instanceof HTMLSelectElement) ||
        !(message instanceof HTMLElement)
      ) {
        return;
      }
      const query = input.value.trim();
      if (!query) {
        return;
      }
      message.textContent = "";
      try {
        const response = await seasonFetch(`/api/players/search?q=${encodeURIComponent(query)}`);
        const data = await response.json();
        if (!response.ok) {
          message.textContent = data.detail || "Search failed";
          return;
        }
        if (!data.items || data.items.length === 0) {
          message.textContent = "No results found";
          return;
        }
        const playerBId = data.items[0].player_id;
        globalThis.location.href = withSeason(buildCompareHref(
          playerAId,
          playerBId,
          windowSelect.value,
          focusSelect.value
        ));
      } catch {
        message.textContent = "Search failed";
      }
    });
  });
}

async function doComparePlayerASearch(query, resultsEl) {
  try {
    const resp = await seasonFetch(`/api/players/search?q=${encodeURIComponent(query)}`);
    if (!resp.ok) return;
    const data = await resp.json();
    if (!data.items || data.items.length === 0) {
      resultsEl.innerHTML = '<div class="viz-search-result"><span class="meta">No results</span></div>';
      resultsEl.hidden = false;
      return;
    }
    resultsEl.innerHTML = data.items
      .map(
        (p) =>
          `<button class="viz-search-result" data-player-id="${escHtml(p.player_id)}">
            ${escHtml(p.player_name)}
            <span class="meta">${escHtml(p.latest_season)}</span>
          </button>`
      )
      .join("");
    resultsEl.hidden = false;
    resultsEl.querySelectorAll(".viz-search-result[data-player-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        globalThis.location.href = withSeason(`/compare?player_a_id=${btn.dataset.playerId}`);
      });
    });
  } catch {
    /* swallow */
  }
}

function setupComparePlayerASearch() {
  const input = document.querySelector("[data-compare-player-a-search]");
  const resultsEl = document.getElementById("compare-player-a-results");
  if (!input || !resultsEl) return;

  let searchTimeout = null;

  input.addEventListener("input", () => {
    clearTimeout(searchTimeout);
    const q = input.value.trim();
    if (q.length < 2) { resultsEl.hidden = true; return; }
    searchTimeout = setTimeout(() => doComparePlayerASearch(q, resultsEl), 280);
  });

  input.addEventListener("keydown", (e) => {
    if (e.key === "Escape") resultsEl.hidden = true;
  });

  document.addEventListener("click", (e) => {
    if (!e.target.closest(".compare-pa-search-row")) resultsEl.hidden = true;
  });
}

function renderPlayerSearchResult(player) {
  const rank = player.overall_rank ? `Rank #${escHtml(player.overall_rank)}` : "Qualified";
  const team = player.latest_team_abbr || "NBA";
  const games = player.games_sampled ? `${player.games_sampled} games` : "5+ games";
  return `
    <button class="player-search-result" type="button" data-player-id="${escHtml(player.player_id)}" data-profile-url="${escHtml(playerSearchHref(player))}">
      ${renderHeadshot(player)}
      <span>
        <strong>${escHtml(player.player_name)}</strong>
        <span class="meta">${escHtml(team)} · ${escHtml(games)}</span>
      </span>
      <span class="status">${rank}</span>
    </button>
  `;
}

async function runQualifiedPlayerSearch(formNode, query, { navigateFirst = false } = {}) {
  const resultsEl = formNode.querySelector("[data-player-search-results]");
  if (!(resultsEl instanceof HTMLElement)) {
    return;
  }
  try {
    const response = await seasonFetch(`/api/players/search?q=${encodeURIComponent(query)}`);
    const data = await response.json();
    if (!response.ok) {
      resultsEl.innerHTML = `<div class="empty-state"><strong>${escHtml(data.detail || "Search failed")}</strong></div>`;
      resultsEl.hidden = false;
      return;
    }
    const items = Array.isArray(data.items) ? data.items : [];
    if (navigateFirst && items[0]) {
      globalThis.location.href = playerSearchHref(items[0]);
      return;
    }
    if (items.length === 0) {
      resultsEl.innerHTML = '<div class="empty-state"><strong>No qualified players found.</strong></div>';
      resultsEl.hidden = false;
      return;
    }
    resultsEl.innerHTML = items.map(renderPlayerSearchResult).join("");
    resultsEl.hidden = false;
    resultsEl.querySelectorAll("[data-player-id]").forEach((button) => {
      button.addEventListener("click", () => {
        globalThis.location.href = button.dataset.profileUrl;
      });
    });
  } catch {
    resultsEl.innerHTML = '<div class="empty-state"><strong>Search failed.</strong></div>';
    resultsEl.hidden = false;
  }
}

let searchDismissInitialized = false;
function setupQualifiedPlayerSearch() {
  document.querySelectorAll("[data-player-search-form]").forEach((formNode) => {
    if (!(formNode instanceof HTMLFormElement)) {
      return;
    }
    const input = formNode.querySelector("[data-player-search-input]");
    const resultsEl = formNode.querySelector("[data-player-search-results]");
    if (!(input instanceof HTMLInputElement) || !(resultsEl instanceof HTMLElement)) {
      return;
    }
    if (formNode.dataset.searchInitialized) return;
    formNode.dataset.searchInitialized = "true";
    let searchTimeout = null;
    input.addEventListener("input", () => {
      clearTimeout(searchTimeout);
      const query = input.value.trim();
      if (query.length < 2) {
        resultsEl.hidden = true;
        return;
      }
      searchTimeout = setTimeout(() => runQualifiedPlayerSearch(formNode, query), 220);
    });
    input.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        resultsEl.hidden = true;
      }
    });
    formNode.addEventListener("submit", (event) => {
      event.preventDefault();
      const query = input.value.trim();
      if (query) {
        runQualifiedPlayerSearch(formNode, query, { navigateFirst: true });
      }
    });
  });

  if (searchDismissInitialized) return;
  searchDismissInitialized = true;
  document.addEventListener("click", (event) => {
    const target = event.target;
    if (target instanceof Element && target.closest("[data-player-search-form]")) {
      return;
    }
    document.querySelectorAll("[data-player-search-results]").forEach((resultsEl) => {
      if (resultsEl instanceof HTMLElement) {
        resultsEl.hidden = true;
      }
    });
  });
}

function setupTabs() {
  document.querySelectorAll("[data-tab-group]").forEach((group) => {
    const buttons = Array.from(group.querySelectorAll("[data-tab-target]"));
    const panels = Array.from(group.querySelectorAll("[data-tab-panel]"));
    const activate = (targetName) => {
      buttons.forEach((button) => {
        const isActive = button.dataset.tabTarget === targetName;
        button.classList.toggle("is-active", isActive);
        button.setAttribute("aria-selected", isActive ? "true" : "false");
      });
      panels.forEach((panel) => {
        const isActive = panel.dataset.tabPanel === targetName;
        panel.classList.toggle("is-active", isActive);
        panel.hidden = !isActive;
      });
    };
    buttons.forEach((button) => {
      button.addEventListener("click", () => activate(button.dataset.tabTarget));
    });
  });
}

const TREND_STATS = {
  pts: { label: "PTS" },
  reb: { label: "REB" },
  ast: { label: "AST" },
  stl: { label: "STL" },
  blk: { label: "BLK" },
  tov: { label: "TOV" },
  min: { label: "MIN" },
};

function formatChartNumber(value) {
  if (!Number.isFinite(value)) {
    return "";
  }
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

function buildTrendTooltip(point, stat, baselineValue, width, baselineLabel) {
  const tooltipWidth = point.matchup ? 208 : 154;
  const tooltipHeight = baselineValue === null ? 42 : 56;
  const x = Math.min(width - tooltipWidth - 8, Math.max(8, point.x - tooltipWidth / 2));
  const y = point.y - tooltipHeight - 12 < 8 ? point.y + 14 : point.y - tooltipHeight - 12;
  const baselineText =
    baselineValue === null
      ? ""
      : `<text class="trend-tooltip-text" x="${x + 10}" y="${y + 47}">${baselineLabel} ${formatChartNumber(baselineValue)}</text>`;
  return `
    <g class="trend-tooltip">
      <rect class="trend-tooltip-box" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${tooltipWidth}" height="${tooltipHeight}" rx="8" />
      <text class="trend-tooltip-text" x="${x + 10}" y="${y + 18}">${escHtml(point.date)}${point.matchup ? " · " + escHtml(point.matchup) : ""}</text>
      <text class="trend-tooltip-text" x="${x + 10}" y="${y + 33}">${escHtml(stat.label)} ${formatChartNumber(point.value)}</text>
      ${baselineText}
    </g>
  `;
}

function buildTrendSvg(games, statKey, baselines = {}, seasonTrend = false) {
  const stat = TREND_STATS[statKey] || TREND_STATS.pts;
  const baselineLabel = seasonTrend ? "Season average" : "League average";
  const rawBaseline = baselines[statKey]?.value;
  const baselineValue = rawBaseline == null ? NaN : Number(rawBaseline);
  const hasBaseline = Number.isFinite(baselineValue);
  const values = games
    .map((game, index) => ({
      index,
      date: game.game_date,
      value: game[statKey] == null ? NaN : Number(game[statKey]),
      matchup: game.matchup,
    }))
    .filter((point) => Number.isFinite(point.value));
  if (values.length === 0) {
    return '<div class="empty-state"><strong>No trend data available.</strong></div>';
  }

  const width = 720;
  const height = 250;
  const pad = { top: 26, right: 28, bottom: 46, left: 46 };
  const innerWidth = width - pad.left - pad.right;
  const innerHeight = height - pad.top - pad.bottom;
  const maxValue = Math.max(
    ...values.map((point) => point.value),
    hasBaseline ? baselineValue : 0,
    1
  );
  const yMax = Math.max(1, Math.ceil(maxValue * 1.15));
  const bottom = pad.top + innerHeight;
  const firstDay = Date.parse(values[0].date);
  const daySpan = Date.parse(values[values.length - 1].date) - firstDay;
  const points = values.map((point, index) => {
    const x =
      values.length === 1
        ? pad.left + innerWidth / 2
        : pad.left + (seasonTrend && daySpan > 0
          ? (Date.parse(point.date) - firstDay) / daySpan
          : index / (values.length - 1)) * innerWidth;
    const y = bottom - (point.value / yMax) * innerHeight;
    return { ...point, x, y };
  });
  const linePoints = points.map((point) => `${point.x.toFixed(1)},${point.y.toFixed(1)}`).join(" ");
  const areaPoints = `${pad.left},${bottom} ${linePoints} ${points[points.length - 1].x.toFixed(1)},${bottom}`;
  const baselineY = hasBaseline
    ? bottom - (baselineValue / yMax) * innerHeight
    : null;
  const legend = hasBaseline
    ? `<div class="trend-legend">${baselineLabel} <strong>${baselineValue.toFixed(1)} ${stat.label}</strong></div>`
    : "";
  const baselineMarkup = hasBaseline
    ? `
      <line class="trend-baseline" x1="${pad.left}" y1="${baselineY.toFixed(1)}" x2="${width - pad.right}" y2="${baselineY.toFixed(1)}" />
    `
    : "";
  const gridStep = Math.ceil(yMax / 4);
  const grid = Array.from({ length: Math.floor(yMax / gridStep) + 1 }, (_, i) => i * gridStep)
    .map((label) => {
      const y = bottom - (label / yMax) * innerHeight;
      return `
        <line x1="${pad.left}" y1="${y.toFixed(1)}" x2="${width - pad.right}" y2="${y.toFixed(1)}" stroke="rgba(255,255,255,0.08)" />
        <text class="trend-axis" x="12" y="${(y + 4).toFixed(1)}">${label}</text>
      `;
    })
    .join("");
  const dots = points
    .map(
      (point) => `
        <g class="trend-point" tabindex="0" aria-label="${escHtml(point.date)} ${escHtml(stat.label)} ${formatChartNumber(point.value)}">
          <circle class="trend-dot" cx="${point.x.toFixed(1)}" cy="${point.y.toFixed(1)}" r="5" />
          ${buildTrendTooltip(point, stat, !seasonTrend && hasBaseline ? baselineValue : null, width, baselineLabel)}
        </g>
      `
    )
    .join("");
  const firstDate = values[0]?.date || "";
  const lastDate = values[values.length - 1]?.date || "";

  return `
    ${legend}
    <svg role="img" aria-label="${escHtml(stat.label)} game trend" viewBox="0 0 ${width} ${height}">
      ${grid}
      <polygon class="trend-area" points="${areaPoints}" />
      ${baselineMarkup}
      <polyline class="trend-line" points="${linePoints}" />
      ${dots}
      <text class="trend-label" x="${pad.left}" y="${height - 16}">${escHtml(firstDate)}</text>
      <text class="trend-label" text-anchor="end" x="${width - pad.right}" y="${height - 16}">${escHtml(lastDate)}</text>
      <text class="trend-label" text-anchor="middle" x="${width / 2}" y="18">${escHtml(stat.label)}</text>
    </svg>
  `;
}

function setupPlayerTrendCharts() {
  document.querySelectorAll("[data-player-trend-chart]").forEach((chart) => {
    if (!(chart instanceof HTMLElement) || chart.dataset.trendReady) {
      return;
    }
    chart.dataset.trendReady = "true";
    const dataNode = chart.querySelector("[data-trend-data]");
    const baselineNode = chart.querySelector("[data-baseline-data]");
    let games = [];
    let baselines = {};
    try {
      games = JSON.parse(dataNode?.textContent || "[]");
    } catch {
      games = [];
    }
    try {
      baselines = JSON.parse(baselineNode?.textContent || "{}");
    } catch {
      baselines = {};
    }
    const group = chart.closest("[data-tab-group], article") || document;
    const controls = group.querySelector("[data-player-trend-controls]");
    const render = (statKey) => {
      chart.innerHTML = buildTrendSvg(games, statKey, baselines, chart.hasAttribute("data-season-trend"));
    };
    if (controls) {
      controls.querySelectorAll("[data-stat-key]").forEach((button) => {
        button.addEventListener("click", () => {
          controls.querySelectorAll("[data-stat-key]").forEach((item) => {
            item.classList.toggle("is-active", item === button);
            item.setAttribute("aria-pressed", String(item === button));
          });
          render(button.dataset.statKey || "pts");
        });
      });
    }
    render("pts");
  });
}

export function initPlayerContent() {
  setupQualifiedPlayerSearch();
  setupTabs();
  setupPlayerTrendCharts();
}

function setupPlayerLinkPrefetch() {
  if (!document.body.hasAttribute("data-player-prefetch") || navigator.connection?.saveData) return;
  const selector = "[data-player-search-results] [data-profile-url], a.player-directory-card, [data-comps-list] a";
  let timer, target, lastUrl, lastStart = 0, pending = false;
  function enter(event) {
    const link = event.target.closest?.(selector);
    if (!link || link === target || event.pointerType === "touch") return;
    clearTimeout(timer);
    target = link;
    timer = setTimeout(async () => {
      const url = new URL(link.dataset.profileUrl || link.href, location.href);
      if (pending || url.origin !== location.origin || !/^\/players\/\d+$/.test(url.pathname)) return;
      url.pathname += "/content";
      if (lastUrl === url.href && performance.now() - lastStart < 5000) return;
      pending = true;
      lastUrl = url.href;
      lastStart = performance.now();
      try {
        // Share server-side validation with navigation. The destination still
        // checks current eligibility before rendering any player facts.
        await fetch(url, { headers: { "X-Player-Prefetch": "1" }, cache: "no-store", signal: AbortSignal.timeout(10000) });
      } catch { /* A normal navigation can retry. */ }
      finally { pending = false; }
    }, event.type === "focusin" ? 0 : 100);
  }
  function leave(event) {
    if (target?.contains(event.target) && !target.contains(event.relatedTarget)) {
      clearTimeout(timer);
      target = null;
    }
  }
  document.addEventListener("pointerover", enter);
  document.addEventListener("pointerout", leave);
  document.addEventListener("focusin", enter);
  document.addEventListener("focusout", leave);
}

export function initWorkbench() {
  setupPlayerLinkPrefetch();
  setupHealthStatus();
  if (document.querySelector("[data-following-open]") && !document.querySelector("[data-ask-account]")) {
    createAskAccount().refresh();
  }
  setupCompareSearch();
  setupComparePlayerASearch();
  setupQualifiedPlayerSearch();
  setupTabs();
  setupPlayerTrendCharts();
}

if (typeof document !== "undefined") {
  setupHealthStatus();
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initWorkbench);
  } else {
    initWorkbench();
  }
}
