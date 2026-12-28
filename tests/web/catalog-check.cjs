// Exercise the real local file. Python also verifies the output of each download.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

async function test(root, engine) {
  const browser = await require("playwright")[engine].launch();
  const errors = [];
  try {
    for (const width of [1280, 390, 320]) {
      const page = await browser.newPage({ viewport: {width, height:940}, acceptDownloads:true });
      page.setDefaultTimeout(15000);
      page.on("request", r => { if (!r.url().startsWith("file:")) errors.push(r.url()); });
      page.on("console", m => { if (m.type() === "error") errors.push(m.text()); });
      page.on("pageerror", e => errors.push(e.message));
      const text = id => page.locator("#" + id).textContent();
      const save = async (id, expected) => {
        const pending = page.waitForEvent("download");
        await page.click("#" + id);
        const file = await pending;
        assert.equal(file.suggestedFilename(), expected);
        const data = await fs.readFile(await file.path());
        assert.deepEqual(data, await fs.readFile(path.join(root, expected)));
      };
      const upload = async (id, data) => page.setInputFiles("#" + id, {
        name:"operator-private.csv", mimeType:"text/csv", buffer:Buffer.from(data),
      });
      const fits = async () => assert(await page.evaluate(() =>
        document.documentElement.scrollWidth <= innerWidth && document.styleSheets[0].cssRules.length > 10));
      await page.goto(pathToFileURL(path.join(root, "catalog.html")).href);
      await page.waitForSelector("#list button");
      assert.equal(await text("lost"), "8 lost");
      assert.equal(await text("gained"), "7 gained");
      await fits();
      await page.click("#next");
      assert.match(await text("range"), /7–12/);
      await page.click("#prev");
      await page.click("#replaced");
      assert.equal(await text("current"), "status-06");
      assert.equal(await text("later"), "status-07");
      assert.equal(await text("interrupted"),"4 interrupted");
      await page.click("#interrupted");
      assert.equal(await text("range"), "1–4 of 4");
      assert.match(await text("list"), /Jan 20 · Gap/);
      assert.match(await text("list"), /Jan 17 · Conflict/);
      assert.match(await text("inspection"), /2026-01-20 · No active source/);
      assert.match(await text("records"),/Expired/);
      assert.match(await text("records"),/Upcoming/);
      assert.equal(await page.locator("#days button").count(),8);
      await page.click('#days button[value="2026-01-21"]');
      assert.equal(await text("inspection"), "2026-01-21 · One match · status-07");
      assert.match(await text("records"),/Current/);
      await page.click('#list button[value="case-021"]');
      assert.equal(await text("inspection"), "2026-01-17 · Conflict");
      assert.equal(await page.locator("#days .issue").count(),2);
      await page.click('#days button[value="2026-01-19"]');
      assert.equal(await text("inspection"), "2026-01-19 · One match · renewal-4");
      assert.equal(await text("unique b"), "12");
      await fits();
      await page.click("#multiple");
      assert.equal(await text("current"), "Conflict");
      assert.equal(await text("later"), "track-34");
      await page.fill("#find", "unknown");
      assert(await page.locator("#empty").isVisible());
      await page.click("#all");
      await page.fill("#day", "2026-01-22");
      assert(await page.locator("#export").isDisabled());
      await page.click("#apply");
      assert.equal(await text("unique b"), "11");
      await page.click("#resetDate");
      assert.equal(await text("unique b"), "12");
      await page.click("#import");
      await save("sampleTickets","tickets.csv");
      await save("sampleBulletins","bulletins.csv");
      const bad = "case_id,topic,state,recipient\n1,topic,open,private-value\n";
      await upload("tickets", bad);
      await page.setInputFiles("#bulletins", path.join(root,"bulletins.csv"));
      await page.fill("#asof", "2026-01-15");
      await page.click("#run");
      await page.waitForSelector("#error");
      assert.doesNotMatch(await text("error"), /operator-private|private-value/);
      assert.equal(await text("origin"),"Fictional example");
      await page.setInputFiles("#tickets", path.join(root,"tickets.csv"));
      await page.click("#run");
      await page.waitForSelector("#files", {state:"hidden"});
      assert.equal(await text("origin"), "Imported CSVs");
      await page.click("#restricted");
      await page.click("#export");
      for (const [id, name] of [["cases","cases.csv"],["routes","routes.csv"],
                                ["changes","changes.csv"],["daily","daily.csv"],["totals","coverage.json"]]) await save(id,name);
      await page.click("#done");
      if (width === 320) {
        const long = "x".repeat(64);
        await page.click("#import");
        await upload("tickets","case_id,topic,state\n" + long + "," + long + ",open\n");
        await upload("bulletins","evidence_id,topic,status,valid_from,valid_through\n" +
          Array.from({length:2048}, (_,i) => "ref-"+i+","+long+",approved,2026-01-01,2026-01-31\n").join(""));
        await page.fill("#asof", "2026-01-15");
        await page.click("#run");
        await page.waitForSelector("#files", {state:"hidden"});
        assert.equal(await text("sourceCount"), "2048 bulletins");
        assert.equal(await text("current"), "Conflict");
        await page.click("#nextSource");
        assert.match(await text("records"), /ref-4/);
        await page.click("#previousSource");
        await fits();
      }
      await page.click("#clear");
      assert.equal(await text("origin"),"Fictional example");
      assert.equal(await page.locator("#tickets").inputValue(),"");
      assert.equal(await page.locator("#bulletins").inputValue(),"");
      assert.doesNotMatch(await page.locator("body").innerText(), /xxxxxxxx|private-value|operator-private/);
      await fits();
      await page.close();
    }
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
}
test(path.resolve(process.argv[2]), process.argv[3] || "chromium")
  .catch(e => { console.error(e.stack); process.exitCode = 1; });
