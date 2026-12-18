import {test, expect} from "@playwright/test";
import {readFileSync} from "node:fs";

test("workspace controller resists duplicate submissions, retries and stale responses", async ({page}) => {
  await page.goto("/ask");
  await page.evaluate(async markup => {
    const {privateSpaces} = await import("/static/workspaces.js");
    const host = document.createElement("section");
    host.id = "fixture";
    host.innerHTML = markup;
    document.body.prepend(host);
    window.keys = [];
    let attempts = 0;
    window.clearPilot = privateSpaces(host.querySelector("details"), async (url, options) => {
      if (url.endsWith("/grants")) {
        window.keys.push(options.body.key);
        return {grant: "fixture"};
      }
      if (url.endsWith("/agent")) {
        await new Promise(resolve => { window.resume = resolve; });
        window.resume = null;
        if (++attempts === 1) throw Error("lost response");
        return {status:"completed"};
      }
      return {workspaces: [{id: "1", title: "A private report", versions: 1, plan: {}}]};
    });
  }, readFileSync("app/templates/workspace.html", "utf8"));
  const panel = page.locator("#fixture");
  await panel.locator("summary").click();
  const refresh = panel.getByText("Refresh");
  await refresh.click();
  await expect(refresh).toBeDisabled();
  await page.waitForFunction(() => window.resume != null);
  await page.evaluate(() => window.resume());
  await expect(refresh).toBeEnabled();
  await refresh.click();
  await page.waitForFunction(() => window.resume != null);
  expect(await page.evaluate(() => new Set(window.keys).size)).toBe(1);
  await page.evaluate(() => {window.clearPilot(); window.resume();});
  await expect(panel.locator("[data-spaces]")).toBeEmpty();
  await expect(panel.locator("details")).not.toHaveAttribute("open");
});

test("a list outage does not hide a committed run", async ({page}) => {
  await page.goto("/ask");
  await page.evaluate(async markup => {
    const {privateSpaces} = await import("/static/workspaces.js");
    const host = document.createElement("section");
    host.id = "fixture";
    host.innerHTML = markup;
    document.body.prepend(host);
    let opened = false;
    privateSpaces(host.querySelector("details"), async (url) => {
      if (url.endsWith("/abc")) {
        opened = true;
        return {title:"My report", run: {artifact: {rows:[]}, until:Date.now()/1000+300, changed:null, bytes_read:80}};
      }
      if (opened) throw Error("lost list");
      return {workspaces: [{id:"abc",title:"Report",plan:{},versions:1}]};
    });
  }, readFileSync("app/templates/workspace.html","utf8"));
  const panel = page.locator("#fixture");
  await panel.locator("summary").click();
  await panel.getByText("Open", {exact:true}).click();
  await expect(panel.locator("[data-report]")).toContainText("My report");
  await expect(panel.getByRole("status")).toContainText("Report ready");
});

test("a terminal 503 requires fresh approval and a new task key", async ({page}) => {
  await page.goto("/ask");
  await page.evaluate(async markup => {
    const {privateSpaces} = await import("/static/workspaces.js");
    const host = document.createElement("section");
    host.id = "retry";
    host.innerHTML = markup;
    document.body.prepend(host);
    window.taskKeys = [];
    privateSpaces(host.querySelector("details"), async (url, options) => {
      if (url.endsWith("/grants")) {
        window.taskKeys.push(options.body.key);
        return {grant: options.body.key};
      }
      if (url.endsWith("/agent")) {
        if (window.taskKeys.length === 1) {
          throw Object.assign(new Error(), {status: 503, taskFailed: true, detail: "Temporary outage"});
        }
        return {status: "completed"};
      }
      return {workspaces: [{id: "1", title: "Report", versions: 1, plan: {}}]};
    });
  }, readFileSync("app/templates/workspace.html", "utf8"));
  const panel = page.locator("#retry");
  await panel.locator("summary").click();
  await panel.getByText("Refresh").click();
  await expect(panel.getByRole("status")).toContainText("Temporary outage");
  expect(await page.evaluate(() => window.taskKeys.length)).toBe(1);
  await panel.getByText("Refresh").click();
  await expect(panel.getByRole("status")).toContainText("completed");
  expect(await page.evaluate(() => new Set(window.taskKeys).size)).toBe(2);
});

test("a withdrawn pinned report disappears even while the panel stays open", async ({page}) => {
  await page.goto("/ask");
  await page.clock.install();
  await page.evaluate(async markup => {
    const {privateSpaces} = await import("/static/workspaces.js");
    const host = document.createElement("section");
    host.id = "pinned";
    host.innerHTML = markup;
    document.body.prepend(host);
    privateSpaces(host.querySelector("details"), async url => {
      if (url.endsWith("/workspaces")) return {workspaces:[{id:"mine",title:"My report",versions:2,plan:{}}]};
      if (url.endsWith("/mine")) return {
        id:"mine",title:"My report",versions:["first","next"],
        run:{id:"next",hash:"ok",artifact:{rows:[]},until:Date.now()/1000+600,bytes_read:10,changed:false}
      };
      if (url.endsWith("/mine?run_id=next")) throw Error("access withdrawn");
      throw Error("unknown route");
    });
  }, readFileSync("app/templates/workspace.html", "utf8"));
  const root = page.locator("#pinned");
  await root.locator("summary").click();
  await root.getByRole("button", {name:"Open",exact:true}).click();
  await expect(root.locator("[data-report]")).toContainText("My report");
  await expect(root.getByText("Open v1")).toBeVisible();
  await page.clock.fastForward(31000);
  await expect(root.locator("[data-report]")).toBeEmpty();
  await expect(root.locator("[role=status]")).toContainText("Access expired");
});
