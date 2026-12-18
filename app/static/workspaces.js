export function privateSpaces(root, request) {
  if (!root) return () => {};
  const form = root.querySelector("form");
  const report = root.querySelector("[data-report]");
  const list = root.querySelector("[data-spaces]");
  const status = root.querySelector("[role=status]");
  const cancel = root.querySelector("[data-cancel]");
  let revision = 0, grant, timer, recheck, pending;
  let busy = false;
  const lock = value => {
    busy = value;
    for (const b of root.querySelectorAll("button")) {
      if (b !== cancel) b.disabled = value;
    }
  };
  const reset = () => {
    revision++;
    clearTimeout(timer);
    clearTimeout(recheck);
    grant = pending = null;
    lock(false);
    form.reset();
    cancel.hidden = true;
    root.open = false;
    report.replaceChildren();
    list.replaceChildren();
    status.textContent = "";
  };
  function add(parent, tag, text, action) {
    const el = document.createElement(tag);
    el.textContent = text;
    if (action) {
      el.type = "button";
      el.className = "button secondary";
      el.onclick = () => run(action);
    }
    parent.append(el);
  }
  async function run(action, interrupt = false) {
    if (busy && !interrupt) return;
    lock(true);
    const ticket = ++revision;
    const call = async (suffix = "", method = "GET", body) => {
      if (revision !== ticket) throw Error();
      const result = await request("/api/workspaces" + suffix, {method, body});
      if (revision !== ticket) throw Error();
      return result;
    };
    clearTimeout(timer);
    clearTimeout(recheck);
    report.replaceChildren();
    status.textContent = "Checking access…";
    try {
      const result = await action(call);
      if (result?.run) {
        const {artifact, until, bytes_read, changed} = result.run;
        add(report, "h3", result.title);
        add(report, "p", (artifact.draft ? "Includes draft · " : "") + bytes_read + " bytes read · expires " + new Date(until * 1000).toLocaleString());
        for (const row of artifact.rows) {
          const definition = artifact.definitions.find(m => m.key === row.metric);
          const formula = definition.denominator ? definition.numerator + " / (" + definition.denominator + ")" : definition.numerator;
          const value = row.display_value == null ? "Unavailable" : row.display_value.toFixed(definition.decimals ?? 1) + (definition.unit === "ratio" ? "%" : "");
          add(report, "p", [row.player, row.season, row.metric, row.aggregation, formula, value, row.valid_games + "/" + row.observed_games + " games", "Through " + row.through].join(" · "));
          if (definition.unit === "ratio" && row.display_value != null && row.display_value >= 0 && row.display_value <= 100) {
            const bar = document.createElement("meter");
            bar.max = 100;
            bar.value = row.display_value;
            bar.title = [row.season, row.metric, value].join(" · ");
            bar.setAttribute("aria-label", bar.title);
            report.append(bar);
          }
        }
        if (changed !== null) add(report, "p", changed ? "Result or source changed" : "Unchanged");
        const path = "/" + result.id;
        const pin = "?run_id=" + encodeURIComponent(result.run.id);
        for (const [i, id] of (result.versions || []).entries()) {
          if (id !== result.run.id) add(report, "button", "Open v" + (i + 1),
            c => c(path + "?run_id=" + encodeURIComponent(id)));
        }
        add(report, "button", "Reproduce this version", c => c(path + "/reproduce" + pin, "POST"));
        const hide = () => {
          if (revision !== ticket) return;
          clearTimeout(recheck);
          report.replaceChildren();
          status.textContent = "Access expired or changed. Reopen to check again.";
        };
        // Never restore old data after an account switch, deletion or lost authority.
        const verify = async () => {
          if (revision !== ticket || !report.hasChildNodes()) return;
          try {
            const fresh = await call(path + pin);
            if (fresh.run.hash !== result.run.hash) return hide();
            if (revision === ticket && report.hasChildNodes()) recheck = setTimeout(verify, 30000);
          } catch { hide(); }
        };
        timer = setTimeout(hide, Math.max(0, Math.min(2147483647, until * 1000 - Date.now())));
        recheck = setTimeout(verify, 30000);
      }
      status.textContent = result?.status || "Private workspace";
      let workspaces;
      try {
        ({workspaces} = await call());
      } catch (error) {
        if (ticket === revision) status.textContent = result?.run
          ? "Report ready. Workspace list could not refresh."
          : "Workspace list unavailable. Reopen to retry.";
        return;
      }
      list.replaceChildren();
      for (const w of workspaces) {
        const url = "/" + w.id;
        add(list, "h3", w.title + " · v" + w.versions);
        add(list, "button", "Open", c => c(url));
        add(list, "button", "Reproduce", c => c(url + "/reproduce", "POST"));
        add(list, "button", "Refresh", c => submit(c, w.plan, w.title, w.id));
        add(list, "button", "Rename", c => {
          const title = prompt("Workspace title", w.title)?.trim();
          return title ? c(url, "PATCH", {title}) : null;
        });
        add(list, "button", "Fork", c => c(url + "/fork", "POST", {title: w.title.slice(0, 70) + " copy"}));
        if (w.plan.draft) add(list, "button", "Propose draft privately", c => c(url + "/propose", "POST"));
        add(list, "button", "Delete", c => confirm("Delete this workspace?") ? c(url, "DELETE") : null);
      }
    } catch (e) {
      if (ticket === revision) {
        status.textContent = e.detail || "Workspace unavailable. Check your session and inputs.";
      }
    } finally {
      if (ticket === revision) lock(false);
    }
  }
  async function submit(call, plan, title, workspace) {
    const signature = JSON.stringify({title, plan, workspace});
    if (pending?.signature !== signature) pending = {signature, key: crypto.randomUUID()};
    const task = pending;
    let active;
    try {
      const t = await call("/grants", "POST", {key: task.key, title, plan, workspace});
      active = grant = t.grant;
      cancel.hidden = false;
      const saved = await call("/agent", "POST", {grant: active});
      if (task === pending) pending = null;
      return saved;
    } catch (e) {
      if (task === pending && (e.taskFailed || (e.status && e.status < 500 && e.detail !== "Run already started"))) {
        pending = null;
      }
      throw e;
    } finally { if (grant === active) cancel.hidden = true; }
  }
  cancel.onclick = () => {
    cancel.hidden = true;
    pending = null;
    const previous = grant;
    grant = null;
    run(c => c("/cancel", "POST", {grant: previous}), true);
  };
  root.ontoggle = () => { if (root.open) run(() => null); else reset(); };
  form.onsubmit = event => {
    event.preventDefault();
    const input = Object.fromEntries(new FormData(form));
    if (!input.allow || busy) return;
    form.elements.allow.checked = false;
    const plan = {players: input.players.split(",").map(Number), seasons: input.seasons.split(",").map(s => s.trim()), last: Number(input.last), metric: input.metric.trim()};
    if (input.draft) plan.draft = {name: "playmaking", numerator: "ast", denominator: "tov"};
    run(c => submit(c, plan, input.title));
  };
  return reset;
}
