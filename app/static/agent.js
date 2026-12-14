import {bindGameInspection, mountReportControls, reportCharts, reportContext, reportHighlights, reportLog} from "./ask_reports.js";
import {bindComparisonPlots} from "./comparison_plot_ui.js";
import {semanticTable, semanticText, semanticChart, metricName, metricHelp, scopeLabel, displayDate} from "./semantic_presentation.js";
import {
  followupFitsReport,
  isFollowupReport,
} from "./ask_followup.js";
import {withholdKnownInvalid, withheldClaimPayload} from "./ask_claim_rollout.js";
import {bindRenderedClaims} from "./ask_claim_bindings.js";
import {gamePerformance, hasMeaningfulTrend, renderGamePerformance} from "./ask_game_report.js";
import {renderAskSources} from "./ask_sources.js";
import { DEFAULT_SEASON, seasonFetch, selectedSeason } from "./season.js";
import {
  askAvatarMarkup,
  askProfileHref,
  comparisonPresentation,
  comparisonAnswer,
  comparisonAssumptions,
  comparisonProfiles,
  comparisonTables,
  publicationPlayerProfile,
} from "./ask_comparison.js";
import {
  normalizeTabs,
  openTab,
  closeTab,
  matchesSession,
  chatTabLabel,
} from "./ask_sessions.js";
import {
  dateLabel,
  overviewPresentation,
  opponentSplitsPresentation,
  overviewMetricsTable,
  overviewTakeaways,
  metricAbbreviation,
  bindMetricHelp,
  ordinal,
} from "./ask_presentation.js";
import {bindMetricDrawer, clearMetricDrawer} from "./metric_drawer.js";
import {createAskAccount} from "./ask_account.js";
import {canSaveQuestion, createSavedView, savedSnapshot} from "./ask_saved.js";
function escHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

const HISTORY_STORAGE_KEY =
  selectedSeason() === DEFAULT_SEASON
    ? "askChatHistory:v1"
    : `askChatHistory:v1:${selectedSeason()}`;
const HISTORY_CONVERSATION_CAP = 25;
const TABS_STORAGE_KEY = `askOpenTabs:v1:${selectedSeason()}`;
let tabState = normalizeTabs();
let historyVisible = false;
let historyQuery = "";
let historyOffset = 0;
let historyGeneration = 0;
let historyHasMore = false;
let viewedPayload = null;
let navigationGeneration = 0;
let workspaceGeneration = 0;
let statusHideTimer = null;
let account = null;
let savedView = null;

function allowsGuestStorage() {
  return !account || account.allowsGuestStorage();
}
function storageNotice(message) {
  const el = document.querySelector("[data-storage-notice]");
  if (el) {
    el.textContent = message;
    el.hidden = !message;
  }
}
function saveTabs() {
  if (!allowsGuestStorage()) return;
  try {
    storageProvider()?.setItem(TABS_STORAGE_KEY, JSON.stringify(tabState));
  } catch {
    storageNotice(
      "Your tabs or drafts could not be saved. Keep this page open to retain this session.",
    );
  }
}
function resizeQuestionInputs() {
  for (const field of document.querySelectorAll("[data-agent-question]")) {
    if (!field.getClientRects().length) continue;
    field.style.height = "36px";
    field.style.height = field.value
      ? Math.max(36, field.scrollHeight) + "px"
      : "36px";
  }
}

function rememberDraft() {
  resizeQuestionInputs();
  const key = activeConversationId || "new";
  tabState.drafts[key] = {
    ...tabState.drafts[key],
    settings: currentAskSettings(),
    question: document.querySelector("[data-agent-question]")?.value || "",
  };
  saveTabs();
}
function restoreDraft() {
  const redirect = document.querySelector("[data-followup-redirect]");
  if (redirect) redirect.hidden = true;
  const draft = tabState.drafts[activeConversationId || "new"] || {};
  const query = document.querySelector("[data-agent-question]");
  const opening = historyState.conversations.find(
    (conversation) => conversation.id === activeConversationId,
  )?.turns[0];
  if (query) query.value = draft.question ?? "";
  restoreAskSettings(draft.settings || opening);
  resizeQuestionInputs();
}
function customChatTitle(id) {
  return Object.hasOwn(tabState.titles, id) ? tabState.titles[id] : "";
}

async function saveForAccount(id, turn = null) {
  const conversation = historyState.conversations.find(chat => chat.id === id);
  if (!conversation?.turns.length || !account?.isEnabled()) return;
  const generation = workspaceGeneration;
  try {
    const title = turn ? "" : customChatTitle(id);
    const item = await savedSnapshot(conversation, title, turn);
    if (generation === workspaceGeneration) savedView.save(item);
  } catch (error) {
    if (generation === workspaceGeneration) savedView.notice(
      error instanceof DOMException ? "This item couldn’t be prepared for saving." : error.message,
    );
  }
}

function renderSaveQuestion(article, conversationId, turn) {
  if (!article || !turn) return;
  article.dataset.historyRequestId = turn.request_id;
  if (!account?.isEnabled() || !canSaveQuestion(turn) ||
      article.querySelector("[data-save-question]")) return;
  const button = document.createElement("button");
  button.type = "button";
  button.className = "button subtle ask-save-question";
  button.dataset.saveQuestion = "";
  button.textContent = "Save question";
  button.addEventListener("click", () => saveForAccount(conversationId, turn));
  article.querySelector(".agent-turn-question")?.after(button);
}

function renderTabs() {
  const el = document.querySelector("[data-chat-tabs]");
  if (!el) return;
  const ids = tabState.open;
  el.innerHTML =
    ids
      .map((id, index) => {
        const chat = historyState.conversations.find((c) => c.id === id);
        const title = chat?.turns[0]?.question || chat?.title || "New question";
        const shortTitle = customChatTitle(id) || chatTabLabel(chat);
        const active = activeConversationId === id && !historyVisible && !savedView?.isVisible();
        const save = account?.isEnabled() && chat?.turns.length
          ? `<button type="button" data-save-chat="${index}">Save chat</button>` : "";
        return `<div class="chat-tab${active ? " is-active" : ""}"><button type="button" role="tab" aria-controls="chat-analysis" aria-selected="${active}" tabindex="${active ? 0 : -1}" data-chat-id="${escHtml(id)}" title="${escHtml(title)}">${escHtml(shortTitle)}</button><details class="chat-actions" name="ask-tab-actions"><summary aria-label="Options for ${escHtml(shortTitle)}" title="Tab options">⋯</summary><div><button type="button" data-rename-chat="${index}">Rename</button>${save}<button type="button" data-close-chat="${index}">Close tab</button></div></details></div>`;
      })
      .join("") +
    (!activeConversationId && !historyVisible && !savedView?.isVisible()
      ? '<div class="chat-tab is-active"><button type="button" role="tab" aria-controls="chat-analysis" aria-selected="true" tabindex="0">New question</button></div>'
      : "");
  el.querySelectorAll("[data-chat-id]").forEach((button) => {
    button.addEventListener("click", () =>
      restoreConversation(button.dataset.chatId),
    );
    button.addEventListener("keydown", (event) => {
      const buttons = [...el.querySelectorAll("[role=tab]")].filter(
        (b) => b.getClientRects().length,
      );
      const index = buttons.indexOf(button);
      let next;
      if (event.key === "ArrowRight") next = (index + 1) % buttons.length;
      if (event.key === "ArrowLeft")
        next = (index - 1 + buttons.length) % buttons.length;
      if (event.key === "Home") next = 0;
      if (event.key === "End") next = buttons.length - 1;
      if (next !== undefined) {
        event.preventDefault();
        buttons[next]?.focus();
      }
    });
  });
  el.querySelectorAll("[data-rename-chat]").forEach((button) => {
    button.addEventListener("click", () => {
      const id = ids[Number(button.dataset.renameChat)];
      button.closest("details").open = false;
      const dialog = document.querySelector("[data-chat-rename]");
      dialog.dataset.chatId = id;
      const field = dialog.querySelector("input");
      field.value = customChatTitle(id) || chatTabLabel(historyState.conversations.find(c => c.id === id));
      dialog.showModal();
      field.select();
    });
  });
  el.querySelectorAll("[data-close-chat]").forEach((button) =>
    button.addEventListener("click", () =>
      closeConversationTab(ids[Number(button.dataset.closeChat)]),
    ),
  );
  el.querySelectorAll("[data-save-chat]").forEach((button) => {
    button.addEventListener("click", () => {
      const menu = button.closest("details");
      menu.open = false;
      menu.querySelector("summary")?.focus();
      saveForAccount(ids[Number(button.dataset.saveChat)]);
    });
  });
  const more = document.querySelector("[data-chat-more]");
  more?.setAttribute("aria-pressed", String(historyVisible));
  el.querySelectorAll("button").forEach((button) => {
    button.disabled = false;
  });
}
function closeConversationTab(id) {
  rememberDraft();
  tabState = closeTab(tabState, id);
  saveTabs();
  if (activeConversationId === id) {
    if (tabState.active) restoreConversation(tabState.active);
    else startNewChat();
  } else renderTabs();
  document.querySelector('[data-chat-tabs] [aria-selected="true"]')?.focus();
}
function showHistory(show = true, restore = true) {
  const returning = historyVisible && !show;
  if (show) rememberDraft();
  historyVisible = show;
  if (show) savedView?.hide();
  const history = document.querySelector("[data-chat-history]");
  const analysis = document.querySelector("[data-chat-analysis]");
  if (history) history.hidden = !show;
  if (analysis) analysis.hidden = show || Boolean(savedView?.isVisible());
  renderTabs();
  if (show) {
    renderHistoryList();
    loadServerHistory(true);
    document.querySelector("[data-history-search]")?.focus();
  }
  if (returning && restore && activeConversationId) return restoreConversation(activeConversationId);
}

function looksLikeMarkdownTableLine(line) {
  const trimmed = String(line || "").trim();
  return trimmed.includes("|") && trimmed.split("|").length >= 3;
}

function looksLikeMarkdownTableSeparator(line) {
  return /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(
    String(line || ""),
  );
}

function stripMarkdownTables(value) {
  const lines = String(value ?? "").split("\n");
  const kept = [];
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index];
    if (
      looksLikeMarkdownTableLine(line) &&
      looksLikeMarkdownTableSeparator(lines[index + 1] || "")
    ) {
      index += 2;
      while (index < lines.length && looksLikeMarkdownTableLine(lines[index])) {
        index += 1;
      }
      index -= 1;
      continue;
    }
    kept.push(line);
  }
  return kept.join("\n");
}

const BLOCK_LINE_START = /^(?:#{1,4}\s|[-*]\s|\d+[.)]\s|>\s?|-{3,}$|\*{3,}$)/;

// Best-effort repairs for models that cram headings/list items onto a single
// line instead of using newlines. They run per line and only on lines that are
// not already block-level Markdown, so prose the model formatted correctly
// (real headings, list items, rules) is left untouched. Because each line is
// processed in isolation, the `\s` runs here never span an existing newline.
function repairInlineMarkdownLine(line) {
  if (BLOCK_LINE_START.test(line.trim())) return line;
  return line
    .replace(/(\S)[ \t]+(#{2,4})[ \t]+(?=\S)/g, "$1\n\n$2 ")
    .replace(/(\S)[ \t]+(-{3,}|\*{3,})(?=[ \t]|$)/g, "$1\n\n$2")
    .replace(
      /[ \t]+-[ \t]+(?=(?:\*\*)?[A-Za-z0-9][^:\n]{0,42}:|\*\*)/g,
      "\n- ",
    );
}

function normalizeAnswerMarkdown(markdown) {
  let text = String(markdown ?? "")
    .replace(/\r\n?/g, "\n")
    .replace(/\u00a0/g, " ");
  text = stripMarkdownTables(text);
  text = text.split("\n").map(repairInlineMarkdownLine).join("\n");
  return text.replace(/\n{3,}/g, "\n\n").trim();
}

function renderInlineMarkdown(value) {
  const codeSegments = [];
  const withCodePlaceholders = escHtml(value).replace(
    /`([^`]+)`/g,
    (_, code) => {
      const index = codeSegments.length;
      codeSegments.push(`<code>${code}</code>`);
      return `@@CODE${index}@@`;
    },
  );
  return withCodePlaceholders
    .replace(/\[([^\]\n]+)\]\((https:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(
      /@@CODE(\d+)@@/g,
      (match, index) => codeSegments[Number(index)] || match,
    );
}

function renderAnswerMarkdown(markdown) {
  const lines = normalizeAnswerMarkdown(markdown).split("\n");
  const blocks = [];
  let paragraph = [];
  let listType = "";
  let listItems = [];

  function flushParagraph() {
    if (!paragraph.length) return;
    blocks.push(`<p>${renderInlineMarkdown(paragraph.join(" "))}</p>`);
    paragraph = [];
  }

  function flushList() {
    if (!listType || !listItems.length) return;
    blocks.push(
      `<${listType}>${listItems.map((item) => `<li>${item}</li>`).join("")}</${listType}>`,
    );
    listType = "";
    listItems = [];
  }

  function addListItem(type, value) {
    flushParagraph();
    if (listType && listType !== type) flushList();
    listType = type;
    listItems.push(renderInlineMarkdown(value));
  }

  lines.forEach((rawLine) => {
    const line = rawLine.trim();
    if (!line) {
      flushParagraph();
      flushList();
      return;
    }

    const heading = /^(#{1,4})\s+(.+)$/.exec(line);
    if (heading) {
      flushParagraph();
      flushList();
      const level =
        heading[1].length <= 2 ? 3 : Math.min(5, heading[1].length + 1);
      blocks.push(`<h${level}>${renderInlineMarkdown(heading[2])}</h${level}>`);
      return;
    }

    if (/^(-{3,}|\*{3,})$/.test(line)) {
      flushParagraph();
      flushList();
      blocks.push("<hr />");
      return;
    }

    const unorderedItem = /^[-*]\s+(.+)$/.exec(line);
    if (unorderedItem) {
      addListItem("ul", unorderedItem[1]);
      return;
    }

    const orderedItem = /^\d+[.)]\s+(.+)$/.exec(line);
    if (orderedItem) {
      addListItem("ol", orderedItem[1]);
      return;
    }

    flushList();
    paragraph.push(line);
  });

  flushParagraph();
  flushList();
  return blocks.join("") || "<p>No answer returned.</p>";
}

function formatNumber(value) {
  if (!Number.isFinite(value)) {
    return "";
  }
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

function asArray(value) {
  return Array.isArray(value) ? value : [];
}

function referenceTable(table, payload) {
  const row = payload.reference_evidence?.rows?.[0];
  const name = payload.reference_player?.player?.player_name;
  if (
    Number.isInteger(table.reference_row_index) ||
    !row?.eligible ||
    !name ||
    !asArray(table.columns).some((column) => column.key === "gap")
  )
    return table;
  return {
    ...table,
    reference_row_index: asArray(table.rows).length,
    rows: [
      ...asArray(table.rows),
      [
        name,
        row.display_value.toFixed(1),
        String(row.observed_games),
        String(row.valid_games),
        String(row.rank),
        row.percentile == null ? "Unavailable" : row.percentile.toFixed(1),
        "0.0",
      ],
    ],
  };
}

function renderTable(table) {
  // Presentation-only compatibility for saved answers; never change evidence.
  const legacyCoverageLabels = {
    "Both valid/observed": "Games with data — both played",
    "Out valid/observed": "Games with data — teammate reported Out",
  };
  const originalColumns = asArray(table.columns);
  const legacyCoverage = originalColumns.map((column) => Object.hasOwn(legacyCoverageLabels, column.label));
  const columns = originalColumns.map((column, index) => ({
    ...column,
    label: legacyCoverage[index] ? legacyCoverageLabels[column.label] : column.label,
  }));
  const rows = asArray(table.rows);
  const description = table.description || (legacyCoverage.some(Boolean)
    ? "Games with data counts games with all the information needed for a stat, out of all games in that group. Counts can differ by stat. Complete data can still yield an unavailable rate when its denominator is zero."
    : "");
  return `
    <section class="stack${table.presentation === "semantic" ? " semantic-results" : ""}">
      ${table.collapsible ? `<details><summary>${escHtml(table.title || "Table")}</summary>` : `<h3>${escHtml(table.title || "Table")}</h3>`}
      ${table.subtitle ? `<p class="meta result-period">${escHtml(table.subtitle)}</p>` : ""}
      ${table.qualification ? `<p class="meta result-qualification">${escHtml(table.qualification)}</p>` : ""}
      ${table.help ? `<details class="result-help"><summary>About this stat and ranking</summary><p class="meta">${escHtml(table.help)}</p></details>` : ""}
      <div class="table-scroll">
        <table class="data-table compact">
          <thead>
            <tr>${columns.map((column) => `<th scope="col" data-column="${escHtml(column.key || "")}">${escHtml(column.label || column.key)}</th>`).join("")}</tr>
          </thead>
          <tbody>
            ${rows
              .map(
                (row, index) =>
                  `<tr${index === table.reference_row_index ? ' class="reference-player-row"' : ""}>${asArray(
                    row,
                  )
                    .map((value, columnIndex) => {
                      const display = legacyCoverage[columnIndex]
                        ? String(value).replace(/^(\d+)\/(\d+)$/, "$1 of $2")
                        : value;
                      return `<td${table.presentation === "semantic" ? ` data-column="${escHtml(columns[columnIndex]?.key || "")}"` : ""}>${escHtml(display)}</td>`;
                    })
                    .join("")}</tr>`,
              )
              .join("")}
          </tbody>
        </table>
      </div>
      ${description ? `<p class="meta">${escHtml(description)}</p>` : ""}
      ${table.collapsible ? "</details>" : ""}
    </section>
  `;
}

function tooltipMarkup({ x, y, label, meta }, width) {
  const tooltipWidth = Math.min(340, Math.max(160, Math.max(String(label).length, String(meta || "").length) * 6 + 24));
  const tooltipHeight = meta ? 56 : 40;
  const tx = Math.min(
    width - tooltipWidth - 8,
    Math.max(8, x - tooltipWidth / 2),
  );
  const ty = y - tooltipHeight - 12 < 8 ? y + 14 : y - tooltipHeight - 12;
  return `
    <g class="agent-tooltip">
      <rect class="agent-tooltip-box" x="${tx.toFixed(1)}" y="${ty.toFixed(1)}" width="${tooltipWidth}" height="${tooltipHeight}" rx="8" />
      <text class="agent-tooltip-text" x="${tx + 10}" y="${ty + 18}">${escHtml(label)}</text>
      ${meta ? `<text class="agent-tooltip-text" x="${tx + 10}" y="${ty + 36}">${escHtml(meta)}</text>` : ""}
    </g>
  `;
}

function renderLineChart(chart) {
  const compact = chart.overview && window.innerWidth <= 600;
  const width = chart.overview ? (compact ? 480 : 960) : 720;
  const height = chart.overview ? (compact ? 240 : 300) : 250;
  // Reserve space between long tick labels and the first plotted value.
  const pad = {
    top: 26,
    right: compact && chart.percent ? 40 : 26,
    bottom: 46,
    left: chart.overview ? (compact ? 92 : 74) : 46,
  };
  const series = asArray(chart.series).filter(
    (item) => asArray(item.points).length > 0,
  );
  const firstSeries = series[0];
  if (!firstSeries) {
    return '<div class="empty-state"><strong>No chart data.</strong></div>';
  }
  const pointsRaw = asArray(firstSeries.points)
    .filter(
      (point) => point.y !== null && point.y !== "" && point.y !== undefined,
    )
    .map((point, index) => ({
      index,
      xLabel: String(point.x ?? ""),
      yValue: Number(point.y),
      meta: String(point.meta ?? ""),
    }))
    .filter((point) => Number.isFinite(point.yValue));
  if (pointsRaw.length === 0) {
    return '<div class="empty-state"><strong>No chart data.</strong></div>';
  }

  const innerWidth = width - pad.left - pad.right;
  const innerHeight = height - pad.top - pad.bottom;
  const bottom = pad.top + innerHeight;
  const maxValue = Math.max(
    ...pointsRaw.map((point) => point.yValue),
    Number.isFinite(chart.average) ? chart.average : 0,
    1,
  );
  const yMax = Math.max(1, Math.ceil(maxValue * 1.15));
  const yMin = Math.min(
    0,
    Math.floor(Math.min(...pointsRaw.map((point) => point.yValue)) * 1.15),
  );
  const points = pointsRaw.map((point, index) => {
    const x =
      pointsRaw.length === 1
        ? pad.left + innerWidth / 2
        : pad.left + (index / (pointsRaw.length - 1)) * innerWidth;
    const y = bottom - ((point.yValue - yMin) / (yMax - yMin)) * innerHeight;
    return { ...point, x, y };
  });
  const grid = [0, 0.25, 0.5, 0.75, 1]
    .map((ratio) => {
      const y = bottom - ratio * innerHeight;
      return `
        <line x1="${pad.left}" y1="${y.toFixed(1)}" x2="${width - pad.right}" y2="${y.toFixed(1)}" stroke="rgba(255,255,255,0.08)" />
        <text class="agent-axis" x="12" y="${(y + 4).toFixed(1)}">${Number((yMin + (yMax - yMin) * ratio).toFixed(2))}</text>
      `;
    })
    .join("");
  const line = points
    .map((point) => `${point.x.toFixed(1)},${point.y.toFixed(1)}`)
    .join(" ");
  const dots = points
    .map((point) => {
      const unit = chart.percent ? "%" : "";
      const label = `${chart.overview ? metricAbbreviation(firstSeries) : firstSeries.label || firstSeries.key}: ${formatNumber(point.yValue)}${unit}`;
      return `
        <g class="agent-point" tabindex="0" aria-label="${escHtml(point.xLabel)} ${escHtml(label)}">
          <circle class="agent-dot" cx="${point.x.toFixed(1)}" cy="${point.y.toFixed(1)}" r="5" />
          ${chart.overview && points.length <= (compact ? 7 : 16) ? `<text class="agent-bar-value" text-anchor="middle" x="${point.x}" y="${point.y - 12}">${point.yValue.toFixed(1)}${unit}</text>` : ""}
          ${tooltipMarkup({ x: point.x, y: point.y, label, meta: point.meta || point.xLabel }, width)}
        </g>
      `;
    })
    .join("");
  const referenceY =
    bottom - ((chart.average - yMin) / (yMax - yMin)) * innerHeight;
  const reference = Number.isFinite(chart.average)
    ? `<line class="agent-reference" x1="${pad.left}" x2="${width - pad.right}" y1="${referenceY}" y2="${referenceY}" /><text class="agent-reference-label" text-anchor="end" x="${width - pad.right}" y="16">${escHtml(chart.referenceLabel || "Period average")}: ${chart.average.toFixed(1)}${chart.percent ? "%" : ""}</text>`
    : "";
  const labelStride = Math.max(1, Math.ceil(points.length / (compact ? 4 : 6)));
  const monthLabels = chart.overview
    ? points
        .filter((p, index) => index === points.length - 1 || (index % labelStride === 0 && (index === 0 || index <= points.length - 1 - labelStride)))
        .map(
          (p, index) =>
            `<text class="agent-axis agent-date-label" text-anchor="${index === 0 ? "start" : p.index === points.length - 1 ? "end" : "middle"}" x="${p.x}" y="${height - 16}">${escHtml(chart.grain === "daily" ? p.xLabel.slice(5).replace("-", "/") : p.xLabel)}</text>`,
        )
        .join("")
    : `<text class="agent-axis" x="${pad.left}" y="${height - 16}">${escHtml(pointsRaw[0].xLabel)}</text><text class="agent-axis" text-anchor="end" x="${width - pad.right}" y="${height - 16}">${escHtml(pointsRaw[pointsRaw.length - 1].xLabel)}</text>`;
  return `
    <svg role="img" aria-label="${escHtml(chart.title || "Line chart")}" viewBox="0 0 ${width} ${height}">
      ${grid}
      ${reference}
      <polyline class="agent-line" points="${line}" />
      ${dots}
      ${monthLabels}
    </svg>
  `;
}

function wrapChartLabel(label, maxWidth = 160, measureWidth, fontSize = 18) {
  if (!measureWidth) {
    const context = document.createElement("canvas").getContext?.("2d");
    if (context) {
      // Size for the largest axis font, so resizing cannot clip saved charts.
      const family = getComputedStyle(document.body).getPropertyValue("--font-body").trim() || "sans-serif";
      context.font = `${fontSize}px ${family}`;
    }
    measureWidth = context ? (text) => context.measureText(text).width : (text) => Array.from(text).length * fontSize;
  }
  const lines = [];
  let line = "";
  for (const word of String(label ?? "").trim().split(/\s+/)) {
    const candidate = line ? `${line} ${word}` : word;
    if (measureWidth(candidate) <= maxWidth) {
      line = candidate;
      continue;
    }
    if (line) lines.push(line);
    line = "";
    // Keep every character, even in a single unusually long name.
    for (const character of word) {
      if (line && measureWidth(line + character) > maxWidth) {
        lines.push(line);
        line = "";
      }
      line += character;
    }
  }
  if (line || !lines.length) lines.push(line);
  return lines;
}

function chartLabelMarkup(lines, x, centerY, lineHeight) {
  const firstY = centerY + lineHeight / 4 - (lines.length - 1) * lineHeight / 2;
  return `<text class="agent-point-label" text-anchor="end">${lines.map((line, i) => `<tspan x="${x}" y="${firstY + i * lineHeight}">${escHtml(line)}</tspan>`).join(" ")}</text>`;
}

function renderBarChart(chart) {
  const width = 760;
  const points = asArray(chart.series?.[0]?.points)
    .filter((p) => typeof p.y === "number" && Number.isFinite(p.y));
  if (!points.length) return '<div class="empty-state">No chart data.</div>';
  const left = 190;
  const right = 690;
  const top = 28;
  const lineHeight = 22;
  const barHeight = 28;
  const axisHeight = 38;
  let bottom = top;
  const rows = points.map((point) => {
    const lines = wrapChartLabel(point.x, 160, undefined, 18);
    const height = Math.max(58, lines.length * lineHeight + 16);
    const row = { point, lines, y: bottom, height };
    bottom += height;
    return row;
  });
  const height = bottom + axisHeight;
  const minimum = Math.min(0, ...points.map((p) => p.y));
  const maximum = Math.max(0, ...points.map((p) => p.y));
  const span = maximum - minimum || 1;
  const low = minimum < 0 ? minimum - span * 0.1 : 0;
  const high = maximum > 0 ? maximum + span * 0.1 : (minimum < 0 ? 0 : 1);
  const scale = (value) => left + ((value - low) / (high - low)) * (right - left);
  const zero = scale(0);
  const ticks = Array.from({ length: 5 }, (_, i) => low + (high - low) * i / 4);
  return `<svg class="agent-bar-chart" role="img" aria-label="${escHtml(chart.title || "Bar chart")}" viewBox="0 0 ${width} ${height}">
    <text class="agent-axis-title" x="${left}" y="14">${escHtml(chart.y_label || "Value")}</text>
    ${ticks.map((v) => `<line class="agent-grid" x1="${scale(v)}" x2="${scale(v)}" y1="${top}" y2="${bottom}" /><text class="agent-axis" text-anchor="middle" x="${scale(v)}" y="${bottom + 20}">${escHtml(formatNumber(v))}</text>`).join("")}
    <line class="agent-reference" x1="${zero}" x2="${zero}" y1="${top}" y2="${bottom}" />
    ${rows.map(({ point, lines, y, height: rowHeight }) => {
      const centerY = y + rowHeight / 2;
      const x = scale(point.y);
      const value = formatNumber(point.y);
      const detail = [`${point.x}: ${value} ${chart.y_label || ""}`.trim(), point.meta].filter(Boolean).join(" · ");
      return `<g class="agent-point" tabindex="0" aria-label="${escHtml(detail)}">
        <title>${escHtml(detail)}</title>
        <rect x="0" y="${y}" width="${width}" height="${rowHeight}" fill="transparent" />
        ${chartLabelMarkup(lines, left - 16, centerY, lineHeight)}
        <rect class="agent-bar" x="${Math.min(x, zero)}" y="${centerY - barHeight / 2}" width="${Math.abs(x - zero)}" height="${barHeight}" rx="3" />
        <text class="agent-bar-value" text-anchor="${point.y < 0 ? "end" : "start"}" x="${x + (point.y < 0 ? -8 : 8)}" y="${centerY + 5}">${escHtml(value)}</text>
        ${tooltipMarkup({ x, y: centerY - barHeight / 2, label: `${value} ${chart.y_label || ""}`, meta: point.meta || "" }, width)}
      </g>`;
    }).join("")}
  </svg>`;
}

function renderPercentileChart(chart) {
  const width = 720;
  const height = 290;
  const pad = { top: 38, right: 26, bottom: 54, left: 54 };
  const series = asArray(chart.series)[0];
  const points = asArray(series?.points)
    .map((point) => ({
      xLabel: String(point.x ?? ""),
      yValue: Number(point.y),
      meta: String(point.meta ?? ""),
    }))
    .filter((point) => Number.isFinite(point.yValue));
  if (points.length === 0) {
    return '<div class="empty-state"><strong>No chart data.</strong></div>';
  }
  const innerWidth = width - pad.left - pad.right;
  const innerHeight = height - pad.top - pad.bottom;
  const bottom = pad.top + innerHeight;
  // Percentiles always live on a fixed 0-100 scale so bars are comparable.
  const yFor = (value) =>
    bottom - (Math.max(0, Math.min(100, value)) / 100) * innerHeight;
  const grid = [0, 25, 50, 75, 100]
    .map((tick) => {
      const y = yFor(tick);
      return `
        <line class="agent-grid" x1="${pad.left}" y1="${y.toFixed(1)}" x2="${width - pad.right}" y2="${y.toFixed(1)}" />
        <text class="agent-axis" text-anchor="end" x="${pad.left - 8}" y="${(y + 4).toFixed(1)}">${tick}</text>
      `;
    })
    .join("");
  const barGap = 16;
  const barWidth = Math.max(
    30,
    (innerWidth - barGap * (points.length - 1)) / points.length,
  );
  const bars = points
    .map((point, index) => {
      const x = pad.left + index * (barWidth + barGap);
      const y = yFor(point.yValue);
      const barHeight = Math.max(2, bottom - y);
      const above = point.yValue >= 50;
      const valueLabel = String(Math.round(point.yValue));
      return `
        <g class="agent-point" tabindex="0" aria-label="${escHtml(point.xLabel)} ${escHtml(valueLabel)}th percentile">
          <rect class="agent-bar ${above ? "is-above" : "is-below"}" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barWidth.toFixed(1)}" height="${barHeight.toFixed(1)}" rx="6" />
          <text class="agent-bar-value" text-anchor="middle" x="${(x + barWidth / 2).toFixed(1)}" y="${(y - 8).toFixed(1)}">${escHtml(valueLabel)}</text>
          <text class="agent-point-label" text-anchor="middle" x="${(x + barWidth / 2).toFixed(1)}" y="${(bottom + 22).toFixed(1)}">${escHtml(point.xLabel)}</text>
          ${tooltipMarkup({ x: x + barWidth / 2, y, label: `${valueLabel}th percentile`, meta: point.meta }, width)}
        </g>
      `;
    })
    .join("");
  const refY = yFor(50);
  const reference = `
    <line class="agent-reference" x1="${pad.left}" y1="${refY.toFixed(1)}" x2="${width - pad.right}" y2="${refY.toFixed(1)}" />
    <text class="agent-reference-label" x="${pad.left + 2}" y="${(refY - 7).toFixed(1)}">League average (50th)</text>
  `;
  return `
    <svg role="img" aria-label="${escHtml(chart.title || "Percentile chart")}" viewBox="0 0 ${width} ${height}">
      <text class="agent-axis-title" x="14" y="${(pad.top - 16).toFixed(1)}">Percentile (vs qualified players)</text>
      ${grid}
      ${bars}
      ${reference}
    </svg>
  `;
}

function isPercentileChart(chart) {
  const yLabel = String(chart.y_label ?? "").toLowerCase();
  const title = String(chart.title ?? "").toLowerCase();
  return yLabel.includes("percentile") || title.includes("percentile");
}

function renderChart(chart) {
  let chartBody;
  if (isPercentileChart(chart)) {
    chartBody = renderPercentileChart(chart);
  } else if (chart.type === "bar") {
    chartBody = renderBarChart(chart);
  } else {
    chartBody = renderLineChart(chart);
  }
  return `
    <article class="agent-chart">
      <header class="agent-chart-heading">
        <h3 class="agent-chart-title">${escHtml(chart.title || "Chart")}</h3>
      </header>
      ${chart.selection_reason ? `<p class="meta">${escHtml(chart.selection_reason)}</p>` : ""}
      ${chartBody}
      ${chart.description ? `<p class="chart-description">${escHtml(chart.description)}</p>` : ""}
      <p class="meta chart-help">Hover, tap or focus a mark for its value and sample details.</p>
    </article>
  `;
}

function comparisonExplorerBody(explorer, key) {
  const metric = explorer.metrics.find((m) => m.key === key);
  const detail = explorer.detail;
  if (!metric || !detail) return '<p class="meta">Game-level detail is unavailable for this saved comparison.</p>';
  const display = (v) => Number.isFinite(v) ? formatNumber(v) : "Not available";
  const rates = detail.rates?.[key];
  const groupNames = ["Both played", `${explorer.teammate} out`];
  const rows = [
    [metric.label + ` (${metric.unit})`, display(metric.both), display(metric.out)],
    ["Minutes per game", display(detail.minutes.participated), display(detail.minutes.reported_out)],
  ];
  if (rates) rows.push([`${metric.label} per 36 minutes`, display(rates[0].value), display(rates[1].value)]);
  const table = renderTable({ title: "Production and playing time", columns: [{ label: "Measure" }, ...groupNames.map((label) => ({ label }))], rows });
  const games = asArray(detail.games);
  const valid = games.filter((g) => Number.isFinite(g.values?.[key]));
  const missing = games.length - valid.length;
  if (!valid.length) return table + '<p class="meta">Game-level values are unavailable for this statistic.</p>';
  const width = 760, left = 190, right = 720;
  const groupLabels = groupNames.map((name) => wrapChartLabel(name));
  const rowHeight = Math.max(72, ...groupLabels.map((lines) => (lines.length + 1) * 22 + 20));
  const height = 45 + rowHeight * 2 + 35;
  const min = Math.min(0, ...valid.map((g) => g.values[key]));
  const max = Math.max(0, ...valid.map((g) => g.values[key]));
  const span = max - min || 1;
  const low = min < 0 ? min - span * 0.05 : 0, high = max + span * 0.05;
  const x = (value) => left + (value - low) / (high - low) * (right - left);
  const groups = ["both", "out"];
  const lines = groups.map((group, i) => {
    const points = valid.filter((g) => g.group === group);
    const y = 45 + rowHeight * (i + 0.5);
    return `${chartLabelMarkup([...groupLabels[i], `${points.length} games`], left - 14, y)}<line class="agent-grid" x1="${left}" x2="${right}" y1="${y}" y2="${y}" />` + points.map((g, j) => {
      const text = `${groupNames[i]} · ${display(g.values[key])} ${metric.label} (${metric.unit}) · ${g.date} · vs ${g.opponent || "unknown opponent"} · Game ${g.game_id} · ${g.phase || ""}`;
      return `<g class="agent-point" tabindex="0" role="button" aria-label="${escHtml(text)}" data-explore-point data-detail="${escHtml(text)}"><circle class="comparison-game-dot ${group}" cx="${x(g.values[key])}" cy="${y + ((j % 5) - 2) * 6}" r="5" /><title>${escHtml(text)}</title></g>`;
    }).join("");
  }).join("");
  const ticks = Array.from({ length: 5 }, (_, i) => low + (high - low) * i / 4).map((v) => `<text class="agent-axis" text-anchor="middle" x="${x(v)}" y="${height - 18}">${escHtml(display(v))}</text>`).join("");
  const relative = Number.isFinite(metric.relative_change) ? ` (${metric.relative_change > 0 ? "+" : ""}${metric.relative_change.toFixed(1)}% versus both played)` : "";
  return `<p>${escHtml(metric.label)}: <strong>${display(metric.out)}</strong> with ${escHtml(explorer.teammate)} out versus <strong>${display(metric.both)}</strong> when both played. Difference: ${display(metric.difference)} ${escHtml(metric.unit === "%" ? "percentage points" : metric.unit)}${relative}.</p>${table}<p class="meta">Per-36 rates account for minutes played, not opponent strength or role. Rates require complete statistic and minutes records in each group.</p><div class="agent-chart"><h3>Game-by-game ${escHtml(metric.label)}</h3><svg class="agent-bar-chart" role="group" aria-label="${escHtml(metric.label)} by game and teammate participation" viewBox="0 0 ${width} ${height}"><text class="agent-axis-title" x="${left}" y="20">${escHtml(metric.label)} (${escHtml(metric.unit)})</text>${lines}${ticks}</svg><p data-explore-tooltip class="comparison-game-detail" role="status">Hover, tap or focus a dot for its game details.</p><p class="meta">Each dot is one game. Vertical offsets separate overlapping dots and have no statistical meaning. ${missing ? `${missing} games have no value for this statistic and are omitted. ` : ""}${metric.unit === "%" ? "Dots show each game's percentage; season averages use combined makes and attempts. " : ""}These groups describe observed games, not a causal effect.</p></div>`;
}

function renderComparisonExplorer(payload) {
  const explorer = payload.comparison_explorer;
  if (!explorer?.detail || !explorer.metrics?.length) return "";
  const preferred = payload.charts?.[0]?.series?.[0]?.key;
  const key = explorer.metrics.some((m) => m.key === preferred) ? preferred : explorer.metrics[0].key;
  return `<details class="comparison-explorer"><summary>Explore the difference</summary><label class="explorer-metric">Metric <select class="input" data-explore-metric>${explorer.metrics.map((m) => `<option value="${escHtml(m.key)}" ${m.key === key ? "selected" : ""}>${escHtml(m.label)}</option>`).join("")}</select></label><div data-explore-body>${comparisonExplorerBody(explorer, key)}</div></details>`;
}

function bindComparisonExplorer(root, payload) {
  const selector = root.querySelector("[data-explore-metric]");
  const body = root.querySelector("[data-explore-body]");
  if (!selector || !body) return;
  const bindPoints = () => body.querySelectorAll("[data-explore-point]").forEach((point) => {
    const reveal = () => { body.querySelector("[data-explore-tooltip]").textContent = point.dataset.detail; };
    for (const event of ["pointerenter", "focus", "click"]) point.addEventListener(event, reveal);
    point.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); reveal(); } });
  });
  selector.addEventListener("change", () => { body.innerHTML = comparisonExplorerBody(payload.comparison_explorer, selector.value); bindPoints(); });
  bindPoints();
}

function initialsForName(name) {
  return (
    String(name || "NBA")
      .trim()
      .split(/\s+/)
      .slice(0, 2)
      .map((part) => part.charAt(0))
      .join("")
      .toUpperCase() || "NBA"
  );
}

function renderPlayerProfile(profile) {
  if (!profile || typeof profile !== "object") return "";
  const player =
    profile.player && typeof profile.player === "object" ? profile.player : {};
  const name = String(player.player_name || "").trim();
  if (!name) return "";

  const initials = String(player.player_initials || initialsForName(name));
  const metaParts = [
    player.team_abbr,
    profile.availability_state,
    profile.sampleLabel ?? (player.games_sampled ? `${player.games_sampled} ${player.games_sampled === 1 ? "appearance" : "appearances"}` : ""),
    profile.scopeLabel,
  ].filter(Boolean);
  const trend =
    profile.trend && typeof profile.trend === "object" ? profile.trend : {};
  const archetype =
    profile.archetype && typeof profile.archetype === "object"
      ? profile.archetype
      : {};
  const chips = [
    player.overall_rank ? `Rank #${player.overall_rank}` : "",
    player.recommendation_score
      ? `P-Rating ${formatNumber(Number(player.recommendation_score))}`
      : "",
    trend.status ? `Trend ${trend.status}` : "",
    archetype.archetype_label ? archetype.archetype_label : "",
    player.category_strengths ? `Strengths ${player.category_strengths}` : "",
    player.category_risks ? `Risks ${player.category_risks}` : "",
  ].filter(Boolean);
  const safeProfileUrl = askProfileHref(profile);
  const avatar = askAvatarMarkup(initials, player.headshot_url);

  const portrait = safeProfileUrl
    ? `<a class="player-avatar ask-profile-avatar" href="${escHtml(safeProfileUrl)}" aria-label="Open ${escHtml(name)}’s profile">${avatar}</a>`
    : `<div class="player-avatar" aria-hidden="true">${avatar}</div>`;

  return `
    <section class="agent-player-profile">
      <div class="agent-profile-top">
        <div class="identity-row">
          ${portrait}
          <div class="agent-profile-copy">
            <h3>${escHtml(name)}</h3>
            ${metaParts.length ? `<p class="meta">${metaParts.map(escHtml).join(" · ")}</p>` : ""}
          </div>
        </div>
        <div class="profile-actions">
          <player-follow data-id="${escHtml(player.player_id)}" data-name="${escHtml(name)}"></player-follow>
          ${safeProfileUrl ? `<a class="button secondary agent-profile-link" href="${escHtml(safeProfileUrl)}">Open profile</a>` : ""}
        </div>
      </div>
      ${chips.length ? `<div class="chip-row agent-profile-chips">${chips.map((chip) => `<span class="chip">${escHtml(chip)}</span>`).join("")}</div>` : ""}
      ${profile.availability_reason ? `<p class="meta">${escHtml(profile.availability_reason)}</p>` : ""}
    </section>
  `;
}

function bindExampleButtons(root = document) {
  root.querySelectorAll("[data-agent-example]").forEach((button) => {
    button.addEventListener("click", () => {
      const input = document.querySelector("[data-agent-question]");
      if (!(input instanceof HTMLTextAreaElement)) return;
      input.value = button.dataset.agentExample || "";
      const redirect = document.querySelector("[data-followup-redirect]");
      if (redirect) redirect.hidden = true;
      rememberDraft();
      input.focus();
    });
  });
}

let activeConversationId = null;
const conversationRuntime = new Map();
function runtimeFor(id = activeConversationId) {
  if (!conversationRuntime.has(id)) conversationRuntime.set(id, {
    lastQuestion: "", currentAnswerEl: null, inFlight: false, pending: null,
  });
  return conversationRuntime.get(id);
}
function newConversationId() {
  return `agent-${crypto.randomUUID()}`;
}
let historyState = { version: 1, conversations: [] };

function startTurn(label) {
  const empty = document.querySelector("[data-agent-empty]");
  const thread = document.querySelector("[data-agent-answer]");
  if (!thread || !empty) return null;
  empty.hidden = true;
  thread.hidden = false;
  thread.querySelectorAll("[data-agent-player-option]").forEach((button) => {
    button.disabled = true;
  });
  const turn = document.createElement("article");
  turn.className = "agent-turn";
  turn.tabIndex = -1;
  turn.innerHTML = `
    <div class="agent-turn-question">${escHtml(label)}</div>
    <div data-agent-profile></div>
    <div class="agent-turn-answer"><span class="meta" data-thinking="true" role="status">Thinking…</span></div>
    ${turnEvidenceMarkup()}
  `;
  thread.appendChild(turn);
  runtimeFor().currentAnswerEl = turn.querySelector(".agent-turn-answer");
  // Keep the document anchored while streaming; don't jump to the composer.
  return turn;
}

function turnEvidenceMarkup() {
  return `<div class="report-focus-evidence" data-agent-focus-evidence hidden></div>
    <section class="evidence-section" data-agent-table-card hidden><h2 data-table-heading>Key metrics</h2><div data-agent-tables></div></section>
    <section class="evidence-section" data-agent-chart-card hidden><div data-agent-charts></div></section>
    <div data-agent-sources></div>`;
}

function renderContext(payload) {
  const assumptions = asArray(payload.assumptions);
  const definitions = asArray(payload.metric_definitions);
  const followups = asArray(payload.followups);
  const toolCalls = asArray(payload.tool_calls);
  const blocks = [];
  const playerProfile = renderPlayerProfile(payload.player_profile);
  if (playerProfile) {
    blocks.push(playerProfile);
  }
  if (assumptions.length) {
    blocks.push(`
      <section class="stack-list">
        <h3>Assumptions</h3>
        ${assumptions.map((item) => `<span class="chip">${escHtml(item)}</span>`).join("")}
      </section>
    `);
  }
  if (definitions.length) {
    blocks.push(`
      <section class="stack-list">
        <h3>Metrics</h3>
        ${definitions
          .map(
            (item) =>
              `<p><strong>${escHtml(metricName(item))}</strong><br /><span class="meta">${escHtml(metricHelp(item) || item.definition)}</span></p>`,
          )
          .join("")}
      </section>
    `);
  }
  if (toolCalls.length) {
    blocks.push(`
      <section class="stack-list">
        <h3>Tool Calls</h3>
        ${toolCalls.map((item) => `<span class="chip">${escHtml(item.name)} · ${escHtml(item.status)}</span>`).join("")}
      </section>
    `);
  }
  if (followups.length) {
    blocks.push(`
      <section class="stack-list">
        <h3>Followups</h3>
        ${followups.map((item) => `<button class="button secondary" type="button" data-agent-example="${escHtml(item)}">${escHtml(item)}</button>`).join("")}
      </section>
    `);
  }
  return (
    blocks.join("") ||
    '<div class="empty-state"><p>No extra context returned.</p></div>'
  );
}

function updateSourceCoverage(payload, question = "") {
  const section = document.querySelector("[data-answer-coverage]");
  const context = document.querySelector("[data-answer-context]");
  const label = document.querySelector("[data-coverage-question]");
  if (!section || !context) return;
  section.hidden = !payload;
  if (label) label.textContent = question;
  if (!payload) { context.innerHTML = ""; return; }
  const scope = payload.research_scope;
  const phase = scope?.phase === "Both" ? "Regular season and playoffs" : scope?.phase;
  const scopeText = scope ? [scope.season, phase, scope.start, scope.end ? `through ${scope.end}` : ""].filter(Boolean).join(" · ") : "";
  context.innerHTML = (scopeText ? `<p class="meta">${escHtml(scopeText)}</p>` : "") + renderContext({ ...payload, assumptions: comparisonAssumptions(payload), player_profile: null, followups: [] });
}

function resetAuxiliaryPanels() {
  updateSourceCoverage(null);
  viewedPayload = null;
  for (const selector of ["[data-agent-profile]"]) {
    const el = document.querySelector(selector);
    if (el) el.innerHTML = "";
  }
  syncComposerMode(null);
  const focus = document.querySelector("[data-agent-focus-evidence]");
  if (focus) {
    focus.hidden = true;
    focus.innerHTML = "";
  }
  const tableCard = document.querySelector("[data-agent-table-card]");
  const tableEl = document.querySelector("[data-agent-tables]");
  const chartCard = document.querySelector("[data-agent-chart-card]");
  const chartEl = document.querySelector("[data-agent-charts]");
  if (tableCard) tableCard.hidden = true;
  if (tableEl) tableEl.innerHTML = "";
  if (chartCard) chartCard.hidden = true;
  if (chartEl) chartEl.innerHTML = "";
}

function renderClarifyOptions(payload) {
  const options = asArray(payload.clarification_options);
  if (!options.length) return "";
  const labels = options.map(option => `${String(option.player_name || "").trim().toLowerCase()}|${String(option.team_abbr || "").trim().toLowerCase()}`);
  if (new Set(labels).size !== labels.length) {
    return `<p class="agent-clarify-options">Some source records have the same player name and team, so these choices cannot be distinguished. Please narrow the season or team before selecting a player.</p>`;
  }
  return `
    <div class="agent-clarify-options">
      ${options
        .map((option) => {
          const name = String(option.player_name || "").trim();
          if (!name) return "";
          const team = option.team_abbr
            ? ` &middot; ${escHtml(option.team_abbr)}`
            : "";
          return `<button class="button secondary" type="button" data-agent-player-option data-player-id="${escHtml(option.player_id ?? "")}" data-player-name="${escHtml(name)}">${escHtml(name)}${team}</button>`;
        })
        .join("")}
    </div>
  `;
}

function bindClarifyOptions(root, payload) {
  root.querySelectorAll("[data-agent-player-option]").forEach((button) => {
    button.addEventListener("click", () => {
      const playerId = Number(button.dataset.playerId);
      const question = (payload.publication_id && payload.clarification_question) ||
        runtimeFor().lastQuestion || button.dataset.playerName || "";
      askQuestion(question, {
        publicationId: payload.publication_id,
        identityChoices: payload.semantic_plan?.choices,
        comparisonChoices: payload.semantic_plan?.comparison_choices,
        playerId: Number.isFinite(playerId) && playerId > 0 ? playerId : null,
        playerName: button.dataset.playerName || "",
      });
    });
  });
}

function renderPayload(payload, reveal = false) {
  if (!runtimeFor().currentAnswerEl) startTurn(runtimeFor().lastQuestion || "Question");
  if (!runtimeFor().currentAnswerEl) return;

  renderAnswerPayload(payload, runtimeFor().currentAnswerEl);
  const turn = runtimeFor().currentAnswerEl.parentElement;
  renderAuxiliaryPayload(payload, turn || document);
  if (reveal && payload.status === "ok") turn?.classList.add("ask-answer-reveal");
}

function renderScopeAssumptions(payload, targetEl) {
  const notes = asArray(payload.scope_assumptions);
  if (!notes.length) return;
  const block = document.createElement("div");
  block.className = "scope-assumption";
  const options = asArray(payload.period_options);
  block.innerHTML = `<span>${notes.map(escHtml).join(" ")}</span>${options.length ? `<details><summary>Change period</summary>${options.map(o => `<button type="button" class="button subtle" data-period-question="${escHtml(o.question)}">${escHtml(o.label)}</button>`).join("")}</details>` : ""}`;
  block.querySelectorAll("[data-period-question]").forEach(button => {
    button.addEventListener("click", () => askQuestion(button.dataset.periodQuestion));
  });
  targetEl.prepend(block);
}

// Scope notes render in their own block; the backend also leads plain answers
// with them, so drop that leading copy instead of showing the note twice.
function answerWithoutScopeNotes(payload) {
  let text = String(payload.answer || "");
  for (const note of asArray(payload.scope_assumptions)) {
    if (note && text.startsWith(note)) text = text.slice(note.length).replace(/^\s+/, "");
  }
  return text;
}

function overviewAnswer(overview) {
  const {paragraphs, summaryContext, insights} = overview;
  const heading = overview.policy && insights[0]?.title || "Performance overview";
  const [lead, ...more] = paragraphs.filter(p => p !== summaryContext);
  const detail = more.length
    ? `<details class="report-copy-details"><summary>Full analysis</summary>${more.map(p => `<p>${escHtml(p)}</p>`).join("")}</details>` : "";
  return `<div class="result-layout overview-layout">
    <div class="overall-copy"><h2>${escHtml(heading)}</h2>${lead ? `<p>${escHtml(lead)}</p>` : ""}
      ${detail}${summaryContext ? `<p class="meta overview-scope">${escHtml(summaryContext)}</p>` : ""}
    </div>
    ${reportHighlights(overview)}
    ${overviewTakeaways(overview)}${reportContext(overview)}
  </div>`;
}

function renderAnswerPayload(payload, targetEl) {
  if (!targetEl) return;
  if (withholdKnownInvalid(payload)) {
    targetEl.textContent = "This answer could not be verified. Diagnostic code: claim_binding_mismatch.";
    return;
  }
  const comparison = comparisonPresentation(payload);
  if (comparison) {
    targetEl.innerHTML = comparisonAnswer(comparison);
    renderScopeAssumptions(payload, targetEl);
    return;
  }
  const overview = payload.award_evidence || gamePerformance(payload) ? null : overviewPresentation(payload);
  targetEl.innerHTML = overview
    ? overviewAnswer(overview)
    : `<div class="agent-answer-text agent-answer-markdown">${renderAnswerMarkdown(semanticText(answerWithoutScopeNotes(payload), payload) || "No answer returned.")}</div>${renderClarifyOptions(payload)}`;
  if (payload.availability_evidence && !payload.availability_evidence.policy_version) {
    targetEl.innerHTML += '<p class="meta">Saved answer uses earlier availability rules. Ask again to apply final participation and the limited-minutes filter.</p>';
  }
  renderScopeAssumptions(payload, targetEl);
  bindClarifyOptions(targetEl, payload);
}

function latestFollowupReport() {
  const conversation = historyState.conversations.find(c => c.id === activeConversationId);
  return [...(conversation?.turns || [])].reverse().find(turn => isFollowupReport(turn.payload));
}

function scoringSources(payload) {
  const sources = payload.semantic_evidence?.scoring_sources;
  return sources?.status === "ok" && Array.isArray(sources.rows) && sources.rows.length ? sources : null;
}

function scoringGameLogPrompt(payload) {
  if (!scoringSources(payload)) return null;
  return asArray(payload.followups).find(question =>
    question === "Show scoring game by game" || question === "Show me the points game log."
  ) || null;
}

function reportRange(payload, overview) {
  const singleGame = overview.scope.start && overview.scope.start === overview.scope.end;
  return singleGame ? dateLabel(overview.scope.start) : overview.range;
}

function syncComposerMode(report) {
  const followupMode = Boolean(report);
  const composer = document.querySelector("[data-ask-composer]");
  if (composer) composer.dataset.composerMode = followupMode ? "followup" : "new";
  const section = document.querySelector("[data-followup-section]");
  if (section) section.hidden = !followupMode;
  if (!followupMode) {
    const context = document.querySelector("[data-followup-context]");
    const suggestions = document.querySelector("[data-followup-suggestions]");
    if (context) context.textContent = "";
    if (suggestions) suggestions.textContent = "";
  }
  const label = document.querySelector("[data-agent-question-label]");
  if (label) {
    label.textContent = followupMode
      ? "Follow-up question about this report"
      : "Ask a question";
    label.className = followupMode ? "sr-only" : "eyebrow";
  }
  const input = document.querySelector("[data-agent-question]");
  if (input instanceof HTMLTextAreaElement) {
    input.placeholder = followupMode
      ? "Ask about this report…"
      : "Ask a question…";
  }
  const submit = document.querySelector("[data-agent-submit]");
  if (submit) {
    const actionLabel = followupMode ? "Send follow-up" : "Ask";
    submit.setAttribute("aria-label", actionLabel);
    submit.setAttribute("title", actionLabel);
  }
}

function renderFollowupComposer(payload) {
  // A failed follow-up must not remove the usable report or its retry input.
  const report = isFollowupReport(payload) ? payload : latestFollowupReport()?.payload;
  syncComposerMode(report);
  if (!report) return;
  const comparison = comparisonPresentation(report);
  const overview = comparison || gamePerformance(report) ? null : overviewPresentation(report);
  const name = report.conversation_context?.players?.map(p => p.player_name).join(" and ") || report.player_profile?.player?.player_name;
  const scopeLabel = document.querySelector("[data-followup-context]");
  if (scopeLabel) scopeLabel.textContent = comparison
    ? `${comparison.names.join(" and ")} · ${comparison.scopeLabel}`
    : overview
      ? `${name ? name + " · " : ""}${reportRange(report, overview)} · ${overview.scope.phases.join(" + ")}`
      : [name, report.conversation_context?.scope?.season || report.semantic_evidence?.scope?.season || report.availability_scope?.season].filter(Boolean).join(" · ") || "Current report";
  const suggestions = document.querySelector("[data-followup-suggestions]");
  if (suggestions) {
    const gameLogPrompt = scoringGameLogPrompt(report);
    const supplied = asArray(report.followups).filter(question => question !== gameLogPrompt);
    const prompts = overview ? asArray(overview.followups) : supplied.slice(0, 2);
    const labels = comparison ? ["Review scoring", "Review playmaking"]
      : overview ? ["Review scoring in these dates", "Review regular season only"] : prompts;
    suggestions.innerHTML = prompts.map((text, i) =>
      `<button class="button secondary" type="button" data-agent-example="${escHtml(text)}">${escHtml(labels[i])}</button>`,
    ).join("");
    bindExampleButtons(suggestions);
  }
  resizeQuestionInputs();
}

function renderAuxiliaryPayload(
  payload,
  root = document,
  updateComposer = true,
) {
  if (withholdKnownInvalid(payload)) payload = withheldClaimPayload(payload);
  viewedPayload = payload;
  const tableCard = root.querySelector("[data-agent-table-card]");
  const tableEl = root.querySelector("[data-agent-tables]");
  const chartCard = root.querySelector("[data-agent-chart-card]");
  const chartEl = root.querySelector("[data-agent-charts]");
  const sources = root.querySelector("[data-agent-sources]");
  const report = payload.semantic_evidence?.presentation || payload.semantic_evidence?.kind === "player_comparison";
  const showSources = report || gamePerformance(payload) || payload.publication_id ||
    payload.semantic_evidence?.scope?.operation === "game_log";
  if (sources) {
    const body = showSources ? renderAskSources(payload, gameRecordSources(payload)) : "";
    sources.innerHTML = report && body && !payload.publication_id
      ? `<details class="report-source"><summary>Sources and coverage</summary>${body}</details>` : body;
  }
  if (updateComposer) {
    updateSourceCoverage(payload, root.querySelector(".agent-turn-question")?.textContent || "");
    if (isFollowupReport(payload))
      document.querySelectorAll("[data-scoring-game-log]").forEach(button => { button.hidden = true; });
    renderFollowupComposer(payload);
  }
  if (!tableCard || !tableEl || !chartCard || !chartEl) return;
  const scoring = scoringSources(payload);
  const game = gamePerformance(payload);
  const allTables = asArray(payload.tables);
  const allCharts = asArray(payload.charts);
  const evidence = payload.semantic_evidence;
  const gameLog = evidence?.scope?.operation === "game_log";
  const observed = evidence?.observed_games;
  const exactDate = evidence?.scope?.window_start;
  const oneGameLog = gameLog && (observed === 1 || (exactDate && exactDate === evidence.scope.window_end));
  const tables = scoring || game ? [] : allTables;
  const comparison = comparisonPresentation(payload);
  const focus = root.querySelector("[data-agent-focus-evidence]");
  if (scoring) {
    const latestRequest = latestFollowupReport()?.payload.request_id;
    const active = updateComposer || Boolean(payload.request_id && payload.request_id === latestRequest);
    renderScoringTable(scoring, active ? scoringGameLogPrompt(payload) : null, focus);
  } else if (game && focus) {
    focus.hidden = false;
    focus.innerHTML = renderGamePerformance(game);
  } else if (focus) {
    focus.hidden = true;
    focus.innerHTML = "";
  }
  const tableHeading = root.querySelector("[data-table-heading]");
  if (tableHeading)
    tableHeading.textContent = comparison ? "Per-game head-to-head"
      : payload.semantic_evidence?.scope?.operation === "game_log" ? "Game log" : "Key metrics";
  if (comparison) {
    tableCard.hidden = false;
    tableEl.innerHTML = comparisonTables(comparison);
    bindRenderedClaims(tableEl, payload, "comparison", {}, comparison.claimEvidence);
    bindComparisonPlots(tableEl);
    // The head-to-head distributions replace the separate per-stat chart.
    chartCard.hidden = true;
    chartEl.innerHTML = "";
    const profile = root.querySelector("[data-agent-profile]");
    if (profile) profile.innerHTML = comparisonProfiles(comparison);
    mountReportControls(root, payload, comparison.names, runReport);
    return;
  }
  const overview = game ? null : overviewPresentation(payload);
  if (overview?.policy && payload.player_profile?.player?.player_name) {
    mountReportControls(root, payload, [overview.playerName], runReport);
    if (sources && evidence.report_games?.length) sources.insertAdjacentHTML("afterbegin", reportLog(evidence.report_games));
  }
  const opponentSplits = opponentSplitsPresentation(payload, renderTable);
  if (opponentSplits && tableHeading) tableHeading.textContent = "Matchup breakdown";
  tableCard.hidden = tables.length === 0;
  tableEl.innerHTML = opponentSplits ?? (overview
    ? renderOverviewTable(overview)
    : tables
        .map((table, index) => payload.study_id
          ? `<details><summary>See the stat comparison</summary>${renderTable(referenceTable(table, payload))}</details>`
          : renderMetricTable(table, payload, index))
        .join(""));
  if (opponentSplits) bindRenderedClaims(tableEl, payload, "opponent_splits");

  const charts = overview ? reportCharts(payload)
    : scoring || game ? [] : oneGameLog ? allCharts.filter(hasMeaningfulTrend) : allCharts;
  chartCard.hidden = charts.length === 0;
  if (overview) { bindRenderedClaims(tableEl, payload, "overview", {}, overview.claimEvidence); bindMetricHelp(tableEl); bindMetricDrawer(tableEl, overview); }
  if (overview && charts.length) {
    const layout = root.querySelector(".overview-layout");
    if (layout) layout.insertBefore(chartCard, layout.querySelector(".result-takeaways, .report-breakdown"));
    renderOverviewCharts({...payload, charts}, overview.preferredMetric, root);
  }
  else chartEl.innerHTML = charts.map(chart => renderChart(semanticChart(chart, payload, allCharts.indexOf(chart)))).join("") + renderComparisonExplorer(payload);
  if (payload.comparison_explorer?.detail) {
    chartCard.hidden = false;
    bindComparisonExplorer(chartEl, payload);
  }

  const profile = root.querySelector("[data-agent-profile]");
  if (profile && payload.player_profiles?.length === 2) {
    profile.innerHTML = `<div class="ask-answer-players">${payload.player_profiles.map(p => renderPlayerProfile(publicationPlayerProfile(p, payload))).join("")}</div>`;
    return;
  }
  const sampleLabel = Number.isSafeInteger(observed) && observed >= 0
    ? `${observed} ${observed === 1 ? "appearance" : "appearances"}` : "";
  if (profile)
    profile.innerHTML = renderPlayerProfile(
      payload.player_profile
        ? {
            ...publicationPlayerProfile(payload.player_profile, payload),
            ...(gameLog ? {sampleLabel} : {}),
            scopeLabel: overview
              ? `${overview.scope.phases.join(" + ")} · ${reportRange(payload, overview)}`
              : gameLog ? scopeLabel(evidence.scope) : payload.player_profile.scopeLabel,
          }
        : null,
    );

}

function isScopedGameTable(table, payload) {
  return payload.semantic_evidence?.scope?.operation === "game_log"
    && payload.semantic_evidence.scope_presentation === "calendar_dates"
    && asArray(table.columns).some(column => column.key === "game_id");
}

function gameRecordSources(payload) {
  if (gamePerformance(payload) || scoringSources(payload)) return "";
  const tables = asArray(payload.tables)
    .map((table, index) => isScopedGameTable(table, payload)
      ? renderTable({...semanticTable(table, payload, index), title: "Game records"}) : "")
    .join("");
  return tables ? `<details class="chart-disclosure"><summary>Game IDs and source fields</summary>${tables}</details>` : "";
}

function renderMetricTable(rawTable, payload, index) {
  const table = semanticTable(referenceTable(rawTable, payload), payload, index);
  if (!isScopedGameTable(table, payload)) return renderTable(table);
  const coreColumns = new Set(["date", "opponent", "value"]);
  const indices = table.columns.map((column, i) => coreColumns.has(column.key) ? i : -1)
    .filter(i => i >= 0);
  const compact = {
    ...table,
    columns: indices.map(i => table.columns[i]),
    rows: table.rows.map(row => indices.map(i => table.columns[i].key === "date" ? displayDate(row[i]) : row[i])),
  };
  return renderTable(compact);
}

function renderScoringTable(scoring, followup, container) {
  if (!container) return;
  container.hidden = false;
  const rows = [...scoring.rows].sort((a, b) => b.points - a.points);
  const total = scoring.total;
  const pointFormat = new Intl.NumberFormat("en-US");
  const shareFor = ({points, share}) => {
    const ratio = share ?? (total > 0 ? points / total : null);
    return Number.isFinite(ratio) && ratio >= 0 && ratio <= 1 ? ratio : null;
  };
  const percent = ratio => ratio === null ? "—" : `${(ratio * 100).toFixed(1)}%`;
  const shortLabels = {"Three-pointers": "3PT", "Two-pointers": "2PT", "Free throws": "FT"};
  const segments = rows.map(row => {
    const ratio = shareFor(row);
    if (!(ratio > 0)) return "";
    const label = escHtml(row.label);
    const share = percent(ratio);
    return `<div class="scoring-segment" style="--share:${ratio}" title="${label} · ${share}">
      <div class="scoring-segment-label">
        <span class="scoring-segment-full">${label}</span>
        <span class="scoring-segment-short">${escHtml(shortLabels[row.label] || row.label)}</span>
        <span>${share}</span>
      </div>
    </div>`;
  }).join("");
  const renderRow = ({label, points, share, per_game}) => {
    return `
      <tr>
        <th scope="row">${escHtml(label)}</th>
        <td>${pointFormat.format(points)}</td>
        <td>${percent(shareFor({points, share}))}</td>
        <td>${per_game.toFixed(1)}</td>
      </tr>`;
  };
  container.innerHTML = `
    ${segments ? `<div class="scoring-strip" aria-hidden="true">${segments}</div>` : ""}
    <table class="scoring-table">
      <caption>Scoring sources</caption>
      <thead><tr><th scope="col">Source</th><th scope="col">Points</th><th scope="col">Share</th><th scope="col">Per game</th></tr></thead>
      <tbody>${rows.map(renderRow).join("")}</tbody>
    </table>
    ${followup ? '<button type="button" class="button secondary scoring-game-log" data-scoring-game-log>Show scoring game by game</button>' : ""}`;
  const button = container.querySelector("[data-scoring-game-log]");
  button?.addEventListener("click", () => {
    if (!button.hidden) return askQuestion(followup);
  });
}

function renderOverviewTable(overview) {
  return overviewMetricsTable(overview);
}

function renderOverviewCharts(payload, key, root = document) {
  const charts = asArray(payload.charts);
  const chart = charts.find((c) => c.series?.[0]?.key === key) || charts[0];
  const el = root.querySelector("[data-agent-charts]");
  if (!chart || !el) return;
  const metric = payload.semantic_evidence.metrics.find(
    (m) => m.key === chart.series[0].key,
  );
  const daily = chart.grain === "daily";
  const baseline = metric.sample?.comparison_eligible && Number.isFinite(metric.display_change)
    && Number.isFinite(metric.previous?.value);
  const open = el.querySelector("[data-overview-chart]")?.open ?? true;
  const trend = hasMeaningfulTrend(chart);
  const title = trend ? "Performance over time" : "Performance summary";
  const point = asArray(chart.series[0].points).find(entry => Number.isFinite(entry?.y));
  const content = trend
    ? `<div class="agent-chart overview-chart">${renderLineChart({ ...chart, overview: true,
         average: baseline ? metric.previous.value : metric.value,
         referenceLabel: baseline ? "Baseline" : "Period average", percent:metric.unit === "percent" })}</div>
       <p class="report-game-readout" data-game-readout hidden></p>
       <p class="meta">Hover, tap or focus a point for details. ${daily ? "Days" : "Months"} without appearances are omitted. Refer to the markers for observed dates.</p>`
    : point ? `<div class="overview-period-result">
         <strong>${escHtml(formatNumber(point.y))}${metric.unit === "percent" ? "%" : ""} ${escHtml(chart.y_label || metricAbbreviation(metric))}</strong>
         <span class="meta">${escHtml(point.meta || point.x)}</span>
       </div>` : "";
  el.innerHTML = `<details class="chart-disclosure" data-overview-chart${open ? " open" : ""}>
    <summary>${title} · ${escHtml(metricAbbreviation(metric))}</summary>
    <div class="chart-header">
      <div><h2 class="sr-only">${title}</h2><p class="meta">${escHtml(metricAbbreviation(metric))} · ${daily ? "Game-by-game" : "Monthly average"}</p></div>
      <div class="chart-switcher" aria-label="Chart metric">${charts.map((c) => `<button type="button" data-chart-key="${escHtml(c.series[0].key)}" aria-pressed="${c === chart}">${escHtml(metricAbbreviation(c.series[0]))}</button>`).join("")}</div>
    </div>${content}</details>`;
  bindGameInspection(el, chart, payload.semantic_evidence.report_games);
  el.querySelectorAll("[data-chart-key]").forEach((button) =>
    button.addEventListener("click", () => {
      renderOverviewCharts(payload, button.dataset.chartKey, root);
      root
        .querySelector(`[data-chart-key="${button.dataset.chartKey}"]`)
        ?.focus();
    }),
  );
}

function setInterimAnswer(text) {
  if (!runtimeFor().currentAnswerEl) return;
  runtimeFor().currentAnswerEl.innerHTML = `<div class="agent-answer-text agent-answer-markdown">${renderAnswerMarkdown(text || "")}</div>`;
}

function validateResponseOwner(payload, request) {
  if (payload?.conversation_id && payload.conversation_id !== request.conversationId)
    throw new Error("The response belongs to a different conversation.");
  if (request.serverRequestId && payload?.request_id && payload.request_id !== request.serverRequestId)
    throw new Error("The response belongs to a different request.");
  if (payload?.request_id) request.serverRequestId = payload.request_id;
}
function requestIsCurrent(request) {
  return request.generation == null || request.generation === workspaceGeneration;
}
function requestIsVisible(request) {
  return requestIsCurrent(request) && activeConversationId === request.conversationId &&
    !historyVisible && !savedView?.isVisible();
}

function truncateText(value, maxLength = 72) {
  const text = String(value || "")
    .replace(/\s+/g, " ")
    .trim();
  if (text.length <= maxLength) return text;
  return `${text.slice(0, maxLength - 1).trim()}…`;
}

function nowIso() {
  return new Date().toISOString();
}

function historyTimestamp(value) {
  const text = String(value || "").trim();
  return text || nowIso();
}

function formatHistoryDate(value) {
  const timestamp = Date.parse(value);
  if (!Number.isFinite(timestamp)) return "Saved";
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(new Date(timestamp));
}

function storageProvider() {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

function normalizeHistoryTurn(rawTurn, fallbackIndex = 0) {
  if (!rawTurn || typeof rawTurn !== "object") return null;
  const payload =
    rawTurn.payload && typeof rawTurn.payload === "object"
      ? rawTurn.payload
      : {};
  const timestamp = historyTimestamp(rawTurn.timestamp || rawTurn.created_at);
  const requestId = String(
    rawTurn.request_id ||
      payload.request_id ||
      `${timestamp}:${fallbackIndex}:${rawTurn.question || ""}`,
  );
  return {
    request_id: requestId,
    question: String(rawTurn.question || "Question"),
    season: String(rawTurn.season || ""),
    provider: String(rawTurn.provider || ""),
    model: String(rawTurn.model || ""),
    timestamp,
    created_at: timestamp,
    payload,
  };
}

function normalizeHistoryConversation(rawConversation) {
  if (!rawConversation || typeof rawConversation !== "object") return null;
  const id = String(
    rawConversation.id || rawConversation.conversation_id || "",
  ).trim();
  if (!id) return null;
  const turns = asArray(rawConversation.turns)
    .map((turn, index) => normalizeHistoryTurn(turn, index))
    .filter(Boolean);
  const newestTurn = turns[turns.length - 1] || null;
  const title = truncateText(
    (rawConversation.title === "New question" && turns.length ? turns[0].question : rawConversation.title) || turns[0]?.question || "Ask NBA Stats chat",
    80,
  );
  return {
    id,
    conversation_id: id,
    title,
    updated_at: historyTimestamp(
      rawConversation.updated_at || newestTurn?.timestamp,
    ),
    turns,
  };
}

function normalizeHistoryState(value) {
  const conversations = asArray(value?.conversations)
    .map((conversation, index) => ({
      conversation: normalizeHistoryConversation(conversation),
      index,
    }))
    .filter((item) => item.conversation?.turns.length)
    .sort((a, b) => {
      const delta =
        Date.parse(b.conversation.updated_at) -
        Date.parse(a.conversation.updated_at);
      return delta || b.index - a.index;
    })
    .map((item) => item.conversation);
  return { version: 1, conversations };
}

function loadHistoryState() {
  const storage = storageProvider();
  if (!storage) return { version: 1, conversations: [] };
  try {
    return normalizeHistoryState(
      JSON.parse(storage.getItem(HISTORY_STORAGE_KEY) || "{}"),
    );
  } catch {
    return { version: 1, conversations: [] };
  }
}

// Only a local app with AGENT_HISTORY_ENABLED keeps a server-side history file.
function serverHistoryEnabled() {
  return Boolean(document.querySelector("[data-chat-history][data-server-history]"));
}

function saveHistoryState(nextState) {
  const normalized = normalizeHistoryState(nextState);
  historyState = normalized;
  if (!allowsGuestStorage()) return true;
  const storage = storageProvider();
  if (!storage) {
    storageNotice(
      serverHistoryEnabled()
        ? "Browser storage is unavailable. Saving this chat depends on the local app’s history file."
        : "Browser storage is unavailable, so this chat won’t be saved after you leave the page.",
    );
    return false;
  }

  const candidate = {
    version: 1,
    conversations: [...normalized.conversations]
      .sort(
        (a, b) =>
          Number(tabState.open.includes(b.id)) -
          Number(tabState.open.includes(a.id)),
      )
      .slice(0, HISTORY_CONVERSATION_CAP),
  };
  while (candidate.conversations.length >= 0) {
    try {
      storage.setItem(HISTORY_STORAGE_KEY, JSON.stringify(candidate));
      if (
        candidate.conversations.length <
        Math.min(normalized.conversations.length, HISTORY_CONVERSATION_CAP)
      )
        storageNotice(
          serverHistoryEnabled()
            ? "Browser storage is nearly full. Some chats are only available from the local app’s history file; keep this page open if that file is unavailable."
            : "Browser storage is nearly full, so older chats were removed from this browser.",
        );
      return true;
    } catch {
      if (candidate.conversations.length === 0) {
        storageNotice(
          serverHistoryEnabled()
            ? "Browser storage is unavailable. This chat remains on screen; saving depends on the local app’s history file."
            : "Browser storage is unavailable. This chat stays on screen but won’t be saved after you leave the page.",
        );
        return false;
      }
      candidate.conversations.pop();
    }
  }
  return false;
}

function removeStoredHistory() {
  const storage = storageProvider();
  if (!storage) return;
  try {
    storage.removeItem(HISTORY_STORAGE_KEY);
  } catch {
    // History is optional; blocked storage should not affect Ask.
  }
}

function mergeHistoryConversations(conversations) {
  const merged = new Map();
  historyState.conversations.forEach((conversation) => {
    merged.set(conversation.id, {
      ...conversation,
      turns: [...conversation.turns],
    });
  });

  asArray(conversations).forEach((rawConversation) => {
    const incoming = normalizeHistoryConversation(rawConversation);
    if (!incoming) return;
    const existing = merged.get(incoming.id) || {
      ...incoming,
      turns: [],
    };
    const turnsById = new Map();
    [...existing.turns, ...incoming.turns].forEach((turn) => {
      turnsById.set(turn.request_id, turn);
    });
    const turns = [...turnsById.values()].sort(
      (a, b) => Date.parse(a.timestamp) - Date.parse(b.timestamp),
    );
    const newestTurn = turns[turns.length - 1] || null;
    merged.set(incoming.id, {
      ...existing,
      ...incoming,
      title: existing.turns.length ? existing.title : incoming.title,
      updated_at: newestTurn?.timestamp || incoming.updated_at,
      turns,
    });
  });

  return normalizeHistoryState({ conversations: [...merged.values()] });
}

function renderHistoryList() {
  const list = document.querySelector("[data-agent-history-list]");
  if (!list) return;
  const conversations = historyState.conversations.filter((c) =>
    matchesSession(c, historyQuery, customChatTitle(c.id)),
  );
  if (!conversations.length) {
    list.innerHTML = `
      <div class="empty-state">
        <p>${historyQuery ? "No matching chats found." : "Recent chats will appear here after your first answer."}</p>
      </div>
    `;
    return;
  }
  list.innerHTML = conversations
    .map((conversation) => {
      const turnCount = conversation.turns.length;
      const active =
        conversation.id === activeConversationId ? " is-active" : "";
      return `
        <button class="agent-history-item${active}" type="button" data-history-conversation-id="${escHtml(conversation.id)}">
          <span class="agent-history-title">${escHtml(customChatTitle(conversation.id) || conversation.title)}</span>
          <span class="agent-history-meta">${escHtml(formatHistoryDate(conversation.updated_at))} · ${Math.max(0, turnCount - 1)} ${turnCount === 2 ? "follow-up" : "follow-ups"} · Open analysis →</span>
        </button>
      `;
    })
    .join("");
  list.querySelectorAll("[data-history-conversation-id]").forEach((button) => {
    button.addEventListener("click", () => {
      restoreConversation(button.dataset.historyConversationId || "");
    });
  });
}

function persistHistoryTurn(question, payload, ownerId = null, requestBody = null, season = "") {
  const payloadObject = payload && typeof payload === "object" ? payload : {};
  const conversationId = String(
    ownerId || payloadObject.conversation_id || activeConversationId || newConversationId(),
  );
  if (!ownerId) activeConversationId = conversationId;
  let provider = "";
  let model = "";
  try {
    provider = requestBody?.provider || selectedProvider();
    model = requestBody?.model || selectedModel();
  } catch {
    provider = "";
    model = "";
  }
  const turn = normalizeHistoryTurn({
    request_id: payloadObject.request_id || crypto.randomUUID(),
    question,
    season,
    provider,
    model,
    timestamp: nowIso(),
    payload: payloadObject,
  });
  if (!turn) return;
  const title = truncateText(
    question || payloadObject.answer || "Ask NBA Stats chat",
    80,
  );
  const nextState = mergeHistoryConversations([
    {
      id: conversationId,
      title,
      updated_at: turn.timestamp,
      turns: [turn],
    },
  ]);
  saveHistoryState(nextState);
  if (activeConversationId === conversationId) tabState = openTab(tabState, conversationId);
  saveTabs();
  renderTabs();
  renderHistoryList();
  return turn;
}

function appendRestoredTurn(turn, isLatest, preceding) {
  const thread = document.querySelector("[data-agent-answer]");
  if (!thread) return null;
  const article = document.createElement("article");
  article.className = "agent-turn";
  article.tabIndex = 0;
  article.innerHTML = `
    <div class="agent-turn-question">${escHtml(turn.question)}</div>
    <div data-agent-profile></div>
    <div class="agent-turn-answer"></div>
    ${turnEvidenceMarkup()}
  `;
  const answerEl = article.querySelector(".agent-turn-answer");
  renderAnswerPayload(turn.payload, answerEl);
  thread.appendChild(article);
  renderAuxiliaryPayload(
    turn.payload,
    answerEl?.parentElement || document,
    isLatest,
  );
  renderSaveQuestion(article, activeConversationId, turn);
  if (isLatest && turn.payload.status && !["ok", "clarification_required"].includes(turn.payload.status)) {
    const notice = document.createElement("p");
    notice.className = "meta";
    notice.textContent = "Saved response. Opening this chat does not run the question again.";
    const retry = document.createElement("button");
    retry.type = "button";
    retry.className = "button subtle";
    retry.dataset.savedQuestionRetry = "true";
    retry.textContent = "Run this question again";
    retry.addEventListener("click", () => {
      const priorPrompt = turn.payload.status === "publication_unavailable" && [...preceding].reverse().find(
        previous => previous.payload.status === "clarification_required" &&
          previous.payload.publication_id &&
          [previous.question, previous.payload.clarification_question].includes(turn.question)
      );
      const retry = turn.payload.publication_retry;
      const prompt = priorPrompt?.payload;
      const replay = retry || (prompt && {
        publication_id: prompt.publication_id,
        question: prompt.clarification_question || priorPrompt.question,
        choices: prompt.semantic_plan?.choices,
        comparison_choices: prompt.semantic_plan?.comparison_choices,
        restore_clarification: true,
      });
      return askQuestion(replay?.question || turn.question, replay ? {
        publicationId: replay.publication_id,
        identityChoices: replay.choices,
        comparisonChoices: replay.comparison_choices,
        restoreClarification: replay.restore_clarification,
        playerId: replay.player_id,
        playerName: replay.player_name,
      } : null);
    });
    article.appendChild(notice);
    article.appendChild(retry);
  }
  if (!isLatest)
    article.querySelectorAll("[data-agent-player-option]").forEach((button) => {
      button.disabled = true;
    });
  if (isLatest) runtimeFor().currentAnswerEl = answerEl;
  return article;
}

async function restoreConversation(conversationId) {
  const navigation = ++navigationGeneration;
  if (!historyState.conversations.some((c) => c.id === conversationId) && !tabState.drafts[conversationId]) {
    if (!allowsGuestStorage()) return;
    try {
      const response = await seasonFetch(
        `/api/agent/history?conversation_id=${encodeURIComponent(conversationId)}`,
      );
      if (!response.ok) throw new Error("History unavailable");
      const result = await response.json();
      if (navigation !== navigationGeneration || !allowsGuestStorage()) return;
      saveHistoryState(mergeHistoryConversations(result.conversations));
    } catch {
      if (navigation !== navigationGeneration) return;
      storageNotice(
        "This saved chat is not in the browser cache and local history could not be reached.",
      );
      return;
    }
  }
  if (navigation !== navigationGeneration) return;
  const conversation = historyState.conversations.find(
    (item) => item.id === conversationId,
  ) || (tabState.drafts[conversationId] ? {id: conversationId, turns: []} : null);
  if (!conversation) return;
  if (activeConversationId) rememberDraft();
  const empty = document.querySelector("[data-agent-empty]");
  const thread = document.querySelector("[data-agent-answer]");
  const statusEl = document.querySelector("[data-agent-status]");
  if (!thread || !empty) return;
  activeConversationId = conversation.id;
  runtimeFor().lastQuestion =
    conversation.turns[conversation.turns.length - 1]?.question || "";
  runtimeFor().currentAnswerEl = null;
  resetAuxiliaryPanels();
  thread.innerHTML = "";
  empty.hidden = conversation.turns.length > 0;
  thread.hidden = !conversation.turns.length;
  conversation.turns.forEach((turn, index) =>
    appendRestoredTurn(turn, index === conversation.turns.length - 1, conversation.turns.slice(0, index)),
  );
  const pending = runtimeFor().pending;
  if (runtimeFor().inFlight && pending) {
    runtimeFor().lastQuestion = pending.question;
    startTurn(pending.question);
    setInterimAnswer(pending.answerText);
  }
  if (!runtimeFor().inFlight && runtimeFor().error) {
    startTurn(runtimeFor().error.question);
    renderAskFailure(runtimeFor().error.message, runtimeFor().error.statusText);
  }
  setBusy(runtimeFor().inFlight);
  if (statusEl) {
    statusEl.textContent = runtimeFor().inFlight ? "Thinking" : "Restored";
    statusEl.hidden = !runtimeFor().inFlight;
  }
  tabState = openTab(tabState, conversationId);
  savedView?.hide();
  showHistory(false, false);
  restoreDraft();
  saveTabs();
  renderTabs();
  renderHistoryList();
}

function startNewChat() {
  navigationGeneration += 1;
  rememberDraft();
  const empty = document.querySelector("[data-agent-empty]");
  const thread = document.querySelector("[data-agent-answer]");
  const statusEl = document.querySelector("[data-agent-status]");
  activeConversationId = newConversationId();
  tabState = openTab(tabState, activeConversationId);
  tabState.drafts[activeConversationId] = {question: ""};
  setBusy(false);
  runtimeFor().lastQuestion = "";
  runtimeFor().currentAnswerEl = null;
  if (thread) {
    thread.innerHTML = "";
    thread.hidden = true;
  }
  if (empty) empty.hidden = false;
  resetAuxiliaryPanels(
    "Metric definitions and assumptions will appear after an answer.",
  );
  if (statusEl) statusEl.textContent = "Ready";
  if (statusEl) statusEl.hidden = true;
  savedView?.hide();
  showHistory(false, false);
  restoreDraft();
  saveTabs();
  renderTabs();
  document.querySelector("[data-agent-question]")?.focus();
  renderHistoryList();
}

async function clearHistory() {
  if ([...conversationRuntime.values()].some((state) => state.inFlight)) {
    storageNotice("Wait for running answers to finish before clearing history.");
    return;
  }
  historyState = { version: 1, conversations: [] };
  tabState.titles = {};
  if (allowsGuestStorage()) removeStoredHistory();
  startNewChat();
  renderHistoryList();
  if (!allowsGuestStorage()) return;
  try {
    await seasonFetch("/api/agent/history", { method: "DELETE" });
  } catch {
    // Server-local history is best effort and should not block the UI.
  }
}

async function loadServerHistory(reset = false) {
  if (!allowsGuestStorage()) return;
  if (reset) {
    historyOffset = 0;
    historyGeneration += 1;
  }
  const generation = historyGeneration;
  const state = document.querySelector("[data-history-state]");
  const more = document.querySelector("[data-history-load-more]");
  if (state) state.textContent = "Loading saved chats…";
  if (more) more.disabled = true;
  try {
    const response = await seasonFetch(
      `/api/agent/history?limit=25&offset=${historyOffset}&q=${encodeURIComponent(historyQuery)}`,
    );
    if (!response.ok) throw new Error("History unavailable");
    const payload = await response.json();
    if (generation !== historyGeneration || !allowsGuestStorage()) return;
    const merged = mergeHistoryConversations(payload.conversations);
    saveHistoryState(merged);
    renderHistoryList();
    historyHasMore = payload.next_offset != null;
    historyOffset = payload.next_offset ?? historyOffset;
    if (state)
      state.textContent =
        "Saved locally. Select a chat to restore its original answer, table and charts.";
  } catch {
    if (generation === historyGeneration && state)
      state.textContent =
        "Local history is unavailable. Showing matching chats from this browser’s recent cache only.";
  } finally {
    if (generation === historyGeneration && more) {
      more.hidden = !historyHasMore;
      more.disabled = false;
    }
  }
}

function loadWorkspace() {
  historyState = allowsGuestStorage() ? loadHistoryState() : {version: 1, conversations: []};
  try {
    const raw = allowsGuestStorage() ? storageProvider()?.getItem(TABS_STORAGE_KEY) : null;
    tabState = normalizeTabs(JSON.parse(raw || "{}"));
  } catch {
    tabState = normalizeTabs();
  }
  if (!tabState.open.length)
    tabState.open = historyState.conversations.slice(0, 4).map((c) => c.id);
  if (tabState.active) restoreConversation(tabState.active);
  else {
    const legacyDraft = tabState.drafts.new;
    startNewChat();
    if (legacyDraft) {
      tabState.drafts[activeConversationId] = legacyDraft;
      delete tabState.drafts.new;
      restoreDraft();
      saveTabs();
    }
  }
  loadServerHistory();
}

function resetWorkspace() {
  clearMetricDrawer();
  workspaceGeneration += 1;
  navigationGeneration += 1;
  historyGeneration += 1;
  historyQuery = "";
  historyOffset = 0;
  historyHasMore = false;
  tabState = normalizeTabs();
  historyState = {version: 1, conversations: []};
  for (const runtime of conversationRuntime.values()) runtime.pending?.controller?.abort();
  conversationRuntime.clear();
  // Aborted requests no longer own the composer, even if restoring the next
  // account's active tab fails or is still waiting for local history.
  setBusy(false);
  const status = document.querySelector("[data-agent-status]");
  status.hidden = true;
  status.textContent = "";
  document.querySelector("[data-agent-empty]").hidden = false;
  activeConversationId = null;
  const rename = document.querySelector("[data-chat-rename]");
  if (rename?.open) {
    rename.returnValue = "";
    rename.close();
  }
  if (rename) rename.querySelector("input").value = "";
  document.querySelector("[data-agent-question]").value = "";
  document.querySelector("[data-history-search]").value = "";
  document.querySelector("[data-agent-answer]").replaceChildren();
  document.querySelector("[data-agent-history-list]").replaceChildren();
  document.querySelector("[data-history-load-more]").hidden = true;
  storageNotice("");
  resetAuxiliaryPanels();
  showHistory(false, false);
  loadWorkspace();
  renderTabs();
  renderHistoryList();
}

function initHistory() {
  loadWorkspace();
  renderHistoryList();
  renderTabs();
  const newButton = document.querySelector("[data-agent-new-chat]");
  const rename = document.querySelector("[data-chat-rename]");
  // A reload can happen before the native dialog dispatches its close event.
  rename?.addEventListener("submit", event => {
    if (event.submitter?.value !== "save") return;
    const id = rename.dataset.chatId;
    const name = rename.querySelector("input").value.trim();
    if (name) tabState.titles = { ...tabState.titles, [id]: name };
    else delete tabState.titles[id];
    saveTabs();
    renderTabs();
    renderHistoryList();
  });
  rename?.addEventListener("close", () => {
    const id = rename.dataset.chatId;
    rename.returnValue = "";
    document.querySelector(`[data-chat-id="${CSS.escape(id)}"]`)?.focus();
  });
  const clearButton = document.querySelector("[data-agent-clear-history]");
  if (newButton instanceof HTMLButtonElement) {
    newButton.addEventListener("click", startNewChat);
    newButton.disabled = false;
  }
  if (clearButton instanceof HTMLButtonElement) {
    clearButton.addEventListener("click", clearHistory);
  }
  const more = document.querySelector("[data-chat-more]");
  if (more) {
    more.addEventListener("click", () => showHistory());
    more.disabled = false;
  }
  document
    .querySelector("[data-history-back]")
    ?.addEventListener("click", () => showHistory(false));
  document
    .querySelector("[data-history-load-more]")
    ?.addEventListener("click", () => loadServerHistory());
  let timer;
  document
    .querySelector("[data-history-search]")
    ?.addEventListener("input", (event) => {
      historyQuery = event.target.value.trim();
      historyGeneration += 1;
      renderHistoryList();
      clearTimeout(timer);
      timer = setTimeout(() => loadServerHistory(true), 250);
    });
}

function handleStreamEvent(eventName, payload, state) {
  if (state.finished || !requestIsCurrent(state)) return;
  const statusEl = requestIsVisible(state) ? document.querySelector("[data-agent-status]") : null;
  if (!requestIsVisible(state) && !["meta", "answer_delta", "final", "error"].includes(eventName)) return;
  if (eventName === "meta") {
    validateResponseOwner(payload, state);
    return;
  }
  if (eventName === "plan") {
    if (statusEl) statusEl.textContent = "Planning the answer…";
    return;
  }
  if (eventName === "tool_start") {
    if (statusEl) statusEl.textContent = "Gathering stats…";
    return;
  }
  if (eventName === "tool_end") {
    if (statusEl) statusEl.textContent = "Checking the numbers…";
    return;
  }
  if (eventName === "answer_delta") {
    state.answerText += payload.delta || "";
    if (requestIsVisible(state)) setInterimAnswer(state.answerText);
    if (statusEl) statusEl.textContent = "Writing the answer…";
    return;
  }
  if (eventName === "final") {
    validateResponseOwner(payload.payload, state);
    const turn = persistHistoryTurn(state.question, payload.payload || {}, state.conversationId, state.body, state.season);
    if (isFollowupReport(payload.payload)) {
      const draft = tabState.drafts[state.conversationId];
      if (draft && String(draft.question || "").trim() === String(state.question || "").trim()) {
        draft.question = "";
        saveTabs();
      }
    }
    if (requestIsVisible(state)) {
      const input = document.querySelector("[data-agent-question]");
      if (
        isFollowupReport(payload.payload) &&
        input instanceof HTMLTextAreaElement &&
        input.value.trim() === String(state.question || "").trim()
      ) {
        input.value = "";
      }
      renderPayload(payload.payload || {}, true);
      if (account) {
        renderSaveQuestion(runtimeFor().currentAnswerEl?.closest(".agent-turn"), state.conversationId, turn);
      }
      if (statusEl) statusEl.textContent = "Answered";
    }
    state.finished = true;
    return;
  }
  if (eventName === "error") {
    state.finished = true;
    renderAskFailure(payload.detail || "Ask NBA Stats is unavailable.", "Unavailable", state);
  }
}

const PROVIDER_STORAGE_KEY = "askAgentProvider";
const MODEL_STORAGE_KEY_PREFIX = "askAgentModel:";

function readJsonScript(selector, fallback) {
  const element = document.querySelector(selector);
  if (!element) return fallback;
  try {
    return JSON.parse(element.textContent || "");
  } catch {
    return fallback;
  }
}

const MODEL_OPTIONS = readJsonScript("[data-agent-model-options]", {});
const DEFAULT_MODELS = readJsonScript("[data-agent-default-models]", {});

function hasModelPicker() {
  return document.querySelector("[data-agent-provider]") instanceof HTMLSelectElement;
}

function selectedProvider() {
  const select = document.querySelector("[data-agent-provider]");
  const value = select instanceof HTMLSelectElement ? select.value : "";
  return ["claude", "openrouter"].includes(value) ? value : "openai";
}

function currentAskSettings() {
  return {season: selectedSeason(), provider: selectedProvider(), model: selectedModel()};
}

function restoreAskSettings(settings) {
  if (!settings) return;
  const provider = document.querySelector("[data-agent-provider]");
  const model = document.querySelector("[data-agent-model]");
  if (provider && [...provider.options].some((option) => option.value === settings.provider)) {
    provider.value = settings.provider;
    populateModelSelect();
    if (model && [...model.options].some((option) => option.value === settings.model))
      model.value = settings.model;
  }
}

function modelStorageKey(provider) {
  return `${MODEL_STORAGE_KEY_PREFIX}${provider}`;
}

function selectedModel() {
  const provider = selectedProvider();
  const select = document.querySelector("[data-agent-model]");
  const value = select instanceof HTMLSelectElement ? select.value : "";
  const options = Array.isArray(MODEL_OPTIONS[provider])
    ? MODEL_OPTIONS[provider]
    : [];
  if (options.some((option) => option.value === value)) return value;
  return DEFAULT_MODELS[provider] || (options[0] && options[0].value) || "";
}

function populateModelSelect() {
  const select = document.querySelector("[data-agent-model]");
  if (!(select instanceof HTMLSelectElement)) return;
  const provider = selectedProvider();
  const options = Array.isArray(MODEL_OPTIONS[provider])
    ? MODEL_OPTIONS[provider]
    : [];
  let stored = null;
  try {
    stored = window.localStorage.getItem(modelStorageKey(provider));
  } catch {
    stored = null;
  }
  const defaultModel =
    DEFAULT_MODELS[provider] || (options[0] && options[0].value) || "";
  const selected = options.some((option) => option.value === stored)
    ? stored
    : defaultModel;
  select.innerHTML = options
    .map(
      (option) =>
        `<option value="${escHtml(option.value)}">${escHtml(option.label || option.value)}</option>`,
    )
    .join("");
  select.value = selected;
}

function initProviderSelect() {
  const select = document.querySelector("[data-agent-provider]");
  if (!(select instanceof HTMLSelectElement)) return;
  let stored = null;
  try {
    stored = window.localStorage.getItem(PROVIDER_STORAGE_KEY);
  } catch {
    stored = null;
  }
  if (["openai", "claude", "openrouter"].includes(stored)) {
    select.value = stored;
  }
  populateModelSelect();
  select.addEventListener("change", () => {
    try {
      window.localStorage.setItem(PROVIDER_STORAGE_KEY, selectedProvider());
    } catch {
      // Private browsing can block storage; the toggle still works for the session.
    }
    populateModelSelect();
    rememberDraft();
  });
  const modelSelect = document.querySelector("[data-agent-model]");
  if (modelSelect instanceof HTMLSelectElement) {
    modelSelect.addEventListener("change", () => {
      try {
        window.localStorage.setItem(
          modelStorageKey(selectedProvider()),
          selectedModel(),
        );
      } catch {
        // Private browsing can block storage; the selection still works for the session.
      }
      rememberDraft();
    });
  }
}

function buildAskBody(question, selection, conversationId = activeConversationId) {
  const body = {
    question,
    conversation_id: conversationId,
  };
  // Without the developer model picker the server applies its configured
  // defaults, so public pages never request a specific provider or model.
  if (hasModelPicker()) {
    body.provider = selectedProvider();
    body.model = selectedModel();
  }
  const conversation = historyState.conversations.find(
    (item) => item.id === conversationId,
  );
  const previous = [...(conversation?.turns || [])]
    .reverse()
    .find((turn) => turn.payload?.status === "ok" ||
      (turn.payload?.status === "clarification_required" &&
        ["groups", "composition", "window_baseline"].includes(turn.payload?.overview_clarification?.kind)) ||
      (turn.payload?.status == null && turn.payload?.availability_scope && turn.payload?.availability_evidence));
  // A typed Overview prompt supersedes older answered context. If history is
  // unavailable after restart, clarify instead of resurrecting another player.
  if (previous && previous.payload?.status !== "clarification_required") {
    const payload = previous.payload;
    const evidence = payload.semantic_evidence || {};
    const canonical = payload.conversation_context;
    const availability = canonical?.availability_scope || payload.availability_scope;
    const scope = canonical?.scope || (availability ? {season: availability.season, start: availability.start, end: availability.end, phases: [availability.phase]} : payload.opponent_splits?.scope || evidence.scope) || {};
    const profiles = payload.player_profiles || [
      payload.player_profile || payload.reference_player,
    ];
    body.previous_context = {
      question: previous.question.slice(0, 4000),
      players: canonical?.players?.slice(0, 2) || (
        payload.opponent_splits?.player?.player_id && payload.opponent_splits?.player?.player_name
          ? [{
              player_id: payload.opponent_splits.player.player_id,
              player_name: payload.opponent_splits.player.player_name.slice(0, 80),
            }]
          : profiles
              .filter((p) => p?.player?.player_id && p.player.player_name)
              .slice(0, 2)
              .map((p) => ({
                player_id: p.player.player_id,
                player_name: p.player.player_name.slice(0, 80),
              }))
      ),
      analysis_type: canonical?.analysis_type || (availability ? "availability" : null),
      ...(canonical?.publication_id ? {publication_id: canonical.publication_id} : {}),
      availability_scope: availability || null,
      split_question: canonical?.split_question?.slice(0, 4000) || null,
      opponent_splits_question: canonical?.opponent_splits_question?.slice(0, 4000) || null,
      reference_question: canonical?.reference_question?.slice(0, 4000) || null,
      award_reference: canonical?.award_evidence ? {
        award_key: canonical.award_evidence.award_key,
        season: canonical.award_evidence.season,
        performance_phase: canonical.award_evidence.performance_phase,
      } : null,
      scope: {
        season: scope.season || null,
        start: scope.start || scope.start_date || null,
        end: scope.end || scope.as_of || null,
        start_date: scope.start_date || null,
        as_of: scope.as_of || null,
        season_type: scope.season_type || null,
        playoff_round: scope.playoff_round || null,
        ...(scope.report_baseline ? {report_baseline: scope.report_baseline} : {}),
        team_abbr: scope.team_abbr || null,
        opponent_abbr: scope.opponent_abbr || null,
        home_away: scope.home_away || null,
        game_result: scope.game_result || null,
        weekdays: scope.weekdays || null,
        stat_filters: scope.stat_filters || null,
        window: scope.window || null,
        n: scope.n || null,
        seasons: scope.seasons || null,
        phases: (scope.phases || (scope.season_type ? [scope.season_type] : []))
          .filter((phase) =>
            ["Regular Season", "Playoffs", "Both"].includes(phase),
          )
          .slice(0, 2),
      },
      metrics: canonical?.metrics?.slice(0, 24) || (evidence.metrics || [evidence.metric])
        .map((m) => m?.key)
        .filter((key) => ["pts", "reb", "ast", "stl", "blk"].includes(key))
        .slice(0, 5),
    };
  }
  if (selection && selection.playerName) {
    body.selected_player_id = selection.playerId || null;
    body.selected_player_name = selection.playerName;
  }
  if (/^pub_[a-f0-9]{16}$/.test(selection?.publicationId)) {
    const choices = Object.entries(selection.identityChoices || {})
      .filter(([mention, player]) => mention.length > 0 && mention.length <= 80 &&
        Number.isSafeInteger(player?.player_id) && player.player_id > 0 &&
        typeof player.player_name === "string" && player.player_name.length > 0 && player.player_name.length <= 80)
      .slice(0, 6)
      .map(([mention, {player_id, player_name}]) => ({mention, player_id, player_name}));
    const comparisonChoices = Object.entries(selection.comparisonChoices || {})
      .filter(([side, id]) => ["0", "1"].includes(side) && Number.isSafeInteger(id) && id > 0);
    body.previous_context = {
      ...(body.previous_context || {question: question.slice(0, 4000)}),
      publication_id: selection.publicationId,
      ...(selection.restoreClarification ? {
        question: question.slice(0, 4000),
        restore_publication_clarification: true,
      } : {}),
      ...(choices.length ? {publication_identity_choices: choices} : {}),
      ...(comparisonChoices.length ? {publication_comparison_choices: Object.fromEntries(comparisonChoices)} : {}),
    };
  }
  return body;
}

function parseSseChunk(buffer, onEvent) {
  const parts = buffer.split("\n\n");
  const remaining = parts.pop() || "";
  parts.forEach((part) => {
    const lines = part.split("\n");
    const eventLine = lines.find((line) => line.startsWith("event:"));
    const dataLine = lines.find((line) => line.startsWith("data:"));
    if (!dataLine) return;
    const eventName = eventLine ? eventLine.slice(6).trim() : "message";
    let payload;
    try { payload = JSON.parse(dataLine.slice(5).trim()); }
    catch { return; }
    onEvent(eventName, payload);
  });
  return remaining;
}

function renderAskFailure(message, statusText, request) {
  if (request && !requestIsCurrent(request)) return;
  if (request) runtimeFor(request.conversationId).error = {
    message, statusText, question: request.question,
  };
  if (request && !requestIsVisible(request)) return;
  const statusEl = document.querySelector("[data-agent-status]");
  renderPayload({
    answer: message,
    assumptions: [],
    tables: [],
    charts: [],
    metric_definitions: [],
    followups: [],
  });
  if (statusEl) {
    statusEl.textContent = statusText;
    statusEl.hidden = false;
  }
}

async function askQuestionStream(request) {
  const identity = account?.expectedIdentity();
  const headers = {"Content-Type": "application/json"};
  if (identity) {
    // Another tab may already have changed the session cookie.
    headers["X-Ask-Account"] = identity;
    headers["X-Requested-With"] = "NBA Stats Desk";
  }
  const response = await seasonFetch("/api/agent/ask/stream", {
    method: "POST",
    headers,
    body: JSON.stringify(request.body),
    signal: request.controller?.signal,
  });
  if (!requestIsCurrent(request)) {
    await response.body?.cancel();
    return;
  }
  if (account && (response.headers?.get("X-Ask-Account-Changed") === "1" ||
      response.headers?.get("X-Ask-Private") === "1" && identity === "@guest")) {
    await response.body?.cancel();
    await account.refresh();
    const message = "Your account changed. Submit the question again to continue.";
    if (requestIsCurrent(request)) renderAskFailure(message, "Account changed", request);
    else savedView?.notice(message);
    return;
  }
  if (!response.ok) {
    // The server answered (rate limit, validation, ...): surface its detail
    // without automatically submitting a second request.
    let detail = "Ask NBA Stats is unavailable.";
    try {
      const payload = await response.json();
      if (payload && payload.detail) detail = payload.detail;
    } catch {
      // Keep the generic message when the error body is not JSON.
    }
    renderAskFailure(detail, "Unavailable", request);
    return;
  }
  if (!response.body) {
    throw new Error("stream unavailable");
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  const state = request;
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    buffer = parseSseChunk(buffer, (eventName, payload) => {
      state.eventCount += 1;
      handleStreamEvent(eventName, payload, state);
    });
    if (state.finished) {
      // A terminal event owns the outcome; a later transport failure must not
      // replace an already completed answer with a connection error.
      await reader.cancel().catch(() => {});
      break;
    }
  }
  if (!state.finished) {
    throw new Error("stream ended without final event");
  }
}

function askNewQuestion(question) {
  question = String(question).trim();
  if (runtimeFor().inFlight || !question) return;
  if (!activeConversationId) startNewChat();
  const input = document.querySelector("[data-agent-question]");
  const settings = currentAskSettings();
  const submitted = {question, ...settings};
  const conversation = historyState.conversations.find((c) => c.id === activeConversationId);
  const opening = conversation?.turns[0];
  const previous = tabState.drafts[activeConversationId]?.submitted || (opening && {
    question: opening.question.trim(), season: selectedSeason(),
    provider: opening.provider, model: opening.model,
  });
  const sameSearch = previous && Object.keys(submitted).every(
    (key) => previous[key] === submitted[key],
  );
  // The top composer reuses an existing answer, even after later follow-ups.
  // Unsuccessful requests remain eligible for an explicit retry.
  const answered = sameSearch && conversation?.turns.some((turn) =>
    turn.question.trim() === question &&
    turn.provider === settings.provider && turn.model === settings.model &&
    ["ok", "clarification_required"].includes(turn.payload?.status),
  );
  if (answered) return;
  if ((previous || conversation?.turns.length || runtimeFor().error) && !sameSearch) {
    // Leave the original analysis with its submitted search, not the edits
    // that are about to become a separate analysis.
    if (previous) {
      if (input) input.value = previous.question;
      restoreAskSettings(previous);
    }
    startNewChat();
    restoreAskSettings(settings);
  }
  if (input) input.value = question;
  rememberDraft();
  tabState.drafts[activeConversationId].submitted = submitted;
  saveTabs();
  showHistory(false, false);
  return askQuestion(question);
}

function runReport(question) {
  if (runtimeFor().inFlight) return;
  void askQuestion(question);
  runtimeFor().currentAnswerEl?.closest(".agent-turn")?.scrollIntoView({block:"start"});
}

async function askQuestion(question, selection = null) {
  if (runtimeFor().inFlight || !String(question).trim()) return;
  navigationGeneration += 1;
  rememberDraft();
  if (!activeConversationId) startNewChat();
  const owner = runtimeFor();
  const body = buildAskBody(question, selection);
  const request = {conversationId: activeConversationId, question, body, season: selectedSeason(),
    answerText: "", finished: false, eventCount: 0, generation: workspaceGeneration,
    controller: new AbortController()};
  owner.pending = request;
  owner.error = null;
  owner.inFlight = true;
  setBusy(true);
  const statusEl = document.querySelector("[data-agent-status]");
  const submit = document.querySelector("[data-agent-submit]");
  if (statusHideTimer) {
    clearTimeout(statusHideTimer);
    statusHideTimer = null;
  }
  if (statusEl) statusEl.textContent = "Thinking";
  if (statusEl) statusEl.hidden = false;
  if (submit instanceof HTMLButtonElement) submit.disabled = true;
  if (selection && selection.playerName) {
    startTurn(selection.playerName);
  } else {
    runtimeFor().lastQuestion = question;
    startTurn(question);
  }
  try {
    await askQuestionStream(request);
  } catch {
    // A failed connection can hide an accepted request even before the first
    // event arrives. Automatic replay could duplicate work and provider cost.
    renderAskFailure(
      "Ask NBA Stats lost the connection. The request may still be finishing on the server. A manual retry can run the question again.",
      "Failed", request,
    );
  } finally {
    owner.inFlight = false;
    owner.pending = null;
    if (!requestIsCurrent(request)) return;
    if (!requestIsVisible(request)) { renderTabs(); return; }
    setBusy(false);
    renderTabs();
    rememberDraft();
    if (statusEl?.textContent === "Answered") {
      if (statusHideTimer) clearTimeout(statusHideTimer);
      statusHideTimer = setTimeout(() => {
        statusHideTimer = null;
        if (statusEl.textContent === "Answered") statusEl.hidden = true;
      }, 1500);
    }
    if (submit instanceof HTMLButtonElement) submit.disabled = false;
  }
}

const SEND_ICON = '<svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M8 13V3M3.5 7.5 8 3l4.5 4.5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>';

function setBusy(busy) {
  const button = document.querySelector("[data-agent-submit]");
  if (button) {
    if (busy) button.textContent = "…";
    else button.innerHTML = SEND_ICON;
    button.dataset.thinking = String(busy);
  }
  const status = document.querySelector("[data-agent-status]");
  if (status) status.dataset.thinking = String(busy);
  document
    .querySelectorAll(
      ".report-controls button, [data-agent-submit], [data-saved-question-retry], [data-scoring-game-log], [data-agent-provider], [data-agent-model]",
    )
    .forEach((el) => {
      el.disabled = busy;
    });
}

async function initAgentPage() {
  window.addEventListener("resize", resizeQuestionInputs);
  bindExampleButtons();
  initProviderSelect();
  if (document.querySelector("[data-ask-account]")) {
    let initialized = false;
    const updateHistoryScope = () => {
      document.querySelector("[data-history-scope]").hidden = !allowsGuestStorage();
      if (!allowsGuestStorage()) document.querySelector("[data-history-state]").textContent =
        account.isEnabled()
          ? "Recent chats on this page. Use Saved to keep a chat in your account."
          : "Recent chats on this page.";
    };
    account = createAskAccount(preserve => {
      savedView.accountChanged(preserve);
      if (initialized && !preserve) resetWorkspace();
      if (preserve) {
        historyGeneration += 1;
        renderTabs();
        // Restore Save on answers completed while accounts were unavailable
        // without rebuilding the thread or interrupting a pending question.
        const chat = historyState.conversations.find(c => c.id === activeConversationId);
        for (const article of document.querySelectorAll(".agent-turn[data-history-request-id]")) {
          if (!account.isEnabled()) {
            article.querySelector("[data-save-question]")?.remove();
            continue;
          }
          const turn = chat?.turns.find(t => t.request_id === article.dataset.historyRequestId);
          renderSaveQuestion(article, activeConversationId, turn);
        }
      }
      updateHistoryScope();
    });
    savedView = createSavedView(account, (visible, returning) => {
      if (visible) {
        rememberDraft();
        historyVisible = false;
        document.querySelector("[data-chat-history]").hidden = true;
      }
      document.querySelector("[data-chat-analysis]").hidden = visible || historyVisible;
      renderTabs();
      if (!visible) resizeQuestionInputs();
      if (returning && activeConversationId) restoreConversation(activeConversationId);
    });
    await account.refresh();
    updateHistoryScope();
    initialized = true;
  }
  initHistory();
  const form = document.querySelector("[data-agent-form]");
  const input = document.querySelector("[data-agent-question]");
  if (
    !(form instanceof HTMLFormElement) ||
    !(input instanceof HTMLTextAreaElement)
  ) {
    return;
  }
  const url = new URL(window.location.href);
  const profileDraft = url.searchParams.get("draft")?.trim();
  if (profileDraft) {
    startNewChat();
    input.value = profileDraft.slice(0, input.maxLength);
    rememberDraft();
    url.searchParams.delete("draft");
    url.searchParams.delete("publication_id");
    window.history.replaceState(null, "", url);
  }
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const sentQuestion = input.value.trim();
    if (!sentQuestion || runtimeFor().inFlight) return;
    const report = latestFollowupReport();
    if (report) {
      const conversation = historyState.conversations.find(
        (c) => c.id === activeConversationId,
      );
      const reportQuestion = [
        conversation?.turns[0]?.question,
        report?.question,
      ]
        .filter(Boolean)
        .join(" ");
      const suggestions = [
        ...document.querySelectorAll(
          "[data-followup-suggestions] [data-agent-example]",
        ),
      ].map((button) => button.dataset.agentExample);
      const redirect = document.querySelector("[data-followup-redirect]");
      if (
        !followupFitsReport(
          sentQuestion,
          report.payload,
          reportQuestion,
          suggestions,
        )
      ) {
        if (redirect) redirect.hidden = false;
        return;
      }
      if (redirect) redirect.hidden = true;
      await askQuestion(sentQuestion);
      return;
    }
    await askNewQuestion(sentQuestion);
  });
  input.addEventListener("input", () => {
    const redirect = document.querySelector("[data-followup-redirect]");
    if (redirect) redirect.hidden = true;
    rememberDraft();
  });
  document
    .querySelector("[data-followup-new-tab]")
    ?.addEventListener("click", () => {
      const question = input.value.trim();
      if (!question || runtimeFor().inFlight) return;
      startNewChat();
      askNewQuestion(question);
    });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  });
  input.disabled = false;
  setBusy(runtimeFor().inFlight);
}

if (typeof window === "undefined" || window.__NBA_ASK_TEST_HOOKS__) {
  globalThis.__askAgentTest = {
    referenceTable,
    renderTable,
    renderAuxiliaryPayload,
    renderFollowupComposer,
    syncComposerMode,
    turnEvidenceMarkup,
    buildAskBody,
    askQuestion,
    askQuestionStream,
    askNewQuestion,
    handleStreamEvent,
    runtimeFor,
    initHistory,
    startTurn,
    setBusy,
    renderLineChart,
    wrapChartLabel,
    renderBarChart,
    renderChart,
    comparisonExplorerBody,
    renderComparisonExplorer,
    bindComparisonExplorer,
    normalizeAnswerMarkdown,
    renderAnswerMarkdown,
    renderAnswerPayload,
    loadHistoryState,
    saveHistoryState,
    persistHistoryTurn,
    bindExampleButtons,
    restoreConversation,
    clearHistory,
    normalizeHistoryState,
    renderOverviewTable,
    closeConversationTab,
    startNewChat,
    showHistory,
    renderTabs,
    getNavigation: () => ({ ...tabState, activeConversationId }),
  };
}

if (typeof document !== "undefined") {
  document.addEventListener("DOMContentLoaded", initAgentPage);
}
