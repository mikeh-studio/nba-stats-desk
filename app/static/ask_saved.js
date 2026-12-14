import {seasonOf} from "./ask_reports.js";
import {comparisonPresentation} from "./ask_comparison.js";
import {gamePerformance} from "./ask_game_report.js";
import {overviewPresentation} from "./ask_presentation.js";
import {withholdKnownInvalid} from "./ask_claim_rollout.js";
import {semanticText} from "./semantic_presentation.js";

function savedAnswer(payload) {
  if (withholdKnownInvalid(payload)) return "This answer could not be verified.";
  const comparison = comparisonPresentation(payload);
  const overview = comparison || payload.award_evidence || gamePerformance(payload)
    ? null : overviewPresentation(payload);
  const notes = Array.isArray(payload.scope_assumptions) ? payload.scope_assumptions : [];
  if (comparison) {
    return [
      ...notes, comparison.verdict.text, comparison.verdict.note,
      ...comparison.areas.map(area => area.text),
      ...comparison.insights.flatMap(insight => [insight.text, insight.evidence]),
    ].filter(Boolean).join("\n\n");
  }
  if (overview) {
    return [...notes, ...overview.paragraphs, ...overview.insights.map(insight => insight.text)]
      .filter(Boolean).join("\n\n");
  }
  return semanticText(payload.answer, payload).trim();
}

export function canSaveQuestion(turn) {
  const payload = turn?.payload;
  return Boolean(payload && (payload.status === "ok" || payload.status == null) &&
    !withholdKnownInvalid(payload) && savedAnswer(payload));
}

function dateRange(start, end) {
  const dates = [...new Set([start, end].filter(date => /^\d{4}-\d{2}-\d{2}$/.test(date)))];
  return dates.join(" through ");
}

function snapshotTurn(turn) {
  const payload = turn.payload;
  const evidence = payload.semantic_evidence;
  const coverage = payload.source_coverage;
  const scope = payload.conversation_context?.scope || evidence?.scope ||
    evidence?.current?.scope || payload.research_scope || payload.availability_scope ||
    payload.opponent_splits?.scope || payload.reference_evidence?.scope || {};
  const provenance = evidence?.provenance || evidence?.current?.provenance ||
    payload.reference_evidence?.provenance || payload.research?.provenance;
  const publicationId = [payload.publication_id, coverage?.publication_id,
    payload.conversation_context?.publication_id].find(id => /^pub_[0-9a-f]{16}$/.test(id));
  const dateWindow = dateRange(scope.start || scope.start_date || scope.window_start,
    scope.end || scope.end_date || scope.window_end || scope.as_of);
  const freshness = coverage?.last || provenance?.data_through || evidence?.data_through;
  const through = (freshness && typeof freshness === "object" ? Object.values(freshness) : [freshness])
    .filter(date => /^\d{4}-\d{2}-\d{2}$/.test(date)).sort().at(-1);
  const sourceLabels = [...new Set([
    publicationId && "Verified publication",
    provenance?.source || (!publicationId && evidence?.source),
    payload.award_evidence?.source_url && "NBA award record",
    payload.study_id && "Published teammate study",
    payload.availability_evidence && "NBA availability evidence",
  ].filter(label => typeof label === "string" && label))];
  const profiles = Array.isArray(payload.player_profiles) ? payload.player_profiles : [];
  const playerNames = [...new Set([payload.player_profile, ...profiles]
    .map(profile => profile?.player?.player_name)
    .filter(name => typeof name === "string" && name.trim()))];
  // Overview queries may load extra seasons solely for a reference period.
  let seasons = Array.isArray(scope.seasons) ? scope.seasons : [];
  if (/^\d{4}-\d{2}-\d{2}$/.test(scope.start) && /^\d{4}-\d{2}-\d{2}$/.test(scope.end)) {
    const first = seasonOf(scope.start), last = seasonOf(scope.end);
    seasons = seasons.filter(s => first <= s && s <= last);
  }
  const season = (publicationId && (coverage?.season || scope.season)) || seasons.join(", ") ||
    scope.season || coverage?.season || payload.award_evidence?.season ||
    turn.season || "";
  return {
    question: turn.question,
    answer: savedAnswer(payload) || "No answer returned.",
    season: String(season),
    ...(playerNames.length ? {player_names: playerNames} : {}),
    context: {
      ...(publicationId ? {publication_id: publicationId} : {}),
      ...(dateWindow || through ? {
        date_window: [dateWindow, through && `Data through ${through}`].filter(Boolean).join(" · "),
      } : {}),
      ...(sourceLabels.length ? {source_label: sourceLabels.join(" · ")} : {}),
    },
  };
}

export async function savedSnapshot(conversation, title, turn) {
  const kind = turn ? "question" : "chat";
  const turns = (turn ? [turn] : conversation.turns).map(snapshotTurn);
  const identity = JSON.stringify([kind, conversation.id, turn?.request_id]);
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(identity));
  const sourceId = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
  const snapshot = {
    kind, source_id: sourceId,
    title: title || Array.from(turns[0].question).slice(0, 200).join(""),
    turns,
  };
  const length = value => Array.from(value).length;
  if (turns.length > 32 || turns.some(item => length(item.question) > 2000 ||
      length(item.answer) > 32000 || length(item.season) > 128 ||
      item.player_names?.length > 24 || item.player_names?.some(name => length(name) > 100) ||
      length(item.context.source_label || "") > 256) ||
      new TextEncoder().encode(JSON.stringify(snapshot)).length > 100 * 1024) {
    throw new Error(turn ? "This answer is too large to save." :
      "This chat is too large to save in full. You can save its answered questions individually.");
  }
  return snapshot;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function itemType(kind) {
  return kind === "chat" ? "Chat" : "Question";
}

export function createSavedView(account, onVisibility) {
  const trigger = document.querySelector("[data-saved-open]");
  const panel = document.querySelector("[data-saved-panel]");
  const guest = panel.querySelector("[data-saved-signed-out]");
  const library = panel.querySelector("[data-saved-library]");
  const search = panel.querySelector("[data-saved-search]");
  const filters = [...panel.querySelectorAll("[data-saved-kind]")];
  const more = panel.querySelector("[data-saved-more]");
  const list = panel.querySelector("[data-saved-list]");
  const state = panel.querySelector("[data-saved-state]");
  const detail = panel.querySelector("[data-saved-detail]");
  let requestVersion = 0;
  let noticeVersion = 0;
  let offset = 0;
  let kind = "";
  let timer;

  // A rejected save clears the old account before the refreshed identity
  // arrives. Carry only this generic error through that second transition.
  let keepNoticeOnRefresh = false;
  function notice(message, keepOnRefresh = false) {
    keepNoticeOnRefresh = keepOnRefresh;
    const current = ++noticeVersion;
    const feedback = document.querySelector("[data-saved-notice]");
    feedback.textContent = message;
    if (message) setTimeout(() => {
      if (current === noticeVersion) feedback.textContent = "";
    }, 6000);
  }

  function clear() {
    requestVersion += 1;
    clearTimeout(timer);
    detail.replaceChildren();
    detail.hidden = true;
    list.replaceChildren();
    more.hidden = true;
    more.disabled = false;
    state.textContent = "";
    offset = 0;
  }

  function setVisible(visible, returning = false) {
    if (panel.hidden === !visible) return;
    if (visible && !account.isEnabled()) return;
    clear();
    panel.hidden = !visible;
    trigger.setAttribute("aria-pressed", String(visible));
    onVisibility(visible, returning);
    if (visible) {
      render();
      if (account.isSignedIn()) search.focus();
      else guest.querySelector("button").focus();
    }
  }

  function render() {
    trigger.hidden = !account.isEnabled();
    guest.hidden = account.isSignedIn();
    library.hidden = !account.isSignedIn();
    if (!panel.hidden && !account.isEnabled()) setVisible(false);
    if (!panel.hidden && account.isSignedIn()) loadList();
  }

  function accountChanged(preserve) {
    clear();
    if (!keepNoticeOnRefresh) notice("");
    keepNoticeOnRefresh = false;
    if (!preserve) {
      kind = "";
      search.value = "";
      syncFilters();
    }
    render();
  }

  function syncFilters() {
    filters.forEach(button => {
      button.setAttribute("aria-pressed", String(button.dataset.savedKind === kind));
    });
  }

  function listEntry(item) {
    const button = element("button", "agent-history-item");
    button.type = "button";
    const title = element("span", "agent-history-title", item.title);
    const summary = [
      itemType(item.kind), item.season,
      item.kind === "chat" && `${item.turn_count} ${item.turn_count === 1 ? "turn" : "turns"}`,
    ].filter(Boolean).join(" · ");
    button.append(title, element("span", "agent-history-meta", summary));
    button.addEventListener("click", () => openItem(item.id));
    return button;
  }

  async function loadList() {
    if (panel.hidden || !account.isSignedIn()) return;
    const current = ++requestVersion;
    const q = search.value.trim();
    const parameters = {limit: 25, offset, ...(kind ? {kind} : {})};
    if (!offset) list.replaceChildren();
    more.disabled = true;
    state.textContent = "Loading saved items…";
    try {
      const result = q
        ? await account.savedRequest("/api/saved/search", {
          method: "POST", body: {...parameters, q},
        })
        : await account.savedRequest(`/api/saved?${new URLSearchParams(parameters)}`);
      if (current !== requestVersion) return;
      list.append(...result.items.map(listEntry));
      offset += result.items.length;
      state.textContent = result.total ? "" :
        (search.value.trim() ? "No saved items match your search." : "No saved items here yet.");
      more.hidden = offset >= result.total || !result.items.length;
    } catch {
      if (current === requestVersion) state.textContent = "Saved items could not load. Try opening Saved again.";
    } finally {
      if (current === requestVersion) more.disabled = false;
    }
  }

  async function openItem(id) {
    const current = ++requestVersion;
    state.textContent = "Opening saved item…";
    const path = `/api/saved/${encodeURIComponent(id)}`;
    try {
      const {item} = await account.savedRequest(path);
      if (current !== requestVersion) return;
      const back = element("button", "button secondary", "Back to Saved");
      back.type = "button";
      back.addEventListener("click", () => {
        clear();
        render();
        search.focus();
      });
      const remove = element("button", "button subtle", "Remove from Saved");
      remove.type = "button";
      remove.addEventListener("click", async () => {
        if (!window.confirm("Remove this item from Saved?")) return;
        remove.disabled = true;
        try {
          await account.savedRequest(path, {method: "DELETE"});
          if (current !== requestVersion) return;
          back.click();
          notice("Removed from Saved.");
        } catch {
          if (current === requestVersion) notice("Couldn’t remove the saved item.");
        } finally {
          remove.disabled = false;
        }
      });
      const actions = element("div", "ask-account-actions");
      actions.append(back, remove);
      const heading = element("h2", "ask-saved-heading", item.title);
      heading.tabIndex = -1;
      detail.replaceChildren(actions, heading);
      for (const turn of item.turns) {
        const article = element("article", "agent-turn ask-saved-turn");
        const context = turn.context || {};
        article.append(
          element("h3", "agent-turn-question", turn.question),
          element("p", "meta", [
            turn.season, context.date_window, context.source_label, context.publication_id,
          ].filter(Boolean).join(" · ")),
          element("p", "ask-saved-answer", turn.answer),
        );
        detail.append(article);
      }
      library.hidden = true;
      detail.hidden = false;
      heading.focus();
    } catch {
      if (current === requestVersion) state.textContent = "This saved item could not be opened.";
    }
  }

  function resetList() {
    clear();
    loadList();
  }

  trigger.addEventListener("click", () => {
    if (panel.hidden) setVisible(true);
    else {
      clear();
      render();
      if (account.isSignedIn()) search.focus();
    }
  });
  panel.querySelector("[data-saved-close]").addEventListener("click", () => {
    setVisible(false, true);
    trigger.focus();
  });
  panel.querySelector("[data-saved-sign-in]").addEventListener("click", () => account.open(() => {
    setVisible(true);
    search.focus();
  }));
  filters.forEach(button => button.addEventListener("click", () => {
    kind = button.dataset.savedKind;
    syncFilters();
    resetList();
  }));
  search.addEventListener("input", () => {
    clear();
    timer = setTimeout(loadList, 200);
  });
  more.addEventListener("click", loadList);

  return {
    accountChanged,
    hide: () => setVisible(false),
    isVisible: () => !panel.hidden,
    notice,
    save(snapshot) {
      const submit = async () => {
        const displayed = noticeVersion;
        try {
          await account.savedRequest("/api/saved", {method: "POST", body: snapshot});
          if (displayed === noticeVersion) notice(`${itemType(snapshot.kind)} saved.`);
          if (!panel.hidden && detail.hidden) resetList();
        } catch (error) {
          if (error.status === 401 || error.status === 409) {
            notice("Your session changed. Sign in and save again.", true);
          } else if (error.status === 422 && error.detail === "Your library holds up to 100 items.") {
            notice("Saved holds up to 100 items. Remove an item to make room.");
          } else if (error.status === 422) {
            notice("This item can’t be saved because its format or size isn’t supported.");
          } else {
            notice(error.status === 413 ? "This item is too large to save." : "Couldn’t save this item. Try again.");
          }
        }
      };
      if (account.isSignedIn()) return submit();
      account.open(submit, true);
    },
  };
}
