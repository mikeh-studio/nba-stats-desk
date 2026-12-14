import test from "node:test";
import assert from "node:assert/strict";

import {
  TRACKING_CAP,
  TRACKING_KEY,
  addTrackedPlayer,
  buildCompareHref,
  formatHealthStatusText,
  formatAssetHealthText,
  formatSeasonCoverage,
  loadTrackedPlayers,
  normalizeTrackedPayload,
  parseTrackedPayload,
  removeTrackedPlayer,
  serializeTrackedPayload,
} from "../app/static/workbench.js";

function createStorage(initialValue = null) {
  const store = new Map();
  if (initialValue !== null) {
    store.set(TRACKING_KEY, initialValue);
  }
  return {
    getItem(key) {
      return store.has(key) ? store.get(key) : null;
    },
    setItem(key, value) {
      store.set(key, value);
    },
  };
}

test("normalizeTrackedPayload keeps valid payloads", () => {
  const payload = normalizeTrackedPayload({ version: 1, player_ids: [7, 9] });
  assert.deepEqual(payload, { version: 1, player_ids: [7, 9] });
});

test("parseTrackedPayload resets invalid version", () => {
  const payload = parseTrackedPayload(JSON.stringify({ version: 2, player_ids: [7] }));
  assert.deepEqual(payload, { version: 1, player_ids: [] });
});

test("parseTrackedPayload resets oversized payloads", () => {
  const payload = parseTrackedPayload(
    JSON.stringify({ version: 1, player_ids: Array.from({ length: TRACKING_CAP + 1 }, (_, idx) => idx + 1) })
  );
  assert.deepEqual(payload, { version: 1, player_ids: [] });
});

test("loadTrackedPlayers rewrites invalid storage to empty v1 payload", () => {
  const storage = createStorage("{bad json");
  const payload = loadTrackedPlayers(storage);
  assert.deepEqual(payload, { version: 1, player_ids: [] });
  assert.equal(storage.getItem(TRACKING_KEY), serializeTrackedPayload(payload));
});

test("addTrackedPlayer dedupes repeated IDs", () => {
  const payload = { version: 1, player_ids: [7] };
  assert.deepEqual(addTrackedPlayer(payload, 7).payload, payload);
});

test("addTrackedPlayer enforces cap", () => {
  const payload = { version: 1, player_ids: Array.from({ length: TRACKING_CAP }, (_, idx) => idx + 1) };
  const result = addTrackedPlayer(payload, 99);
  assert.equal(result.error, "cap_reached");
  assert.equal(result.payload.player_ids.length, TRACKING_CAP);
});

test("removeTrackedPlayer removes only the selected ID", () => {
  const payload = removeTrackedPlayer({ version: 1, player_ids: [7, 9, 12] }, 9);
  assert.deepEqual(payload, { version: 1, player_ids: [7, 12] });
});

test("buildCompareHref preserves window and focus in compare links", () => {
  const href = buildCompareHref(7, 9, "last_7", "scoring");
  assert.equal(href, "/compare?player_a_id=7&player_b_id=9&window=last_7&focus=scoring");
});

test("formatSeasonCoverage labels full 2025-26 season coverage", () => {
  assert.equal(
    formatSeasonCoverage({
      season: "2025-26",
      season_types: ["Regular Season", "Playoffs"],
      is_full_season: true,
    }),
    "2025-26 full season"
  );
});

test("formatHealthStatusText combines last refresh and season coverage", () => {
  const payload = {
    status: "fresh",
    last_successful_finished_at_utc: new Date(Date.now() - 25 * 60 * 60 * 1000).toISOString(),
    season_coverage: {
      season: "2025-26",
      season_types: ["Regular Season", "Playoffs"],
      is_full_season: true,
    },
  };

  assert.match(
    formatHealthStatusText(payload, "season-coverage"),
    /^Last refresh 1 day ago - 2025-26 full season$/
  );
});


test("offseason status keeps completed data separate from fresh data", () => {
  assert.equal(formatHealthStatusText({status: "offseason"}), "Offseason — waiting for regular-season games");
  assert.equal(formatHealthStatusText({status: "partially_updated", season_phase: "offseason"}), "Partially updated — check data sources");
  assert.equal(formatHealthStatusText({status: "awaiting_refresh"}), "Regular season started — awaiting first refresh");
  assert.equal(formatHealthStatusText({status: "stale"}), "Data update overdue");
});


test("asset health distinguishes retained publication time from source date", () => {
  const text = formatAssetHealthText({
    label: "Similarity", status: "refresh_failed", serving_previous_version: true,
    last_successful_finished_at_utc: "2026-06-19T12:00:00+00:00", latest_source_date: "2026-06-18",
  });
  assert.match(text, /serving previous version/);
  assert.match(text, /Last successful refresh: Jun 19, 2026/);
  assert.match(text, /Latest source data: Jun 18, 2026/);
});

test("Following preserves legacy IDs and stores only current guest labels", async () => {
  const {guestPlayers} = await import("../app/static/following.js");
  const storage = createStorage('{"version":1,"player_ids":[7]}');
  const player = {player_id: 8, player_name: "Avery Example"};
  const follow = {...player, following: true};
  assert.deepEqual(guestPlayers(storage, follow), [{player_id: 7, player_name: "Player #7"}, player]);
  assert.equal(guestPlayers(storage, follow).length, 2);
  assert.deepEqual(guestPlayers(storage), guestPlayers(storage, follow));
  guestPlayers(storage, {...player, following: false});
  assert.equal(storage.getItem(TRACKING_KEY), '{"version":1,"player_ids":[7]}');
  assert.deepEqual(parseTrackedPayload('{"version":1,"player_ids":[-7]}').player_ids, []);
  assert.deepEqual(parseTrackedPayload('{"version":1,"player_ids":[7],"names":{"7":"<img>"}}'),
    {version: 1, player_ids: [7]});
});
