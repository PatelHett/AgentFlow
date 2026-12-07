import { execFileSync } from "node:child_process";
import os from "node:os";
import path from "node:path";

import { expect, test, type Page } from "@playwright/test";

/**
 * ADR-032 timeline and inspector, against the throwaway API and Next server (never the Docker
 * stack). The Executions are fixtures written as a worker would write them by
 * e2e/support/timeline_fixtures.py.
 */
const repoRoot = path.resolve(import.meta.dirname, "../../..");
const urlFile = path.join(os.tmpdir(), "agentflow_e2e_db_url_8100");

function emit(action: string, node = ""): void {
  execFileSync(
    "uv",
    ["run", "python", "apps/web/e2e/support/timeline_fixtures.py", urlFile, action, node],
    { cwd: repoRoot, stdio: "pipe" },
  );
}

async function login(page: Page, email = "viewer@agentflow.dev") {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("list", { name: "Workflows" })).toBeVisible({ timeout: 30_000 });
}

async function organization(page: Page): Promise<string> {
  const me = (await (await page.request.get("/api/backend/auth/me")).json()) as {
    memberships: { organization_id: string }[];
  };
  return (me.memberships[0] as { organization_id: string }).organization_id;
}

interface Row {
  id: string;
  status: string;
  trigger_type: string;
  steps_total?: number;
}

async function executions(page: Page, org: string): Promise<Row[]> {
  const body = (await (
    await page.request.get(`/api/backend/organizations/${org}/executions?limit=50`)
  ).json()) as { items: Row[] };
  return body.items;
}

async function openExecution(page: Page, org: string, pick: (row: Row) => boolean) {
  const rows = await executions(page, org);
  const found = rows.find(pick);
  if (!found) throw new Error("fixture Execution not found");
  await page.goto(`/executions/${org}/${found.id}`);
  return found.id;
}

const urls: string[] = [];
test.beforeEach(({ page }) => {
  urls.length = 0;
  page.on("request", (request) => urls.push(request.url()));
});
test.afterEach(() => {
  expect(urls.filter((u) => /stream_token|stream-token/.test(u))).toEqual([]);
});

test("the list shows Executions, marks only the playground one, and rows open the view", async ({
  page,
}) => {
  await login(page);
  const org = await organization(page);
  await page.goto(`/executions/${org}`);

  await expect(page.getByRole("heading", { name: "Executions" })).toBeVisible();
  await expect(page.locator("tbody tr", { hasText: "playground" })).toHaveCount(1);
  await page.getByLabel("Status").selectOption("FAILED");
  await expect(page.getByRole("row")).toHaveCount(2); // header and the failed one
  await page.getByRole("link", { name: /^Open Execution/ }).click();
  await expect(page.getByRole("region", { name: "Execution summary" })).toContainText("Failed");
});

test("a failed Execution: skipped branch, retries, hostile payloads as text, truncation and full fetch", async ({
  page,
}) => {
  await login(page);
  const org = await organization(page);
  await openExecution(page, org, (r) => r.status === "FAILED");

  const grid = page.getByRole("treegrid", { name: "Execution timeline" });
  await expect(grid.getByRole("row", { name: /right/ })).toContainText("Skipped");
  await expect(grid.getByRole("row", { name: /right/ })).toContainText("branch not taken");
  await expect(grid.getByRole("row", { name: /^Completed left / })).toContainText("Completed");
  await expect(grid.getByRole("row", { name: /fetch/ })).toContainText("3 attempts");

  await page.getByRole("button", { name: "Expand fetch" }).click();
  for (const n of [1, 2, 3]) {
    await expect(grid.getByRole("row", { name: new RegExp(`Attempt ${String(n)}`) })).toContainText(
      `upstream down (attempt ${String(n)})`,
    );
  }

  await grid
    .getByRole("row", { name: /^.*fetch/ })
    .first()
    .click();
  const inspector = page.getByRole("complementary", { name: "Step fetch" });
  await inspector.getByRole("tab", { name: "Input and output" }).click();

  // The latest attempt's input holds markup: it is text, never an element, link or script.
  await expect(inspector.getByLabel("Input", { exact: true })).toContainText(
    "<script>window.__pwned = 1</script>",
  );
  await expect(inspector.locator("script, img, a")).toHaveCount(0);
  expect(
    await page.evaluate(() => (window as unknown as Record<string, unknown>)["__pwned"]),
  ).toBeUndefined();

  // The 100 KB output is cut at 64 KiB with its total size, and the full content loads on demand.
  await expect(inspector.getByText(/Truncated, 78\.\d KiB total/)).toBeVisible();
  const before = await inspector
    .getByLabel("Output", { exact: true })
    .evaluate((el) => el.textContent.length);
  await inspector.getByRole("button", { name: "Show full content" }).click();
  await expect(inspector.getByText(/Truncated/)).toHaveCount(0);
  const after = await inspector
    .getByLabel("Output", { exact: true })
    .evaluate((el) => el.textContent.length);
  expect(after).toBeGreaterThan(before);

  // The attempt selector switches the data to attempt 1.
  await inspector.getByLabel("Attempt").selectOption("1");
  await expect(inspector.getByLabel("Input", { exact: true })).toContainText('"attempt": 1');

  // Escape returns focus to the row.
  await page.keyboard.press("Escape");
  await expect(page.getByRole("complementary", { name: /^Step / })).toHaveCount(0);
  await expect(grid.getByRole("row", { name: /^.*fetch/ }).first()).toBeFocused();
});

test("a playground run is badged and its would-have-called Tool call has no result", async ({
  page,
}) => {
  await login(page);
  const org = await organization(page);
  await openExecution(page, org, (r) => r.trigger_type === "playground");

  await expect(page.getByRole("region", { name: "Execution summary" })).toContainText("playground");
  await page.getByRole("row", { name: /agent/ }).click();
  const inspector = page.getByRole("complementary", { name: "Step agent" });
  await inspector.getByRole("tab", { name: "Tool calls" }).click();
  await expect(inspector.getByText(/Would have called/)).toBeVisible();
  await expect(inspector.getByText("web.search").first()).toBeVisible();
  await expect(inspector.getByText("Result", { exact: true })).toHaveCount(0);
  await inspector.getByRole("tab", { name: "Usage" }).click();
  await expect(inspector.getByText("gpt-test")).toBeVisible();
});

test("a waiting Step shows the waiting state and no action buttons", async ({ page }) => {
  await login(page);
  const org = await organization(page);
  await openExecution(page, org, (r) => r.status === "WAITING_APPROVAL");

  const row = page.getByRole("row", { name: /send_email/ });
  await expect(row).toContainText("Waiting for approval");
  await row.click();
  const inspector = page.getByRole("complementary", { name: "Step send_email" });
  await expect(inspector.getByText("Waiting for approval").first()).toBeVisible();
  // "Run again" (the whole Execution, from its header) is the only run action on the page.
  await expect(
    page
      .getByRole("button", { name: /approve|reject|deny|cancel|run|execute/i })
      .filter({ hasNotText: "Run again" }),
  ).toHaveCount(0);
});

test("a long Execution is virtualised and the keyboard reaches the last row", async ({ page }) => {
  await login(page);
  const org = await organization(page);
  // The list does not carry Steps: find the one with 400 rows by opening the completed ones.
  const rows = (await executions(page, org)).filter((r) => r.status === "COMPLETED");
  for (const candidate of rows) {
    await page.goto(`/executions/${org}/${candidate.id}`);
    if ((await page.getByRole("treegrid").getAttribute("aria-rowcount")) === "400") break;
  }

  const grid = page.getByRole("treegrid", { name: "Execution timeline" });
  await expect(grid).toHaveAttribute("aria-rowcount", "400");
  expect(await grid.getByRole("row").count()).toBeLessThan(80);

  await grid.getByRole("row").first().focus();
  await page.keyboard.press("End");
  const last = grid.getByRole("row", { name: /step-0399/ });
  await expect(last).toBeFocused();
  await expect(last).toHaveAttribute("aria-rowindex", "400");
  expect(await grid.getByRole("row").count()).toBeLessThan(80);
});

test("an unknown Execution shows the not-found page", async ({ page }) => {
  await login(page);
  const org = await organization(page);
  await page.goto(`/executions/${org}/99999999-9999-4999-8999-999999999999`);
  await expect(page.getByRole("heading", { name: "Execution not found" })).toBeVisible();
});

test("a dropped stream resumes by seq with no duplicate and no loss, and ends equal to history", async ({
  page,
}) => {
  await login(page);
  const org = await organization(page);
  const id = (await executions(page, org)).find((r) => r.status === "RUNNING")?.id ?? "";
  expect(id).not.toBe("");

  const streamUrls: string[] = [];
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  let lastDelivered = 0;
  let opened = 0;
  await page.route("**/api/stream/**", async (route) => {
    opened += 1;
    streamUrls.push(route.request().url());
    if (opened === 1) {
      // The first connection delivers some progress, then is cut without an end frame.
      emit("done", "second");
      emit("start", "third");
      const logs = (await (
        await page.request.get(`/api/backend/organizations/${org}/executions/${id}/logs?limit=200`)
      ).json()) as { items: { seq: number; kind: string }[] };
      lastDelivered = Math.max(...logs.items.map((e) => e.seq));
      const frames = logs.items
        .map((e) => `id: ${String(e.seq)}\nevent: ${e.kind}\ndata: ${JSON.stringify(e)}\n\n`)
        .join("");
      await route.fulfill({
        status: 200,
        headers: { "content-type": "text/event-stream", "cache-control": "no-cache" },
        body: frames,
      });
    } else {
      await gate; // hold the reconnect until the work below has happened
      await route.continue();
    }
  });

  await page.goto(`/executions/${org}/${id}`);
  const grid = page.getByRole("treegrid", { name: "Execution timeline" });

  // The cut shows the banner; the Timeline keeps what it had and shows the progress delivered.
  await expect(page.getByText(/Live updates interrupted, reconnecting/)).toBeVisible({
    timeout: 20_000,
  });
  await expect(grid.getByRole("row", { name: /second/ })).toContainText("Completed");
  await expect(grid.getByRole("row", { name: /third/ })).toContainText("Running");

  // Meanwhile the Execution finishes; none of this reaches the browser until it reconnects.
  emit("done", "third");
  emit("start", "fourth");
  emit("done", "fourth");
  emit("finish");
  release();

  // It reconnects from the last applied seq (no token in the URL) and applies what it missed.
  await expect(page.getByRole("status", { name: "Live updates" })).toContainText(
    "Execution completed",
    { timeout: 45_000 },
  );
  await expect(grid.getByRole("row", { name: /fourth/ })).toContainText("Completed");
  expect(streamUrls.length).toBeGreaterThanOrEqual(2);
  expect(streamUrls[1]).toMatch(new RegExp(`last_event_id=${String(lastDelivered)}$`));
  expect(streamUrls.some((u) => /token/.test(u))).toBe(false);

  // No duplicates, none lost: the live Timeline equals what a fresh history load shows.
  const live = await grid.getByRole("row").allInnerTexts();
  expect(live).toHaveLength(4);
  await page.unroute("**/api/stream/**");
  await page.goto(`/executions/${org}/${id}`);
  await expect(grid.getByRole("row", { name: /fourth/ })).toContainText("Completed");
  const history = await grid.getByRole("row").allInnerTexts();
  const strip = (rows: string[]) =>
    rows.map((r) =>
      r
        .replace(/\d+(\.\d+)?\s*(ms|s)|\d\d:\d\d:\d\d/g, "")
        .replace(/\s+/g, " ")
        .trim(),
    );
  expect(strip(history)).toEqual(strip(live));
  expect(
    await page.evaluate(() => JSON.stringify(localStorage) + JSON.stringify(sessionStorage)),
  ).not.toMatch(/token/i);
});
