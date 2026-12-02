// Pure helpers for the similarity page (Comp Orbit + League Galaxy).
// No DOM or Plotly access here so the logic is unit-testable in Node.

const MONTHS = [
  "Jan", "Feb", "Mar", "Apr", "May", "Jun",
  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
];
const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const STALE_GRACE_DAYS = 2;

export const ARCHETYPE_COLORS = [
  "#f04e23",
  "#6bc5f2",
  "#5dd39e",
  "#f0c823",
  "#c77dff",
  "#ff6b6b",
  "#4dd0e1",
  "#ffa94d",
  "#9ccc65",
  "#ba68c8",
  "#ff8a65",
  "#7986cb",
];

function parseIsoDate(value) {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}/.test(value)) {
    return null;
  }
  const [year, month, day] = value.slice(0, 10).split("-").map(Number);
  const date = new Date(Date.UTC(year, month - 1, day));
  return Number.isNaN(date.getTime()) ? null : date;
}

export function formatShortDate(value) {
  const date = parseIsoDate(value);
  if (!date) {
    return null;
  }
  return (
    WEEKDAYS[date.getUTCDay()] +
    ", " +
    MONTHS[date.getUTCMonth()] +
    " " +
    date.getUTCDate()
  );
}

/**
 * Describe when the model was updated and when it updates next.
 * `today` is an ISO date (YYYY-MM-DD) in the viewer's calendar.
 */
// A season has no more games once June 30 of its end year has passed.
export function seasonComplete(season, today) {
  const match = /^(\d{4})-\d{2}$/.exec(typeof season === "string" ? season : "");
  const todayDate = parseIsoDate(today);
  if (!match || !todayDate) {
    return false;
  }
  return todayDate > parseIsoDate(Number(match[1]) + 1 + "-06-30");
}

export function describeModelRun(run, today, season) {
  if (!run || typeof run !== "object") {
    return {
      headline: "Update schedule unavailable",
      detail: "This projection was published before weekly updates.",
      status: "unknown",
    };
  }
  const cadence =
    run.cadence === "weekly"
      ? "Updated weekly"
      : run.cadence === "biweekly"
        ? "Updated every two weeks"
        : "Updated with each data refresh";
  const through = formatShortDate(run.data_through_date);
  const playerCount =
    typeof run.player_count === "number" ? run.player_count + " players" : null;
  if (seasonComplete(season, today)) {
    return {
      headline: "Season complete",
      detail: [through && "final games through " + through, playerCount]
        .filter(Boolean)
        .join(" · "),
      status: "complete",
    };
  }
  const next = formatShortDate(run.next_update_date);
  const parts = [];
  if (through) {
    parts.push("games through " + through);
  }
  if (next) {
    parts.push("next update " + next);
  }
  if (playerCount) {
    parts.push(playerCount);
  }
  let status = "current";
  const nextDate = parseIsoDate(run.next_update_date);
  const todayDate = parseIsoDate(today);
  if (nextDate && todayDate) {
    const overdueDays = (todayDate - nextDate) / 86400000;
    if (overdueDays > STALE_GRACE_DAYS) {
      status = "overdue";
    }
  }
  return {
    headline: status === "overdue" ? cadence + " · update overdue" : cadence,
    detail: parts.join(" · "),
    status,
  };
}

export function describeMapAccuracy(quality) {
  if (!quality || typeof quality.neighbor_overlap !== "number") {
    return null;
  }
  const pct = Math.round(quality.neighbor_overlap * 100);
  const k = quality.neighbors || 10;
  return {
    label: "Map accuracy " + pct + "%",
    detail:
      "On average " +
      pct +
      "% of a player's top-" +
      k +
      " matches are also among their " +
      k +
      " nearest dots on the map" +
      (typeof quality.trustworthiness === "number"
        ? " (trustworthiness " + quality.trustworthiness.toFixed(2) + ")."
        : "."),
  };
}

/** "assist share & steals pressure ← → defensive rebounding & frame strength" */
export function poleAxisTitle(meta, fallback, perPole = 2) {
  if (!meta) {
    return fallback;
  }
  const negative = (meta.negative_pole || []).slice(0, perPole).join(" & ");
  const positive = (meta.positive_pole || []).slice(0, perPole).join(" & ");
  if (negative && positive) {
    return "← " + negative + " · " + positive + " →";
  }
  const top = (meta.drivers || [])[0];
  return top ? fallback + " · " + top : fallback;
}

export function baseArchetype(label) {
  const text = String(label || "Unclassified").split(" - ")[0].trim();
  return text || "Unclassified";
}

/** Stable color per archetype family across both views. */
export function archetypeColorMap(labels) {
  const map = new Map();
  labels.forEach((label) => {
    if (!map.has(label)) {
      map.set(label, ARCHETYPE_COLORS[map.size % ARCHETYPE_COLORS.length]);
    }
  });
  return map;
}

/** Arrow segments + labels for the feature-family compass ("feature clock"). */
export function compassGeometry(compass, extent) {
  const lines = { x: [], y: [], z: [] };
  const tips = { x: [], y: [], z: [], text: [] };
  (compass || []).forEach((item) => {
    const direction = item && item.direction;
    if (!Array.isArray(direction) || direction.length !== 3) {
      return;
    }
    const length = extent * (0.45 + 0.55 * (item.strength ?? 1));
    const end = direction.map((value) => value * length);
    lines.x.push(0, end[0], null);
    lines.y.push(0, end[1], null);
    lines.z.push(0, end[2], null);
    tips.x.push(end[0]);
    tips.y.push(end[1]);
    tips.z.push(end[2]);
    tips.text.push(item.label || item.family || "");
  });
  return { lines, tips };
}

/** Points on circles in the x/y plane at the given radii (orbit guides). */
export function orbitRings(radii, segments = 72) {
  const ring = { x: [], y: [], z: [] };
  radii.forEach((radius) => {
    for (let i = 0; i <= segments; i += 1) {
      const angle = (2 * Math.PI * i) / segments;
      ring.x.push(radius * Math.cos(angle));
      ring.y.push(radius * Math.sin(angle));
      ring.z.push(0);
    }
    ring.x.push(null);
    ring.y.push(null);
    ring.z.push(null);
  });
  return ring;
}

/** Blend shares as display segments; the remainder becomes "Other". */
export function blendSegments(blend) {
  const items = (Array.isArray(blend) ? blend : [])
    .filter((item) => item && typeof item.share === "number" && item.share > 0)
    .map((item) => ({ label: item.label, share: item.share }));
  const total = items.reduce((sum, item) => sum + item.share, 0);
  if (total < 0.995 && items.length) {
    items.push({ label: "Other", share: Math.max(0, 1 - total) });
  }
  return items.map((item) => ({
    label: item.label,
    share: item.share,
    percent: Math.round(item.share * 100),
  }));
}

export function blendSentence(blend) {
  const segments = blendSegments(blend).filter((item) => item.label !== "Other");
  if (!segments.length) {
    return "";
  }
  return segments.map((item) => item.percent + "% " + item.label).join(" · ");
}

export function formatScore(score) {
  return typeof score === "number" ? Math.round(score * 100) + "%" : "–";
}

/** Anchor for the orbit: ?player=…, else the biggest mover, else most games. */
export function chooseDefaultAnchor(data, requestedId) {
  const players = Array.isArray(data?.players) ? data.players : [];
  const ids = new Set(players.map((player) => player.player_id));
  const requested = Number(requestedId);
  if (Number.isFinite(requested) && ids.has(requested)) {
    return requested;
  }
  const mover = (data?.role_shifts || []).find((item) => ids.has(item.player_id));
  if (mover) {
    return mover.player_id;
  }
  const ranked = players
    .slice()
    .sort(
      (a, b) =>
        (b.games_sampled || 0) - (a.games_sampled || 0) ||
        String(a.player_name || "").localeCompare(String(b.player_name || "")),
    );
  return ranked.length ? ranked[0].player_id : null;
}

/** Format a group-defining stat range in its unit. */
export function formatRange(item) {
  const unit = item?.unit || "";
  const fmt = (value) => {
    if (typeof value !== "number") {
      return "–";
    }
    if (unit === "pct") {
      return Math.round(value * 100) + "%";
    }
    if (unit === "in") {
      const total = Math.round(value);
      const feet = Math.floor(total / 12);
      const inches = total % 12;
      return feet + "′" + inches + "″";
    }
    return value.toFixed(value >= 20 ? 0 : 1);
  };
  const suffix = unit === "per75" ? " per 75" : unit === "lbs" ? " lbs" : unit === "min" ? " min" : "";
  return fmt(item?.low) + "–" + fmt(item?.high) + suffix;
}

/** Players whose role moved most, with previous→current segments. */
export function movementSegments(players, limit) {
  const moved = (players || [])
    .filter(
      (player) =>
        player?.history?.previous &&
        typeof player.history.role_shift === "number" &&
        player.history.role_shift > 0,
    )
    .sort((a, b) => b.history.role_shift - a.history.role_shift)
    .slice(0, limit);
  const lines = { x: [], y: [], z: [] };
  moved.forEach((player) => {
    const previous = player.history.previous;
    lines.x.push(previous.x, player.x, null);
    lines.y.push(previous.y, player.y, null);
    lines.z.push(previous.z, player.z, null);
  });
  return { lines, players: moved };
}

/**
 * Wireframe spheres: three great circles (xy, xz, yz planes) per radius.
 * Unlike a flat ring, at least one circle stays visible from any camera angle.
 */
export function sphereShells(radii, segments = 96) {
  const shell = { x: [], y: [], z: [] };
  radii.forEach((radius) => {
    for (const plane of ["xy", "xz", "yz"]) {
      for (let i = 0; i <= segments; i += 1) {
        const angle = (2 * Math.PI * i) / segments;
        const a = radius * Math.cos(angle);
        const b = radius * Math.sin(angle);
        shell.x.push(plane === "yz" ? 0 : a);
        shell.y.push(plane === "xy" ? b : plane === "yz" ? a : 0);
        shell.z.push(plane === "xy" ? 0 : b);
      }
      shell.x.push(null);
      shell.y.push(null);
      shell.z.push(null);
    }
  });
  return shell;
}

/**
 * Three axis lines through the center with a label at each tip.
 * `axes` is [{negative, positive}, ...] for x, y, z.
 */
export function axisGuides(extent, axes) {
  const lines = { x: [], y: [], z: [] };
  const labels = { x: [], y: [], z: [], text: [] };
  const keys = ["x", "y", "z"];
  (axes || []).slice(0, 3).forEach((axis, index) => {
    const key = keys[index];
    const point = (value) => keys.map((other) => (other === key ? value : 0));
    const [start, end] = [point(-extent), point(extent)];
    keys.forEach((other, i) => {
      lines[other].push(start[i], end[i], null);
    });
    [
      [-extent * 1.1, axis?.negative],
      [extent * 1.1, axis?.positive],
    ].forEach(([value, text]) => {
      if (!text) {
        return;
      }
      const tip = point(value);
      labels.x.push(tip[0]);
      labels.y.push(tip[1]);
      labels.z.push(tip[2]);
      labels.text.push(text);
    });
  });
  return { lines, labels };
}

/** Galaxy axis tips from the projection poles ("steals pressure" ↔ "rebounding"). */
export function poleTips(axes) {
  return [0, 1, 2].map((index) => {
    const meta = (axes || [])[index] || {};
    return {
      negative: (meta.negative_pole || [])[0] || null,
      positive: (meta.positive_pole || [])[0] || null,
    };
  });
}

/**
 * Distance of each point from the center (the league-average profile), the
 * median and 90th-percentile shells, and each point's distinctiveness
 * percentile (share of players closer to average).
 */
export function radialProfile(points) {
  const radii = (points || []).map((point) =>
    Math.sqrt(point.x * point.x + point.y * point.y + point.z * point.z),
  );
  const sorted = radii.slice().sort((a, b) => a - b);
  const quantile = (q) => {
    if (!sorted.length) {
      return 0;
    }
    const position = (sorted.length - 1) * q;
    const low = Math.floor(position);
    const high = Math.ceil(position);
    return sorted[low] + (sorted[high] - sorted[low]) * (position - low);
  };
  const percentile = radii.map((radius) => {
    if (sorted.length < 2) {
      return 0;
    }
    let below = 0;
    while (below < sorted.length && sorted[below] < radius) {
      below += 1;
    }
    return below / (sorted.length - 1);
  });
  return {
    radii,
    percentile,
    median: quantile(0.5),
    p90: quantile(0.9),
    max: sorted.length ? sorted[sorted.length - 1] : 0,
  };
}

export function describeDistinctiveness(percentile) {
  if (typeof percentile !== "number") {
    return "";
  }
  const top = Math.max(1, Math.round((1 - percentile) * 100));
  // Measured on the 3-D map, which keeps only the leading components; a
  // player's unusual traits can sit in the components the map leaves out.
  if (percentile >= 0.9) {
    return "Map outlier: top " + top + "% farthest from the map center";
  }
  if (percentile <= 0.25) {
    return "Near the map center";
  }
  return "Farther from the map center than " + Math.round(percentile * 100) + "% of players";
}

/** Group color shaded by depth: outer specialists fade toward the rim. */
export function depthColor(hex, depth, dim = false) {
  const value = String(hex || "#f04e23").replace("#", "");
  const r = parseInt(value.slice(0, 2), 16);
  const g = parseInt(value.slice(2, 4), 16);
  const b = parseInt(value.slice(4, 6), 16);
  const t = Math.min(Math.max(depth || 0, 0), 1);
  const alpha = dim ? 0.08 : 0.95 - 0.4 * t;
  return "rgba(" + r + ", " + g + ", " + b + ", " + alpha.toFixed(2) + ")";
}

/** Most typical members of a group: highest confidence in the selected model. */
export function typicalMembers(players, label, assignmentFor, limit = 3) {
  return (players || [])
    .map((player) => ({ player, assignment: assignmentFor(player) }))
    .filter(({ assignment }) => baseArchetype(assignment.archetype_label) === label)
    .sort(
      (a, b) =>
        (b.assignment.cluster_confidence ?? 0) - (a.assignment.cluster_confidence ?? 0) ||
        String(a.player.player_name || "").localeCompare(String(b.player.player_name || "")),
    )
    .slice(0, limit)
    .map(({ player }) => player);
}

/** Bar geometry for a z-score against the league average (center line). */
export function zBar(z, cap = 2.5) {
  const value = Math.max(-cap, Math.min(cap, typeof z === "number" ? z : 0));
  const width = (Math.abs(value) / cap) * 50;
  return { left: value >= 0 ? 50 : 50 - width, width, high: value >= 0 };
}

/** Score annotations on the orbit's three radial shells (r = 1, 2, 3). */
export function orbitShellLabels(neighbors) {
  const scores = (neighbors || [])
    .map((item) => item?.similarity_score)
    .filter((value) => typeof value === "number");
  if (!scores.length) {
    return { x: [], y: [], z: [], text: [] };
  }
  const best = Math.max(...scores);
  const worst = Math.min(...scores);
  const mid = (best + worst) / 2;
  const diag = Math.SQRT1_2;
  const entries =
    best - worst < 0.005
      ? [[1, formatScore(best)]]
      : [
          [1, formatScore(best)],
          [2, formatScore(mid)],
          [3, formatScore(worst)],
        ];
  return {
    x: entries.map(([r]) => -r * diag),
    y: entries.map(([r]) => -r * diag),
    z: entries.map(() => 0),
    text: entries.map(([, label]) => label),
  };
}
