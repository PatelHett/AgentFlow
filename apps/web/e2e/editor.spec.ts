import { expect, test, type Page } from "@playwright/test";

async function login(page: Page, email: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Workflows" })).toBeVisible();
  // The page loads the user and the workflow list after hydration; acting earlier races it.
  await expect(page.getByRole("list", { name: "Workflows" })).toBeVisible({ timeout: 30_000 });
}

async function dragFromPalette(page: Page, name: RegExp, x: number, y: number) {
  // node types come before the Presets group (ADR-019), which can repeat a name (http.request)
  await page
    .getByRole("button", { name })
    .first()
    .dragTo(page.getByTestId("canvas"), { targetPosition: { x, y } });
}

test("primary flow: log in, build a workflow, save, reload and it is restored", async ({
  page,
}) => {
  const name = `E2E workflow ${String(Date.now())}`;

  await login(page, "editor@agentflow.dev");
  await page.getByLabel("New workflow name").fill(name);
  await page.getByRole("button", { name: "Create workflow" }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
  await expect(page.getByText("Draft (not saved yet)")).toBeVisible();

  // Drag two nodes from the palette onto the canvas.
  await dragFromPalette(page, /manual trigger/i, 120, 150);
  await dragFromPalette(page, /http request/i, 640, 150);
  await expect(page.locator(".react-flow__node")).toHaveCount(2);
  await expect(page.getByRole("status")).toContainText("Unsaved changes");

  // Connect the trigger's output handle to the HTTP node's input handle.
  const source = page.locator(".react-flow__node-workflow", { hasText: "Manual trigger" });
  const target = page.locator(".react-flow__node-workflow", { hasText: "HTTP request" });
  await source
    .locator(".react-flow__handle.source")
    .dragTo(target.locator(".react-flow__handle.target"));
  await expect(page.locator(".react-flow__edge")).toHaveCount(1);

  // Edit the config of the selected HTTP node.
  await target.click();
  await page.getByRole("textbox", { name: "URL" }).fill("https://example.com/orders");
  await page.getByRole("combobox", { name: "Method" }).selectOption("POST");

  // Save: becomes version 1 and the unsaved indicator clears.
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Version 1", { exact: true })).toBeVisible();
  await expect(page.getByRole("status")).toContainText("All changes saved");

  // Reload: the saved workflow is restored from the API.
  await page.reload();
  await expect(page.getByRole("heading", { name })).toBeVisible();
  await expect(page.getByText("Version 1", { exact: true })).toBeVisible();
  await expect(page.locator(".react-flow__node")).toHaveCount(2);
  await expect(page.locator(".react-flow__edge")).toHaveCount(1);
  await page.locator(".react-flow__node-workflow", { hasText: "HTTP request" }).click();
  await expect(page.getByRole("textbox", { name: "URL" })).toHaveValue(
    "https://example.com/orders",
  );
  await expect(page.getByRole("combobox", { name: "Method" })).toHaveValue("POST");
});

test("Test stays disabled until the workflow is saved", async ({ page }) => {
  await login(page, "editor@agentflow.dev");
  await page.getByLabel("New workflow name").fill(`No exec ${String(Date.now())}`);
  await page.getByRole("button", { name: "Create workflow" }).click();

  const test_ = page.getByRole("button", { name: "Test" });
  await expect(test_).toHaveAttribute("aria-disabled", "true");
  await test_.hover();
  await expect(page.getByRole("tooltip")).toContainText(
    "Save the workflow first: Test runs the latest saved version.",
  );
});

test("an unauthenticated visitor is sent to the login screen", async ({ page, context }) => {
  await context.clearCookies();
  await page.goto("/workflows");
  await expect(page).toHaveURL(/\/login$/);
});

test("cookies hold the session, not the page: tokens are not reachable from JavaScript", async ({
  page,
}) => {
  await login(page, "viewer@agentflow.dev");

  expect(await page.evaluate(() => document.cookie)).toBe("");
  expect(await page.evaluate(() => JSON.stringify(localStorage))).toBe("{}");
  expect(page.url()).not.toMatch(/token/i);
});
