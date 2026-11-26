import { expect, test, type Page } from "@playwright/test";

/**
 * ADR-024 in the browser: the Timeline renders a Branch, a Join and a For-Each (fixture written
 * as a worker writes it, see e2e/support/timeline_fixtures.py, seeded by the throwaway API), and
 * the editor offers the new nodes and edits Branch cases and a For-Each body. Against the
 * throwaway API and Next server, never the Docker stack.
 */

async function login(page: Page, email: string) {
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

test("the Timeline shows a Branch path, a Join with its paths and a For-Each with its items", async ({
  page,
}) => {
  await login(page, "viewer@agentflow.dev");
  const org = await organization(page);
  const body = (await (
    await page.request.get(`/api/backend/organizations/${org}/executions?limit=50`)
  ).json()) as { items: { id: string; trigger_type: string }[] };
  const flow = body.items.find((e) => e.trigger_type === "schedule");
  if (!flow) throw new Error("control-flow fixture Execution not found");
  await page.goto(`/executions/${org}/${flow.id}`);

  const grid = page.getByRole("treegrid", { name: "Execution timeline" });
  await expect(grid.getByRole("row", { name: /pick/ })).toContainText("took big");
  await expect(grid.getByRole("row", { name: /small_path/ })).toContainText("Skipped");
  await expect(grid.getByRole("row", { name: /small_path/ })).toContainText("branch not taken");
  await expect(grid.getByRole("row", { name: /merge/ })).toContainText(
    "join all: left completed, right completed",
  );
  // the two fan-out paths overlap in time
  await expect(grid.getByRole("row", { name: /^Completed left / })).toContainText("parallel");
  await expect(grid.getByRole("row", { name: /^Completed right / })).toContainText("parallel");

  const loop = grid.getByRole("row", { name: /\sloop\s/ });
  await expect(loop).toContainText("3 of 3 items: 2 completed, 1 failed");
  await page.getByRole("button", { name: "Expand loop" }).click();
  await expect(grid.getByRole("row", { name: /loop\[0\]\/work/ })).toContainText("item 1 of 3");
  await expect(grid.getByRole("row", { name: /loop\[1\]\/work/ })).toContainText("Failed");
  await expect(grid.getByRole("row", { name: /loop\[2\]\/work/ })).toContainText("item 3 of 3");

  await grid.getByRole("row", { name: /merge/ }).click();
  const inspector = page.getByRole("complementary", { name: "Step merge" });
  await expect(inspector).toContainText("Join");
  await expect(inspector).toContainText("left completed, right completed");
});

test("the editor offers Join and For-Each, edits Branch cases and a For-Each body, and saves", async ({
  page,
}) => {
  await login(page, "editor@agentflow.dev");
  await page.getByLabel("New workflow name").fill(`E2E control flow ${String(Date.now())}`);
  await page.getByRole("button", { name: "Create workflow" }).click();
  await expect(page.getByText("Draft (not saved yet)")).toBeVisible();

  const canvas = page.getByTestId("canvas");
  await page
    .getByRole("button", { name: /^Branch/ })
    .first()
    .dragTo(canvas, {
      targetPosition: { x: 100, y: 100 },
    });
  await page
    .getByRole("button", { name: /^Join/ })
    .first()
    .dragTo(canvas, {
      targetPosition: { x: 400, y: 100 },
    });
  await page
    .getByRole("button", { name: /^For-Each/ })
    .first()
    .dragTo(canvas, {
      targetPosition: { x: 700, y: 100 },
    });
  await expect(page.locator(".react-flow__node")).toHaveCount(3);

  // Branch: switch to ordered cases, name the first case and give it a condition.
  await page.locator(".react-flow__node-workflow", { hasText: "Branch" }).click();
  await page.getByRole("button", { name: "Use ordered cases" }).click();
  await page.getByRole("button", { name: /Add case/ }).click();
  await expect(page.getByLabel("Case 1 name")).toHaveValue("true");
  await expect(page.getByLabel("Case 2 name")).toHaveValue("case_2");
  await page.getByLabel("Case 1 name").fill("big");
  await page.getByLabel("Case 1 name").blur();
  await page
    .getByRole("group", { name: "Branch cases" })
    .getByLabel("Condition")
    .first()
    .fill("input.n > 5");
  await page
    .getByRole("group", { name: "Branch cases" })
    .getByLabel("Condition")
    .last()
    .fill("input.n > 2");
  await expect(page.getByText(/taken when no case is true/)).toBeVisible();
  // the node now has a handle per case plus else
  await expect(
    page
      .locator(".react-flow__node-workflow", { hasText: "Branch" })
      .locator(".react-flow__handle.source"),
  ).toHaveCount(3);

  // Join: the policy select and the paths panel.
  await page.locator(".react-flow__node-workflow", { hasText: "Join" }).click();
  await page.getByRole("combobox", { name: "Join policy" }).selectOption("optional");
  await expect(page.getByRole("group", { name: "Join paths" })).toContainText("optional");

  // For-Each: items, a body of two nodes in order, and the 20-node counter.
  await page.locator(".react-flow__node-workflow", { hasText: "For-Each" }).click();
  await page.getByRole("textbox", { name: /^Items/ }).fill("{{ payload.items }}");
  const bodyGroup = page.getByRole("group", { name: "For-Each body" });
  await bodyGroup.getByRole("button", { name: "Add to body" }).click();
  await bodyGroup.getByRole("button", { name: "Add to body" }).click();
  await expect(bodyGroup).toContainText("2 of 20 nodes");
  const expressions = bodyGroup.getByLabel("Expression");
  await expressions.first().fill("item.name");
  await expressions.last().fill("value");
  await expect(bodyGroup.getByRole("option", { name: /trigger/i })).toHaveCount(0);

  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Version 1", { exact: true })).toBeVisible();

  // Reload: cases and the body are restored.
  await page.reload();
  await page.locator(".react-flow__node-workflow", { hasText: "Branch" }).click();
  await expect(page.getByLabel("Case 1 name")).toHaveValue("big");
  await page.locator(".react-flow__node-workflow", { hasText: "For-Each" }).click();
  await expect(page.getByRole("group", { name: "For-Each body" })).toContainText("2 of 20 nodes");
});
