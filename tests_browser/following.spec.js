import {test, expect} from "@playwright/test";

const panel = "[data-following-dialog]";
const open = "[data-following-open]";
const list = "[data-following-list]";
const button = (page, name) => page.getByRole("button", {name, exact: true});

for (const width of [390, 1280]) {
  test(`Following connects a report, search, player and Compare at ${width}px`, async ({page}, testInfo) => {
    await page.setViewportSize({width, height: 844});
    await page.route("**/api/ask/highlights**", route => route.fulfill({json: {items: []}}));
    await page.goto("/ask");
    await page.locator("[data-agent-question]").fill("How did Avery Example perform in April 2025?");
    await page.locator("[data-agent-submit]").click();
    await button(page, "Follow Avery Example").click();
    await expect(button(page, "Unfollow Avery Example")).toHaveAttribute("aria-pressed", "true");
    await page.locator(open).click();
    const dialog = page.locator(panel);
    await expect(dialog).toContainText("Saved in this browser only.");
    const search = dialog.getByRole("searchbox");
    await search.fill("Blair");
    await button(dialog, "Follow Blair Sample").click();
    await search.clear();
    await expect(dialog.locator(list + " li")).toHaveCount(2);
    await expect(dialog.locator("[data-following-count]")).toHaveText("2 / 8");
    expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
    await page.screenshot({path: testInfo.outputPath("following.png")});
    await page.keyboard.press("Escape");
    await expect(page.locator(open)).toBeFocused();
    await page.reload();
    await page.locator(open).click();
    await dialog.getByRole("link", {name: "Avery Example"}).click();
    const profile = page.locator(".profile-hero");
    await expect(button(profile, "Unfollow Avery Example")).toBeVisible();
    await expect(profile.locator(".eyebrow")).toContainText("2024-25");
    await expect(profile.locator("[data-bio-status]")).toHaveText("NBA bio unavailable.");
    await profile.getByRole("link", {name: "Compare player"}).click();
    await button(page, "Unfollow Avery Example").click();
    await expect(button(page, "Follow Avery Example")).toBeVisible();
    await page.locator(open).click();
    await expect(dialog.locator(list + " li")).toHaveCount(1);
    await button(dialog, "Unfollow Blair Sample").click();
    await expect(dialog.locator(list + " li")).toHaveCount(0);
    await expect(dialog).toContainText("Find a player above");
  });
}

test("Comp Orbit follows the center and the selected match independently", async ({page}) => {
  const anchor = {player_id: 101, player_name: "Avery Example", x: 1, y: 2, z: 3};
  const match = {player_id: 202, player_name: "Blair Sample", position: {x: 1, y: 0, z: 0}, x: 2, y: 1, z: 3, similarity_score: 0.9};
  await page.route("https://cdn.plot.ly/**", route => route.abort());
  await page.addInitScript(() => { HTMLCanvasElement.prototype.getContext = () => null; });
  await page.route("**/api/similarity-map", route => route.fulfill({json: {players: [anchor, match]}}));
  await page.route("**/api/similarity-map/orbit/**", route => route.fulfill({
    json: {state: "fresh", anchor, neighbors: [match]},
  }));
  await page.goto("/comps?player=101");
  await button(page, "Follow Avery Example").click();
  await button(page, "Follow Blair Sample").click();
  await page.locator(open).click();
  await expect(page.locator(list + " a")).toHaveText(["Avery Example", "Blair Sample"]);
});
