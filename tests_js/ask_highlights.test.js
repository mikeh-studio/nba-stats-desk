import assert from "node:assert/strict";
import test from "node:test";

import { cardLabel, cardLinkLabel, formatThrough, safeCardHref } from "../app/static/ask_highlights.js";

test("highlight strip labels its data cutoff", () => {
  assert.equal(formatThrough("2026-11-29"), "Games through Nov 29");
  assert.equal(formatThrough(null), "");
});

test("cards are labeled by kind", () => {
  assert.equal(cardLabel({ kind: "trending" }), "Trending up");
  assert.equal(cardLabel({ kind: "role_change" }), "Role change");
  assert.equal(cardLinkLabel({ kind: "trending" }), "Profile →");
  assert.equal(cardLinkLabel({ kind: "role_change" }), "Comps →");
});

test("safeCardHref only permits internal player and comps links", () => {
  assert.equal(safeCardHref({ href: "/players/123" }), "/players/123");
  assert.equal(safeCardHref({ href: "/comps?player=123" }), "/comps?player=123");
  assert.equal(safeCardHref({ href: "https://example.com" }), null);
  assert.equal(safeCardHref({ href: "javascript:alert(1)" }), null);
  assert.equal(safeCardHref({}), null);
});
