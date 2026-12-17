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
      status: "partial", display: "2.667", observed_games: 3, valid_games: 2, data_through: "2025-03-12",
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
  await panel.locator("select[name=phase]").selectOption("Playoffs");
  await expect(panel.locator("meter")).toBeHidden();
  await expect(panel.getByRole("status")).toBeEmpty();
});
