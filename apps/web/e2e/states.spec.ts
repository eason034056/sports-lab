import { expect, test, type Route } from "@playwright/test";

import { expectAccessible, openPage } from "./board";

const PROBLEMS = {
  "not-posted": {
    title: "Tonight's board isn't up yet",
    answer: (route: Route) => route.fulfill({ status: 403 }),
  },
  unreachable: {
    title: "The board didn't load",
    answer: (route: Route) => route.abort("internetdisconnected"),
  },
  invalid: {
    title: "We can't read tonight's board",
    answer: (route: Route) => route.fulfill({ body: "<html>not json</html>" }),
  },
};

for (const [name, { title, answer }] of Object.entries(PROBLEMS)) {
  test(`tells visitors when the board is ${name}`, async ({ page }) => {
    await page.route("**/data/v1/public/**", answer);
    await openPage(page, "/");
    await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
    await expectAccessible(page);
    await expect(page).toHaveScreenshot(`state-${name}.png`);
  });
}
