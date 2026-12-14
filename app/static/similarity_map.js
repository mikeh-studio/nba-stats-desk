import { seasonFetch } from "./season.js";
import {
  ARCHETYPE_COLORS,
  archetypeColorMap,
  axisGuides,
  baseArchetype,
  blendSegments,
  blendSentence,
  chooseDefaultAnchor,
  compassGeometry,
  depthColor,
  describeDistinctiveness,
  describeMapAccuracy,
  describeModelRun,
  formatRange,
  formatScore,
  movementSegments,
  orbitShellLabels,
  poleAxisTitle,
  poleTips,
  radialProfile,
  sphereShells,
  typicalMembers,
  zBar,
} from "./similarity_map_core.js";

(function () {
  "use strict";

  const FONT = "Barlow, Arial, sans-serif";
  const FONT_COLOR = "#e7e0d4";
  const TRANSPARENT = "rgba(0, 0, 0, 0)";
  const ACCENT = "#f04e23";
  const EDGE_COLOR = "#f0c823";
  const SHELL_COLOR = "rgba(231, 224, 212, 0.09)";
  const GUIDE_COLOR = "rgba(231, 224, 212, 0.3)";
  const TRAIL_LIMIT = 12;
  const ORBIT_LABEL_COUNT = 4;
  const ORBIT_EXTENT = 3.3;
  const ORBIT_CAMERA = { eye: { x: 1.05, y: -1.25, z: 0.75 } };
  const SPIN_RADIUS = 1.2;
  const SPIN_HEIGHT = 0.45;
  const CAMERAS = {
    iso: { eye: { x: 0.85, y: 0.85, z: 0.5 } },
    top: { eye: { x: 0.01, y: 0.01, z: 1.3 } },
    front: { eye: { x: 0.01, y: -1.3, z: 0.12 } },
  };

  const $ = (id) => document.getElementById(id);
  const orbitEl = $("orbit-plot");
  const galaxyEl = $("similarity-plot");
  if (!orbitEl || !galaxyEl) {
    return;
  }

  const state = {
    data: null,
    view: "orbit",
    lens: "overall",
    anchorId: null,
    orbitLoaded: false,
    orbit: null,
    focusId: null,
    modelKey: null,
    galaxySelectedId: null,
    galaxySelection: null,
    highlightedGroup: null,
    galaxyDrawn: false,
    baseTraceCount: 0,
    radial: null,
    spinning: false,
    spinTouched: false,
    spinAngle: Math.PI / 4,
  };
  const playerById = new Map();
  const idByName = new Map();
  let colors = new Map();
  let orbitRequest = 0;

  function colorFor(label) {
    const key = label || "Unclassified";
    if (!colors.has(key)) {
      colors.set(key, ARCHETYPE_COLORS[colors.size % ARCHETYPE_COLORS.length]);
    }
    return colors.get(key);
  }

  // ---------- shared ----------

  // Plotly's 3D scenes need WebGL. Without it Plotly paints its own
  // "WebGL is not supported" banner over the page, so the charts are skipped
  // instead and the comp lists, which carry the same results, stay usable.
  const WEBGL_AVAILABLE = (() => {
    try {
      const canvas = document.createElement("canvas");
      return Boolean(
        window.WebGLRenderingContext &&
          (canvas.getContext("webgl2") || canvas.getContext("webgl")),
      );
    } catch {
      return false;
    }
  })();

  function withNoopEvents(el) {
    if (el && typeof el.on !== "function") {
      el.on = () => {};
    }
    return Promise.resolve(el);
  }

  const PLOTLY_WITHOUT_WEBGL = {
    newPlot: withNoopEvents,
    react: withNoopEvents,
    relayout: (el) => Promise.resolve(el),
    Plots: { resize: () => {} },
  };

  function plotly() {
    return WEBGL_AVAILABLE ? window.Plotly : PLOTLY_WITHOUT_WEBGL;
  }

  function showWebglNotice(el, message) {
    const note = document.createElement("div");
    note.className = "similarity-webgl-note meta";
    note.setAttribute("role", "note");
    note.textContent = message;
    el.replaceChildren(note);
  }

  function showEmpty(el, message) {
    el.innerHTML = '<div class="similarity-empty meta"></div>';
    el.firstChild.textContent = message;
  }

  // The orbit plot is reused across anchors, so messages overlay it instead
  // of replacing Plotly's DOM.
  function showOrbitMessage(message) {
    const overlay = $("orbit-empty");
    overlay.textContent = message || "";
    overlay.hidden = !message;
  }

  // Axis values are unitless PCA blends, so both scenes drop the box, grid and
  // ticks; shells and labeled center lines carry the orientation instead.
  function bareAxis(extent) {
    return {
      visible: false,
      range: [-extent, extent],
      showspikes: false,
    };
  }

  function bareScene(extent, camera) {
    const scene = {
      xaxis: bareAxis(extent),
      yaxis: bareAxis(extent),
      zaxis: bareAxis(extent),
      aspectmode: "cube",
      dragmode: "orbit",
    };
    if (camera) {
      scene.camera = camera;
    }
    return scene;
  }

  function lineTrace(points, color, width, dash) {
    return {
      type: "scatter3d",
      mode: "lines",
      ...points,
      line: { color, width, dash },
      hoverinfo: "skip",
      showlegend: false,
    };
  }

  function textTrace(points, color, size) {
    return {
      type: "scatter3d",
      mode: "text",
      x: points.x,
      y: points.y,
      z: points.z,
      text: points.text,
      textfont: { family: FONT, color, size },
      hoverinfo: "skip",
      showlegend: false,
    };
  }

  function todayIso() {
    const now = new Date();
    const pad = (value) => String(value).padStart(2, "0");
    return now.getFullYear() + "-" + pad(now.getMonth() + 1) + "-" + pad(now.getDate());
  }

  function renderStatus(data) {
    const run = describeModelRun(data.model_run, todayIso(), data.season);
    $("similarity-status-headline").textContent = run.headline;
    $("similarity-status-detail").textContent = run.detail;
    $("similarity-status").dataset.status = run.status;
    const accuracy = describeMapAccuracy(data.projection && data.projection.quality);
    const accuracyEl = $("similarity-accuracy");
    if (accuracy) {
      accuracyEl.textContent = accuracy.label;
      accuracyEl.title = accuracy.detail;
      accuracyEl.hidden = false;
    }
  }

  function assignmentFor(player) {
    const assignments = Array.isArray(player.model_assignments)
      ? player.model_assignments
      : [];
    return (
      assignments.find((item) => item.model_key === state.modelKey) ||
      assignments.find((item) => item.is_recommended) ||
      assignments[0] || {
        archetype_label: player.archetype_label,
        top_traits: player.top_traits || [],
        model_label: "Active model",
      }
    );
  }

  /** Round headshot with an initials fallback (shared .player-avatar styles). */
  function avatar(player, size) {
    const wrap = document.createElement("span");
    wrap.className = "player-avatar sim-avatar" + (size ? " " + size : "");
    wrap.setAttribute("aria-hidden", "true");
    const fallback = document.createElement("span");
    fallback.className = "player-avatar-fallback";
    fallback.textContent = player?.player_initials || "NBA";
    if (player?.headshot_url) {
      const img = document.createElement("img");
      img.src = player.headshot_url;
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

  function setAvatar(container, player, size) {
    container.innerHTML = "";
    container.appendChild(avatar(player, size));
  }

  // ---------- hover card (photos over the 3D scenes) ----------

  const hoverCard = document.createElement("div");
  hoverCard.className = "sim-hovercard";
  hoverCard.hidden = true;
  hoverCard.setAttribute("role", "presentation");
  document.body.appendChild(hoverCard);

  function showHoverCard(player, lines, event) {
    hoverCard.innerHTML = "";
    hoverCard.appendChild(avatar(player, "small"));
    const body = document.createElement("div");
    const name = document.createElement("strong");
    name.textContent = player.player_name || "Unknown";
    body.appendChild(name);
    lines.filter(Boolean).forEach((line) => {
      const row = document.createElement("span");
      row.className = "meta";
      row.textContent = line;
      body.appendChild(row);
    });
    hoverCard.appendChild(body);
    hoverCard.hidden = false;
    const pointer = event?.event || {};
    const x = (pointer.clientX ?? 0) + 16;
    const y = (pointer.clientY ?? 0) + 16;
    const maxX = window.innerWidth - hoverCard.offsetWidth - 8;
    const maxY = window.innerHeight - hoverCard.offsetHeight - 8;
    hoverCard.style.left = Math.max(8, Math.min(x, maxX)) + "px";
    hoverCard.style.top = Math.max(8, Math.min(y, maxY)) + "px";
  }

  function hideHoverCard() {
    hoverCard.hidden = true;
  }

  // ---------- search, views ----------

  function indexPlayers(players) {
    const datalist = $("map-player-list");
    const fragment = document.createDocumentFragment();
    players.forEach((player) => {
      playerById.set(player.player_id, player);
      const name = (player.player_name || "").trim().toLowerCase();
      if (name && !idByName.has(name)) {
        idByName.set(name, player.player_id);
      }
      if (player.player_name) {
        const option = document.createElement("option");
        option.value = player.player_name;
        fragment.appendChild(option);
      }
    });
    datalist.innerHTML = "";
    datalist.appendChild(fragment);
  }

  function setUrlPlayer(playerId) {
    const url = new URL(window.location.href);
    if (playerId === null) {
      url.searchParams.delete("player");
    } else {
      url.searchParams.set("player", String(playerId));
    }
    window.history.replaceState(null, "", url);
  }

  function resolveSearch() {
    const input = $("map-search-input");
    const playerId = idByName.get(input.value.trim().toLowerCase());
    if (playerId === undefined) {
      return;
    }
    if (state.view === "orbit") {
      loadOrbit(playerId);
    } else {
      selectGalaxyPlayer(playerId);
    }
  }

  function switchView(view) {
    state.view = view;
    hideHoverCard();
    document.querySelectorAll(".similarity-views .tab-button").forEach((button) => {
      const active = button.dataset.view === view;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-selected", active ? "true" : "false");
    });
    $("view-orbit").hidden = view !== "orbit";
    $("view-galaxy").hidden = view !== "galaxy";
    if (view === "galaxy") {
      if (!state.galaxyDrawn) {
        drawGalaxy();
      }
      const selected =
        state.galaxySelectedId !== null ? playerById.get(state.galaxySelectedId) : null;
      $("map-search-input").value = selected ? selected.player_name || "" : "";
      window.requestAnimationFrame(() => plotly().Plots.resize(galaxyEl));
      if (!state.spinTouched) {
        startSpin();
      }
    } else {
      stopSpin();
      if (!state.orbitLoaded) {
        const target =
          state.galaxySelectedId ??
          chooseDefaultAnchor(
            state.data,
            new URLSearchParams(window.location.search).get("player"),
          );
        if (target !== null) {
          loadOrbit(target);
        }
      } else {
        const anchor =
          (state.anchorId !== null ? playerById.get(state.anchorId) : null) ||
          state.orbit?.anchor;
        $("map-search-input").value = anchor ? anchor.player_name || "" : "";
      }
      window.requestAnimationFrame(() => plotly().Plots.resize(orbitEl));
    }
  }

  // ---------- Comp Orbit ----------

  function renderLenses(lenses) {
    const container = $("orbit-lenses");
    container.innerHTML = "";
    (lenses || []).forEach((lens) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "chip lens-chip" + (lens.key === state.lens ? " is-active" : "");
      button.textContent = lens.label;
      button.setAttribute("aria-pressed", lens.key === state.lens ? "true" : "false");
      button.addEventListener("click", () => {
        if (state.lens === lens.key) {
          return;
        }
        state.lens = lens.key;
        renderLenses(lenses);
        if (state.anchorId !== null) {
          loadOrbit(state.anchorId);
        }
      });
      container.appendChild(button);
    });
  }

  function renderBlend(el, blend) {
    el.innerHTML = "";
    blendSegments(blend).forEach((segment) => {
      const part = document.createElement("span");
      part.className = "blend-segment";
      part.style.width = segment.percent + "%";
      part.style.background =
        segment.label === "Other" ? "var(--surface-3)" : colorFor(segment.label);
      part.title = segment.percent + "% " + segment.label;
      el.appendChild(part);
    });
  }

  function archetypeDot(label) {
    const dot = document.createElement("span");
    dot.className = "archetype-dot";
    dot.setAttribute("aria-hidden", "true");
    dot.style.background = colorFor(label);
    return dot;
  }

  function renderFollow(id, player) {
    const follow = document.createElement("player-follow");
    follow.dataset.id = player.player_id || "";
    follow.dataset.name = player.player_name || "";
    $(id).replaceChildren(follow);
  }

  function renderAnchor(orbit) {
    const anchor = orbit.anchor || {};
    setAvatar($("orbit-anchor-photo"), anchor, "large");
    $("orbit-anchor-name").textContent = anchor.player_name || "Player";
    const archEl = $("orbit-anchor-archetype");
    archEl.innerHTML = "";
    if (anchor.base_archetype_label) {
      archEl.append(archetypeDot(anchor.base_archetype_label), document.createTextNode(anchor.base_archetype_label));
    }
    const meta = [anchor.team_abbr];
    if (typeof anchor.games_sampled === "number") {
      meta.push(anchor.games_sampled + " games");
    }
    $("orbit-anchor-meta").textContent = meta.filter(Boolean).join(" · ");
    renderBlend($("orbit-anchor-blend"), anchor.archetype_blend);
    const sentence = blendSentence(anchor.archetype_blend);
    $("orbit-anchor-blend-text").textContent = sentence ? "Plays like " + sentence : "";
    renderFollow("orbit-anchor-follow", anchor);
    const detail = $("orbit-anchor-detail");
    if (anchor.player_id) {
      detail.href = "/players/" + anchor.player_id;
      detail.hidden = false;
    } else {
      detail.hidden = true;
    }
    const churn = $("orbit-churn");
    if (orbit.has_history) {
      const added = (orbit.neighbors || []).filter((item) => item.is_new_this_week);
      if (added.length) {
        const dropped = (orbit.dropped || []).map((item) => item.player_name).filter(Boolean);
        churn.textContent =
          "New top comps vs. last update's rebuilt profile: " +
          added.map((item) => item.player_name).join(", ") +
          (dropped.length ? ". No longer top comps: " + dropped.join(", ") + "." : ".");
      } else {
        churn.textContent = "Same top comps as last update's rebuilt profile.";
      }
      churn.hidden = false;
    } else {
      churn.hidden = true;
    }
  }

  function renderCompList(orbit) {
    const list = $("orbit-comp-list");
    list.innerHTML = "";
    (orbit.neighbors || []).forEach((neighbor) => {
      const focused = neighbor.player_id === state.focusId;
      const item = document.createElement("li");
      item.className = "orbit-comp" + (focused ? " is-focus" : "");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "orbit-comp-button";
      button.setAttribute("aria-pressed", focused ? "true" : "false");
      button.title = "Select to see why they match; double-click to center the orbit";
      const name = document.createElement("span");
      name.className = "orbit-comp-name";
      name.textContent = neighbor.player_name || "Unknown";
      const sub = document.createElement("span");
      sub.className = "meta orbit-comp-sub";
      if (neighbor.base_archetype_label) {
        sub.appendChild(archetypeDot(neighbor.base_archetype_label));
      }
      const subText = document.createElement("span");
      subText.className = "orbit-comp-sub-text";
      subText.textContent = [neighbor.team_abbr, neighbor.base_archetype_label]
        .filter(Boolean)
        .join(" · ");
      sub.appendChild(subText);
      const score = document.createElement("span");
      score.className = "orbit-comp-score";
      score.textContent = formatScore(neighbor.similarity_score);
      const text = document.createElement("span");
      text.className = "orbit-comp-text";
      text.append(name, sub);
      button.append(avatar(neighbor, "small"), text);
      if (neighbor.is_new_this_week) {
        const badge = document.createElement("span");
        badge.className = "new-badge";
        badge.textContent = "New";
        button.append(badge);
      }
      button.append(score);
      button.addEventListener("click", () => focusComp(neighbor.player_id));
      button.addEventListener("dblclick", () => loadOrbit(neighbor.player_id));

      const recenter = document.createElement("button");
      recenter.type = "button";
      recenter.className = "orbit-comp-center";
      recenter.textContent = "⌖";
      const targetName = neighbor.player_name || "player";
      recenter.title = "Center orbit on " + targetName;
      recenter.setAttribute("aria-label", "Center orbit on " + targetName);
      recenter.addEventListener("click", () => loadOrbit(neighbor.player_id));

      item.append(button, recenter);
      list.appendChild(item);
    });
  }

  function renderWhy(neighbor) {
    const why = $("orbit-why");
    if (!neighbor) {
      why.hidden = true;
      return;
    }
    renderFollow("orbit-why-follow", neighbor);
    setAvatar($("orbit-why-photo"), neighbor, "small");
    $("orbit-why-title").textContent = "Why " + (neighbor.player_name || "they") + " matches";
    $("orbit-why-score").textContent = formatScore(neighbor.similarity_score);
    const traits = [];
    if ((neighbor.shared_traits || []).length) {
      traits.push("Both lean on " + neighbor.shared_traits.join(", "));
    }
    if ((neighbor.contrasting_traits || []).length) {
      traits.push("biggest gaps: " + neighbor.contrasting_traits.join(", "));
    }
    $("orbit-why-traits").textContent = traits.join("; ");
    const bars = $("orbit-why-bars");
    bars.innerHTML = "";
    (neighbor.breakdown || []).forEach((entry) => {
      const item = document.createElement("li");
      const label = document.createElement("span");
      label.className = "family-label";
      label.textContent = entry.label;
      const track = document.createElement("span");
      track.className = "family-track";
      const fill = document.createElement("span");
      fill.className = "family-fill";
      fill.style.width = Math.round((entry.match || 0) * 100) + "%";
      track.appendChild(fill);
      const note = document.createElement("span");
      note.className = "family-note meta";
      note.textContent = entry.note || "";
      item.append(label, track, note);
      bars.appendChild(item);
    });
    if (!(neighbor.breakdown || []).length) {
      const item = document.createElement("li");
      item.className = "meta";
      item.textContent = "Family breakdown appears after the next weekly model update.";
      bars.appendChild(item);
    }
    const compare = $("orbit-compare");
    const anchorId = state.orbit?.anchor?.player_id;
    if (compare && anchorId && neighbor.player_id) {
      compare.href =
        "/compare?player_a_id=" +
        encodeURIComponent(anchorId) +
        "&player_b_id=" +
        encodeURIComponent(neighbor.player_id);
      compare.hidden = false;
    } else if (compare) {
      compare.hidden = true;
    }
    why.hidden = false;
  }

  function focusComp(playerId) {
    state.focusId = playerId;
    const neighbor = (state.orbit?.neighbors || []).find((item) => item.player_id === playerId);
    renderWhy(neighbor);
    renderCompList(state.orbit);
    drawOrbit(state.orbit);
  }

  function drawOrbit(orbit) {
    showOrbitMessage("");
    const neighbors = orbit.neighbors || [];
    const spokes = { x: [], y: [], z: [] };
    neighbors.forEach((item) => {
      spokes.x.push(0, item.position.x, null);
      spokes.y.push(0, item.position.y, null);
      spokes.z.push(0, item.position.z, null);
    });
    const focus = neighbors.find((item) => item.player_id === state.focusId);
    // Labels sit 10% past each tip, so keep the tips inside the scene range.
    const guides = axisGuides(
      ORBIT_EXTENT * 0.82,
      (orbit.axes || []).map((axis) => ({
        negative: axis.negative,
        positive: axis.positive,
      })),
    );
    const shellLabels = orbitShellLabels(neighbors);
    const traces = [
      lineTrace(sphereShells([1, 2]), SHELL_COLOR, 1.5),
      lineTrace(sphereShells([3]), SHELL_COLOR, 1.5, "dot"),
      textTrace(shellLabels, "rgba(231, 224, 212, 0.55)", 10),
      lineTrace(guides.lines, GUIDE_COLOR, 2),
      textTrace(guides.labels, "rgba(231, 224, 212, 0.75)", 11),
      lineTrace(spokes, "rgba(240, 200, 35, 0.28)", 2),
      {
        type: "scatter3d",
        mode: "markers+text",
        x: neighbors.map((item) => item.position.x),
        y: neighbors.map((item) => item.position.y),
        z: neighbors.map((item) => item.position.z),
        customdata: neighbors.map((item) => item.player_id),
        text: neighbors.map((item, index) =>
          index < ORBIT_LABEL_COUNT || item.player_id === state.focusId
            ? item.player_name
            : "",
        ),
        textposition: "top center",
        textfont: { family: FONT, color: FONT_COLOR, size: 11 },
        hoverinfo: "none",
        marker: {
          size: neighbors.map((item) => 6 + 10 * Math.max(0, item.similarity_score - 0.3)),
          color: neighbors.map((item) => colorFor(item.base_archetype_label)),
          opacity: 0.95,
          line: {
            color: neighbors.map((item) =>
              item.player_id === state.focusId
                ? "#ffffff"
                : item.is_new_this_week
                  ? EDGE_COLOR
                  : "rgba(0,0,0,0.6)",
            ),
            // scatter3d accepts per-point outline colors but one width.
            width: 2,
          },
        },
        showlegend: false,
      },
      {
        type: "scatter3d",
        mode: "markers+text",
        x: [0],
        y: [0],
        z: [0],
        text: [orbit.anchor?.player_name || ""],
        textposition: "bottom center",
        textfont: { family: FONT, color: "#ffffff", size: 13 },
        hoverinfo: "skip",
        marker: { size: 16, color: "#ffffff", line: { color: ACCENT, width: 4 } },
        showlegend: false,
      },
    ];
    if (focus) {
      traces.push(
        lineTrace(
          { x: [0, focus.position.x], y: [0, focus.position.y], z: [0, focus.position.z] },
          "#ffffff",
          5,
        ),
      );
    }
    const layout = {
      paper_bgcolor: TRANSPARENT,
      plot_bgcolor: TRANSPARENT,
      font: { family: FONT, color: FONT_COLOR },
      margin: { l: 0, r: 0, t: 0, b: 0 },
      showlegend: false,
      uirevision: "orbit",
      scene: bareScene(ORBIT_EXTENT, ORBIT_CAMERA),
    };
    plotly().react(orbitEl, traces, layout, { responsive: true, displaylogo: false });
  }

  function setOrbitLoading(loading) {
    const layout = $("orbit-layout");
    if (layout) {
      layout.classList.toggle("is-loading", loading);
    }
  }

  function loadOrbit(playerId, { fallbackOnUnavailable = false } = {}) {
    const requestId = ++orbitRequest;
    state.orbitLoaded = true;
    state.anchorId = playerId;
    state.focusId = null;
    setUrlPlayer(playerId);
    const player = playerById.get(playerId);
    $("map-search-input").value = player ? player.player_name || "" : "";
    $("orbit-meta").textContent = "Loading comps…";
    setOrbitLoading(true);
    seasonFetch(
      "/api/similarity-map/orbit/" +
        encodeURIComponent(playerId) +
        "?lens=" +
        encodeURIComponent(state.lens),
    )
      .then((response) => {
        if (!response.ok) {
          throw new Error("Request failed: " + response.status);
        }
        return response.json();
      })
      .then((orbit) => {
        if (requestId !== orbitRequest) {
          return;
        }
        if (orbit.state === "unavailable" && fallbackOnUnavailable) {
          const fallback = chooseDefaultAnchor(state.data, null);
          if (fallback !== null && fallback !== playerId) {
            loadOrbit(fallback);
            return;
          }
        }
        setOrbitLoading(false);
        state.orbit = orbit;
        renderAnchor(orbit);
        if (orbit.state !== "fresh") {
          $("orbit-meta").textContent = orbit.reason || "No comps available.";
          renderCompList({ neighbors: [] });
          renderWhy(null);
          plotly().react(orbitEl, [], orbitEl.layout || {});
          showOrbitMessage(orbit.reason || "No comps available for this player.");
          return;
        }
        const lens = (orbit.lenses || []).find((item) => item.key === orbit.lens);
        $("orbit-meta").textContent =
          (orbit.neighbors || []).length +
          " closest comps · " +
          (lens ? lens.label + " lens" : "Overall lens") +
          (orbit.is_legacy_profile ? " · legacy profile" : "");
        state.focusId = orbit.neighbors[0]?.player_id ?? null;
        renderWhy(orbit.neighbors[0]);
        renderCompList(orbit);
        drawOrbit(orbit);
      })
      .catch(() => {
        if (requestId !== orbitRequest) {
          return;
        }
        setOrbitLoading(false);
        // The search field and URL already name the new player; never leave
        // the previous player's comps, explanation or links behind.
        const failed = playerById.get(playerId) || { player_id: playerId };
        state.orbit = { anchor: failed, neighbors: [], dropped: [], has_history: false };
        renderAnchor(state.orbit);
        renderCompList({ neighbors: [] });
        renderWhy(null);
        plotly().react(orbitEl, [], orbitEl.layout || {});
        $("orbit-meta").textContent = "Could not load comps.";
        showOrbitMessage("Could not load comps for this player.");
      });
  }

  // ---------- League Galaxy ----------

  function galaxyGroups() {
    const byLabel = new Map();
    state.data.players.forEach((player) => {
      const label = baseArchetype(assignmentFor(player).archetype_label);
      if (!byLabel.has(label)) {
        byLabel.set(label, []);
      }
      byLabel.get(label).push(player);
    });
    return Array.from(byLabel.entries()).sort(
      (a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0]),
    );
  }

  function radialFor(player) {
    const index = state.radialIndex.get(player.player_id);
    return index === undefined
      ? { radius: 0, percentile: null }
      : {
          radius: state.radial.radii[index],
          percentile: state.radial.percentile[index],
        };
  }

  function galaxyHoverLines(player) {
    const assignment = assignmentFor(player);
    const bits = [player.team_abbr];
    if (typeof player.games_sampled === "number") {
      bits.push(player.games_sampled + " games");
    }
    const lines = [
      bits.filter(Boolean).join(" · "),
      blendSentence(assignment.archetype_blend) || assignment.archetype_label || "",
      describeDistinctiveness(radialFor(player).percentile),
    ];
    if (typeof player.history?.role_shift === "number") {
      lines.push("Role change since last update: " + player.history.role_shift.toFixed(2));
    }
    return lines;
  }

  function baseGalaxyTraces() {
    const groups = galaxyGroups();
    const showHalos = $("toggle-halos").checked;
    const selecting = state.galaxySelectedId !== null;
    const maxRadius = state.radial.max || 1;
    const traces = groups.map(([label, members]) => {
      const color = colorFor(label);
      const dimmed = selecting || (state.highlightedGroup && state.highlightedGroup !== label);
      return {
        type: "scatter3d",
        mode: "markers",
        name: label + " (" + members.length + ")",
        legendgroup: label,
        x: members.map((p) => p.x),
        y: members.map((p) => p.y),
        z: members.map((p) => p.z),
        customdata: members.map((p) => p.player_id),
        hoverinfo: "none",
        marker: {
          // Fake depth: specialists toward the rim are a little smaller and fainter.
          size: members.map((p) => {
            const depth = radialFor(p).radius / maxRadius;
            const base = p.sample_status === "limited_sample" ? 4.5 : 6.5;
            return base * (1 - 0.3 * depth);
          }),
          color: members.map((p) => depthColor(color, radialFor(p).radius / maxRadius, dimmed)),
          line: { width: 0 },
        },
      };
    });
    const halos = [];
    if (showHalos) {
      groups.forEach(([label, members]) => {
        if (members.length < 5) {
          return;
        }
        const color = colorFor(label);
        halos.push({
          type: "mesh3d",
          x: members.map((p) => p.x),
          y: members.map((p) => p.y),
          z: members.map((p) => p.z),
          alphahull: 0,
          color,
          opacity:
            state.highlightedGroup === label ? 0.2 : state.highlightedGroup ? 0.03 : 0.06,
          hoverinfo: "skip",
          showlegend: false,
          legendgroup: label,
          flatshading: true,
        });
        const centroid = ["x", "y", "z"].map(
          (axis) => members.reduce((sum, p) => sum + p[axis], 0) / members.length,
        );
        halos.push({
          type: "scatter3d",
          mode: "text",
          x: [centroid[0]],
          y: [centroid[1]],
          z: [centroid[2]],
          text: [label],
          textfont: { family: FONT, color, size: 12 },
          hoverinfo: "skip",
          showlegend: false,
          legendgroup: label,
        });
      });
    }
    return { traces, halos };
  }

  function sphereTraces(extent) {
    const { median, p90 } = state.radial;
    const guides = axisGuides(extent, poleTips(state.data.axes));
    const traces = [
      lineTrace(sphereShells([median]), "rgba(231, 224, 212, 0.16)", 1.5),
      lineTrace(sphereShells([p90]), "rgba(231, 224, 212, 0.1)", 1.5, "dot"),
      lineTrace(guides.lines, GUIDE_COLOR, 2),
      textTrace(guides.labels, "rgba(231, 224, 212, 0.8)", 11),
      textTrace(
        {
          x: [0, 0, 0],
          y: [0, 0, 0],
          z: [0, median, p90],
          text: ["League average", "Typical", "Outer 10%"],
        },
        "rgba(231, 224, 212, 0.6)",
        10,
      ),
    ];
    return traces;
  }

  function overlayTraces(extent) {
    const overlays = [];
    if ($("toggle-compass").checked) {
      const geometry = compassGeometry(state.data.projection?.compass, extent * 0.8);
      overlays.push(
        lineTrace(geometry.lines, "rgba(255, 255, 255, 0.5)", 4),
        textTrace(geometry.tips, "#ffffff", 11),
      );
    }
    if ($("toggle-trails").checked) {
      const movement = movementSegments(state.data.players, TRAIL_LIMIT);
      overlays.push(lineTrace(movement.lines, EDGE_COLOR, 4, "dot"));
      overlays.push({
        type: "scatter3d",
        mode: "markers",
        x: movement.players.map((p) => p.history.previous.x),
        y: movement.players.map((p) => p.history.previous.y),
        z: movement.players.map((p) => p.history.previous.z),
        hoverinfo: "skip",
        marker: { size: 4, color: "rgba(240, 200, 35, 0.35)", line: { width: 0 } },
        showlegend: false,
      });
    }
    return overlays;
  }

  function selectionTraces(anchor, payload) {
    const seg = { x: [], y: [], z: [] };
    const nodes = { x: [], y: [], z: [], text: [] };
    (payload.neighbors || []).forEach((neighbor) => {
      const match = playerById.get(neighbor.player_id);
      if (!match) {
        return;
      }
      seg.x.push(anchor.x, match.x, null);
      seg.y.push(anchor.y, match.y, null);
      seg.z.push(anchor.z, match.z, null);
      nodes.x.push(match.x);
      nodes.y.push(match.y);
      nodes.z.push(match.z);
      nodes.text.push(neighbor.player_name || "");
    });
    const traces = [
      lineTrace(seg, "rgba(240, 200, 35, 0.7)", 3),
      {
        type: "scatter3d",
        mode: "markers+text",
        ...nodes,
        textposition: "top center",
        textfont: { family: FONT, color: FONT_COLOR, size: 10 },
        hoverinfo: "skip",
        marker: { size: 7, color: EDGE_COLOR, line: { color: "#1a1a1a", width: 1 } },
        showlegend: false,
      },
      {
        type: "scatter3d",
        mode: "markers+text",
        x: [anchor.x],
        y: [anchor.y],
        z: [anchor.z],
        text: [anchor.player_name || ""],
        textposition: "top center",
        textfont: { color: "#ffffff", size: 12 },
        hoverinfo: "skip",
        marker: { size: 12, color: "#ffffff", line: { color: ACCENT, width: 2 } },
        showlegend: false,
      },
    ];
    const previous = anchor.history?.previous;
    if (previous) {
      traces.push(
        lineTrace(
          { x: [previous.x, anchor.x], y: [previous.y, anchor.y], z: [previous.z, anchor.z] },
          "#ffffff",
          3,
          "dot",
        ),
      );
    }
    return traces;
  }

  function drawGalaxy(selectionPayload) {
    const { traces, halos } = baseGalaxyTraces();
    const extent = state.radial.max || 1;
    const anchor =
      state.galaxySelectedId !== null ? playerById.get(state.galaxySelectedId) : null;
    const selection = anchor && selectionPayload ? selectionTraces(anchor, selectionPayload) : [];
    state.baseTraceCount = traces.length;
    const layout = {
      paper_bgcolor: TRANSPARENT,
      plot_bgcolor: TRANSPARENT,
      font: { family: FONT, color: FONT_COLOR },
      margin: { l: 0, r: 0, t: 0, b: 0 },
      showlegend: true,
      uirevision: "galaxy",
      // A horizontal legend under the plot leaves the sphere the full width.
      legend: {
        font: { family: FONT, color: FONT_COLOR, size: 11 },
        bgcolor: TRANSPARENT,
        itemsizing: "constant",
        orientation: "h",
        x: 0,
        y: -0.02,
        yanchor: "top",
      },
      scene: {
        ...bareScene(extent * 1.12, state.galaxyDrawn ? null : CAMERAS.iso),
        domain: { x: [0, 1], y: [0.08, 1] },
      },
    };
    plotly().react(
      galaxyEl,
      [...traces, ...sphereTraces(extent), ...halos, ...overlayTraces(extent), ...selection],
      layout,
      { responsive: true, displaylogo: false },
    );
    if (!state.galaxyDrawn) {
      galaxyEl.on("plotly_click", (event) => {
        const point = event?.points?.[0];
        if (!point || point.curveNumber >= state.baseTraceCount) {
          return;
        }
        if (point.customdata !== undefined) {
          selectGalaxyPlayer(point.customdata);
        }
      });
      galaxyEl.on("plotly_hover", (event) => {
        const point = event?.points?.[0];
        const player =
          point && point.curveNumber < state.baseTraceCount
            ? playerById.get(point.customdata)
            : null;
        if (player) {
          showHoverCard(player, galaxyHoverLines(player), event);
        }
      });
      galaxyEl.on("plotly_unhover", hideHoverCard);
      ["pointerdown", "wheel", "touchstart"].forEach((name) => {
        galaxyEl.addEventListener(name, userTookCamera, { passive: true });
      });
      state.galaxyDrawn = true;
    }
    const assignment = assignmentFor(state.data.players[0] || {});
    $("map-model-note").textContent =
      state.data.players.length +
      " players · " +
      traces.length +
      " groups · " +
      (assignment.model_label || "Active model") +
      ". The center is the league-average profile; distance from it on this map approximates how specialized the style is.";
  }

  function renderAxesCaption(axes) {
    const parts = (axes || []).map((meta, index) => {
      const share =
        typeof meta.variance === "number" && meta.variance > 0
          ? " (" + Math.round(meta.variance * 100) + "% of variation)"
          : "";
      return "Line " + (index + 1) + share + ": " + poleAxisTitle(meta, "");
    });
    $("map-axes-note").textContent = parts.length
      ? parts.join(". ") +
        ". Shells mark the typical (median) and outer (top 10%) map distance from the league average. " +
        "Compass arrows point where each stat family increases. Positions are approximate; matches come from the full profile."
      : "";
  }

  function renderGalaxyFilterPill() {
    const pill = $("galaxy-filter-pill");
    if (!pill) {
      return;
    }
    if (!state.highlightedGroup) {
      pill.hidden = true;
      return;
    }
    pill.style.setProperty("--group-color", colorFor(state.highlightedGroup));
    pill.textContent = "Showing: " + state.highlightedGroup + " ×";
    pill.title = "Clear group highlight";
    pill.hidden = false;
  }

  function renderModelControls() {
    const container = $("map-model-controls");
    const options = state.data.models || [];
    container.innerHTML = "";
    if (!options.length) {
      return;
    }
    const label = document.createElement("label");
    label.className = "galaxy-model-picker";
    const text = document.createElement("span");
    text.textContent = "Grouping";
    const select = document.createElement("select");
    select.className = "select galaxy-model-select";
    select.setAttribute("aria-label", "Archetype grouping model");
    options.forEach((option) => {
      const opt = document.createElement("option");
      opt.value = option.model_key;
      opt.textContent = option.model_label + (option.is_recommended ? " (recommended)" : "");
      opt.selected = option.model_key === state.modelKey;
      select.appendChild(opt);
    });
    select.addEventListener("change", () => {
      state.modelKey = select.value;
      state.highlightedGroup = null;
      renderGalaxyFilterPill();
      renderGroupCards();
      drawGalaxy(state.galaxySelection);
    });
    label.append(text, select);
    container.appendChild(label);
  }

  function groupStatRow(item) {
    const row = document.createElement("li");
    row.className = "group-stat";
    const label = document.createElement("span");
    label.className = "group-stat-label";
    label.textContent = item.label;
    const track = document.createElement("span");
    track.className = "group-stat-track";
    track.title =
      (item.direction === "high" ? "Above" : "Below") +
      " league average" +
      (typeof item.z === "number" ? " by " + Math.abs(item.z).toFixed(1) + " SD" : "");
    const bar = zBar(item.z);
    const fill = document.createElement("span");
    fill.className = "group-stat-fill" + (bar.high ? " is-high" : " is-low");
    fill.style.left = bar.left + "%";
    fill.style.width = bar.width + "%";
    track.appendChild(fill);
    const range = document.createElement("span");
    range.className = "group-stat-range";
    range.textContent = formatRange(item);
    row.append(label, track, range);
    return row;
  }

  function renderGroupCards() {
    const grid = $("group-card-grid");
    grid.innerHTML = "";
    const groups = (state.data.groups || {})[state.modelKey] || [];
    if (!groups.length) {
      grid.innerHTML =
        '<p class="meta">Group descriptions appear after the next weekly model update.</p>';
      return;
    }
    groups.forEach((group) => {
      const color = colorFor(group.label);
      const card = document.createElement("article");
      card.className = "group-card" + (state.highlightedGroup === group.label ? " is-active" : "");
      card.style.setProperty("--group-color", color);

      const head = document.createElement("header");
      head.className = "group-card-head";
      const swatch = document.createElement("span");
      swatch.className = "group-swatch";
      const title = document.createElement("h4");
      title.textContent = group.label;
      const count = document.createElement("span");
      count.className = "group-count";
      count.textContent = (group.player_count || 0) + " players";
      head.append(swatch, title, count);

      const members = typicalMembers(state.data.players, group.label, assignmentFor, 3);
      const people = document.createElement("div");
      people.className = "group-people";
      members.forEach((player) => {
        const person = document.createElement("button");
        person.type = "button";
        person.className = "group-person";
        person.title = "Open " + (player.player_name || "player") + " on the map";
        const name = document.createElement("span");
        name.textContent = player.player_name || "";
        person.append(avatar(player, "small"), name);
        person.addEventListener("click", (event) => {
          event.stopPropagation();
          selectGalaxyPlayer(player.player_id);
        });
        people.appendChild(person);
      });

      const statsTitle = document.createElement("p");
      statsTitle.className = "group-section-label";
      statsTitle.textContent = "What sets them apart";
      const stats = document.createElement("ul");
      stats.className = "group-stats";
      (group.defining || []).forEach((item) => stats.appendChild(groupStatRow(item)));

      const action = document.createElement("button");
      action.type = "button";
      action.className = "group-highlight";
      action.setAttribute("aria-pressed", state.highlightedGroup === group.label ? "true" : "false");
      action.textContent =
        state.highlightedGroup === group.label ? "Showing on map · clear" : "Highlight on map";
      action.addEventListener("click", () => {
        const activating = state.highlightedGroup !== group.label;
        state.highlightedGroup = activating ? group.label : null;
        renderGalaxyFilterPill();
        renderGroupCards();
        drawGalaxy(state.galaxySelection);
        if (activating) {
          const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
          galaxyEl.scrollIntoView?.({ behavior: reduced ? "auto" : "smooth", block: "nearest" });
        }
      });

      card.append(head, people, statsTitle, stats, action);
      grid.appendChild(card);
    });
  }

  function personRow(player, valueText, onClick) {
    const li = document.createElement("li");
    li.className = "map-neighbor";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "map-person";
    const name = document.createElement("span");
    name.className = "map-neighbor-name";
    name.textContent = (player.player_name || "Unknown") + (player.team_abbr ? " · " + player.team_abbr : "");
    const value = document.createElement("span");
    value.className = "map-neighbor-score";
    value.textContent = valueText;
    button.append(avatar(player, "small"), name, value);
    button.addEventListener("click", onClick);
    li.appendChild(button);
    return li;
  }

  function renderShiftList() {
    const list = $("map-shift-list");
    list.innerHTML = "";
    const shifts = state.data.role_shifts || [];
    if (!shifts.length) {
      $("map-shifts-note").textContent =
        "Week-over-week movement appears once two weekly updates exist.";
      $("toggle-trails").disabled = true;
      return;
    }
    shifts.forEach((item) => {
      list.appendChild(
        personRow(item, item.role_shift.toFixed(2), () => selectGalaxyPlayer(item.player_id)),
      );
    });
  }

  function selectGalaxyPlayer(playerId) {
    const anchor = playerById.get(playerId);
    if (!anchor) {
      return;
    }
    stopSpin();
    state.spinTouched = true;
    state.galaxySelectedId = playerId;
    $("map-search-input").value = anchor.player_name || "";
    seasonFetch("/api/similarity-map/neighbors/" + encodeURIComponent(playerId))
      .then((response) => (response.ok ? response.json() : { neighbors: [] }))
      .catch(() => ({ neighbors: [], reason: "Could not load similar players." }))
      .then((payload) => {
        if (state.galaxySelectedId !== playerId) {
          return;
        }
        state.galaxySelection = payload;
        renderGalaxyPanel(anchor, payload);
        drawGalaxy(payload);
      });
  }

  function renderGalaxyPanel(anchor, payload) {
    const assignment = assignmentFor(anchor);
    setAvatar($("map-panel-photo"), anchor, "large");
    $("map-panel-name").textContent = anchor.player_name || "Player";
    $("map-panel-archetype").textContent =
      blendSentence(assignment.archetype_blend) || assignment.archetype_label || "";
    const distinct = describeDistinctiveness(radialFor(anchor).percentile);
    const neighbors = payload.neighbors || [];
    $("map-panel-status").textContent =
      (distinct ? distinct + ". " : "") +
      (neighbors.length
        ? "Top " + neighbors.length + " profile matches:"
        : payload.reason || "No similar-player matches are available.");
    const list = $("map-neighbor-list");
    list.innerHTML = "";
    neighbors.forEach((neighbor) => {
      list.appendChild(
        personRow(neighbor, formatScore(neighbor.similarity_score), () =>
          selectGalaxyPlayer(neighbor.player_id),
        ),
      );
    });
    $("map-selection").hidden = false;
  }

  function clearGalaxySelection() {
    state.galaxySelectedId = null;
    state.galaxySelection = null;
    $("map-selection").hidden = true;
    drawGalaxy();
  }

  function setCamera(name) {
    stopSpin();
    state.spinTouched = true;
    plotly().relayout(galaxyEl, { "scene.camera": CAMERAS[name] });
  }

  // Slow "lazy susan" rotation on first view (as in Google's Embedding
  // Projector); it stops for good on the first drag, scroll or selection.
  function spinFrame() {
    if (!state.spinning || state.view !== "galaxy") {
      state.spinning = false;
      return;
    }
    state.spinAngle += 0.0035;
    plotly().relayout(galaxyEl, {
      "scene.camera.eye": {
        x: SPIN_RADIUS * Math.cos(state.spinAngle),
        y: SPIN_RADIUS * Math.sin(state.spinAngle),
        z: SPIN_HEIGHT,
      },
    });
    window.requestAnimationFrame(spinFrame);
  }

  function startSpin() {
    if (
      state.spinning ||
      window.matchMedia("(prefers-reduced-motion: reduce)").matches
    ) {
      return;
    }
    state.spinning = true;
    document.querySelector('[data-camera="spin"]').setAttribute("aria-pressed", "true");
    window.requestAnimationFrame(spinFrame);
  }

  function stopSpin() {
    state.spinning = false;
    const button = document.querySelector('[data-camera="spin"]');
    if (button) {
      button.setAttribute("aria-pressed", "false");
    }
  }

  function userTookCamera() {
    state.spinTouched = true;
    stopSpin();
  }

  // ---------- boot ----------

  function wireControls() {
    $("map-search-form").addEventListener("submit", (event) => {
      event.preventDefault();
      resolveSearch();
    });
    $("map-search-input").addEventListener("change", resolveSearch);
    document.querySelectorAll(".similarity-views .tab-button").forEach((button) => {
      button.addEventListener("click", () => switchView(button.dataset.view));
    });
    $("orbit-recenter").addEventListener("click", () => {
      if (state.focusId !== null) {
        loadOrbit(state.focusId);
      }
    });
    const resetOrbit = $("orbit-reset-view");
    if (resetOrbit) {
      resetOrbit.addEventListener("click", () => {
        plotly().relayout(orbitEl, { "scene.camera": ORBIT_CAMERA });
      });
    }
    const filterPill = $("galaxy-filter-pill");
    if (filterPill) {
      filterPill.addEventListener("click", () => {
        state.highlightedGroup = null;
        renderGalaxyFilterPill();
        renderGroupCards();
        drawGalaxy(state.galaxySelection);
      });
    }
    orbitEl.on("plotly_click", (event) => {
      const point = event?.points?.[0];
      if (point && typeof point.customdata === "number") {
        focusComp(point.customdata);
      }
    });
    orbitEl.on("plotly_hover", (event) => {
      const point = event?.points?.[0];
      const neighbor = (state.orbit?.neighbors || []).find(
        (item) => point && item.player_id === point.customdata,
      );
      if (neighbor) {
        showHoverCard(
          neighbor,
          [
            formatScore(neighbor.similarity_score) + " match · #" + neighbor.rank,
            [neighbor.team_abbr, neighbor.base_archetype_label].filter(Boolean).join(" · "),
            neighbor.is_new_this_week ? "New top comp this week" : "",
          ],
          event,
        );
      }
    });
    orbitEl.on("plotly_unhover", hideHoverCard);
    orbitEl.addEventListener("pointerleave", hideHoverCard);
    galaxyEl.addEventListener("pointerleave", hideHoverCard);
    ["toggle-halos", "toggle-compass", "toggle-trails"].forEach((id) => {
      $(id).addEventListener("change", () => drawGalaxy(state.galaxySelection));
    });
    document.querySelectorAll("[data-camera]").forEach((button) => {
      button.addEventListener("click", () => {
        if (button.dataset.camera === "spin") {
          if (state.spinning) {
            userTookCamera();
          } else {
            startSpin();
          }
        } else {
          setCamera(button.dataset.camera);
        }
      });
    });
    $("map-clear-btn").addEventListener("click", clearGalaxySelection);
    $("map-open-orbit").addEventListener("click", () => {
      if (state.galaxySelectedId !== null) {
        loadOrbit(state.galaxySelectedId);
        switchView("orbit");
      }
    });
  }

  function render(data) {
    const players = (data.players || []).filter(
      (p) => typeof p.x === "number" && typeof p.y === "number" && typeof p.z === "number",
    );
    renderStatus(data);
    if (!players.length) {
      const message =
        "The similarity model is not available yet. It is published after the next weekly update.";
      showEmpty(orbitEl, message);
      showEmpty(galaxyEl, message);
      $("orbit-meta").textContent = "";
      return;
    }
    state.data = { ...data, players };
    state.radial = radialProfile(players);
    state.radialIndex = new Map(players.map((player, index) => [player.player_id, index]));
    const recommended = (data.models || []).find((item) => item.is_recommended);
    state.modelKey = (recommended || (data.models || [])[0] || {}).model_key || null;
    indexPlayers(players);
    const allLabels = [...galaxyGroups().map(([label]) => label)];
    players.forEach((player) => {
      (player.model_assignments || []).forEach((assignment) => {
        allLabels.push(
          assignment.base_archetype_label || baseArchetype(assignment.archetype_label),
        );
      });
    });
    Object.values(data.groups || {})
      .flat()
      .forEach((group) => {
        if (group?.label) {
          allLabels.push(group.label);
        }
      });
    colors = archetypeColorMap(allLabels);
    renderLenses(data.lenses);
    renderAxesCaption(data.axes);
    renderModelControls();
    renderGroupCards();
    renderShiftList();
    // Orbit needs Plotly's event API on its element before wiring.
    plotly().newPlot(orbitEl, [], {
      paper_bgcolor: TRANSPARENT,
      plot_bgcolor: TRANSPARENT,
      margin: { l: 0, r: 0, t: 0, b: 0 },
    });
    wireControls();
    const params = new URLSearchParams(window.location.search);
    const requestedParam = params.get("player");
    const requestedId = /^\d+$/.test(requestedParam || "") ? Number(requestedParam) : null;
    if (params.get("view") === "galaxy") {
      switchView("galaxy");
      if (requestedId !== null && playerById.has(requestedId)) {
        selectGalaxyPlayer(requestedId);
      }
    } else if (requestedId !== null && !playerById.has(requestedId)) {
      loadOrbit(requestedId, { fallbackOnUnavailable: true });
    } else {
      const anchorId = chooseDefaultAnchor(state.data, requestedParam);
      if (anchorId !== null) {
        loadOrbit(anchorId);
      }
    }
  }

  function init() {
    if (!WEBGL_AVAILABLE) {
      showWebglNotice(
        orbitEl,
        "The 3D orbit needs WebGL, which is turned off or unsupported in this browser. The comps list beside it shows the same matches.",
      );
      showWebglNotice(
        galaxyEl,
        "The 3D league map needs WebGL, which is turned off or unsupported in this browser. Comp Orbit’s list still shows each player’s closest comps.",
      );
      const legend = $("orbit-legend");
      if (legend) legend.hidden = true;
    } else if (!window.Plotly) {
      showEmpty(orbitEl, "3D rendering library failed to load.");
      $("similarity-status-headline").textContent = "Unavailable";
      return;
    }
    seasonFetch("/api/similarity-map")
      .then((response) => {
        if (!response.ok) {
          throw new Error("Request failed: " + response.status);
        }
        return response.json();
      })
      .then(render)
      .catch(() => {
        showEmpty(orbitEl, "Could not load the similarity model.");
        $("similarity-status-headline").textContent = "Could not load the similarity model";
      });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
