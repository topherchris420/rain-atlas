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
      const save = async (id, name) => {
        const pending = page.waitForEvent("download");
        await page.click(id);
        const download = await pending;
        assert.equal(download.suggestedFilename(), name);
        return fs.readFile(await download.path());
      };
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
      await page.goto(file("pair/review/index.html"));
      assert.deepEqual(await page.locator(".changes dd").allTextContents(), ["2", "2", "2", "6"]);
      await fits();
      await page.goto(file("desk.html"));
      await page.waitForSelector("#results");
      await fits();
      assert.equal(await text("#status"), "Hold");
      assert.equal(await text("#score"), "8 of 12 matched");
      assert.equal(await page.locator("#rows tr").count(), 2);
      assert.match(await text("#rows"), /ticket-05/);
      assert.match(await text("#rows"), /ticket-07/);
      await page.click("#movements .fixed");
      assert.match(await text("#rows"), /ticket-02/);
      await page.click("#movements .persistent");
      assert.match(await text("#rows"), /ticket-09/);
      const changes = await fs.readFile(path.join(root,"pair/private/changes.csv"));
      assert.deepEqual(await save("#saveChanges","changes.csv"), changes);
      await page.click("#before");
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
      const candidate = path.join(root, "pair/private/candidate/private/input.csv");
      await page.setInputFiles("#responses", candidate);
      await page.setInputFiles("#previous", privateFile("input.csv"));
      await page.click("#run");
      await page.waitForSelector("#movements");
      assert.deepEqual(await save("#saveChanges","changes.csv"), changes);
      await page.fill("#search","private-search");
      const summary = (await save("#share","audit-summary.html")).toString();
      assert.doesNotMatch(summary, /private-search|ticket-|input\.csv|reference\.csv|bulletin-|send_update|<script/i);
      assert.match(summary, /Hold · 8 of 12 matched/);
      const output = "snapshot-" + width + ".html";
      await fs.writeFile(path.join(root,output), summary);
      await page.click("#removePrevious");
      assert.equal(await visible("#results"), false);
      await page.click("#run");
      await page.waitForSelector("#results");
      assert.equal(await visible("#movements"), false);
      await page.setInputFiles("#previous", privateFile("input.csv"));
      await page.setInputFiles("#responses", {
        name: "bad.csv", mimeType: "text/csv", buffer: Buffer.from("case_id,action,evidence_id\nunseen,escalate,\n"),
      });
      assert.equal(await visible("#results"), false);
      await page.click("#run");
      await page.waitForSelector("#error");
      assert.equal(await visible("#results"), false);
      await page.click("#reset");
      assert.equal(await page.evaluate(() =>
        Array.from(document.querySelectorAll("input[type=file]")).reduce((n,x) => n+x.files.length, 0)), 0);
      assert.equal(await text("#rows"), "");
      assert.equal(await text("#score"), "");
      assert.equal(await visible("#error"), false);
      await page.goto(file(output));
      assert.equal(await page.locator("tbody tr").count(), 6);
      assert.equal(await page.evaluate(() => getComputedStyle(document.querySelector("dl")).display), "grid");
      await fits();
      await page.goto(file("queue/queue.html"));
      assert.equal(await text("#blocked"),"5");
      assert.equal(await text("#deferred"),"3");
      await page.click("#accept");
      await page.click("#next");
      await page.click("#reject");
      assert.equal(await text("#accepted"),"1");
      assert.equal(await text("#rejected"),"1");
      const votes = await save("#download","operator-choices.json");
      const record = JSON.parse(votes);
      assert.deepEqual(record.decisions.map(r => r.decision),["accept","reject","defer"]);
      const downloadPath = path.join(root,"choices-"+width+".json");
      await fs.writeFile(downloadPath,votes);
      await page.click("#blockedOnly");
      assert.equal(await visible("#actions"),false);
      assert.match(await text("#problems"),/escalation/);
      await page.fill("#search","ticket-03");
      assert.match(await text("#problems"),/last valid date/);
      await fits();
      await page.fill("#search","no-results");
      assert.equal(await visible("#empty"),true);
      await page.reload();
      assert.equal(await text("#accepted"),"0");
      await page.setInputFiles("#restore",downloadPath);
      await page.waitForFunction(()=>document.getElementById("accepted").textContent==="1");
      record.decisions[0].request_id="update-02";
      await page.setInputFiles("#restore",{
        name:"blocked.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify(record)),
      });
      await page.waitForSelector("#alert");
      assert.equal(await text("#accepted"),"1");
      assert.deepEqual(await save("#download","operator-choices.json"),votes);
      await fits();
      await page.close();
    }
    assert.deepEqual(problems, []);
  } finally {
    await browser.close();
  }
}

check(path.resolve(process.argv[2])).catch(error => { console.error(error); process.exitCode = 1; });
