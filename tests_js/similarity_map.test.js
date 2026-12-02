import assert from "node:assert/strict";
import test from "node:test";

import {
  archetypeColorMap,
  baseArchetype,
  blendSegments,
  blendSentence,
  chooseDefaultAnchor,
  compassGeometry,
  describeMapAccuracy,
  describeModelRun,
  seasonComplete,
  formatRange,
  formatShortDate,
  movementSegments,
  orbitRings,
  poleAxisTitle,
} from "../app/static/similarity_map_core.js";

const RUN = {
  cadence: "weekly",
  data_through_date: "2026-11-29",
  next_update_date: "2026-12-07",
  player_count: 412,
};

test("model run badge names cadence, data cutoff and next update", () => {
  assert.equal(formatShortDate("2026-11-29"), "Sun, Nov 29");
  const badge = describeModelRun(RUN, "2026-12-01");
  assert.equal(badge.headline, "Updated weekly");
  assert.equal(
    badge.detail,
    "games through Sun, Nov 29 · next update Mon, Dec 7 · 412 players",
  );
  assert.equal(badge.status, "current");
});

test("model run badge flags an update more than two days overdue", () => {
  assert.equal(describeModelRun(RUN, "2026-12-09").status, "current");
  const late = describeModelRun(RUN, "2026-12-10");
  assert.equal(late.status, "overdue");
  assert.match(late.headline, /overdue/);
  assert.equal(describeModelRun({ ...RUN, cadence: "biweekly" }, "2026-12-01").headline,
    "Updated every two weeks");
  assert.equal(describeModelRun(null, "2026-12-01").status, "unknown");
});

test("model run badge marks a finished season complete instead of overdue", () => {
  const final = { ...RUN, data_through_date: "2026-06-13", next_update_date: "2026-06-22" };
  assert.equal(seasonComplete("2025-26", "2026-06-30"), false);
  assert.equal(seasonComplete("2025-26", "2026-07-01"), true);
  assert.equal(seasonComplete("2026-27", "2026-12-02"), false);
  assert.equal(seasonComplete(undefined, "2026-12-02"), false);
  const badge = describeModelRun(final, "2026-12-02", "2025-26");
  assert.equal(badge.headline, "Season complete");
  assert.equal(badge.detail, "final games through Sat, Jun 13 · 412 players");
  assert.equal(badge.status, "complete");
  assert.equal(describeModelRun(final, "2026-06-25", "2025-26").status, "overdue");
});

test("map accuracy explains neighbor overlap", () => {
  const accuracy = describeMapAccuracy({
    neighbors: 10,
    neighbor_overlap: 0.612,
    trustworthiness: 0.9703,
  });
  assert.equal(accuracy.label, "Map accuracy 61%");
  assert.match(accuracy.detail, /top-10 matches/);
  assert.match(accuracy.detail, /0\.97/);
  assert.equal(describeMapAccuracy(null), null);
});

test("axis titles read from the negative pole to the positive pole", () => {
  assert.equal(
    poleAxisTitle(
      { negative_pole: ["assist share", "steals"], positive_pole: ["rebounding"] },
      "Axis 1",
    ),
    "← assist share & steals · rebounding →",
  );
  assert.equal(
    poleAxisTitle(
      { negative_pole: ["assist share", "steals"], positive_pole: ["rebounding"] },
      "Axis 1",
      1,
    ),
    "← assist share · rebounding →",
  );
  assert.equal(poleAxisTitle({ drivers: ["height"] }, "Axis 2"), "Axis 2 · height");
  assert.equal(poleAxisTitle(undefined, "Axis 3"), "Axis 3");
});

test("archetype colors stay stable per family", () => {
  assert.equal(baseArchetype("Stretch Big - Rebounding / Height"), "Stretch Big");
  const colors = archetypeColorMap(["Stretch Big", "Role Scorer", "Stretch Big"]);
  assert.equal(colors.size, 2);
  assert.notEqual(colors.get("Stretch Big"), colors.get("Role Scorer"));
});

test("compass arrows scale with family strength", () => {
  const geometry = compassGeometry(
    [
      { label: "Creation", direction: [1, 0, 0], strength: 1 },
      { label: "Size", direction: [0, 1, 0], strength: 0 },
      { label: "Broken", direction: [1, 0] },
    ],
    2,
  );
  assert.deepEqual(geometry.tips.text, ["Creation", "Size"]);
  assert.deepEqual(geometry.lines.x, [0, 2, null, 0, 0, null]);
  assert.equal(geometry.tips.y[1], 0.9);
});

test("orbit rings close each circle and separate them", () => {
  const rings = orbitRings([1, 2], 4);
  assert.equal(rings.x.length, 2 * 6);
  assert.equal(rings.x[0], 1);
  assert.ok(Math.abs(rings.x[4] - 1) < 1e-9);
  assert.equal(rings.x[5], null);
});

test("blend segments add an Other remainder and a readable sentence", () => {
  const blend = [
    { label: "Spacing Wing", share: 0.62 },
    { label: "Connector Wing", share: 0.25 },
  ];
  assert.deepEqual(
    blendSegments(blend).map((item) => [item.label, item.percent]),
    [
      ["Spacing Wing", 62],
      ["Connector Wing", 25],
      ["Other", 13],
    ],
  );
  assert.equal(blendSentence(blend), "62% Spacing Wing · 25% Connector Wing");
  assert.equal(blendSentence([]), "");
});

test("default anchor prefers the URL, then the biggest mover, then most games", () => {
  const data = {
    players: [
      { player_id: 1, player_name: "A", games_sampled: 10 },
      { player_id: 2, player_name: "B", games_sampled: 20 },
    ],
    role_shifts: [{ player_id: 1 }],
  };
  assert.equal(chooseDefaultAnchor(data, "2"), 2);
  assert.equal(chooseDefaultAnchor(data, "999"), 1);
  assert.equal(chooseDefaultAnchor({ ...data, role_shifts: [] }, null), 2);
  assert.equal(chooseDefaultAnchor({ players: [] }, null), null);
});

test("group ranges format by unit", () => {
  assert.equal(formatRange({ unit: "pct", low: 0.312, high: 0.455 }), "31%–46%");
  assert.equal(formatRange({ unit: "in", low: 79, high: 82.4 }), "6′7″–6′10″");
  assert.equal(formatRange({ unit: "in", low: 79, high: 83.75 }), "6′7″–7′0″");
  assert.equal(formatRange({ unit: "per75", low: 4.25, high: 6.5 }), "4.3–6.5 per 75");
  assert.equal(formatRange({ unit: "lbs", low: 215, high: 240 }), "215–240 lbs");
});

test("movement trails keep the largest role shifts", () => {
  const players = [
    { player_id: 1, x: 1, y: 1, z: 1, history: { previous: { x: 0, y: 0, z: 0 }, role_shift: 0.2 } },
    { player_id: 2, x: 2, y: 2, z: 2, history: { previous: { x: 1, y: 1, z: 1 }, role_shift: 0.9 } },
    { player_id: 3, x: 3, y: 3, z: 3, history: { previous: null, role_shift: null } },
    { player_id: 4, x: 4, y: 4, z: 4, history: { previous: { x: 4, y: 4, z: 4 }, role_shift: 0 } },
  ];
  const movement = movementSegments(players, 1);
  assert.deepEqual(movement.players.map((player) => player.player_id), [2]);
  assert.deepEqual(movement.lines.x, [1, 2, null]);

  const allMoved = movementSegments(players, 10);
  assert.deepEqual(allMoved.players.map((player) => player.player_id), [2, 1]);
});

import {
  axisGuides,
  depthColor,
  describeDistinctiveness,
  orbitShellLabels,
  poleTips,
  radialProfile,
  sphereShells,
  typicalMembers,
  zBar,
} from "../app/static/similarity_map_core.js";

test("sphere shells draw three closed great circles per radius", () => {
  const shell = sphereShells([2], 4);
  assert.equal(shell.x.length, 3 * 6);
  const points = shell.x
    .map((x, i) => [x, shell.y[i], shell.z[i]])
    .filter(([x]) => x !== null);
  points.forEach(([x, y, z]) => {
    assert.ok(Math.abs(Math.hypot(x, y, z) - 2) < 1e-9);
  });
});

test("axis guides run through the center with labels past each tip", () => {
  const guides = axisGuides(2, [
    { negative: "Less creation", positive: "More creation" },
    { negative: null, positive: "Heavier load" },
  ]);
  assert.deepEqual(guides.lines.x.slice(0, 3), [-2, 2, null]);
  assert.deepEqual(guides.lines.y.slice(3, 6), [-2, 2, null]);
  assert.deepEqual(guides.labels.text, ["Less creation", "More creation", "Heavier load"]);
  assert.ok(Math.abs(guides.labels.x[1] - 2.2) < 1e-9);
});

test("pole tips take the leading feature at each end", () => {
  const tips = poleTips([{ negative_pole: ["steals", "assists"], positive_pole: ["rebounds"] }]);
  assert.deepEqual(tips[0], { negative: "steals", positive: "rebounds" });
  assert.deepEqual(tips[2], { negative: null, positive: null });
});

test("radial profile ranks distinctiveness from the league-average center", () => {
  const profile = radialProfile([
    { x: 0, y: 0, z: 1 },
    { x: 0, y: 2, z: 0 },
    { x: 3, y: 0, z: 0 },
  ]);
  assert.deepEqual(profile.radii, [1, 2, 3]);
  assert.deepEqual(profile.percentile, [0, 0.5, 1]);
  assert.equal(profile.median, 2);
  assert.equal(profile.max, 3);
  assert.match(describeDistinctiveness(1), /^Specialist: top 1%/);
  assert.equal(describeDistinctiveness(0.1), "Close to the league-average profile");
  assert.equal(describeDistinctiveness(0.5), "More distinctive than 50% of players");
});

test("depth shading fades outer points and dims deselected ones", () => {
  assert.equal(depthColor("#f04e23", 0), "rgba(240, 78, 35, 0.95)");
  assert.equal(depthColor("#f04e23", 1), "rgba(240, 78, 35, 0.55)");
  assert.equal(depthColor("#f04e23", 0.5, true), "rgba(240, 78, 35, 0.08)");
});

test("typical members are the most confident players in the group", () => {
  const players = [
    { player_name: "A", a: { archetype_label: "Stretch Big - Height", cluster_confidence: 0.2 } },
    { player_name: "B", a: { archetype_label: "Stretch Big", cluster_confidence: 0.9 } },
    { player_name: "C", a: { archetype_label: "Role Scorer", cluster_confidence: 1 } },
  ];
  const members = typicalMembers(players, "Stretch Big", (player) => player.a, 2);
  assert.deepEqual(members.map((player) => player.player_name), ["B", "A"]);
});

test("z bars grow from the league-average line", () => {
  assert.deepEqual(zBar(1.25), { left: 50, width: 25, high: true });
  assert.deepEqual(zBar(-5), { left: 0, width: 50, high: false });
});

test("orbit shell labels annotate inner, mid, and outer score radii", () => {
  const labels = orbitShellLabels([
    { similarity_score: 0.86 },
    { similarity_score: 0.74 },
    { similarity_score: 0.62 },
  ]);
  assert.deepEqual(labels.text, ["86%", "74%", "62%"]);
  assert.equal(labels.x.length, 3);
  assert.ok(Math.abs(Math.hypot(labels.x[0], labels.y[0]) - 1) < 1e-9);
  assert.ok(Math.abs(Math.hypot(labels.x[2], labels.y[2]) - 3) < 1e-9);
  assert.deepEqual(orbitShellLabels([{ similarity_score: 0.8 }]).text, ["80%"]);
  assert.deepEqual(orbitShellLabels([]).text, []);
});
