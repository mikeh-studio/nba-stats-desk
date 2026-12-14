import {playerSearchHref, seasonFetch} from "./season.js";

export const TRACKING_KEY = "nba_workbench_tracked_players_v1";
export const TRACKING_VERSION = 1;
export const TRACKING_CAP = 8;

function isObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function normalizePlayerIds(playerIds, cap = TRACKING_CAP) {
  if (!Array.isArray(playerIds)) {
    return [];
  }
  const normalized = [];
  for (const value of playerIds) {
    if (!validId(value)) {
      return [];
    }
    if (!normalized.includes(value)) {
      normalized.push(value);
    }
  }
  if (normalized.length > cap) {
    return [];
  }
  return normalized;
}

export function normalizeTrackedPayload(payload, cap = TRACKING_CAP) {
  if (!isObject(payload) || payload.version !== TRACKING_VERSION) {
    return { version: TRACKING_VERSION, player_ids: [] };
  }
  const playerIds = normalizePlayerIds(payload.player_ids, cap);
  if (!Array.isArray(payload.player_ids) || playerIds.length !== payload.player_ids.length) {
    return { version: TRACKING_VERSION, player_ids: [] };
  }
  const names = {};
  for (const id of playerIds) {
    if (validName(payload.names?.[id])) names[id] = payload.names[id].trim();
  }
  return { version: TRACKING_VERSION, player_ids: playerIds, ...(Object.keys(names).length ? {names} : {}) };
}

export function parseTrackedPayload(raw, cap = TRACKING_CAP) {
  if (typeof raw !== "string" || !raw.trim()) {
    return { version: TRACKING_VERSION, player_ids: [] };
  }
  try {
    return normalizeTrackedPayload(JSON.parse(raw), cap);
  } catch {
    return { version: TRACKING_VERSION, player_ids: [] };
  }
}

export function serializeTrackedPayload(payload) {
  return JSON.stringify(payload);
}

export function loadTrackedPlayers(storage, cap = TRACKING_CAP) {
  if (!storage || typeof storage.getItem !== "function") {
    return { version: TRACKING_VERSION, player_ids: [] };
  }
  const normalized = parseTrackedPayload(storage.getItem(TRACKING_KEY), cap);
  storage.setItem(TRACKING_KEY, serializeTrackedPayload(normalized));
  return normalized;
}

export function saveTrackedPlayers(storage, payload) {
  if (!storage || typeof storage.setItem !== "function") {
    return;
  }
  storage.setItem(TRACKING_KEY, serializeTrackedPayload(payload));
}

export function addTrackedPlayer(payload, playerId, cap = TRACKING_CAP) {
  if (!validId(playerId)) {
    return { payload, error: "invalid_player_id" };
  }
  if (payload.player_ids.includes(playerId)) {
    return { payload, error: null };
  }
  if (payload.player_ids.length >= cap) {
    return { payload, error: "cap_reached" };
  }
  return {
    payload: {
      ...payload,
      player_ids: [...payload.player_ids, playerId],
    },
    error: null,
  };
}

export function removeTrackedPlayer(payload, playerId) {
  return normalizeTrackedPayload({...payload, player_ids: payload.player_ids.filter(id => id !== playerId)});
}

function validId(id) {
  return Number.isInteger(id) && id > 0 && id <= 2147483647;
}

function validName(name) {
  return typeof name === "string" && name.trim() && name.length <= 100 && !/[<>\x00-\x1f\x7f]/.test(name);
}

// Retain IDs from Compare's original browser-only list. Never import into an account.
export function guestPlayers(storage, change) {
  let data = parseTrackedPayload(storage.getItem(TRACKING_KEY));
  if (change) {
    const {player_id: id, player_name: name, following} = change;
    if (following) {
      const result = addTrackedPlayer(data, id);
      if (result.error) throw new Error(result.error);
      data = {...result.payload, names: {...data.names, [id]: name}};
    } else {
      data = removeTrackedPlayer(data, id);
    }
    saveTrackedPlayers(storage, data);
  }
  return data.player_ids.map(player_id => ({
    player_id, player_name: data.names?.[player_id] || `Player #${player_id}`,
  }));
}

export function createFollowing(request, refreshAccount) {
  const open = document.querySelector("[data-following-open]");
  if (!open) return {setAccount() {}};
  const dialog = document.querySelector("[data-following-dialog]");
  const list = dialog.querySelector("[data-following-list]");
  const scope = dialog.querySelector("[data-following-scope]");
  const count = dialog.querySelector("[data-following-count]");
  const status = dialog.querySelector("[data-following-status]");
  const search = dialog.querySelector("[data-following-search]");
  const results = dialog.querySelector("[data-following-results]");
  const notice = document.querySelector("[data-following-notice]");
  const cap = Number(document.body.dataset.trackingCap) || TRACKING_CAP;
  const full = "Following is full. Unfollow a player to make room for another.";
  let owner;
  let players = [];
  let ready = false;
  let pending = false;
  let generation = 0;
  let message = "";
  let timer;
  let lookup;
  let channel;
  let rejectedOwner;

  function sync(button) {
    const id = Number(button.parentElement.dataset.id);
    const name = button.parentElement.dataset.name;
    const selected = players.some(p => p.player_id === id);
    const inList = list.contains(button);
    button.disabled = !ready || pending;
    button.textContent = selected ? (inList ? "Unfollow" : "Following") : "Follow";
    button.setAttribute("aria-label", (selected ? "Unfollow " : "Follow ") + name);
    button.setAttribute("aria-pressed", String(selected));
    button.title = !selected && players.length >= cap ? full : button.getAttribute("aria-label");
  }

  // The same control also upgrades profiles inserted after streaming or navigation.
  customElements.define("player-follow", class extends HTMLElement {
    connectedCallback() {
      const player_id = Number(this.dataset.id);
      const player_name = this.dataset.name;
      if (!validId(player_id) || !validName(player_name)) return;
      const button = document.createElement("button");
      button.type = "button";
      button.className = "follow-button";
      button.addEventListener("click", () => changePlayer({player_id, player_name}));
      this.replaceChildren(button);
      sync(button);
    }
  });

  function playerRow(player) {
    const row = document.createElement("li");
    const link = document.createElement("a");
    link.href = playerSearchHref(player);
    link.textContent = player.player_name;
    const control = document.createElement("player-follow");
    control.dataset.id = player.player_id;
    control.dataset.name = player.player_name;
    row.append(link, control);
    return row;
  }

  function render() {
    scope.textContent = owner == null ? "" : owner
      ? "Private to your account. Available across devices."
      : "Saved in this browser only.";
    count.textContent = ready ? `${players.length} / ${cap}` : "";
    status.textContent = message || (players.length >= cap ? full :
      ready && !players.length ? "Find a player above or choose Follow on a report or profile." : "");
    search.disabled = !ready;
    if (dialog.open) {
      const index = [...list.children].findIndex(row => row.contains(document.activeElement));
      list.replaceChildren(...players.map(playerRow));
      if (index >= 0) (list.children[index]?.querySelector("a") || search).focus();
    } else list.replaceChildren();
    document.querySelectorAll(".follow-button").forEach(sync);
  }

  function announce(text) {
    clearTimeout(timer);
    notice.hidden = dialog.open || !text;
    notice.textContent = text;
    timer = setTimeout(() => { notice.hidden = true; }, 4000);
  }

  async function update(change) {
    const current = ++generation;
    pending = Boolean(change);
    message = ready ? "" : "Loading players…";
    if (change) document.querySelectorAll(".follow-button").forEach(sync);
    else render();
    try {
      const next = owner
        ? (await request("/api/following", change ? {method: "POST", body: change} : {})).players
        : guestPlayers(localStorage, change);
      if (current !== generation) return;
      if (!Array.isArray(next) || next.length > cap ||
          next.some(p => !validId(p.player_id) || !validName(p.player_name))) throw new Error();
      players = next;
      rejectedOwner = null;
      ready = true;
      message = "";
      if (change) {
        if (owner) channel?.postMessage("changed");
        const action = change.following ? "Following" : "Unfollowed";
        announce(`${action} ${change.player_name}${owner ? "" : " in this browser"}.`);
      }
    } catch (error) {
      if (current !== generation) return;
      if (owner && (error.status === 401 || error.status === 409)) {
        // Recheck a stale tab once. A persistent failure must not poll the server.
        players = [];
        ready = false;
        message = "Couldn’t verify your account. Reopen Following to retry.";
        if (rejectedOwner !== owner) {
          rejectedOwner = owner;
          refreshAccount();
        }
        return;
      }
      message = error.message === "cap_reached" || error.detail === `You can follow up to ${cap} players.` ? full
        : owner ? "Couldn’t sync Following. Reopen it to try again."
        : "Browser storage is unavailable. Allow storage to follow players.";
      if (change) announce(message);
    } finally {
      if (current === generation) {
        pending = false;
        render();
      }
    }
  }

  function changePlayer(player) {
    if (!ready || pending) return;
    const following = !players.some(p => p.player_id === player.player_id);
    if (following && players.length >= cap) return announce(full);
    update({...player, following});
  }

  function resetSearch() {
    clearTimeout(lookup);
    lookup = null;
    search.value = "";
    results.replaceChildren();
    results.hidden = true;
  }

  function setAccount(state) {
    const next = state ? state.user?.uid || "" : null;
    if (next === owner && (ready || pending)) return;
    generation++;
    owner = next;
    players = [];
    ready = pending = false;
    resetSearch();
    announce("");
    if (owner === null) {
      message = "Couldn’t check your account. Reopen Following to retry.";
      render();
      return;
    }
    if (owner && !channel && "BroadcastChannel" in window) {
      channel = new BroadcastChannel("nba-stats-desk-following");
      channel.onmessage = () => { if (owner && !pending) update(); };
    }
    update();
  }

  search.addEventListener("input", () => {
    clearTimeout(lookup);
    const query = search.value.trim();
    results.hidden = !query;
    results.textContent = "Searching…";
    if (!query) return;
    lookup = setTimeout(async () => {
      const current = lookup;
      try {
        const response = await seasonFetch(`/api/players/search?q=${encodeURIComponent(query)}`);
        if (!response.ok) throw new Error();
        const {items} = await response.json();
        if (lookup !== current || !dialog.open || search.value.trim() !== query) return;
        const matches = document.createElement("ul");
        matches.setAttribute("aria-label", "Player search results");
        matches.append(...items.map(playerRow));
        results.replaceChildren(items.length ? matches : "No matching players.");
      } catch {
        if (lookup === current && search.value.trim() === query) results.textContent = "Search unavailable. Try again.";
      }
    }, 250);
  });

  open.hidden = false;
  open.addEventListener("click", () => {
    announce("");
    dialog.showModal();
    if (owner == null) {
      render();
      refreshAccount();
    } else if (!pending) {
      // Verify private membership before exposing names in a newly opened dialog.
      if (owner) {
        players = [];
        ready = false;
      }
      update();
    } else render();
  });
  dialog.addEventListener("close", () => {
    resetSearch();
    list.replaceChildren();
  });
  window.addEventListener("pageshow", event => {
    if (event.persisted && owner === "") update();
  });
  window.addEventListener("storage", event => {
    if (owner === "" && (!event.key || event.key === TRACKING_KEY)) update();
  });
  return {setAccount};
}
