import { expect, test, type Page } from "@playwright/test";

async function login(page: Page, email: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Workflows" })).toBeVisible();
  await expect(page.getByRole("list", { name: "Workflows" })).toBeVisible({ timeout: 30_000 });
}

test("Templates: clone a built-in Template and open the clone in the editor", async ({ page }) => {
  await login(page, "editor@agentflow.dev");
  await page
    .getByRole("navigation", { name: "Main" })
    .getByRole("link", { name: "Templates" })
    .click();
  await expect(page.getByRole("heading", { name: "Templates", level: 1 })).toBeVisible();
  await expect(page.getByText("Unread Message Summary")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("Daily Tech News")).toBeVisible();

  await page.getByRole("button", { name: "Clone Unread Message Summary" }).click();

  // The report says what is still missing; nothing was bound or run.
  const report = page.getByRole("region", { name: "Clone report" });
  await expect(report).toContainText('Cloned as "Unread Message Summary"');
  await expect(report).toContainText("needs a Connection");
  await report.getByRole("link", { name: "Open in the editor" }).click();

  await expect(page).toHaveURL(/\/editor\//);
  await expect(page.getByText("Read unread Messages").first()).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("Summarize").first()).toBeVisible();
});
