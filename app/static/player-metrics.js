export function initializeMetrics(box) {
  if (!box || !box.hidden) return;
  box.hidden = false;
  const form = box.querySelector("form");
  const info = box.querySelector("[role=status]");
  const meter = box.querySelector("meter");
  const button = form.querySelector("button");
  const choices = new Map();
  let revision = 0;
  const clear = () => {
    revision++;
    info.textContent = "";
    meter.hidden = true;
  };
  const metricInput = form.elements.metric;
  const operation = form.elements.aggregation;
  function updateOptions() {
    const key = metricInput.value.trim().toLowerCase();
    const options = choices.get(key)?.aggregations || [];
    operation.replaceChildren(...options.map(value =>
      new Option(({total: "Total", average: "Per game", ratio: "Ratio"})[value] || value, value)));
    if (["ppg", "mpg"].includes(key) && options.includes("average")) operation.value = "average";
    operation.disabled = options.length < 2;
    form.querySelector("[data-aggregation]").hidden = operation.disabled;
  }
  metricInput.addEventListener("input", updateOptions);
  form.addEventListener("input", clear);
  box.addEventListener("toggle", async () => {
    if (!box.open || choices.size || button.disabled) return;
    button.disabled = true;
    try {
      const response = await fetch("/api/analytics/metrics");
      if (!response.ok) throw Error();
      for (const m of (await response.json()).metrics) {
        const option = new Option([m.label, ...m.aliases].join(" · "), m.key);
        box.querySelector("datalist").append(option);
        for (const key of [m.key, m.label, ...m.aliases]) choices.set(key.toLowerCase(), m);
      }
      choices.set("fantasy", choices.get("fantasy_proxy_weighted"));
      updateOptions();
    } catch {
      info.textContent = "Metric dictionary unavailable. Reopen to retry.";
    } finally { button.disabled = false; }
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    clear();
    const turn = revision;
    const {metric, season, phase, first, last} = Object.fromEntries(new FormData(form));
    const m = choices.get(metric.trim().toLowerCase());
    if (!m) { info.textContent = "Select a metric from the dictionary."; return; }
    const aggregation = m.aggregations.length === 1 ? m.aggregations[0] : operation.value;
    if (!m.aggregations.includes(aggregation)) {
      info.textContent = "Choose a supported aggregation.";
      return;
    }
    const scope = {player_id: Number(box.dataset.player), season, phase};
    if (first || last) Object.assign(scope, {first, last});
    info.textContent = "Checking coverage…";
    button.disabled = true;
    try {
      const response = await fetch("/api/analytics/query", {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({metric: m.key, aggregation, scope}),
      });
      const result = await response.json();
      if (turn !== revision) return;
      const row = result.results?.[0];
      if (!response.ok || row?.display == null) {
        info.textContent = "Unavailable for this scope. Check both dates and source coverage.";
        return;
      }
      const sample = row.valid_games + " of " + row.observed_games + " games";
      const source = {
        gold_warehouse: "Gold warehouse", research_snapshot: "Research snapshot",
        retained_local_review: "Local review", player_publication: "Player publication",
      }[row.authority?.source];
      info.textContent = [season, phase, m.label, aggregation, row.display, row.status, sample, source, "Data through " + row.data_through, m.description].filter(Boolean).join(" · ");
      meter.max = row.observed_games;
      meter.value = row.valid_games;
      meter.title = row.display + " · " + sample;
      meter.hidden = false;
    } catch {
      if (turn === revision) info.textContent = "Verified data unavailable.";
    } finally { button.disabled = false; }
  });
}
