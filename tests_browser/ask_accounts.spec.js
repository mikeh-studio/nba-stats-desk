import {test, expect} from "@playwright/test";

const CDN = "https://www.gstatic.com/firebasejs/13.4.0";
const question = "How many points did JJ score?";
const answer = "Jalen Johnson scored 24 points.";
const fixtureConfig = {
  apiKey: "fixture", authDomain: "fixture.firebaseapp.com", projectId: "fixture", appId: "fixture",
};

async function mockAccounts(context, beforeAnswer) {
  let uid = null;
  const owned = new Map();
  const calls = {saves: [], asks: [], logouts: [], history: 0};
  await context.route("**/api/ask/highlights**", route => route.fulfill({json: {items: []}}));
  const state = () => ({
    enabled: true,
    firebase: fixtureConfig,
    user: uid ? {uid, name: `Account ${uid}`, email: `${uid}@example.test`} : null,
  });
  await context.addInitScript(() => { window.testGoogleAccount = "first"; });
  await context.route(`${CDN}/*`, async route => {
    const isAuth = route.request().url().endsWith("/firebase-auth.js");
    await route.fulfill({
      contentType: "text/javascript",
      headers: {"Access-Control-Allow-Origin": "*"},
      body: isAuth ? `
        export const inMemoryPersistence = {};
        export const browserPopupRedirectResolver = {};
        export function initializeAuth() { return {authStateReady: async () => {}}; }
        export class GoogleAuthProvider { setCustomParameters() {} }
        export async function signInWithPopup() {
          return {user: {getIdToken: async () => window.testGoogleAccount}};
        }
        export async function signOut() {}
      ` : "export const initializeApp = config => config;",
    });
  });
  await context.route("**/api/account**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/account/login") {
      expect(route.request().headers()["x-requested-with"]).toBe("NBA Stats Desk");
      uid = route.request().postDataJSON().id_token;
    }
    if (path === "/api/account/logout") {
      expect(route.request().headers()["x-ask-account"]).toEqual(uid);
      expect(route.request().headers()["x-requested-with"]).toBe("NBA Stats Desk");
      calls.logouts.push(route.request().postDataJSON());
      uid = null;
    }
    await route.fulfill({json: state()});
  });
  const watchlists = new Map();
  await context.route("**/api/following", route => {
    const req = route.request();
    if (!uid || req.headers()["x-ask-account"] !== uid) return route.fulfill({status: 409, json: {}});
    const entries = watchlists.get(uid) || new Map();
    watchlists.set(uid, entries);
    if (req.method() === "POST") {
      expect(req.headers()["x-requested-with"]).toBe("NBA Stats Desk");
      const {player_id, player_name, following} = req.postDataJSON();
      if (following) entries.set(player_id, {player_id, player_name});
      else entries.delete(player_id);
    }
    return route.fulfill({json: {players: [...entries.values()]}});
  });
  await context.route("**/api/saved**", async route => {
    const request = route.request();
    if (!uid) return route.fulfill({status: 401, json: {}});
    if (request.headers()["x-ask-account"] !== uid) return route.fulfill({status: 409, json: {}});
    const url = new URL(request.url());
    const entries = owned.get(uid) || new Map();
    owned.set(uid, entries);
    if (url.pathname === "/api/saved" && request.method() === "POST") {
      expect(request.headers()["x-requested-with"]).toBe("NBA Stats Desk");
      const body = request.postDataJSON();
      calls.saves.push({uid, body});
      entries.set(body.source_id, {
        ...body, id: body.source_id, turn_count: body.turns.length, season: body.turns.at(-1).season,
      });
      return route.fulfill({json: {item: entries.get(body.source_id)}});
    }
    if (url.pathname !== "/api/saved" && url.pathname !== "/api/saved/search") {
      const id = url.pathname.split("/").at(-1);
      if (request.method() === "DELETE") {
        expect(request.headers()["x-requested-with"]).toBe("NBA Stats Desk");
        entries.delete(id);
        return route.fulfill({status: 204});
      }
      return route.fulfill({json: {item: entries.get(id)}});
    }
    expect(url.searchParams.has("q")).toBe(false);
    const query = url.pathname === "/api/saved/search" ? request.postDataJSON() : {};
    if (url.pathname === "/api/saved/search") {
      expect(request.method()).toBe("POST");
      expect(request.headers()["x-requested-with"]).toBe("NBA Stats Desk");
    }
    const q = query.q?.toLowerCase() || "";
    const kind = query.kind || url.searchParams.get("kind");
    const items = [...entries.values()].filter(item => {
      const text = [item.title, ...item.turns.flatMap(turn => [turn.question, ...(turn.player_names || [])])]
        .join(" ").toLowerCase();
      return (!kind || item.kind === kind) && text.includes(q);
    });
    await route.fulfill({json: {items, total: items.length}});
  });
  await context.route("**/api/agent/history**", async route => {
    calls.history += 1;
    await route.fulfill({json: {conversations: [], next_offset: null}});
  });
  await context.route("**/api/agent/ask/stream**", async route => {
    const request = route.request();
    expect(request.headers()["x-ask-account"]).toBe(uid || "@guest");
    expect(request.headers()["x-requested-with"]).toBe("NBA Stats Desk");
    const body = request.postDataJSON();
    calls.asks.push(body);
    if (beforeAnswer) await beforeAnswer(body);
    const payload = {
      status: "ok",
      request_id: `fixture-${calls.asks.length}`,
      conversation_id: body.conversation_id,
      answer: body.question === question ? answer : `Answer to ${body.question}`,
      publication_id: "pub_0123456789abcdef",
      source_coverage: {season: "2025-26", last: "2026-04-12"},
      ...(body.question === question ? {player_profile: {
        player: {player_id: 1, player_name: "Jalen Johnson"},
        profile_url: "/players/1",
      }} : {}),
    };
    await route.fulfill({
      contentType: "text/event-stream",
      headers: uid ? {"X-Ask-Private": "1"} : {},
      body: `event: final\ndata: ${JSON.stringify({payload})}\n\n`,
    });
  });
  return {calls, revoke() { uid = null; }, signInElsewhere() { uid = "first"; }};
}

async function ask(page, text) {
  await page.locator("[data-agent-question]").fill(text);
  await page.locator("[data-agent-submit]").click();
  await expect(page.locator("[data-agent-submit]")).toBeEnabled();
  await expect(page.locator(".agent-turn-question").last()).toHaveText(text);
}

async function googleSignIn(page) {
  await page.getByRole("button", {name: "Continue with Google"}).click();
  await expect(page.getByRole("button", {name: "Account", exact: true})).toBeVisible();
}

test("account controls are absent when Google sign-in is disabled", async ({page}) => {
  await page.route("**/api/account", route => route.fulfill({json: {enabled: false}}));
  await page.goto("/ask");
  await expect(page.getByRole("tab", {name: "New question"})).toBeVisible();
  await expect(page.getByRole("button", {name: "More…"})).toBeVisible();
  await expect(page.getByRole("button", {name: "Saved", exact: true})).toHaveCount(0);
  await expect(page.getByRole("button", {name: "Sign in", exact: true})).toHaveCount(0);
});

test("mobile Save resumes after sign-in and reads chat and question snapshots", async ({page, context}) => {
  await page.setViewportSize({width: 390, height: 844});
  const {calls} = await mockAccounts(context);
  await page.goto("/ask");
  await expect(page.getByRole("button", {name: "Sign in", exact: true})).toBeVisible();
  await ask(page, question);
  await expect(page.getByText("Jalen Johnson scored 24 points.", {exact: false})).toBeVisible();
  const options = page.locator(".chat-tab.is-active summary");
  await options.click();
  await page.getByRole("button", {name: "Rename"}).click();
  await page.getByRole("textbox", {name: "Tab name"}).fill("April points");
  await page.getByRole("button", {name: "Save", exact: true}).click();
  await expect(page.getByRole("tab", {name: "April points"})).toBeVisible();
  await options.click();
  await page.getByRole("button", {name: "Save chat"}).click();
  await expect(page.getByRole("dialog")).toContainText("Sign in to finish saving this item.");
  await page.getByRole("button", {name: "Close account"}).click();
  expect(calls.saves).toHaveLength(0);
  await options.click();
  await page.getByRole("button", {name: "Save chat"}).click();
  await googleSignIn(page);
  await expect(page.getByRole("status").filter({hasText: "Chat saved."})).toBeVisible();
  await expect(page.getByRole("tab", {name: "April points"})).toBeVisible();
  await page.getByRole("button", {name: "Save question"}).click();
  await expect(page.getByRole("status").filter({hasText: "Question saved."})).toBeVisible();
  expect(calls.saves).toHaveLength(2);
  expect(calls.saves[0]).toMatchObject({
    uid: "first",
    body: {title: "April points", kind: "chat", turns: [{
      question, answer, season: "2025-26",
      player_names: ["Jalen Johnson"],
      context: {
        publication_id: "pub_0123456789abcdef",
        date_window: "Data through 2026-04-12",
        source_label: "Verified publication",
      },
    }]},
  });
  const localBefore = await page.evaluate(() => JSON.stringify(localStorage));
  const historyBefore = calls.history;
  await page.getByRole("button", {name: "New chat"}).click();
  await ask(page, "Private analysis about fantasy picks");
  await expect(page.getByText("Answer to Private analysis about fantasy picks")).toBeVisible();
  await page.getByRole("button", {name: "More…"}).click();
  await expect(page.getByRole("heading", {name: "Previous chats"})).toBeVisible();
  expect(calls.history).toEqual(historyBefore);
  expect(await page.evaluate(() => JSON.stringify(localStorage))).toBe(localBefore);
  await page.getByRole("button", {name: "Saved", exact: true}).click();
  await page.getByRole("button", {name: "Chats", exact: true}).click();
  await expect(page.getByRole("button", {name: /April points/})).toBeVisible();
  await page.getByRole("button", {name: "Questions", exact: true}).click();
  await expect(page.getByRole("button", {name: /April points/})).toHaveCount(0);
  await page.getByRole("searchbox", {name: "Search saved items"}).fill("no match");
  await expect(page.getByText("No saved items match your search.")).toBeVisible();
  await page.getByRole("searchbox", {name: "Search saved items"}).fill("Jalen");
  await page.getByRole("button", {name: /How many points did JJ score/}).click();
  const detail = page.locator("[data-saved-detail]");
  await expect(detail.getByText(answer, {exact: true})).toBeVisible();
  await expect(detail).toContainText("2025-26 · Data through 2026-04-12 · Verified publication");
  await expect(detail.locator("img")).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  expect(calls.asks).toHaveLength(2);
  page.once("dialog", dialog => dialog.accept());
  await page.getByRole("button", {name: "Remove from Saved"}).click();
  await expect(page.getByText("Removed from Saved.")).toBeVisible();
  await expect(page.getByText("No saved items match your search.")).toBeVisible();
  await page.getByRole("button", {name: "Account", exact: true}).click();
  await page.getByRole("button", {name: "Sign out everywhere"}).click();
  await expect(detail).toBeHidden();
  await expect(page.getByText("Private analysis about fantasy picks")).toHaveCount(0);
  expect(calls.logouts).toEqual([{all_devices: true}]);
});

test("another tab's account transitions and history navigation clear private views", async ({page, context}) => {
  const {revoke} = await mockAccounts(context);
  await page.goto("/ask");
  await page.getByRole("button", {name: "Sign in", exact: true}).click();
  await googleSignIn(page);
  await ask(page, "Private question for the first account");
  await page.getByRole("button", {name: "Save question"}).click();
  await expect(page.getByText("Question saved.")).toBeVisible();
  await page.getByRole("button", {name: "Saved", exact: true}).click();
  await page.getByRole("button", {name: /Private question for the first account/}).click();
  await expect(page.locator("[data-saved-detail]")).toBeVisible();

  const other = await context.newPage();
  await other.goto("/ask");
  await other.getByRole("button", {name: "Account", exact: true}).click();
  await other.getByRole("button", {name: "Sign out", exact: true}).click();
  await expect(page.getByText("Private question for the first account", {exact: true})).toHaveCount(0);
  await other.evaluate(() => { window.testGoogleAccount = "second"; });
  await other.getByRole("button", {name: "Sign in", exact: true}).click();
  await googleSignIn(other);
  await expect(page.getByRole("button", {name: "Account", exact: true})).toBeVisible();
  await page.getByRole("button", {name: "Saved", exact: true}).click();
  await expect(page.getByText("No saved items here yet.")).toBeVisible();
  await page.getByRole("button", {name: "Back to analysis"}).click();
  await ask(page, "Private question for the second account");
  await expect(page.getByText("Answer to Private question for the second account")).toBeVisible();

  // Invoke the browser events directly because automation can disable BFCache.
  await page.evaluate(() => dispatchEvent(new PageTransitionEvent("pagehide", {persisted: true})));
  await expect(page.getByText("Answer to Private question for the second account")).toBeHidden();
  revoke();
  await page.evaluate(() => dispatchEvent(new PageTransitionEvent("pageshow", {persisted: true})));
  await expect(page.getByRole("button", {name: "Sign in", exact: true})).toBeVisible();
  await expect(page.getByText("Answer to Private question for the second account")).toHaveCount(0);
});

test("a stale Ask session refreshes identity without replaying or caching the question", async ({page, context}) => {
  const {revoke} = await mockAccounts(context);
  await page.goto("/ask");
  await page.getByRole("button", {name: "Sign in", exact: true}).click();
  await googleSignIn(page);
  revoke();
  let rejected = 0;
  await page.route("**/api/agent/ask/stream**", route => {
    rejected += 1;
    expect(route.request().headers()["x-ask-account"]).toBe("first");
    return route.fulfill({
      status: 409,
      headers: {"X-Ask-Account-Changed": "1"},
      json: {detail: "Your account changed. Refresh and try again."},
    });
  });
  await page.locator("[data-agent-question]").fill("Pending confidential question");
  await page.locator("[data-agent-submit]").click();
  await expect(page.getByRole("button", {name: "Sign in", exact: true})).toBeVisible();
  await expect(page.getByText("Your account changed. Submit the question again to continue.")).toBeVisible();
  await expect(page.getByText("Pending confidential question", {exact: true})).toHaveCount(0);
  expect(await page.evaluate(() => JSON.stringify(localStorage))).not.toContain("Pending confidential question");
  expect(rejected).toEqual(1);
});

test("Following separates guests and accounts across tabs and clears private players on logout", async ({page, context}) => {
  await mockAccounts(context);
  await page.goto("/ask");
  const key = "nba_workbench_tracked_players_v1";
  const guest = JSON.stringify({version: 1, player_ids: [42], names: {"42": "Guest Player"}});
  await page.evaluate(([key, guest]) => localStorage.setItem(key, guest), [key, guest]);
  await page.reload();
  await page.getByRole("button", {name: "Sign in", exact: true}).click();
  await googleSignIn(page);
  await page.locator("[data-following-open]").click();
  const players = page.locator("[data-following-list] a");
  await expect(page.locator("[data-following-count]")).toHaveText("0 / 8");
  await page.keyboard.press("Escape");
  await ask(page, question);
  await page.getByRole("button", {name: "Follow Jalen Johnson"}).click();
  await expect(page.getByRole("button", {name: "Unfollow Jalen Johnson"})).toBeVisible();
  expect(await page.evaluate(key => localStorage.getItem(key), key)).toBe(guest);
  const other = await context.newPage();
  await other.goto("/ask");
  await other.locator("[data-following-open]").click();
  await expect(other.locator("[data-following-list] a")).toHaveText(["Jalen Johnson"]);
  await other.locator("[data-following-list] button").click();
  await expect(page.getByRole("button", {name: "Follow Jalen Johnson"})).toBeVisible();
  await page.getByRole("button", {name: "Follow Jalen Johnson"}).click();
  await expect(other.locator("[data-following-list] a")).toHaveText(["Jalen Johnson"]);
  await other.keyboard.press("Escape");
  await page.locator("[data-following-open]").click();
  await expect(players).toHaveText(["Jalen Johnson"]);
  await other.locator("[data-ask-account]").click();
  await other.getByRole("button", {name: "Sign out", exact: true}).click();
  await expect(players).toHaveText(["Guest Player"]);
  await other.evaluate(() => { window.testGoogleAccount = "second"; });
  await other.locator("[data-ask-account]").click();
  await googleSignIn(other);
  await expect(page.locator("[data-following-scope]")).toContainText("Private to your account");
  await expect(page.locator("[data-following-count]")).toHaveText("0 / 8");
  await expect(players).toHaveCount(0);
});

test("a failed Following sync never falls back to browser storage or displays an unverified list", async ({page, context}) => {
  const {revoke} = await mockAccounts(context);
  await page.goto("/ask");
  await page.locator("[data-ask-account]").click();
  await googleSignIn(page);
  await ask(page, question);
  const follow = page.getByRole("button", {name: "Follow Jalen Johnson"});
  await page.route("**/api/following", route => route.fulfill({status: 503, json: {}}));
  await follow.click();
  await expect(page.locator("[data-following-notice]")).toContainText("Couldn’t sync");
  await expect(follow).toHaveAttribute("aria-pressed", "false");
  await page.unroute("**/api/following");
  await follow.click();
  await expect(page.getByRole("button", {name: "Unfollow Jalen Johnson"})).toBeVisible();
  revoke();
  await page.locator("[data-following-open]").click();
  await expect(page.locator("[data-following-scope]")).toContainText("Saved in this browser");
  await expect(page.locator("[data-following-list] li")).toHaveCount(0);
  expect(await page.evaluate(() => localStorage.getItem("nba_workbench_tracked_players_v1"))).toBeNull();
});

test("a stale guest submission refreshes the session without replaying the question", async ({page, context}) => {
  const {signInElsewhere} = await mockAccounts(context);
  await page.goto("/ask");
  await expect(page.locator("[data-ask-account]")).toHaveText("Sign in");
  const sent = [];
  await page.route("**/api/agent/ask/stream**", async route => {
    sent.push(route.request().headers());
    await route.fulfill({status:409, headers:{"X-Ask-Account-Changed":"1"}, json:{}});
  });
  await page.locator("[data-agent-question]").fill(question);
  signInElsewhere();
  await page.locator("[data-agent-submit]").click();
  await expect(page.locator("[data-ask-account]")).toHaveText("Account");
  await expect(page.locator("[data-saved-notice]")).toContainText("Your account changed");
  expect(sent).toHaveLength(1);
  expect(sent[0]).toMatchObject({"x-ask-account":"@guest", "x-requested-with":"NBA Stats Desk"});
});

test("Saved sign-in clears guest analysis without importing it or deleting local history", async ({page, context}) => {
  const {calls} = await mockAccounts(context);
  await page.goto("/ask");
  await ask(page, question);
  await page.locator("[data-saved-open]").click();
  await page.locator("[data-saved-sign-in]").click();
  await googleSignIn(page);
  await expect(page.locator("[data-saved-state]")).toHaveText("No saved items here yet.");
  await page.locator("[data-saved-close]").click();
  await expect(page.locator(".agent-turn-question")).toHaveCount(0);
  await expect(page.locator("[data-agent-question]")).toHaveValue("");
  expect(calls.saves).toHaveLength(0);
  await page.locator("[data-ask-account]").click();
  await page.getByRole("button", {name:"Sign out", exact:true}).click();
  await expect(page.locator(".agent-turn-question")).toHaveText(question);
});

test("expired Save notice survives account refresh", async ({page, context}) => {
  const {revoke, calls} = await mockAccounts(context);
  await page.goto("/ask");
  await page.locator("[data-ask-account]").click();
  await googleSignIn(page);
  await ask(page, question);
  revoke();
  await page.locator("[data-save-question]").click();
  await expect(page.locator("[data-ask-account]")).toBeVisible();
  await expect(page.locator("[data-ask-account]")).toHaveText("Sign in");
  await expect(page.locator("[data-saved-notice]")).toContainText("Sign in and save again");
  expect(calls.saves).toHaveLength(0);
  await expect(page.locator(".agent-turn-question")).toHaveCount(0);
});

test("interrupted Ask resets the composer when the next guest chat cannot load", async ({page, context}) => {
  const {revoke} = await mockAccounts(context);
  await page.goto("/ask");
  await page.locator("[data-ask-account]").click();
  await googleSignIn(page);
  await page.evaluate(() => {
    const key = Object.keys(localStorage).find(k => k.startsWith("askOpenTabs:v1:"));
    localStorage.setItem(key, JSON.stringify({open:["missing"],active:"missing",drafts:{}}));
  });
  await page.route("**/api/agent/history?conversation_id=missing*", route => route.fulfill({status:503}));
  let release;
  const interrupted = new Promise(resolve => { release = resolve; });
  await page.route("**/api/agent/ask/stream**", async route => {
    await interrupted;
    await route.abort();
  }, {times:1});
  const submit = page.locator("[data-agent-submit]");
  const started = page.waitForRequest("**/api/agent/ask/stream**");
  await page.locator("[data-agent-question]").fill("Private interrupted question");
  await submit.click();
  await started;
  await expect(submit).toBeDisabled();
  revoke();
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  try {
    await expect(page.locator("[data-storage-notice]")).toContainText("could not be reached");
  } finally {
    release();
  }
  await expect(submit).toBeEnabled();
  await expect(page.locator("[data-agent-status]")).toBeHidden();
  await expect(page.locator("[data-agent-empty]")).toBeVisible();
  await ask(page, question);
  expect(await page.evaluate(() => JSON.stringify(localStorage))).not.toContain("Private interrupted question");
});

test("an unverified account hides drafts and chats until the same owner returns", async ({page, context}) => {
  const {revoke} = await mockAccounts(context);
  await page.goto("/ask");
  await page.locator("[data-ask-account]").click();
  await googleSignIn(page);
  await ask(page, "Private rotation question");
  const input = page.locator("[data-agent-question]");
  await input.fill("Private draft");
  const answer = page.getByText("Answer to Private rotation question", {exact:true});
  const coverage = page.locator("[data-coverage-question]");
  await page.locator("[data-publication-health] summary").click();
  await expect(coverage).toHaveText("Private rotation question");
  const retry = page.getByRole("button", {name:"Retry account check"});
  const interrupt = async () => {
    await page.route("**/api/account", route => route.fulfill({status:503, json:{}}));
    await page.evaluate(() => window.dispatchEvent(new Event("focus")));
    await expect(retry).toBeVisible({timeout: 2500});
    await expect(input).toBeHidden();
    await expect(answer).toBeHidden();
    await expect(coverage).toBeHidden();
    await page.unroute("**/api/account");
  };
  await interrupt();
  await retry.click();
  await expect(answer).toBeVisible();
  await expect(input).toHaveValue("Private draft");
  await expect(coverage).toBeVisible();
  await interrupt();
  revoke();
  await retry.click();
  await expect(page.locator("[data-ask-account]")).toHaveText("Sign in");
  await expect(input).toHaveValue("");
  await expect(answer).toHaveCount(0);
  await expect(coverage).toHaveText("");
  expect(await page.evaluate(() => JSON.stringify(localStorage))).not.toContain("Private");
});

test("Saved renders even unexpected markup from a stored response as text", async ({page, context}) => {
  const {signInElsewhere} = await mockAccounts(context);
  signInElsewhere();
  const markup = "<img src=x onerror=alert(1)>";
  const item = {id:"legacy", title:"Legacy snapshot", kind:"question", turns:[{question, answer:markup}]};
  await page.route("**/api/saved?**", route => route.fulfill({json:{items:[item], total:1}}));
  await page.route("**/api/saved/legacy", route => route.fulfill({json:{item}}));
  await page.goto("/ask");
  await page.locator("[data-saved-open]").click();
  await page.getByRole("button", {name:/Legacy snapshot/}).click();
  await expect(page.locator(".ask-saved-answer")).toHaveText(markup);
  await expect(page.locator("[data-saved-detail] img")).toHaveCount(0);
});

test("returning during a failed logout rechecks the owner and restores the workspace", async ({page, context}) => {
  const {signInElsewhere} = await mockAccounts(context);
  signInElsewhere();
  let release;
  const paused = new Promise(resolve => { release = resolve; });
  await page.route("**/api/account/logout", async route => {
    await paused;
    await route.fulfill({status:503, json:{}});
  });
  await page.goto("/ask");
  await ask(page, "Rotation before logout");
  await page.locator("[data-ask-account]").click();
  const pending = page.waitForRequest("**/api/account/logout");
  await page.getByRole("button", {name:"Sign out", exact:true}).click();
  await pending;
  await page.evaluate(() => {
    dispatchEvent(new PageTransitionEvent("pagehide", {persisted:true}));
    dispatchEvent(new PageTransitionEvent("pageshow", {persisted:true}));
  });
  await expect(page.locator(".ask-desk")).toBeHidden();
  const rechecked = page.waitForResponse("**/api/account");
  release();
  await rechecked;
  await expect(page.getByText("Answer to Rotation before logout")).toBeVisible();
  await expect(page.locator("[data-agent-question]")).toBeEnabled();
});

test("same owner broadcast preserves unsaved answers and an active stream", async ({page, context}) => {
  let release;
  const paused = new Promise(resolve => { release = resolve; });
  const {signInElsewhere, calls} = await mockAccounts(context, body =>
    body.question === "Still streaming" ? paused : undefined);
  signInElsewhere();
  await page.goto("/ask");
  await ask(page, "Unsaved opener");
  await page.locator("[data-agent-new-chat]").click();
  const started = page.waitForRequest("**/api/agent/ask/stream**");
  await page.locator("[data-agent-question]").fill("Still streaming");
  await page.locator("[data-agent-submit]").click();
  await started;
  try {
    const rechecked = page.waitForResponse("**/api/account");
    await page.evaluate(() => {
      const channel = new BroadcastChannel("nba-stats-desk-account");
      channel.postMessage("changed");
      channel.close();
    });
    await rechecked;
    await expect(page.locator(".ask-desk")).toBeVisible();
    await expect(page.getByRole("tab", {name:"Unsaved opener"})).toBeVisible();
    await expect(page.locator("[data-agent-submit]")).toBeDisabled();
  } finally {
    release();
  }
  await expect(page.getByText("Answer to Still streaming")).toBeVisible();
  expect(calls.asks).toHaveLength(2);
  await page.getByRole("tab", {name:"Unsaved opener"}).click();
  await expect(page.getByText("Answer to Unsaved opener")).toBeVisible();
  expect(await page.evaluate(() => JSON.stringify(localStorage))).not.toContain("Unsaved opener");
});

test("guest chats survive failed account checks, recovery and reload", async ({page, context}) => {
  await mockAccounts(context);
  await page.route("**/api/account", route => route.fulfill({status:503, json:{}}));
  await page.goto("/ask");
  await ask(page, "Guest opener");
  await page.locator("[data-agent-new-chat]").click();
  await ask(page, "Guest follow-up");
  await page.unroute("**/api/account");
  await page.evaluate(() => dispatchEvent(new Event("focus")));
  await expect(page.locator("[data-ask-account]")).toBeVisible();
  await expect(page.getByText("Answer to Guest follow-up")).toBeVisible();
  await expect(page.locator("[data-save-question]")).toBeVisible();
  await page.reload();
  await expect(page.getByText("Answer to Guest follow-up")).toBeVisible();
  await page.getByRole("tab", {name:/Guest opener/}).click();
  await expect(page.getByText("Answer to Guest opener")).toBeVisible();
});

test("invalid Saved snapshots explain the validation failure", async ({page, context}) => {
  const {signInElsewhere} = await mockAccounts(context);
  signInElsewhere();
  await page.route("**/api/saved", route => route.fulfill({status:422, json:{detail:[]}}));
  await page.goto("/ask");
  await ask(page, "Invalid snapshot");
  await page.locator("[data-save-question]").click();
  await expect(page.locator("[data-saved-notice]")).toContainText("format or size");
});

test("workspace recipes require the current signed-in account and clear on logout", async ({page, context}) => {
  const session = await mockAccounts(context);
  let reads = 0;
  await page.route("**/api/workspaces", route => {
    expect(route.request().headers()["x-ask-account"]).toBe("first");
    reads++;
    return route.fulfill({json: {workspaces: [
      {id: "id", title: "Private shooting report", versions: 2, plan: {metric:"fg3_pct"}},
    ]}});
  });
  await page.goto("/ask");
  const trigger = page.locator("[data-ask-account]");
  const panel = page.locator("[data-private-space]");
  await trigger.click();
  await expect(panel).toBeHidden();
  expect(reads).toEqual(0);
  session.signInElsewhere();
  await page.reload();
  await expect(trigger).not.toHaveText("Sign in");
  await trigger.click();
  await panel.locator("summary").click();
  await expect(panel).toContainText("Private shooting report");
  expect(reads).toEqual(1);
  await page.locator("[data-account-logout]").click();
  await expect(trigger).toHaveText("Sign in");
  await expect(panel).not.toContainText("Private shooting report");
  await expect(panel).toBeHidden();
});
