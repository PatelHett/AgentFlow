import { expect, test, type Page } from "@playwright/test";

// Must match apps/web/e2e/support/fake_llm_server.py (a fake OpenAI-compatible server, no network).
const FAKE_KEY = "e2e-provider-key-5f3a9c";
const FAKE_BASE_URL = "http://127.0.0.1:8101/v1";

async function login(page: Page, email: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("list", { name: "Workflows" })).toBeVisible({ timeout: 30_000 });
  await page.goto("/settings/llm-providers");
  await expect(page.getByRole("heading", { name: "LLM providers" })).toBeVisible();
  await expect(page.getByRole("list", { name: "LLM providers" })).toBeVisible();
}

test("an admin adds a Groq-style provider with a write-only key, tests it and sets it default", async ({
  page,
}) => {
  const bodies: string[] = [];
  page.on("response", (response) => {
    if (response.url().includes("/llm-providers")) {
      void response.text().then((text) => bodies.push(text));
    }
  });
  await login(page, "admin@agentflow.dev");

  await page.getByRole("button", { name: "Add provider" }).click();
  await page.getByLabel("Preset").selectOption("groq");
  await expect(page.getByLabel("Base URL")).toHaveValue("https://api.groq.com/openai/v1");
  // Point at the local fake server instead of the real service; the preset only fills defaults.
  await page.getByLabel("Base URL").fill(FAKE_BASE_URL);
  await page.getByLabel("Model").fill("fake-model");
  await expect(page.getByLabel("API key")).toHaveAttribute("type", "password");
  await page.getByLabel("API key").fill(FAKE_KEY);
  await page.getByLabel("Use as the organization default").check();
  await page.getByRole("button", { name: "Save" }).click();

  const row = page.getByRole("listitem", { name: "Groq" });
  await expect(row).toBeVisible();
  await expect(row.getByText("key saved")).toBeVisible();
  await expect(row.getByText("Default", { exact: true })).toBeVisible();
  // The key is never rendered, not even after a reload.
  await expect(page.locator("body")).not.toContainText(FAKE_KEY);
  await page.reload();
  await expect(page.getByRole("listitem", { name: "Groq" }).getByText("key saved")).toBeVisible();
  await expect(page.locator("body")).not.toContainText(FAKE_KEY);

  // Test connection: the fake server only answers 200 when the stored key arrives intact.
  await page
    .getByRole("listitem", { name: "Groq" })
    .getByRole("button", { name: "Test connection" })
    .click();
  await expect(page.getByRole("listitem", { name: "Groq" }).getByRole("status")).toContainText(
    "Connection OK",
  );

  // Editing shows an empty key field; no response ever carried the key.
  await page.getByRole("listitem", { name: "Groq" }).getByRole("button", { name: "Edit" }).click();
  await expect(page.getByLabel("API key")).toHaveValue("");
  expect(bodies.some((text) => text.includes(FAKE_KEY))).toBe(false);
});

test("a viewer sees the providers read-only", async ({ page }) => {
  await login(page, "viewer@agentflow.dev");

  await expect(page.getByText(/only admins and owners/i)).toBeVisible();
  await expect(page.getByRole("button", { name: "Add provider" })).toHaveCount(0);
});
