import test from "node:test";
import assert from "node:assert/strict";
import {reportQuestion, reportHighlights, reportLog, reportContext} from "../app/static/ask_reports.js";

const settings = {
  names:["Avery Example"], phases:["Regular Season"], start:"2025-03-01",
  end:"2025-04-15", profile:"playmaking", period:"10", baseline:"auto",
};

test("report controls preserve phase, focus, season and end date", () => {
  for (const period of ["5","10","15"]) {
    assert.equal(reportQuestion({...settings, period}),
      `How did Avery Example perform in playmaking in the last ${period} games of the 2024-25 regular season as of 2025-04-15?`);
  }
  assert.equal(reportQuestion({...settings, period:"custom", baseline:"prior-year"}),
    "How did Avery Example perform in playmaking from 2025-03-01 through 2025-04-15 in the regular season using prior-year baseline?");
  assert.match(reportQuestion({...settings, period:"season", phases:["Playoffs"]}), /2024-25 playoffs/);
  assert.throws(() => reportQuestion({...settings, period:"custom", baseline:"season", start:"2024-03-01"}));
});

test("a scorecard always has shared dates or a shared season", () => {
  const pair = {...settings, names:["Avery Example","Blair Sample"]};
  assert.throws(() => reportQuestion(pair));
  const combined = {...pair, phases:["Regular Season","Playoffs"]};
  assert.match(reportQuestion({...combined, period:"dates"}), /through 2025-04-15 in both phases\.$/);
  assert.match(reportQuestion({...combined, period:"season"}), /2024-25 season across both phases/);
  assert.throws(() => reportQuestion({...pair, period:"dates", names:["Avery Example","avery example"]}));
  assert.equal(reportQuestion({...pair, period:"dates"}),
    "Compare Avery Example and Blair Sample from 2025-03-01 through 2025-04-15 in the regular season.");
});

test("unqualified deltas and missing game values never appear as production", () => {
  const metrics = [{key:"pts", value:0, change:19, display_change:null},
    {key:"ast", value:6, missing_component_games:1}];
  const view = {metrics, allMetrics:metrics, policy:{profile:"general"}, claimEvidence:{semantic_evidence:{metrics}}};
  const highlights = reportHighlights(view);
  assert.match(highlights, /0\.0/);
  assert.doesNotMatch(highlights, /AST|19\.0/);
  assert.equal(reportContext(view),"");
  const log = reportLog([{date:"2025-04-11", opponent:"<bad>", pts:0, ast:null}]);
  assert.match(log, /&lt;bad&gt;/);
  assert.match(log, /<td>0<\/td><td>—<\/td>/);
});

test("question builder rejects a prior-year baseline outside archive coverage", () => {
  const first = {...settings, period:"custom", start:"2023-10-01", end:"2024-04-15"};
  assert.throws(() => reportQuestion({...first, baseline:"prior-year"}), /outside available coverage/);
  assert.match(reportQuestion({...first, baseline:"season"}), /using season baseline/);
});

test("scoring breakdown excludes missing and nonfinite values but keeps zero", () => {
  const metric = {value:0, previous:{value:1}, sample:{comparison_eligible:true}, display_change:-1};
  const view = {policy:{profile:"scoring"}, allMetrics:[{...metric, key:"min"}]};
  for (const bad of [{value:null}, {value:NaN}, {missing_component_games:1}]) {
    assert.equal(reportContext({...view, allMetrics:[...view.allMetrics, {...metric,key:"fta", ...bad}]}), "");
  }
  view.allMetrics.push({...metric,key:"fta"});
  assert.match(reportContext(view), /<td>0.0<\/td>/);
});
