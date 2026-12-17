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
    const aggregation = ["ppg", "mpg"].includes(metric.trim().toLowerCase()) ? "average" : m.aggregations[0];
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
      info.textContent = [season, phase, m.label, aggregation, row.display, row.status, sample, "Data through " + row.data_through, m.description].join(" · ");
      meter.max = row.observed_games;
      meter.value = row.valid_games;
      meter.title = row.display + " · " + sample;
      meter.hidden = false;
    } catch {
      if (turn === revision) info.textContent = "Verified data unavailable.";
    } finally { button.disabled = false; }
  });
}
