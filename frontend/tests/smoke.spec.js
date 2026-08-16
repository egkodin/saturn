import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";


async function expectAccessible(page) {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
    .options({ rules: { "target-size": { enabled: true } } })
    .analyze();
  expect(results.violations, JSON.stringify(results.violations, null, 2)).toEqual([]);
}


test("landing and authentication are keyboard-accessible", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expectAccessible(page);

  await page.goto("/login");
  await page.keyboard.press("Tab");
  await expect(page.locator(":focus")).toBeVisible();
  await expectAccessible(page);

  await page.goto("/register");
  await expect(page.getByLabel("Имя пользователя")).toBeVisible();
  await expectAccessible(page);
});


test("authenticated feed, chat and editor smoke", async ({ page }) => {
  const suffix = `${Date.now()}${Math.floor(Math.random() * 1000)}`;
  await page.goto("/register");
  await page.getByLabel("Имя пользователя").fill(`e2e_${suffix}`);
  await page.getByLabel("Отображаемое имя").fill("E2E Writer");
  await page.getByLabel("Email").fill(`e2e-${suffix}@example.com`);
  await page.getByLabel("Пароль").fill("password123");
  await page.getByRole("button", { name: "Войти в орбиту" }).click();
  await page.waitForURL("**/feed");
  await expect(page.getByText("Новый пост")).toBeVisible();
  await expectAccessible(page);

  await page.goto("/chat");
  await page.getByRole("button", { name: "+ Новая комната" }).click();
  await expect(page.getByRole("dialog", { name: "Создать комнату" })).toBeVisible();
  await page.getByLabel("Название").fill("E2E room");
  await page.getByRole("button", { name: "Создать", exact: true }).click();
  await expect(page.getByText("E2E room").first()).toBeVisible();
  await expectAccessible(page);

  await page.goto("/editor");
  await page.getByRole("button", { name: "+ Новая сессия" }).click();
  await page.getByLabel("Название документа").fill("E2E document");
  await page.getByLabel("Содержимое документа").fill("Accessible collaborative text.");
  await expect(page.getByRole("status")).toContainText(/Сохранено|несохранённые|Сохраняем/);
  await expectAccessible(page);
});


test("admin dashboard smoke", async ({ page }) => {
  const username = process.env.E2E_ADMIN_USERNAME;
  const password = process.env.E2E_ADMIN_PASSWORD;
  test.skip(!username || !password, "E2E admin credentials are not configured");

  await page.goto("/login");
  await page.getByLabel("Имя пользователя").fill(username);
  await page.getByLabel("Пароль").fill(password);
  await page.getByRole("button", { name: "Войти" }).click();
  await page.waitForURL("**/feed");
  await page.goto("/admin");
  await expect(page.getByRole("heading", { name: "Админ-панель" })).toBeVisible();
  await expect(page.getByLabel("Поиск пользователей")).toBeVisible();
  await expectAccessible(page);
});
