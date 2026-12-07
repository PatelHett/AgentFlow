import { expect, test, type Page } from "@playwright/test";

async function login(page: Page, email: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Workflows" })).toBeVisible();
  await expect(page.getByRole("list", { name: "Workflows" })).toBeVisible({ timeout: 30_000 });
}

test("Agent page: edit the Draft, publish versions, restore one and see the safety rules", async ({
  page,
}) => {
  const name = `E2E agent ${String(Date.now())}`;
  await login(page, "editor@agentflow.dev");
  await page.getByRole("link", { name: "Agents" }).click();
  await expect(page.getByRole("heading", { name: "Agents" })).toBeVisible();
  await expect(page.getByLabel("New Agent name")).toBeVisible({ timeout: 30_000 });
  await page.getByLabel("New Agent name").fill(name);
  await page.getByRole("button", { name: "Create Agent" }).click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  await expect(page.getByRole("status")).toContainText("Draft (never published)");

  // Tool permissions show a sensitivity indicator per Tool; nothing is granted by default.
  await expect(page.getByText("Sensitive: always needs an approval").first()).toBeVisible();
  await expect(page.getByText("Read-only: runs directly").first()).toBeVisible();

  // Publishing checks that the model provider resolves (ADR-023). This stack has no real
  // provider, so the Agent uses the built-in mock test double.
  await page.getByLabel("Provider").fill("mock");

  // Save the Draft.
  const prompt = page.getByRole("textbox", { name: "System prompt" });
  await prompt.fill("Version one prompt.");
  await expect(page.getByRole("status")).toContainText("Unsaved changes");
  await page.getByRole("button", { name: "Save Draft" }).click();
  await expect(page.getByText(/Draft saved/)).toBeVisible();
  await expect(page.getByRole("status")).toContainText("All changes saved");

  // A Tool the organization has not granted blocks publish, with a plain explanation.
  await page.getByRole("checkbox", { name: "http.request" }).check();
  await page.getByRole("button", { name: "Publish" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "Not granted" })).toContainText(
    "http.request",
  );
  await page.getByRole("checkbox", { name: "http.request" }).uncheck();

  // Publish version 1, then change the prompt and publish version 2.
  await page.getByLabel("Change note (optional)").fill("first");
  await page.getByRole("button", { name: "Publish" }).click();
  await expect(page.getByText("Published version 1.")).toBeVisible();
  await expect(page.getByRole("list", { name: "Version history" })).toContainText("first");

  await prompt.fill("Version two prompt.");
  await page.getByRole("button", { name: "Publish" }).click();
  await expect(page.getByText("Published version 2.")).toBeVisible();
  await expect(page.getByLabel("System prompt changes in version 2")).toContainText(
    "+Version two prompt.",
  );

  // Restore copies version 1 into the Draft only; history keeps both versions.
  await page.getByRole("button", { name: "Restore version 1" }).click();
  await expect(page.getByText(/Version 1 was copied into the Draft/)).toBeVisible();
  await expect(prompt).toHaveValue("Version one prompt.");
  await expect(page.getByRole("list", { name: "Version history" })).toContainText("Version 2");

  // The Playground reports plainly when the chosen provider is not configured (no OpenAI key here).
  await page.getByLabel("Provider").fill("openai");
  await page.getByRole("button", { name: "Save Draft" }).click();
  await expect(page.getByRole("status")).toContainText("All changes saved");
  await page.getByLabel("Test input").fill("hello");
  await page.getByRole("button", { name: "Run Draft" }).click();
  await expect(
    page.getByRole("alert").filter({ hasText: "Playground is unavailable" }),
  ).toBeVisible();

  // The Draft survives a reload.
  await page.reload();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  await expect(page.getByRole("textbox", { name: "System prompt" })).toHaveValue(
    "Version one prompt.",
  );
});

test("a Viewer cannot create Agents and is told why", async ({ page }) => {
  await login(page, "viewer@agentflow.dev");
  await page.getByRole("link", { name: "Agents" }).click();
  await expect(page.getByRole("heading", { name: "Agents" })).toBeVisible();
  await expect(page.getByLabel("New Agent name")).toBeVisible({ timeout: 30_000 });
  // A Viewer cannot create: the API refuses (403), and the page says so instead of failing silently.
  await page.getByLabel("New Agent name").fill(`Viewer agent ${String(Date.now())}`);
  await page.getByRole("button", { name: "Create Agent" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
});
