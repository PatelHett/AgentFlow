import { expect, test, type Page } from "@playwright/test";

async function openMembers(page: Page, email: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("list", { name: "Workflows" })).toBeVisible({ timeout: 30_000 });
  await page
    .getByRole("navigation", { name: "Main" })
    .getByRole("link", { name: "Members" })
    .click();
  await expect(page.getByRole("heading", { name: "Members", level: 1 })).toBeVisible();
}

test("an Owner invites someone, copies the link, and revokes the invitation", async ({ page }) => {
  const email = `invitee-${String(Date.now())}@example.com`;
  await openMembers(page, "owner@agentflow.dev");

  await expect(page.getByRole("row", { name: /viewer@agentflow\.dev/ })).toBeVisible();

  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Role", { exact: true }).selectOption("viewer");
  await page.getByRole("button", { name: "Send invite" }).click();

  await expect(page.getByRole("textbox", { name: "Invite link" })).toHaveValue(
    /\/invite\?token=.+/,
  );
  const pending = page.getByRole("row", { name: new RegExp(email.replace(".", "\\.")) });
  await expect(pending).toBeVisible();

  await pending.getByRole("button", { name: `Revoke invitation for ${email}` }).click();
  await expect(pending).toHaveCount(0);
});

test("a Viewer sees the members read-only", async ({ page }) => {
  await openMembers(page, "viewer@agentflow.dev");

  await expect(page.getByText(/only owners and admins/i)).toBeVisible();
  await expect(page.getByRole("button", { name: "Send invite" })).toHaveCount(0);
  await expect(page.getByRole("combobox")).toHaveCount(0);
});
