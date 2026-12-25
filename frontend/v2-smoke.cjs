// Run only against a disposable v2 test release with three robotics advisors and AI disabled or the isolated offline_server.py fixture.
const assert = require("node:assert/strict");
const { chromium } = require("playwright-core");
const fixturePage = require("./fixture-page.cjs");

async function run() {
  const localAI = process.env.JL_LOCAL_MODEL === "1";
  const url = new URL(process.env.JL_TEST_URL);
  assert.equal(url.hostname, "127.0.0.1");
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  try {
    const p = await browser.newPage();
    await fixturePage(p, url);
    p.setDefaultTimeout(4500);
    const errors = [],
      calls = [];
    p.on("pageerror", (error) => errors.push(error.message));
    p.on("request", (req) => {
      if (req.method() === "POST") calls.push(new URL(req.url()).pathname);
    });
    p.on("dialog", (d) => d.accept(d.type() === "prompt" ? "研究组" : ""));
    const el = (s) => p.locator(s);
    await p.goto(url.href);
    await el(".v2-row").first().waitFor();
    assert.equal(await el("#navigation a").count(), 2);
    assert.equal(await el('[data-action="write"]').count(), 0);
    const usage = await (await p.request.get(url + "api/v2/usage")).json();
    assert.equal(usage.data.aiEnabled, localAI);
    // Only the CS fixture has a semantic index.
    const cs = el('[data-form="discipline"][value="cs"]');
    if (await cs.count()) await cs.check();
    await el('[data-form="ai"]').check();
    await el("#v2-search .primary:enabled").waitFor();
    await el("[data-add-filter]").selectOption("direction");
    await el('[data-form="direction"]').fill("robotics");
    await el("#v2-search .primary").click();
    await el(".v2-score").first().waitFor();
    if (localAI) assert.match(await el(".v2-score").first().textContent(), /共同方向为机器人研究/);
    await el('[data-form="preset"]').selectOption("research");
    await Promise.all([
      p.waitForResponse((res) => res.url().endsWith("/matches/reorder")),
      el('[data-do="reorder"]').click(),
    ]);
    await el('[aria-busy="false"] .v2-row').first().waitFor();
    assert.equal(calls.filter((x) => x === "/api/v2/matches").length, 1);
    for (let i = 0; i < 3; i++) {
      await el('[data-action="save"]').nth(i).click();
      await el('.folder-form [type="submit"]').click();
    }
    await el('[href="#saved"]').click();
    await el("[data-pick]").first().waitFor();
    await el("[data-pick]").first().check();
    await el('[data-do="add"]').click();
    await el('.folder-form input[name="folder"]').fill("研究组");
    await el(".folder-form .primary").click();
    await el('.folder-list [data-val="*"]').click();
    await el("[data-pick]").nth(2).waitFor();
    await el("[data-pick]").nth(1).check();
    await el("[data-pick]").nth(2).check();
    await el("#v2-experience").fill("Synthetic research");
    await el('[data-do="generate"]').click();
    await el('[data-do="edit"]').nth(2).waitFor();
    assert.equal(calls.filter((x) => x === "/api/v2/drafts").length, 3);
    await el('[data-do="edit"]').first().click();
    assert.match(await el("#draft-body").inputValue(), /Synthetic research/);
    if (localAI) {
      assert.match(await el("#draft-body").inputValue(), /via local model/);
      const after = await (await p.request.get(url + "api/v2/usage")).json();
      assert.equal(usage.data.remaining - after.data.remaining, 4);
    }
    await p.keyboard.press("Escape");
    for (const width of [390, 1280]) {
      await p.setViewportSize({ width, height: 900 });
      assert.ok(
        await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
        "overflow " + width,
      );
    }
    assert.deepEqual(errors, []);
    console.log("v2 browser smoke passed", calls);
  } finally {
    await browser.close();
  }
}
run().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
