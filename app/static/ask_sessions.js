// Open tabs are navigation, not storage. Closing/overflow never removes a chat.
export const TAB_LIMIT = 5;

export function normalizeTabs(raw = {}) {
  const open = [
    ...new Set(
      (Array.isArray(raw.open) ? raw.open : []).filter(
        (id) => typeof id === "string" && id.length && id.length < 200,
      ),
    ),
  ].slice(-TAB_LIMIT);
  return {
    open,
    active: open.includes(raw.active) ? raw.active : null,
    titles: Object.fromEntries(Object.entries(raw.titles || {}).filter(
      ([, name]) => typeof name === "string" && name.trim() && name.length <= 48,
    )),
    drafts: raw.drafts && typeof raw.drafts === "object" ? raw.drafts : {},
  };
}

export function openTab(state, id) {
  const next = normalizeTabs(state);
  if (!next.open.includes(id)) next.open.push(id);
  // Keep existing positions when switching; only a newly opened tab overflows.
  next.open = next.open.slice(-TAB_LIMIT);
  next.active = id;
  return next;
}

export function closeTab(state, id) {
  const next = normalizeTabs(state);
  const index = next.open.indexOf(id);
  next.open = next.open.filter((item) => item !== id);
  if (next.active === id)
    next.active = next.open[Math.max(0, index - 1)] || null;
  return next;
}

const topics = [
  [/\b(points?|scor(?:e|ed|ing)|ppg)\b/i, "Scoring"],
  [/\b(rebounds?|rpg)\b/i, "Rebounds"],
  [/\b(assists?|apg)\b/i, "Assists"],
  [/\b(shooting|accuracy|efficiency)\b/i, "Shooting"],
  [/\b(steals?|blocks?|defen[cs]e)\b/i, "Defense"],
  [/\b(minutes?|playing time)\b/i, "Minutes"],
];

function clipLabel(text) {
  return text.length <= 26 ? text : text.slice(0, 25).trimEnd() + "…";
}

export function chatTabLabel(chat) {
  const opening = chat?.turns?.[0];
  const question = opening?.question || chat?.title || "New question";
  const payload = opening?.payload || {};
  const profiles = Array.isArray(payload.player_profiles) ? payload.player_profiles : [];
  const names = [...new Set([payload.player_profile, ...profiles]
    .map(profile => profile?.player?.player_name).filter(name => typeof name === "string" && name.trim()))];
  const surnames = names.map(name => name.trim().replace(/\s+(Jr\.?|Sr\.?|II|III|IV)$/i, "").split(/\s+/).pop());
  if (surnames.length > 1) return clipLabel(surnames.slice(0, 2).join(" vs "));
  if (surnames.length) {
    const period = /\b(?:past|last)\s+(\d+)\s+(games?|days?|weeks?|months?)\b/i.exec(question);
    const matched = topics.filter(([pattern]) => pattern.test(question));
    const topic = period ? `Last ${period[1]}${/^games?$/i.test(period[2]) ? "" : " " + period[2].toLowerCase()}`
      : matched.length === 1 ? matched[0][1] : "Overview";
    return clipLabel(`${surnames[0]} · ${topic}`);
  }
  return clipLabel(question.replace(/^(?:tell me (?:about )?|show me |how has |how is )/i, "").trim() || question);
}

export function matchesSession(conversation, query, customTitle = "") {
  const terms = String(query || "")
    .toLocaleLowerCase()
    .trim()
    .split(/\s+/);
  const text = [
    customTitle,
    conversation.title,
    ...(conversation.turns || []).flatMap((turn) => [
      turn.question,
      turn.payload?.player_profile?.player?.player_name,
      ...(Array.isArray(turn.payload?.player_profiles)
        ? turn.payload.player_profiles.map(
            (profile) => profile?.player?.player_name,
          )
        : []),
    ]),
  ]
    .join(" ")
    .toLocaleLowerCase();
  return terms.every((term) => text.includes(term));
}
