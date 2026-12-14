// Conservative UI navigation aid. Backend identity and evidence checks still apply.
const words = new Set(("rebounding passing rating ratings plus minus pattern patterns clutch bench starter starters threshold limited research review playmaking give overview among guards wings forwards centers s a an the this that these those it its he him his she her they them their both each "
+ "player players report result results answer answers comparison compare compared versus vs and or but of for from to through in on at by with without about against than as per "
+ "is are was were be been do does did can could would will should has have had i me my you your we us please tell show explain expand break down breakdown why how what which when where "
+ "only just also instead now same other another more less most least much many better worse higher lower above below average averages averaged mean median total totals sum rate rates percentage percentages percent "
+ "points point pts rebounds rebound reb assists assist ast steals steal stl blocks block blk turnovers turnover tov minutes minute min scoring score scored scores shooting shot shots made makes missed misses attempts attempted "
+ "field goal goals free throw throws three two pointers pointer ts efg fg ft usage efficiency offensive offense defensive defense production performance perform performed playing play played "
+ "time workload sample size games game appearances appearance count counts distribution trend trends consistent consistency variation variability volatile volatility percentile rank ranked ranking league baseline peers peer group groups teammates teammate team teams impact contribution "
+ "season seasons regular playoffs playoff postseason pre all entire last past previous prior current year years month months week weeks day days date dates window period periods range recent recently since before after during between until over under every first second third fourth half quarter "
+ "january february march april may june july august september october november december jan feb mar apr jun jul aug sep sept oct nov dec today yesterday tonight "
+ "explanation detail details meaning means value values numbers number statistic statistics stat stats evidence source sources log logs coverage available missing qualify qualified qualification enough "
+ "up out off floor court win wins loss losses winning losing home away split splits include including exclude excluding besides except change use using keep narrow focus highlight highest lowest best worst peak low high top bottom single start end per36 per100 true effective difference differences gap").split(/\s+/));
const tokens = text => String(text || "").toLowerCase().match(/[\p{L}\p{N}]+/gu) || [];
const opponentSplitMetricWords = new Set((
  "gp games played game count pts points point ppg scoring reb rebounds rebound rbs boards rpg "
  + "oreb offensive dreb defensive pf personal fouls foul ast assists assist playmaking apg "
  + "stl steals steal spg blk blocks block blcks bpg tov turnovers turnover tos ball security tpg "
  + "fg3m 3pm threes three pointers makes min minutes playing time mpg fga field goal goals attempts attempted "
  + "fg3a 3pa 3pt fta free throw throws fg fg3 3p ft ts efg pct percentage true effective "
  + "pts_per36 ast_per36 per36 36 plus minus plusminus impact net "
  + "fantasy simple box score index proxy bsi weighted points created attributed 2 x2"
).split(/\s+/));

function resemblesOpponentMetric(question, allowed) {
  const text = String(question || "").trim().replace(
    /^(?:and|what about|how about|show(?: me)?|compare|now)\s+/i, "",
  );
  // Let the server validate qualified metrics in the existing report scope.
  if (!/\b(?:percent(?:age)?s?|pct|ratio|rate|attempts?|makes?|points?|shots?|scoring|shooting|assists?|rebounds?|steals?|blocks?|turnovers?|minutes?)\b|%/i.test(text)) return false;
  if (/\b(?:what|which|who|when|where|why|season|playoffs?|postseason|home|away|road|vs|versus)\b|\b\d{4}\b|\b\w+['’]s\b/i.test(text)) return false;
  const names = text.match(/\b[A-Z][a-z]+\s+[A-Z][a-z]+\b/g) || [];
  return !names.some(name => tokens(name).every(word => !allowed.has(word)));
}

export function isFollowupReport(payload) {
  return Boolean(payload && (["ok", "clarification_required"].includes(payload.status) ||
    (payload.status == null && payload.availability_scope && payload.availability_evidence)));
}

export function followupFitsReport(question, payload, reportQuestion = "", suggestions = []) {
  if (!payload) return false;
  const normalize = value => String(value || "").trim().replace(/\s+/g, " ").toLowerCase();
  const proposed = normalize(question);
  // Exact suggestions are already scoped by the report, including vocabulary
  // outside this conservative navigation aid. Edits still use the normal gate.
  if (proposed && [...(payload.followups || []), ...suggestions].some(text => normalize(text) === proposed)) return true;
  const profiles = payload.player_profiles?.length ? payload.player_profiles : [payload.player_profile || payload.reference_player];
  const scopedPlayers = payload.conversation_context?.players;
  const players = scopedPlayers?.length ? scopedPlayers : [payload.opponent_splits?.player, ...profiles.map(p => p?.player)].filter(Boolean);
  const isOpponentSplits = Boolean(
    payload.opponent_splits ||
    payload.conversation_context?.analysis_type === "opponent_splits" ||
    payload.ask_route?.route === "opponent_splits"
  );
  const metricTokens = isOpponentSplits
    ? [
        ...opponentSplitMetricWords,
        ...Object.entries(payload.opponent_splits?.metric_definitions || {}).flatMap(([key, def]) => [
          ...tokens(key),
          ...tokens(def?.key),
          ...tokens(def?.label),
        ]),
      ]
    : [];
  const allowed = new Set([...words, ...metricTokens, ...tokens(reportQuestion), ...players.flatMap(p => tokens(p.player_name))]);
  const parts = tokens(question);
  return parts.length > 0 && (
    parts.every(word => allowed.has(word) || /^\d+$/.test(word)) ||
    (isOpponentSplits && resemblesOpponentMetric(question, allowed))
  );
}
