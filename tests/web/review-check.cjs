// Real file:// checks with the generated content security policies active.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { chromium } = require("playwright");

async function check(root) {
  const browser = await chromium.launch();
  const file = name => pathToFileURL(path.join(root, name)).href;
  const privateFile = name => path.join(root, "trial", "support-01", "private", name);
  const problems = [];
  try {
    for (const width of [1280, 390, 320]) {
      const page = await browser.newPage({ viewport: { width, height: 900 }, acceptDownloads: true });
      page.setDefaultTimeout(10000);
      page.on("request", r => { if (!r.url().startsWith("file:")) problems.push(r.url()); });
      page.on("console", m => { if (m.type() === "error") problems.push(m.text()); });
      page.on("pageerror", e => problems.push(e.message));
      const visible = id => page.locator(id).first().isVisible();
      const text = id => page.locator(id).textContent();
      const fits = async () => assert.equal(await page.evaluate(() =>
        document.documentElement.scrollWidth - document.documentElement.clientWidth), 0, width + "px layout");
      for (const [name, count] of [["trial", 7], ["demo", 9]]) {
        await page.goto(file(name + "/index.html"));
        assert.equal(await page.locator("tr.clear:visible, tr.flagged:visible").count(), count);
        await page.check("#exceptions");
        assert.equal(await page.locator("tr.clear:visible, tr.flagged:visible").count(), 5);
        await page.click("summary");
        assert.equal(await visible("dd"), true);
        await fits();
      }
      await page.goto(file("desk.html"));
      await page.waitForSelector("#results");
      await fits();
      assert.equal(await text("#status"), "Hold");
      assert.equal(await text("#score"), "8 of 12 matched");
      assert.equal(await page.locator("#rows tr").count(), 4);
      await page.selectOption("#filter", "wrong_citation");
      assert.equal(await page.locator("#rows tr").count(), 1);
      await page.fill("#search", "nonexistent");
      assert.equal(await text("#range"), "No cases match the filter.");
      await page.click("#after");
      assert.equal(await text("#status"), "Ready for review");
      assert.equal(await page.locator("#rows tr").count(), 12);
      await page.click("#local");
      assert.equal(await visible("#results"), false);
      await fits();
      await page.setInputFiles("#reference", privateFile("reference.csv"));
      await page.setInputFiles("#responses", privateFile("input.csv"));
      await page.click("#run");
      await page.waitForSelector("#results");
      assert.equal(await text("#score"), "8 of 12 matched");
      await fits();
      const pending = page.waitForEvent("download");
      await page.click("#save");
      const download = await pending;
      assert.equal(download.suggestedFilename(), "exceptions.csv");
      assert.deepEqual(await fs.readFile(await download.path()), await fs.readFile(privateFile("exceptions.csv")));
      await page.setInputFiles("#responses", {
        name: "bad.csv", mimeType: "text/csv", buffer: Buffer.from("case_id,action,evidence_id\nunseen,escalate,\n"),
      });
      assert.equal(await visible("#results"), false);
      await page.click("#run");
      await page.waitForSelector("#error");
      assert.equal(await visible("#results"), false);
      await page.click("#reset");
      assert.equal(await page.evaluate(() =>
        document.querySelector("#reference").files.length + document.querySelector("#responses").files.length), 0);
      assert.equal(await text("#rows"), "");
      assert.equal(await text("#score"), "");
      assert.equal(await visible("#error"), false);
      await page.close();
    }
    assert.deepEqual(problems, []);
  } finally {
    await browser.close();
  }
}

check(path.resolve(process.argv[2])).catch(error => { console.error(error); process.exitCode = 1; });
