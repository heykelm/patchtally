import { chromium } from "playwright-core";
import { readFileSync } from "node:fs";
const browser = await chromium.launch({ channel: "chrome" });
const page = await browser.newPage();
for (const n of [192, 512]) {
  await page.setViewportSize({ width: n, height: n });
  await page.setContent(
    "<style>body{margin:0}</style>" + readFileSync("public/mark.svg", "utf8"),
  );
  await page.screenshot({
    path: "public/icon-" + n + ".png",
    omitBackground: true,
  });
}
await browser.close();
