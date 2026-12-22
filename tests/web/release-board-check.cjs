"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { chromium } = require("playwright");

async function check() {
  const browser = await chromium.launch({ executablePath: process.env.ATLAS_CHROMIUM || undefined });
  try {
    for (const width of [1440, 390]) {
      const page = await browser.newPage({ viewport: { width, height: 900 } });
      const errors = [], requests = [];
      page.on("pageerror", error => errors.push(error.message));
      page.on("console", message => {
        if (message.type() === "error") errors.push(message.text());
      });
      page.on("request", request => {
        if (!/^(file|data|blob):/.test(request.url())) requests.push(request.url());
      });
      await page.goto(pathToFileURL(path.resolve(process.argv[2])).href);
      const summary = page.locator(".release-summary");
      assert.match(await summary.innerText(), /Ready in this replay[\s\S]*9 of 9/);
      assert.match(await page.locator("main").innerText(), /6 Lop Nur claims remain uncheckable/);
      await page.getByLabel("Recorded revision").focus();
      await page.keyboard.press("Home");
      await page.keyboard.press("Enter");
      assert.match(await summary.innerText(), /Blocked in this replay[\s\S]*3 of 9/);
      assert.match(await page.locator("#view").innerText(), /Failed · portfolio-claims/);
      assert.equal(await page.evaluate(() => document.activeElement.id), "release-snapshot");
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
      assert.notEqual(await page.evaluate(() => getComputedStyle(document.body).backgroundColor),
        "rgba(0, 0, 0, 0)");
      assert.deepEqual(errors, []);
      assert.deepEqual(requests, []);
      await page.close();
      console.log(`Release replay passed at ${width}px`);
    }
  } finally {
    await browser.close();
  }
}

check().catch(error => { console.error(error); process.exitCode = 1; });
