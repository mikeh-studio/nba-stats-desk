import {comparisonDistribution, distributionNumber} from "./comparison_distribution.js";
import {claimMode, observeClaims} from "./ask_claim_rollout.js";
// Exact canonical evidence -> final DOM relationships; rendered text is never an oracle.
export const UI_CLAIM_VERSION = "ask_ui_claim_bindings/1";
const finite = Number.isFinite,
  clone = (v) => structuredClone(v);
const equal = (a, b) => {
  if (Object.is(a, b)) return true;
  if (
    a === null ||
    b === null ||
    typeof a !== "object" ||
    typeof b !== "object" ||
    Array.isArray(a) !== Array.isArray(b)
  )
    return false;
  const keys = Object.keys(a);
  return (
    keys.length === Object.keys(b).length &&
    keys.every((k) => Object.hasOwn(b, k) && equal(a[k], b[k]))
  );
};
function assertFiniteTree(value) {
  if (typeof value === "number" && !finite(value))
    throw Error("Nonfinite canonical evidence");
  if (value && typeof value === "object")
    Object.values(value).forEach(assertFiniteTree);
}
const num = (v, d = 1, zero = false) =>
  finite(v) ? (zero && Math.abs(v) < 0.05 ? 0 : v).toFixed(d) : "Unavailable";
const ordinal = (v) => {
  const n = Math.round(v),
    r = n % 100;
  return `${n}${r >= 11 && r <= 13 ? "th" : { 1: "st", 2: "nd", 3: "rd" }[n % 10] || "th"}`;
};
const date = (v) =>
  /^\d{4}-\d{2}-\d{2}$/.test(v || "")
    ? new Intl.DateTimeFormat("en-US", {
        month: "short",
        day: "numeric",
        year: "numeric",
        timeZone: "UTC",
      }).format(new Date(`${v}T00:00:00Z`))
    : String(v || "");
const suffix = (u) =>
  u === "percent"
    ? "%"
    : u === "minutes per game"
      ? " min"
      : u === "per 36 minutes"
        ? " /36"
        : "";
const fmt = (v, u) => num(v) + (finite(v) && u === "percent" ? "%" : "");
const baselineChangeField = metric => metric.sample ? "display_change" : "change";
export const hasOverviewRank = metric => finite(metric.percentile) && metric.sample?.status !== "limited";
export const recentOverviewRange = scope =>
  `Recent comparison · ${date(scope.start)} – ${date(scope.end)} vs ${date(scope.previous_start)} – ${date(scope.previous_end)}`;
export function overviewColumns(evidence, metrics) {
  const recent = evidence.recent_comparison;
  const recentAvailable = Array.isArray(recent?.metrics)
    && recent.metrics.some(metric => finite(metric.change) && metrics.some(m => m.key === metric.key))
    && ["start", "end", "previous_start", "previous_end"].every(key =>
      /^\d{4}-\d{2}-\d{2}$/.test(recent[key]) && finite(Date.parse(recent[key])));
  return {
    league: metrics.some(hasOverviewRank),
    change: metrics.some(metric => finite(metric[baselineChangeField(metric)]))
      ? "baseline" : recentAvailable ? "recent" : null,
  };
}
export function overviewChange(evidence, metric, mode) {
  if (mode === "recent") {
    const index = evidence.recent_comparison.metrics.findIndex(row => row.key === metric.key);
    const recent = evidence.recent_comparison.metrics[index];
    return recent
      ? {value: recent.change, unit: recent.change_unit, path: ["recent_comparison", "metrics", index, "change"]}
      : {};
  }
  const field = baselineChangeField(metric);
  return {
    value: metric[field],
    unit: metric.change_unit || metric.unit,
    path: Object.hasOwn(metric, field) ? [field] : null,
  };
}
export function claimSource(document, path) {
  let v = document;
  for (const k of path) {
    if (
      v === null ||
      typeof v !== "object" ||
      !Object.hasOwn(v, k) ||
      ["__proto__", "constructor", "prototype"].includes(k)
    )
      throw Error("Missing or unsafe canonical source");
    v = v[k];
  }
  return v;
}
export function prepareClaimEvidence(payload) {
  return clone(
    Object.fromEntries(
      [
        "semantic_evidence", "player_profile", "player_profiles",
        ...(payload.opponent_splits ? ["opponent_splits", "tables"] : []),
      ]
        .filter((k) => Object.hasOwn(payload, k))
        .map((k) => [k, payload[k]]),
    ),
  );
}
export const UI_CLAIM_GAPS = {
  overview: [
    "Generated prose and takeaways",
    "Overview time-series, profiles, generated sample prose",
  ],
  comparison: ["Generated prose, profile cards, methodology prose"],
  drawer: [
    "Freeform percentile methodology note and legacy missing sample-count fields; data-source truth and statistical methodology remain separate from presentation fidelity",
  ],
  opponent_splits: [],
  legacy: [
    "Other routes, generic charts/tables, comparison explorer, standalone Research",
  ],
};
export function formatClaim(v, f, c = {}) {
  const m = c.metric || {},
    e = c.evidence || {};
  switch (f) {
    case "abbreviation":
      return (
        {
          pts: "PTS",
          reb: "REB",
          ast: "AST",
          stl: "STL",
          blk: "BLK",
          tov: "TOV",
          min: "MIN",
          fg3m: "3PM",
          fg3a: "3PA",
          fg3_pct: "3P%",
          fga: "FGA",
          fta: "FTA",
          fg_pct: "FG%",
          ft_pct: "FT%",
          efg_pct: "eFG%",
          ts_pct: "TS%",
          pts_per36: "PTS/36",
          ast_per36: "AST/36",
        }[v] ||
        m.label ||
        v
      );
    case "detail-label":
      return `${v}${c.unit}`;
    case "peer-heading":
      return `${formatClaim(c.metricKey, "abbreviation", { metric: { label: c.label } })} · ${v.kind === "position" ? { Guard: "Guards", Wing: "Wings/forwards", Big: "Bigs/centers" }[v.group] || v.group : "League-wide"}`;
    case "peer-standing":
      return `${v.mode === "ordinal" ? `${v.tied ? "Tied " : ""}${ordinal(v.rank)} of ${v.cohort_size}` : `${v.percentile.toFixed(1)}% of other qualifiers below this value`} · ${v.cohort_size} qualifiers · ${v.season || ""} ${v.phases.join(" + ")}`;
    case "peer-sample":
      return `${v.start} through ${v.end} · at least ${v.qualification.min_games} complete appearances${finite(v.classified_players) ? ` · ${v.classified_players}/${v.eligible_players} eligible players classified` : ""}`;
    case "peer-bin":
      return `${v.start.toFixed(1)} to ${v.end.toFixed(1)}: ${v.count} players`;
    case "peer-bin-geometry":
      return String(
        {
          x: (c.index * 240) / c.length,
          y: 60 - (55 * v.count) / c.max,
          width: Math.max(1, 240 / c.length - 1),
          height: (55 * v.count) / c.max,
        }[c.coordinate],
      );
    case "variation-count":
      return `${v} complete appearances · one dot per game · shaded middle 50% · dashed median · gold highs${c.truncated ? " · latest " + c.displayed + " games plotted; summaries and high use the full sample" : ""}`;
    case "variation-geometry": {
      const y = (n) => 112 - (90 * (n - c.min)) / (c.max - c.min || 1);
      return String(
        c.coordinate === "height" ? Math.max(1, y(v) - y(c.q3)) : y(v),
      );
    }
    case "text":
      return String(v ?? "");
    case "number":
      return num(v);
    case "ordinal":
      return ordinal(v);
    case "meter":
      return String(Math.round(v));
    case "overview-meter":
      return String(Math.round(Math.max(0, Math.min(100, v))));
    case "overview-value":
      return (
        (finite(v) ? num(v, 1, true) + suffix(m.unit || "per game") : "—") +
        (m.sample?.status === "limited" ? " Limited" : "")
      );
    case "overview-value-aria":
      return finite(v)
        ? `${num(v, 1, true)} ${m.unit || "per game"}`
        : "Unavailable";
    case "change":
      return finite(v)
        ? (v >= 0.05 ? "+" : "") +
            num(v, 1, true) +
            (m.change_unit === "percentage points"
              ? " pp"
              : (m.change_unit || m.unit) === "percent"
                ? ""
                : suffix(m.change_unit || m.unit || "per game"))
        : "—";
    case "change-aria":
      return finite(v)
        ? `${num(v, 1, true)} ${m.change_unit || m.unit || "per game"}`
        : "Comparison unavailable";
    case "overview-recent-scope":
      return recentOverviewRange(v);
    case "comparison-value":
      return (
        num(v) +
        (m.missing_component_games
          ? `Partial: ${m.valid_games}/${m.observed_games} games`
          : "")
      );
    case "comparison-percentile":
      return `${ordinal(v)} percentile`;
    case "comparison-summary":
      return distributionNumber(v);
    case "comparison-plot-label":
      return `${c.player} ${c.label}: game-by-game distribution over ${v} recorded games`;
    case "comparison-box-position":
      return String(Number((5 + 90 * (v - c.lo) / (c.hi - c.lo)).toFixed(3)));
    case "comparison-box-width": {
      const x = (value) => Number((5 + 90 * (value-c.lo)/(c.hi-c.lo)).toFixed(3));
      return String(Number((x(c.q3)-x(v)).toFixed(3)));
    }
    case "comparison-mean-position": {
      const x = Number((5 + 90 * (v-c.lo)/(c.hi-c.lo)).toFixed(3));
      return `${x},6 ${Number((x+1.8).toFixed(3))},12 ${x},18 ${Number((x-1.8).toFixed(3))},12`;
    }
    case "comparison-axis":
      return distributionNumber(comparisonDistribution(v)[c.endpoint]);
    case "comparison-precision":
      return m.missing_component_games ? "Unavailable" : num(v, 3);
    case "comparison-precision-gap":
      return [m.left, m.right].every((side) => side && finite(side.value) && !side.missing_component_games) && finite(v) ? num(Math.abs(v), 3) : "Unavailable";
    case "comparison-margin":
      return `+${num(Math.abs(v))}`;
    case "scope":
      return `${e.scope.phases.join(" + ")} · ${date(e.scope.start)} – ${date(e.scope.end)}`;
    case "overview-scope":
      return `Versus ${(e.scope.previous_phases || e.scope.phases).join(" + ")} · ${date(e.scope.previous_start)} – ${date(e.scope.previous_end)}`;
    case "detail-value":
      return (
        num(v, m.requested_decimals ?? 1) +
        (c.unit === "percent" && finite(v) ? "%" : "") +
        `${m.valid_games} of ${m.observed_games} games${m.missing_component_games ? " · partial inputs" : ""}` +
        (c.unit === "percent"
          ? Object.entries(m.components || {})
              .filter(([k]) => ["fga", "fg3a", "fta"].includes(k))
              .map(
                ([k, x]) =>
                  `${num(x, 0)} ${k === "fg3a" ? "3PA" : k.toUpperCase()}`,
              )
              .join(" · ")
          : "")
      );
    case "impact":
      return num(v, c.key === "ws48" ? 3 : 1);
    case "drawer-title":
      return `${m.display_label || m.label} · ${c.name}`;
    case "drawer-scope":
      return `${date(e.scope.start)} – ${date(e.scope.end)} · ${e.scope.phases.join(" + ")}`;
    case "drawer-value":
      return fmt(v, m.unit);
    case "drawer-count":
      if (!finite(v) || v < 0)
        throw Error("Unavailable canonical sample count");
      return String(v);
    case "drawer-quartiles":
      return finite(v)
        ? `${fmt(v, m.unit)} – ${fmt(c.summary.q3, m.unit)}`
        : "Unavailable";
    case "drawer-rank":
      return c.view === "across_games"
        ? `Period ${m.unit === "percent" ? "pooled percentage" : "average"}`
        : finite(v)
          ? `${ordinal(v)} percentile`
          : m.percentile_label || "Not ranked";
    case "drawer-axis":
      return c.coordinate === "count"
        ? String(c.max)
        : fmt(c.coordinate === "lo" ? c.lo : c.hi, m.unit);
    case "drawer-chart-label":
      return `${m.display_label || m.label} ${c.view === "among_players" ? "distribution of qualified player values" : "individual game values; shaded middle 50 percent"}`;
    case "drawer-position": {
      if (!finite(v) || (c.coordinate === "width" && !finite(c.q3)))
        throw Error("Unavailable canonical chart position");
      const x = (n) => 24 + ((n - c.lo) / (c.hi - c.lo)) * 312;
      return String(
        c.coordinate === "width" ? Math.max(1, x(c.q3) - x(v)) : x(v),
      );
    }
    case "point-index":
      return String(c.index);
    case "drawer-point-y":
      return String(183 + (c.index % 3) * 4);
    case "drawer-point-label": {
      const opportunity =
        m.key === "ts_pct" &&
        v.components &&
        finite(v.components.fga) &&
        finite(v.components.fta)
          ? `${v.components.fga} FGA, ${v.components.fta} FTA`
          : finite(v.attempts)
            ? `${v.attempts} ${{ fga: "FGA", fta: "FTA", fg3a: "3PA" }[v.attempt_field] || v.attempt_field || "attempts"}`
            : "";
      return `${v.date}${c.separator === "title" ? " · " : ": "}${fmt(v.value, m.unit)}${opportunity ? (c.separator === "title" ? " · " : ", ") + opportunity : ""}`;
    }
    case "drawer-option":
      return `${v.date} · ${fmt(v.value, m.unit)}`;
    case "drawer-sample": {
      const count = (n) => (finite(n) && n >= 0 ? n : 0);
      return `${count(v.observed_games)} observed appearances; ${count(v.missing_games)} with missing components; ${count(v.zero_denominator_games)} with zero denominators omitted.${v.points_truncated ? " Showing the latest " + count(v.displayed_games) + " dots; summaries use all valid games." : ""} ${m.unit === "percent" ? "Game percentage medians differ from the pooled period percentage. Hover or focus a dot for its attempts." : "Zero-event games remain observations."}`;
    }
    case "drawer-qualification": {
      const policy = v.percentile_policy || {},
        attempts = policy.attempt_field
          ? v.components?.[policy.attempt_field]
          : null;
      return `${v.percentile_label || "Not qualified"}${finite(attempts) && policy.min_attempts ? " · " + attempts + " attempts; " + policy.min_attempts + " required" : ""}. ${finite(v.value) && v.distribution?.among_players?.summary?.n ? "Not included in the qualified cohort; the dashed marker shows your recorded value without a rank." : "The period value or qualified cohort is unavailable; no marker comparison is shown."}`;
    }
    case "variation-point-label":
      return `${v.date}${v.opponent ? " vs " + v.opponent : ""}: ${v.value} ${formatClaim(c.metricKey, "abbreviation", { metric: { label: c.label } })}`;
    case "variation-point-x":
      return String(
        28 + (440 * (Date.parse(v) - c.low)) / (c.high - c.low || 1),
      );
    case "variation-point-radius":
      return String(v === c.max ? 4 : 2.5);
    case "variation-point-color":
      return v === c.max ? "#e7b45b" : "currentColor";
    case "bin-title":
      return `${fmt(v.start, m.unit)} to ${fmt(v.end, m.unit)}: ${v.count} ${c.view === "among_players" ? "qualified players" : "valid games"}`;
    case "bin-geometry": {
      const x = (n) => 24 + ((n - c.lo) / (c.hi - c.lo)) * 312;
      return String(
        {
          x: x(v.start),
          y: 174 - (v.count / c.max) * 126,
          width: Math.max(1, x(v.end) - x(v.start) - 2),
          height: (v.count / c.max) * 126,
        }[c.coordinate],
      );
    }
    default:
      throw Error("Unknown claim format");
  }
}
// Fixed component schemas regenerate both destinations and semantic coordinates.
// Descriptors cannot select an equal-valued different metric/player/side/format.
export function claimSchema(payload, component, options = {}) {
  const e = payload.semantic_evidence;
  if (component === "opponent_splits") return opponentSplitSchema(payload);
  if (!e?.metrics) return [];
  if (
    component === "overview" &&
    e.metrics.some((m) => !Object.hasOwn(m, "value"))
  )
    return []; // preserved incomplete legacy records
  const records = [],
    base = ["semantic_evidence"],
    names = payload.player_profiles?.map((p) => p.player.player_name) || [];
  const identity =
    e.player_id ??
    e.players ??
    payload.player_profiles?.map((p) => ({
      player_id: p.player.player_id,
      player_name: p.player.player_name,
    }));
  const add = (selector, source, format, context = {}, attribute = null) => {
    const compact = { ...context };
    if (context.metric) {
      let path = source.slice();
      while (path.length && claimSource(payload, path) !== context.metric)
        path.pop();
      if (!path.length && Number.isInteger(context.metricIndex)) {
        path = base.concat("metrics", context.metricIndex);
        if (context.side && claimSource(payload, path) !== context.metric)
          path.push(context.side);
      }
      if (!path.length || claimSource(payload, path) !== context.metric)
        throw Error("Metric not anchored to source");
      compact.metricPath = path;
      delete compact.metric;
    }
    if (context.summary) {
      compact.summaryPath = base.concat(
        "metrics",
        context.metricIndex,
        "distribution",
        context.view,
        "summary",
      );
      delete compact.summary;
    }
    if (context.names) {
      compact.namesPath = ["player_profiles"];
      delete compact.names;
    }
    records.push({
      id: `${component}-${records.length}`,
      component,
      selector,
      source,
      format,
      attribute,
      identity: clone(identity ?? null),
      scope: clone(e.scope),
      context: compact,
    });
  };
  if (component === "overview") {
    const keys = e.presentation?.primary_keys,
      primary = Array.isArray(keys)
        ? keys
            .map((k) => e.metrics.findIndex((m) => m.key === k))
            .filter((i) => i >= 0)
        : e.metrics.map((_, i) => i),
      extra = e.metrics.map((_, i) => i).filter((i) => !primary.includes(i));
    const primaryColumns = overviewColumns(e, primary.map(i => e.metrics[i]));
    [primary, extra].forEach((indices, group) => {
      const columns = group ? overviewColumns(e, indices.map(i => e.metrics[i])) : primaryColumns;
      const scopeSelector = group ? "[data-additional-metrics] > .metric-comparison" : ":scope > .metric-comparison";
      if (!group || columns.change !== primaryColumns.change) {
        if (columns.change === "baseline")
          add(scopeSelector, base.concat("scope"), "overview-scope");
        if (columns.change === "recent")
          add(scopeSelector, base.concat("recent_comparison"), "overview-recent-scope");
      }
      indices.forEach((i, ri) => {
        const m = e.metrics[i],
          p = base.concat("metrics", i),
          c = { metric: m, metricIndex: i, metricKey: m.key };
        const s = `${group ? "[data-additional-metrics] " : ":scope > "}.table-scroll:has(> table.compact-metrics) tbody tr:nth-child(${ri + 1})`;
        add(s, p.concat("key"), "text", c, "data-metric-key");
        add(
          `${s} > th > ${m.key === "ts_pct" ? "[data-metric-help]" : "abbr"}`,
          p.concat("key"),
          "abbreviation",
          c,
        );
        add(`${s} > td[data-overview-average]`, p.concat("value"), "overview-value", c);
        add(
          `${s} > td[data-overview-average]`,
          p.concat("value"),
          "overview-value-aria",
          c,
          "aria-label",
        );
        const change = overviewChange(e, m, columns.change);
        if (columns.change && change.path) {
          const source = (columns.change === "recent" ? base : p).concat(change.path);
          const context = columns.change === "recent"
            ? {...c, metric: e.recent_comparison.metrics[change.path[2]]}
            : c;
          add(`${s} > td[data-overview-change]`, source, "change", context);
          add(
            `${s} > td[data-overview-change]`,
            source,
            "change-aria",
            context,
            "aria-label",
          );
        }
        if (columns.league && hasOverviewRank(m)) {
          add(
            `${s} meter`,
            p.concat("percentile"),
            "overview-meter",
            c,
            "value",
          );
          add(
            `${s} .percentile-cell > span`,
            p.concat("percentile"),
            "ordinal",
            c,
          );
        }
      });
    });
  }
  if (component === "comparison") {
    add(":scope > .metric-comparison", base.concat("scope"), "scope");
    names.forEach((_, i) =>
      add(
        `.h2h-table thead th.h2h-name-${i === 0 ? "a" : "b"}`,
        ["player_profiles", i, "player", "player_name"],
        "text",
        { side: i },
      ),
    );
    e.metrics.forEach((m, i) => {
      const p = base.concat("metrics", i),
        r = `.h2h-table tbody tr:nth-child(${i + 1})`;
      add(`${r} > th > .h2h-label`, p.concat("key"), "abbreviation", {
        metricIndex: i,
        metricKey: m.key,
      });
      ["left", "right"].forEach((side, j) => {
        const cell = j === 0 ? "a" : "b",
          c = {
            metric: m[side],
            metricKey: m.key,
            metricIndex: i,
            side,
            player: names[j],
          };
        add(
          `${r} .h2h-player-${cell} .h2h-num`,
          p.concat(side, "value"),
          "comparison-value",
          c,
        );
        if (finite(m[side].percentile)) {
          add(`${r} .h2h-player-${cell} .h2h-pct`, p.concat(side, "percentile"), "comparison-percentile", c);
        }
        const scale = comparisonDistribution(m), summary = scale[side];
        if (summary) {
          const plot = `${r} .h2h-player-${cell}`, sp = p.concat(side, "distribution", "across_games", "summary");
          const geometry = {...c, lo:scale.lo, hi:scale.hi};
          add(`${plot} .h2h-plot-trigger`, sp.concat("n"), "comparison-plot-label", {...c, label:m.label}, "aria-label");
          for (const key of ["median", "min", "max", "q1", "q3"])
            add(`${plot} [data-summary="${key}"]`, sp.concat(key), "comparison-summary", c);
          for (const [selector, attribute, key] of [
            [".h2h-whisker","x1","min"], [".h2h-whisker","x2","max"],
            [".h2h-min","x1","min"], [".h2h-min","x2","min"],
            [".h2h-max","x1","max"], [".h2h-max","x2","max"],
            [".h2h-box","x","q1"], [".h2h-median","x1","median"], [".h2h-median","x2","median"]
          ]) add(`${plot} ${selector}`, sp.concat(key), "comparison-box-position", geometry, attribute);
          add(`${plot} .h2h-box`, sp.concat("q1"), "comparison-box-width", {...geometry, q3:summary.q3}, "width");
          add(`${plot} .h2h-mean`, p.concat(side,"value"), "comparison-mean-position", geometry, "points");
          for (const [selector, endpoint] of [["min","lo"],["max","hi"]])
            add(`${plot} .h2h-axis-${selector}`, p, "comparison-axis", {...c, endpoint});
        }
      });
    });
    e.metrics.forEach((m, i) => {
      const p = base.concat("metrics", i), r = `.comparison-precision tbody tr:nth-child(${i + 1})`;
      add(`${r} > th`, p.concat("key"), "abbreviation", {metricKey: m.key, metricIndex: i});
      ["left", "right"].forEach((side) => add(`${r} > td[data-side="${side}"]`, p.concat(side, "value"), "comparison-precision", {metric: m[side], metricKey: m.key, metricIndex: i, side}));
      add(`${r} > .precision-gap`, p.concat("delta"), "comparison-precision-gap", {metric: m, metricKey: m.key, metricIndex: i});
    });
    (e.comparison_sections || []).forEach((section, si) =>
      section.metrics.forEach((m, i) => {
        const p = base.concat("comparison_sections", si, "metrics", i),
          r = `[data-comparison-section-index="${si}"] tbody tr:nth-child(${i + 1})`;
        add(`${r} > th`, p.concat("label"), "detail-label", {
          unit: m.unit,
          metricKey: m.key,
        });
        ["left", "right"].forEach((side, j) =>
          add(
            `${r} > td:nth-child(${j + 2})`,
            p.concat(side, "value"),
            "detail-value",
            { metric: m[side], unit: m.unit, metricKey: m.key, side },
          ),
        );
      }),
    );
    let shown = 0;
    (e.impact || []).forEach((m, i) => {
      if (!finite(m.left) || !finite(m.right)) return;
      shown++;
      ["left", "right"].forEach((side, j) =>
        add(
          `.impact-table tbody tr:nth-child(${shown}) > td:nth-child(${j + 2})`,
          base.concat("impact", i, side),
          "impact",
          { key: m.key, side },
        ),
      );
    });
  }
  if (component === "drawer") {
    const i = e.metrics.findIndex((m) => m.key === options.key);
    if (i < 0) throw Error("Unknown drawer metric");
    const m = e.metrics[i],
      view = options.view || "among_players",
      p = base.concat("metrics", i),
      d = m.distribution?.[view],
      s = d?.summary;
    if (!s) return [];
    const c = {
      metric: m,
      metricIndex: i,
      metricKey: m.key,
      view,
      summary: s,
      name: payload.player_profile?.player?.player_name || "The player",
    };
    add(".drawer-header h2", p.concat("label"), "drawer-title", c);
    add(".drawer-scope", base.concat("scope"), "drawer-scope", c);
    add(".drawer-value strong", p.concat("value"), "drawer-value", c);
    if (Object.hasOwn(m, "percentile"))
      add(".drawer-value > span", p.concat("percentile"), "drawer-rank", c);
    for (const key of ["q1", "q3", "median", "min", "max"])
      if (Object.hasOwn(s, key) && s[key] !== null && !finite(s[key]))
        throw Error("Malformed canonical distribution summary");
    const dp = p.concat("distribution", view, "summary");
    if (Object.hasOwn(s, "n") && s.n !== null)
      add(
        ".drawer-stats > div:nth-child(1) dd",
        dp.concat("n"),
        "drawer-count",
        c,
      );
    if (Object.hasOwn(s, "median"))
      add(
        ".drawer-stats > div:nth-child(2) dd",
        dp.concat("median"),
        "drawer-value",
        c,
      );
    if (Object.hasOwn(s, "q1") && Object.hasOwn(s, "q3"))
      add(
        ".drawer-stats > div:nth-child(3) dd",
        dp.concat("q1"),
        "drawer-quartiles",
        c,
      );
    if (
      view === "across_games" &&
      ["observed_games", "missing_games", "zero_denominator_games"].every(
        (k) => finite(d[k]) && d[k] >= 0,
      ) &&
      (!d.points_truncated ||
        (finite(d.displayed_games) && d.displayed_games >= 0))
    )
      add(".drawer-note", p.concat("distribution", view), "drawer-sample", c);
    else if (
      view !== "across_games" &&
      !m.distribution?.among_players?.focal_in_cohort
    )
      add(".drawer-warning", p, "drawer-qualification", c);
    const bins = (d.bins || [])
      .map((b, i) => ({ b, i }))
      .filter(
        ({ b }) => [b.start, b.end, b.count].every(finite) && b.count >= 0,
      );
    if (s.n > 0) {
      const max = Math.max(1, ...bins.map(({ b }) => b.count)),
        marker = view === "among_players" ? m.value : s.median;
      let lo = Math.min(
          bins[0]?.b.start ?? s.min,
          finite(marker) ? marker : s.min,
        ),
        hi = Math.max(
          bins.at(-1)?.b.end ?? s.max,
          finite(marker) ? marker : s.max,
        );
      if (hi === lo) {
        lo -= 0.5;
        hi += 0.5;
      }
      const geometry = { ...c, lo, hi, max };
      add(
        ".distribution-chart",
        p.concat("label"),
        "drawer-chart-label",
        c,
        "aria-label",
      );
      ["count", "lo", "hi"].forEach((coordinate, axis) =>
        add(
          `.distribution-chart > text:nth-of-type(${axis + 1})`,
          dp,
          "drawer-axis",
          { ...geometry, coordinate },
        ),
      );
      if (finite(marker)) {
        const mp =
          view === "among_players" ? p.concat("value") : dp.concat("median");
        ["x1", "x2"].forEach((attribute) =>
          add(
            ".distribution-chart > line:last-of-type",
            mp,
            "drawer-position",
            geometry,
            attribute,
          ),
        );
      }
      if (view === "across_games") {
        if (finite(s.q1) && finite(s.q3)) {
          add(
            ".distribution-chart > rect:first-of-type",
            dp.concat("q1"),
            "drawer-position",
            geometry,
            "x",
          );
          add(
            ".distribution-chart > rect:first-of-type",
            dp.concat("q1"),
            "drawer-position",
            { ...geometry, q3: s.q3, coordinate: "width" },
            "width",
          );
        }
        const points = (d.points || [])
          .map((point, index) => ({ point, index }))
          .filter(({ point }) => finite(point.value));
        points.forEach(({ point, index }, shown) => {
          const pp = p.concat("distribution", view, "points", index),
            selector = `.distribution-chart > circle:nth-of-type(${shown + 1})`;
          add(selector, pp.concat("value"), "drawer-position", geometry, "cx");
          add(
            selector,
            pp,
            "point-index",
            { ...c, index: shown },
            "data-game-index",
          );
          add(
            `[data-game-select] > option:nth-child(${shown + 2})`,
            pp,
            "point-index",
            { ...c, index: shown },
            "value",
          );
          add(
            selector,
            pp.concat("value"),
            "drawer-point-y",
            { ...c, index: shown },
            "cy",
          );
          add(
            selector,
            pp,
            "drawer-point-label",
            { ...c, separator: "aria" },
            "aria-label",
          );
          add(`${selector} > title`, pp, "drawer-point-label", {
            ...c,
            separator: "title",
          });
          add(
            `[data-game-select] > option:nth-child(${shown + 2})`,
            pp,
            "drawer-option",
            c,
          );
          if (options.selectedPoint === shown)
            add("[data-game-point-info]", pp, "drawer-point-label", {
              ...c,
              separator: "aria",
            });
        });
      }
      bins.forEach(({ b, i }, bi) => {
        const bp = p.concat("distribution", view, "bins", i),
          sel = `.distribution-chart > rect:nth-of-type(${bi + 1 + (view === "across_games" && finite(s.q1) && finite(s.q3) ? 1 : 0)})`;
        add(`${sel} > title`, bp, "bin-title", c);
        ["x", "y", "width", "height"].forEach((coordinate) =>
          add(
            sel,
            bp,
            "bin-geometry",
            { ...c, lo, hi, max, coordinate },
            coordinate,
          ),
        );
      });
    }
  }
  if (component === "overview") {
    let displayed = 0;
    e.metrics.forEach((m, i) => {
      const p = m.peer_comparison;
      if (!p?.mode || p.mode === "withheld") return;
      displayed++;
      const pp = base.concat("metrics", i, "peer_comparison"),
        r = `[data-peer-details] [data-peer-index="${displayed - 1}"]`,
        c = { metricKey: m.key, label: m.label };
      add(`${r} > h4`, pp, "peer-heading", c);
      add(`${r} > p:not(.meta)`, pp, "peer-standing", c);
      add(`${r} > .meta`, pp, "peer-sample", c);
      const bins = p.distribution?.among_players?.bins || [],
        max = Math.max(1, ...bins.map((b) => b.count));
      bins.forEach((b, bi) => {
        const bp = pp.concat("distribution", "among_players", "bins", bi),
          rect = `${r} svg > rect:nth-of-type(${bi + 1})`;
        add(`${rect} > title`, bp, "peer-bin");
        ["x", "y", "width", "height"].forEach((coordinate) =>
          add(
            rect,
            bp,
            "peer-bin-geometry",
            { index: bi, length: bins.length, max, coordinate },
            coordinate,
          ),
        );
      });
    });
    const vi = e.insights?.findIndex((v) => v.game_variation),
      v = vi >= 0 ? e.insights[vi].game_variation : null;
    if (v) {
      const mi = e.metrics.findIndex((m) => m.key === v.metric_key),
        m = e.metrics[mi],
        games = m?.distribution?.across_games,
        stats = v.summary;
      if (
        games?.points?.some(
          (p) => finite(p.value) && Number.isFinite(Date.parse(p.date)),
        ) &&
        stats &&
        [stats.min, stats.max, stats.median, stats.q1, stats.q3].every(finite)
      ) {
        const sp = base.concat("insights", vi, "game_variation", "summary"),
          r = "[data-game-variation]",
          c = { min: stats.min, max: stats.max, q3: stats.q3 };
        const points = games.points
            .map((point, index) => ({ point, index }))
            .filter(
              ({ point }) =>
                finite(point.value) && Number.isFinite(Date.parse(point.date)),
            ),
          times = points.map(({ point }) => Date.parse(point.date)),
          low = Math.min(...times),
          high = Math.max(...times);
        points.forEach(({ point, index }, shown) => {
          const pp = base.concat(
              "metrics",
              mi,
              "distribution",
              "across_games",
              "points",
              index,
            ),
            sel = `${r} svg > circle:nth-of-type(${shown + 1})`,
            context = { ...c, low, high, metricKey: m.key, label: m.label };
          add(`${sel} > title`, pp, "variation-point-label", context);
          add(sel, pp.concat("date"), "variation-point-x", context, "cx");
          add(
            sel,
            pp.concat("value"),
            "variation-geometry",
            { ...context, coordinate: "y" },
            "cy",
          );
          add(sel, pp.concat("value"), "variation-point-radius", context, "r");
          add(
            sel,
            pp.concat("value"),
            "variation-point-color",
            context,
            "fill",
          );
        });
        [0, points.length - 1].forEach((shown, label) =>
          add(
            `${r} svg > text:nth-of-type(${label + 1})`,
            base.concat(
              "metrics",
              mi,
              "distribution",
              "across_games",
              "points",
              points[shown].index,
              "date",
            ),
            "text",
          ),
        );
        add(`${r} svg > text:nth-of-type(3)`, sp.concat("max"), "text");
        add(`${r} svg > text:nth-of-type(4)`, sp.concat("min"), "text");
        add(
          `${r} svg > rect`,
          sp.concat("q3"),
          "variation-geometry",
          { ...c, coordinate: "y" },
          "y",
        );
        add(
          `${r} svg > rect`,
          sp.concat("q1"),
          "variation-geometry",
          { ...c, coordinate: "height" },
          "height",
        );
        ["y1", "y2"].forEach((attr) =>
          add(
            `${r} svg > line`,
            sp.concat("median"),
            "variation-geometry",
            { ...c, coordinate: attr },
            attr,
          ),
        );
        add(`${r} > .meta`, sp.concat("n"), "variation-count", {
          truncated: !!games.points_truncated,
          displayed: games.displayed_games,
        });
      }
    }
  }
  return records;
}
function opponentSplitSchema(payload) {
  const e = payload.opponent_splits;
  if (e?.version !== "opponent_splits/1") throw Error("Unknown opponent split evidence");
  const records = [], base = ["opponent_splits"];
  const labels = e.display_metrics.map(key => e.metric_definitions[key].label);
  const splitLabels = e.display_metrics.map(key => {
    const {label, unit} = e.metric_definitions[key];
    if (["ratio", "per36", "games"].includes(unit)) return label;
    return label + (e.aggregation === "total" ? " total" : " / game");
  });
  const tables = [
    ["Opponent splits", ["Opponent", "Games", "W–L", "Struggle score", "Sample", ...splitLabels]],
    ["Change from the player's baseline", ["Opponent", ...labels]],
  ];
  const gameFields = ["game_date", "game_id", "team_abbr", "opponent_abbr", "game_result"];
  if (e.toughest_opponent_games.length)
    tables.push(["Games against the toughest opponent", ["Date", "Game ID", "Team", "Opponent", "Result", ...labels]]);
  const rowCounts = [e.opponents.length, e.opponents.length, e.toughest_opponent_games.length];
  if (payload.tables?.length !== tables.length || tables.some(([, columns], ti) => {
    const table = payload.tables[ti];
    return table?.columns?.length !== columns.length || table?.rows?.length !== rowCounts[ti] ||
      table.rows.some(row => row?.length !== columns.length);
  })) throw Error("Opponent split table shape contradicts canonical evidence");
  function add(ti, selector, source, format = "text", context = {}) {
    const panel = `[data-opponent-split-table="${ti}"]`;
    records.push({
      id: `opponent-splits-${records.length}`, component: "opponent_splits",
      selector: `${panel} ${selector}`, source, format, context,
      attribute: null, identity: clone(e.player), scope: clone(e.scope),
    });
  }
  function cell(ti, ri, ci, source, format, context) {
    add(ti, `tbody tr:nth-child(${ri + 1}) td:nth-child(${ci + 1})`, source, format, context);
  }
  function metricCell(ti, ri, ci, rowPath, key, field) {
    const unit = e.metric_definitions[key].unit;
    cell(ti, ri, ci, [...rowPath, "metrics", key, field], "opponent-number", {
      digits: field !== "difference" && (key === "gp" || (field === "total" && unit === "count")) ? 0 : 2,
      ratio: unit === "ratio", difference: field === "difference",
    });
  }
  tables.forEach(([title, columns], ti) => {
    add(ti, ti === 0 ? "h3" : "summary", null, "opponent-heading", {label: title});
    columns.forEach((label, ci) =>
      add(ti, `thead th:nth-child(${ci + 1})`, null, "opponent-heading", {label}));
  });
  e.opponents.forEach((row, ri) => {
    const path = [...base, "opponents", ri];
    cell(0, ri, 0, [...path, "opponent_abbr"]);
    cell(0, ri, 1, [...path, "games"]);
    cell(0, ri, 2, path, "opponent-record");
    cell(0, ri, 3, [...path, "struggle_score"], "opponent-number", {digits: 2});
    cell(0, ri, 4, [...path, "sample_label"]);
    cell(1, ri, 0, [...path, "opponent_abbr"]);
    e.display_metrics.forEach((key, i) => {
      const field = e.aggregation === "total" && Object.hasOwn(row.metrics[key], "total") ? "total" : "value";
      metricCell(0, ri, i + 5, path, key, field);
      metricCell(1, ri, i + 1, path, key, "difference");
    });
  });
  e.toughest_opponent_games.forEach((_, ri) => {
    const path = [...base, "toughest_opponent_games", ri];
    gameFields.forEach((field, ci) => cell(2, ri, ci, [...path, field], "opponent-game-field"));
    e.display_metrics.forEach((key, i) => metricCell(2, ri, i + 5, path, key, "value"));
  });
  return records;
}

function opponentNumber(value, {digits, ratio, difference}) {
  if (value === null) return "Unavailable";
  if (!finite(value)) throw Error("Invalid opponent split value");
  const scaled = ratio && !difference ? value * 100 : value;
  const magnitude = Math.abs(scaled);
  // Python fixed-point formatting rounds exact binary ties to the even digit.
  const halfSteps = magnitude * 2 ** (digits + 1);
  const factor = 10 ** digits;
  const lower = Math.floor(magnitude * factor);
  const rounded = halfSteps % 2 === 1 && lower % 2 === 0
    ? (lower / factor).toFixed(digits)
    : magnitude.toFixed(digits);
  const sign = Number(rounded) === 0 ? "" : scaled < 0 ? "-" : difference ? "+" : "";
  return sign + rounded + (ratio ? (difference ? " pp" : "%") : "");
}

export function expectedClaim(payload, record) {
  if (record.component === "opponent_splits") {
    if (record.format === "opponent-heading") return record.context.label;
    const value = claimSource(payload, record.source);
    switch (record.format) {
      case "opponent-number":
        return opponentNumber(value, record.context);
      case "opponent-record":
        return `${value.wins}–${value.losses}${value.unknown_outcomes ? ` (${value.unknown_outcomes} unknown)` : ""}`;
      case "opponent-game-field":
        return String(value ?? "Unavailable");
      default:
        return formatClaim(value, record.format);
    }
  }
  const c = {
    ...record.context,
    evidence: { scope: payload.semantic_evidence.scope },
  };
  if (c.metricPath) c.metric = claimSource(payload, c.metricPath);
  if (c.summaryPath) c.summary = claimSource(payload, c.summaryPath);
  if (c.namesPath)
    c.names = claimSource(payload, c.namesPath).map(
      (p) => p.player.player_name,
    );
  return formatClaim(claimSource(payload, record.source), record.format, c);
}
// One pass over targets; duplicate detection must not scan all IDs for each claim.
export function claimTargetCounts(ids) {
  const counts = new Map();
  for (const id of ids) counts.set(id, (counts.get(id) || 0) + 1);
  return counts;
}
export function validateRenderedClaims(root, payload, session) {
  const errors = [];
  let schema = [];
  try {
    assertFiniteTree(session.evidence);
    schema = claimSchema(session.evidence, session.component, session.options);
  } catch (error) {
    errors.push({ reason: error.message });
  }
  if (!equal(schema, session.descriptors))
    errors.push({ reason: "Descriptor schema/source/context changed" });
  if (
    !equal(session.evidence.semantic_evidence, payload.semantic_evidence) ||
    !equal(session.evidence.player_profiles, payload.player_profiles) ||
    !equal(session.evidence.player_profile, payload.player_profile) ||
    (session.component === "opponent_splits" &&
      (!equal(session.evidence.opponent_splits, payload.opponent_splits) ||
       !equal(session.evidence.tables, payload.tables)))
  )
    errors.push({ reason: "Canonical identity/metric/scope/source changed" });
  for (const r of schema) {
    try {
      const nodes = root.querySelectorAll(r.selector);
      if (nodes.length !== 1)
        throw Error(`Expected one destination, found ${nodes.length}`);
      const node = nodes[0],
        actual =
          r.attribute === "style.width"
            ? node.style.width
            : r.attribute
              ? node.getAttribute(r.attribute)
              : node.textContent,
        value = expectedClaim(session.evidence, r);
      const match =
        r.attribute === "style.width"
          ? /^-?[\d.]+%$/.test(actual) &&
            Math.abs(parseFloat(actual) - parseFloat(value)) < 1e-4
          : actual === value;
      if (!match)
        throw Error("Rendered destination contradicts canonical evidence");
    } catch (error) {
      errors.push({
        id: r.id,
        selector: r.selector,
        source: r.source,
        reason: error.message,
      });
    }
  }
  const ids = [...root.querySelectorAll("[data-ui-claim]")].flatMap((n) =>
      n.getAttribute("data-ui-claim").split(" "),
    ),
    wanted = new Set(schema.map((r) => r.id));
  const counts = claimTargetCounts(ids);
  for (const id of counts.keys())
    if (!wanted.has(id))
      errors.push({ id, reason: "Unexpected claim destination" });
  for (const id of wanted)
    if (counts.get(id) !== 1)
      errors.push({ id, reason: "Missing or duplicate claim destination" });
  if (session.component === "opponent_splits" && Array.isArray(payload.tables)) {
    const totalRows = payload.tables.reduce(
      (sum, table) => sum + (table.rows?.length || 0),
      0,
    );
    const totalCols = payload.tables.reduce(
      (sum, table) => sum + (table.columns?.length || 0),
      0,
    );
    const totalCells = payload.tables.reduce(
      (sum, table) =>
        sum + (table.columns?.length || 0) * (table.rows?.length || 0),
      0,
    );
    const structureValid =
      root.querySelectorAll("[data-opponent-split-table]").length ===
        payload.tables.length &&
      root.querySelectorAll("table").length === payload.tables.length &&
      root.querySelectorAll("tr").length === payload.tables.length + totalRows &&
      root.querySelectorAll("tbody tr").length === totalRows &&
      root.querySelectorAll("tfoot, tfoot tr").length === 0 &&
      root.querySelectorAll("th").length === totalCols &&
      root.querySelectorAll("td").length === totalCells &&
      payload.tables.every((table, ti) => {
        const panel = `[data-opponent-split-table="${ti}"]`;
        const colCount = table.columns?.length || 0;
        const rowCount = table.rows?.length || 0;
        const tables = root.querySelectorAll(`${panel} table`);
        if (tables.length !== 1) return false;
        const tableNode = tables[0];
        if (typeof tableNode?.querySelectorAll === "function") {
          if (
            tableNode.querySelectorAll("tr").length !== 1 + rowCount ||
            tableNode.querySelectorAll("tfoot, tfoot tr").length !== 0 ||
            tableNode.querySelectorAll("thead").length !== 1 ||
            tableNode.querySelectorAll("tbody").length !== 1 ||
            tableNode.querySelectorAll("th").length !== colCount ||
            tableNode.querySelectorAll("td").length !== colCount * rowCount
          ) {
            return false;
          }
        }
        return (
          root.querySelectorAll(`${panel} table tr`).length === 1 + rowCount &&
          root.querySelectorAll(`${panel} tfoot, ${panel} tfoot tr`).length ===
            0 &&
          root.querySelectorAll(`${panel} thead`).length === 1 &&
          root.querySelectorAll(`${panel} tbody`).length === 1 &&
          root.querySelectorAll(`${panel} thead tr`).length === 1 &&
          root.querySelectorAll(`${panel} thead th`).length === colCount &&
          root.querySelectorAll(`${panel} thead td`).length === 0 &&
          root.querySelectorAll(`${panel} tbody tr`).length === rowCount &&
          root.querySelectorAll(`${panel} table th`).length === colCount &&
          root.querySelectorAll(`${panel} table td`).length ===
            colCount * rowCount &&
          table.rows.every(
            (_, ri) =>
              root.querySelectorAll(
                `${panel} tbody tr:nth-child(${ri + 1}) td`,
              ).length === colCount &&
              root.querySelectorAll(
                `${panel} tbody tr:nth-child(${ri + 1}) th`,
              ).length === 0,
          )
        );
      });
    if (!structureValid)
      errors.push({
        reason: "Rendered opponent split table structure contradicts canonical evidence",
      });
  }
  return {
    version: UI_CLAIM_VERSION,
    status: errors.length ? "invalid" : session.component === "opponent_splits" ? "complete" : "incomplete",
    checked: schema.length,
    errors,
    gaps:
      UI_CLAIM_GAPS[
        session.component.startsWith("comparison")
          ? "comparison"
          : session.component
      ] || UI_CLAIM_GAPS.legacy,
  };
}
export function bindRenderedClaims(
  root,
  payload,
  component,
  options = {},
  evidence = prepareClaimEvidence(payload),
) {
  let descriptors = [];
  try {
    descriptors = claimSchema(evidence, component, options);
  } catch {
    /* Validation retains the construction error and withholds this surface. */
  }
  const session = { component, options: clone(options), evidence, descriptors };
  root
    .querySelectorAll("[data-ui-claim]")
    .forEach((n) => n.removeAttribute("data-ui-claim"));
  for (const r of session.descriptors) {
    const nodes = root.querySelectorAll(r.selector);
    if (nodes.length === 1)
      nodes[0].setAttribute(
        "data-ui-claim",
        [nodes[0].getAttribute("data-ui-claim"), r.id]
          .filter(Boolean)
          .join(" "),
      );
  }
  root.uiClaimSession = session;
  return enforceRenderedClaims(root, payload, session);
}
export function enforceRenderedClaims(
  root,
  payload,
  session = root.uiClaimSession,
) {
  const report = validateRenderedClaims(root, payload, session);
  root.uiClaimReport = report;
  const code = report.errors.some(
      (e) => e.reason === "Canonical identity/metric/scope/source changed",
    )
      ? "source_changed"
      : report.errors.some(
            (e) =>
              e.reason ===
              "Rendered destination contradicts canonical evidence",
          )
        ? "destination_mismatch"
        : "binding_structure";
  observeClaims(root, payload, session, report, code);
  if (report.status === "invalid") {
    // Local validation-attempt count, separate from deduplicated observations.
    const counts = (root.ownerDocument.uiClaimFailureCounts ||= {});
    counts[code] = Math.min(1000000, (counts[code] || 0) + 1);
  }
  if (report.status === "invalid" && claimMode() === "enforce") {
    const warning = root.ownerDocument.createElement("p");
    warning.className = "meta";
    warning.dataset.claimFailureCode = code;
    warning.textContent =
      "This factual view could not be verified. Diagnostic code: " +
      code +
      ".";
    root.replaceChildren(warning);
    if (root.tagName === "DIALOG") {
      const close = root.ownerDocument.createElement("button");
      close.type = "button";
      close.textContent = "Close metric details";
      close.setAttribute("data-drawer-close", "");
      close.addEventListener("click", () => root.close());
      root.append(close);
      close.focus();
    }
  }
  return report;
}
