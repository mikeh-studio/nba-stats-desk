import test from "node:test";
import assert from "node:assert/strict";
import {canSaveQuestion, savedSnapshot} from "../app/static/ask_saved.js";

const turn = {
  request_id: "req-123",
  question: "Show Avery's last regular season",
  season: "2026-27",
  payload: {
    status: "ok",
    answer: "Avery recorded 24 points.",
    player_profile: {player: {player_name: "Avery Example"}},
    player_profiles: [
      {player: {player_name: "Avery Example"}},
      {player: {player_name: "Blair Sample"}},
    ],
    conversation_context: {
      scope: {season: "2025-26", start: "2026-04-01", end: "2026-04-10"},
    },
    semantic_evidence: {provenance: {source: "NBA archive", data_through: "2026-04-12"}},
    raw_response: {private: "discarded"},
  },
};

test("saved snapshots keep exact text and canonical scope, with stable distinct IDs", async () => {
  const chat = {id: "chat-123", turns: [turn]};
  const item = await savedSnapshot(chat, "April");
  assert.equal(item.kind, "chat");
  assert.equal(item.title, "April");
  assert.deepEqual(item.turns, [{
    question: turn.question,
    answer: turn.payload.answer,
    season: "2025-26",
    player_names: ["Avery Example", "Blair Sample"],
    context: {
      date_window: "2026-04-01 through 2026-04-10 · Data through 2026-04-12",
      source_label: "NBA archive",
    },
  }]);
  assert.equal(item.source_id, (await savedSnapshot(chat, "Renamed")).source_id);
  const question = await savedSnapshot(chat, "", turn);
  assert.notEqual(question.source_id, item.source_id);
  assert.equal(question.title, turn.question);
  assert.equal(question.kind, "question");
});

test("saved question requires a completed answer and saves never silently omit turns", async () => {
  assert.equal(canSaveQuestion(turn), true);
  assert.equal(canSaveQuestion({...turn, payload: {...turn.payload, status: "clarification_required"}}), false);
  assert.equal(canSaveQuestion({...turn, payload: {...turn.payload, answer: ""}}), false);
  const chat = {id: "chat-123", turns: Array(33).fill(turn)};
  await assert.rejects(savedSnapshot(chat, "April"), /too large to save in full/);
  const largeTurn = {...turn, payload: {...turn.payload, answer: "x".repeat(32001)}};
  await assert.rejects(savedSnapshot(chat, "", largeTurn), /answer is too large/);
});

test("four-season labels survive both snapshot types with a bounded season field", async () => {
  const seasons = ["2023-24", "2024-25", "2025-26", "2026-27"];
  const multi = {...turn, payload: {...turn.payload, conversation_context: {scope: {seasons}}}};
  const chat = {id: "four-seasons", turns: [multi]};
  for (const selected of [multi, undefined]) {
    const snapshot = await savedSnapshot(chat, "Overview", selected);
    assert.equal(snapshot.turns[0].season, seasons.join(", "));
  }
  const oversized = {...turn, payload: {...turn.payload, conversation_context: {scope: {season: "x".repeat(129)}}}};
  await assert.rejects(savedSnapshot(chat, "", oversized), /too large/);
});

test("Saved keeps the reported seasons and direct source dates apart from comparison lookups", async () => {
  const scope = {seasons: ["2025-26", "2024-25", "2023-24"], start: "2024-11-01", end: "2025-12-01"};
  const evidence = {scope, source: "NBA archive", data_through: "2025-12-12"};
  const snapshot = async (fields = {}) => {
    const payload = {answer: "Archive result", semantic_evidence: evidence, ...fields};
    const item = await savedSnapshot({id: "report", turns: [{...turn, payload}]}, "");
    return item.turns[0];
  };
  const archived = await snapshot();
  assert.equal(archived.season, "2025-26, 2024-25");
  assert.deepEqual(archived.context, {
    source_label: "NBA archive",
    date_window: "2024-11-01 through 2025-12-01 · Data through 2025-12-12",
  });
  evidence.data_through = {first: "2025-11-03", last: "2025-12-19"};
  assert.match((await snapshot()).context.date_window, /Data through 2025-12-19$/);
  const published = await snapshot({
    publication_id: "pub_0123456789abcdef", source_coverage: {season:"2025-26", last:"2025-12-02"},
  });
  assert.equal(published.season, "2025-26");
  assert.equal(published.context.source_label, "Verified publication");
  assert.match(published.context.date_window, /Data through 2025-12-02$/);
});
