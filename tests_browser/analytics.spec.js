import { test, expect } from "@playwright/test";


test("profile fragment queries a pooled rate and clears stale results", async ({page}) => {
  await page.route("**/players/101/content**", route => route.fulfill({
    contentType: "text/html", body: "<h1>Avery Example</h1>",
  }));
  await page.route("**/api/analytics/query", route => {
    expect(route.request().postDataJSON()).toEqual({
      metric: "ast_to", aggregation: "ratio", scope: {player_id: 101, season: "2024-25", phase: "Regular Season"},
    });
    return route.fulfill({json: {results: [{
      authority: {source: "gold_warehouse"}, status: "partial", display: "2.667", observed_games: 3, valid_games: 2, data_through: "2025-03-12",
    }]}});
  });
  await page.goto("/players/101");
  const panel = page.locator("[data-metric-explorer]");
  await panel.locator("summary").click();
  await expect(panel.locator("option[value=ast_to]")).toHaveCount(1);
  await panel.locator("select[name=season]").selectOption("2024-25");
  await panel.locator("input[type=search]").fill("AST/TO");
  await panel.getByRole("button").click();
  await expect(panel.locator("meter")).toHaveAttribute("title", "2.667 · 2 of 3 games");
  await expect(panel.getByRole("status")).toContainText("Gold warehouse");
  await panel.locator("select[name=phase]").selectOption("Playoffs");
  await expect(panel.locator("meter")).toBeHidden();
  await expect(panel.getByRole("status")).toBeEmpty();
});

test("explorer switches between totals, per-game counts and fixed rates", async ({page}) => {
  const sent = [];
  await page.route("**/players/101/content**", route => route.fulfill({
    contentType: "text/html", body: "<h1>Avery Example</h1>",
  }));
  await page.route("**/api/analytics/query", route => {
    const {metric, aggregation} = route.request().postDataJSON();
    sent.push([metric, aggregation]);
    return route.fulfill({json: {results: [{
      status: "ok", display: aggregation === "average" ? "4.0" : "8.0",
      observed_games: 2, valid_games: 2, data_through: "2025-03-12",
    }]}});
  });
  await page.goto("/players/101");
  const panel = page.locator("[data-metric-explorer]");
  await panel.locator("summary").click();
  await expect(panel.locator("option[value=ast]")).toHaveCount(1);
  const input = panel.locator("input[type=search]");
  const mode = panel.locator("select[name=aggregation]");
  await input.fill("assists");
  await expect(mode).toHaveValue("total");
  await panel.getByRole("button").click();
  await expect(panel.getByRole("status")).toContainText("total · 8.0");
  await mode.selectOption("average");
  await expect(panel.getByRole("status")).toBeEmpty();
  await panel.getByRole("button").click();
  await expect(panel.getByRole("status")).toContainText("average · 4.0");
  expect(sent).toEqual([["ast", "total"], ["ast", "average"]]);
  await input.fill("reb");
  await expect(mode).toHaveValue("total");
  await input.fill("ppg");
  await expect(mode).toHaveValue("average");
  await input.fill("AST/TO");
  await expect(mode).toBeHidden();
});
