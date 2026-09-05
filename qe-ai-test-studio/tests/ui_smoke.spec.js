import { test, expect } from "@playwright/test";

test.describe("QE AI Test Automation Studio", () => {
  test("loads the offline workspace and exposes primary navigation", async ({ page }) => {
    await page.goto("/");
    await expect(page).toHaveTitle(/QE|Test Automation|Studio/i);

    await expect(page.getByText(/offline|demo/i).first()).toBeVisible();
    const navigation = page.locator("nav, aside");
    await expect(navigation).toBeVisible();

    for (const label of [
      "AI Studio",
      "Projects",
      "Requirements",
      "Knowledge Base",
      "Scenarios",
      "Test Cases",
      "Automation",
      "Executions",
      "Healing",
      "Evaluation",
      "Analytics",
      "Settings",
    ]) {
      await expect(page.getByText(label, { exact: true })).toBeVisible();
    }
  });

  test("renders activity and supports project workspace interaction", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByText(/activity/i).first()).toBeVisible();

    const projectControl = page.getByRole("button", { name: /project|workspace|select/i }).first();
    if (await projectControl.count()) {
      await projectControl.click();
    }

    const projectInput = page.getByRole("textbox", { name: /project|workspace|search/i }).first();
    if (await projectInput.count()) {
      await projectInput.fill("demo");
      await expect(projectInput).toHaveValue("demo");
    } else {
      const interactive = page.locator("button, a, input").filter({ hasText: /project|workspace/i }).first();
      if (await interactive.count()) {
        await interactive.click();
      }
    }

    const activity = page.locator("[data-testid='activity-panel'], .activity-panel, [aria-label*='Activity']");
    await expect(activity.first()).toBeVisible();
  });
});