import {dateLabel, metricAbbreviation, changeClass} from "./ask_presentation.js";

const esc = value => String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;")
  .replaceAll(">", "&gt;").replaceAll('"', "&quot;");
const iso = value => /^\d{4}-\d{2}-\d{2}$/.test(value);
export const seasonOf = date => {
  const year = Number(date.slice(0, 4)) - (date.slice(5, 7) < "07" ? 1 : 0);
  return `${year}-${String(year + 1).slice(-2)}`;
};
const hasPriorSeason = season => season > "2023-24";
const completeMetric = metric => Number.isFinite(metric?.value) && !metric.missing_component_games;
const focuses = {general:"", scoring:" in scoring", playmaking:" in playmaking",
  rebounding:" in rebounding", defense:" in defensive activity", contribution:" beyond scoring"};

export function reportQuestion({names, phases, profile, start, end, period, baseline}) {
  if (!iso(start) || !iso(end) || start > end) throw Error("Choose an ordered date range.");
  if (!["auto","season","prior-year"].includes(baseline)) throw Error("Choose a baseline.");
  const season = seasonOf(end);
  // "Regular season and playoffs" can mean a split for one player.
  // Both phases here always describe one pooled window for every player.
  const phase = phases.length === 2 ? "season across both phases" : phases[0].toLowerCase();
  const phaseClause = phases.length === 2 ? "in both phases" : `in the ${phase}`;
  const pair = names.length === 2;
  const recent = ["5", "10", "15"].includes(period);
  if (!pair && !recent && period !== "season" && baseline !== "auto" && seasonOf(start) !== season)
    throw Error("Choose dates within one season for a season baseline.");
  if (!pair && baseline === "prior-year" && !hasPriorSeason(season))
    throw Error("Previous season is outside available coverage.");
  if (pair && recent) throw Error("Use shared dates to compare players.");
  if (pair && names[0].toLowerCase() === names[1].toLowerCase())
    throw Error("Choose two different players.");
  const window = period === "season" ? `in the ${season} ${phase}`
    : recent ? `in the last ${period} games of the ${season} ${phase} as of ${end}`
    : `from ${start} through ${end} ${phaseClause}`;
  if (pair) return `Compare ${names[0]} and ${names[1]} ${window}.`;
  const reference = baseline === "auto" ? "" : ` using ${baseline} baseline`;
  return `How did ${names[0]} perform${focuses[profile] || ""} ${window}${reference}?`;
}

// Reuse the normal Ask endpoint, conversation ownership, publication pin and
// result validation. Never broaden a filtered or round-specific report.
export function mountReportControls(root, payload, names, submit) {
  const evidence = payload.semantic_evidence;
  const scope = evidence.scope;
  if (payload.status !== "ok" || !iso(scope.start) || !iso(scope.end) ||
      !names.every(Boolean) || !scope.phases?.length || scope.playoff_round ||
      scope.baseline_playoff_round || scope.first_appearances ||
      (scope.comparison_intent?.baseline_period && !scope.report_baseline) ||
      scope.comparison_intent?.requested_group || scope.team_abbr || scope.opponent_abbr ||
      scope.home_away || scope.game_result || scope.weekdays?.length || scope.stat_filters?.length) return;
  const pair = names.length === 2;
  const season = seasonOf(scope.end);
  const wholeSeason = !scope.explicit_start && !scope.recent_appearances &&
    !scope.explicit_end && seasonOf(scope.start) === season;
  const form = document.createElement("form");
  form.className = "report-controls";
  form.setAttribute("aria-label", "Report settings");
  form.innerHTML = `
    <label>Period<select name="period" class="select">
      <option value="dates">Report dates</option>
      ${pair ? "" : [5,10,15].map(n => `<option value="${n}">Last ${n} appearances</option>`).join("")}
      <option value="season">${season} season</option>
      <option value="custom">Custom dates</option>
    </select></label>
    <label data-dates hidden>From<input class="input" type="date" name="start" value="${scope.start}" required /></label>
    <label data-dates hidden>Through<input class="input" type="date" name="end" value="${scope.end}" required /></label>
    ${pair ? "" : `<label data-baseline>Baseline<select name="baseline" class="select">
      <option value="auto">Previous period</option>
      <option value="season">Season average</option>
      ${payload.publication_id ? "" : '<option value="prior-year">Previous season</option>'}
    </select></label>
    <label data-peer hidden>Compare with<input name="peer" class="input" placeholder="Full player name" maxlength="80" autocomplete="off" /></label>`}
    <button type="submit" class="button">Update report</button>
    ${pair ? "" : '<button type="button" class="button secondary" data-compare aria-expanded="false">+ Compare player</button>'}
    <p class="meta" data-hint role="status"></p>`;
  const {period, start, end, peer, baseline} = form.elements;
  const hint = form.querySelector("[data-hint]");
  if (wholeSeason && !scope.report_baseline) period.value = "season";
  if (baseline && [...baseline.options].some(option => option.value === scope.report_baseline)) {
    baseline.value = scope.report_baseline;
  }
  if (scope.recent_appearances && ["5","10","15"].includes(String(scope.recent_appearances))) {
    period.value = String(scope.recent_appearances);
  }
  const toggle = form.querySelector("[data-compare]");
  function sync() {
    const comparing = pair || peer.required;
    const custom = period.value === "custom";
    form.querySelectorAll("[data-dates]").forEach(el => el.hidden = !custom);
    start.disabled = end.disabled = !custom;
    end.min = start.value;
    form.querySelector("[type=submit]").textContent = comparing && !pair ? "Compare players" : "Update report";
    if (baseline) {
      form.querySelector("[data-baseline]").hidden = comparing;
      baseline.options[0].text = period.value === "season" && payload.publication_id
        ? "Available data" : period.value === "season"
        ? (scope.phases.length === 1 && scope.phases[0] === "Playoffs" ? "Regular season" : "Previous season")
        : "Previous period";
      baseline.disabled = period.value === "season";
      const prior = baseline.querySelector('[value="prior-year"]');
      if (prior) {
        const anchor = custom && iso(end.value) ? seasonOf(end.value) : season;
        prior.disabled = prior.hidden = !hasPriorSeason(anchor);
      }
      if (baseline.disabled || baseline.selectedOptions[0]?.disabled) baseline.value = "auto";
    }
    hint.textContent = comparing ? "Both players use the same dates and phase."
      : ["5","10","15"].includes(period.value) ? `Through ${dateLabel(scope.end)} · Only recorded appearances count.`
      : baseline.value === "season" ? "The season average includes games in the selected period." : "";
    hint.hidden = !hint.textContent;
  }
  form.addEventListener("change", sync);
  toggle?.addEventListener("click", () => {
    peer.required = !peer.required;
    form.querySelector("[data-peer]").hidden = !peer.required;
    toggle.textContent = peer.required ? "Cancel comparison" : "+ Compare player";
    toggle.setAttribute("aria-expanded", String(peer.required));
    for (const option of period.options) {
      if (["5","10","15"].includes(option.value)) option.disabled = peer.required;
    }
    if (period.selectedOptions[0].disabled) period.value = "dates";
    sync();
    if (peer.required) peer.focus();
  });
  form.addEventListener("submit", event => {
    event.preventDefault();
    try {
      const other = peer?.required ? peer.value.trim() : "";
      if (peer?.required && (!/^[\p{L}\p{M} .’'-]+$/u.test(other) || !/\p{L}/u.test(other)))
        throw Error("Enter a player name.");
      const custom = period.value === "custom";
      const question = reportQuestion({names:other ? [...names, other] : names,
        phases:scope.phases, profile:evidence.presentation?.profile,
        start:custom ? start.value : scope.start, end:custom ? end.value : scope.end,
        period:period.value, baseline:baseline?.value || "auto"});
      submit(question);
    } catch (error) {
      hint.hidden = false;
      hint.textContent = error.message;
    }
  });
  sync();
  root.querySelector("[data-agent-profile]").after(form);
}

export function reportHighlights(view) {

  const preferred = view.policy?.profile === "general"
    ? ["pts", "reb", "ast", "ts_pct"] : [view.preferredMetric];
  const metrics = [...new Set([...preferred, ...view.metrics.map(m => m.key)])]
    .map(key => view.metrics.find(m => m.key === key))
    .filter(completeMetric).slice(0,4);
  if (!metrics.length) return "";
  const comparable = m => m.sample?.comparison_eligible && Number.isFinite(m.display_change);
  const cards = metrics.map(m => {
    const delta = comparable(m) ? m.display_change : null;
    const label = Number.isFinite(delta) ? `<span class="${changeClass(m,delta)}">${delta >= .05 ? "+" : ""}${Math.abs(delta)<.05 ? "0.0" : delta.toFixed(1)}${m.unit === "percent" ? " pp" : ""}</span>` : "";
    return `<div><dt>${esc(metricAbbreviation(m))}</dt><dd>${m.value.toFixed(1)}${m.unit === "percent" ? "%" : ""} ${label}</dd></div>`;
  });
  return `<dl class="report-stats">${cards.join("")}</dl>${metrics.some(comparable) ? `<p class="meta report-reference">Change vs. ${esc(view.comparison)}</p>` : ""}`;
}

const columns = ["pts", "reb", "ast", "stl", "blk", "min"];
const display = value => Number.isFinite(value) ? String(+value.toFixed(1)) : "—";
export function reportContext(view) {
  if (!["general","scoring"].includes(view.policy?.profile)) return "";
  const rows = ["min","fga","fta","ts_pct","pts_per36"].map(key =>
    view.allMetrics.find(m => m.key === key && completeMetric(m) && m.sample?.comparison_eligible &&
      Number.isFinite(m.display_change) && Number.isFinite(m.previous?.value)))
    .filter(Boolean);
  if (rows.length < 2) return "";
  return `<details class="report-breakdown"><summary>Scoring breakdown</summary>
    <p class="meta">${esc(view.range)} vs. ${esc(view.comparison)}</p>
    <table class="report-games"><thead><tr><th>Stat</th><th>Baseline</th><th>Current</th><th>Change</th></tr></thead>
    <tbody>${rows.map(m => {
      const unit = m.unit === "percent" ? "%" : "";
      const delta = m.display_change;
      return `<tr><th scope="row">${esc(metricAbbreviation(m))}</th><td>${m.previous.value.toFixed(1)}${unit}</td><td>${m.value.toFixed(1)}${unit}</td><td>${delta >= .05 ? "+" : ""}${Math.abs(delta) < .05 ? "0.0" : delta.toFixed(1)}${unit ? " pp" : ""}</td></tr>`;
    }).join("")}</tbody></table>
    <p class="meta">Per-game volume, shooting efficiency and points per 36 minutes describe different aspects of scoring. These comparisons cannot establish cause.</p>
  </details>`;
}

export function reportCharts(payload) {
  const charts = Array.isArray(payload.charts) ? payload.charts : [];
  const extra = payload.semantic_evidence.metrics.filter(m =>
    ["min","ts_pct"].includes(m.key) && m.trend?.points?.length &&
    !charts.some(c => c.series?.[0]?.key === m.key));
  return [...charts, ...extra.map(m => ({
    type:"line", title:m.label, grain:m.trend.grain, y_label:m.label,
    series:[{key:m.key, label:m.label, points:m.trend.points}],
  }))];
}

export function reportLog(games) {
  if (!games?.length) return "";
  const rows = games.slice().reverse().map(g =>
    `<tr><th scope="row">${esc(dateLabel(g.date))}</th><td>${esc(g.opponent || "—")}</td>${columns.map(key => `<td>${display(g[key])}</td>`).join("")}</tr>`);
  return `<details class="report-log"><summary>Game log · ${games.length} appearances</summary>
    <div class="table-scroll" tabindex="0" role="region" aria-label="Game log">
    <table class="report-games"><thead><tr><th>Date</th><th>Opp</th>${columns.map(k => `<th>${k.toUpperCase()}</th>`).join("")}</tr></thead>
    <tbody>${rows.join("")}</tbody></table></div></details>`;
}

export function bindGameInspection(root, chart, games) {
  if (!games?.length || chart.grain !== "daily") return;
  const readout = root.querySelector("[data-game-readout]");
  if (!readout) return;
  root.querySelectorAll(".agent-point").forEach((mark, i) => {
    const matches = games.filter(g => g.date === chart.series[0].points[i]?.x);
    if (matches.length !== 1) return;
    const [game] = matches;
    const inspect = () => {
      readout.textContent = [dateLabel(game.date), game.opponent,
        ...columns.map(k => `${display(game[k])} ${k.toUpperCase()}`)].filter(Boolean).join(" · ");
      readout.hidden = false;
    };
    for (const event of ["focus","pointerenter","click"]) mark.addEventListener(event, inspect);
  });
}
