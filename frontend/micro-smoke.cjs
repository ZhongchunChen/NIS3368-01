// Local test server only. Uses database.test_micro.fixture and an isolated Redis.
const assert = require("node:assert/strict");
const { join } = require("node:path");
const { chromium } = require("playwright-core");

async function run() {
  const url = new URL(process.env.JL_TEST_URL);
  assert.equal(url.hostname, "127.0.0.1");
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  try {
    const p = await browser.newPage();
    p.setDefaultTimeout(5000);
    const errors = [];
    p.on("pageerror", (err) => errors.push(err.message));
    p.on("dialog", (d) => d.accept());
    await p.route("**/*", async (route) => {
      const req = new URL(route.request().url());
      if (req.origin !== url.origin) return route.abort();
      if (req.pathname.startsWith("/api/")) return route.continue();
      if (!["/", "/app.css", "/api-client.js", "/workspace.js", "/app.js"].includes(req.pathname)) return route.abort();
      return route.fulfill({path:join(__dirname,"public",req.pathname === "/" ? "index.html" : req.pathname)});
    });
    const el = (key) => p.locator(key);
    await p.goto(url.href);
    await el(".v2-row").first().waitFor();
    const disc = (id) => el('[data-form="discipline"][value="'+id+'"]');
    if (await disc("cs").count()) {
      await disc("microelectronics").check();
      await disc("cs").uncheck();
    }
    await el("[data-add-filter]").selectOption("requiredTopics");
    await el('[data-form="requiredTopics"][value="eda"]').check();
    await el('[data-form="ai"]').check();
    await el("[data-add-filter]").selectOption("topics");
    await el('[data-form="topics"][value="analog"]').check();
    await el('[data-weight="0"]').fill("0");
    await el("#v2-search .primary").click();
    await el(".v2-score").first().waitFor();
    assert.match(await el(".v2-score").first().textContent(), /100.0 分/);
    assert.equal(await p.getByText(/院校排名/).count(),0);
    await Promise.all([p.waitForResponse((r) => r.url().endsWith("/matches/reorder") && r.ok()), el('[data-do="reorder"]').click()]);
    await el('[aria-busy="false"] [data-action="save"]').first().click();
    await el('.folder-form [type="submit"]').click();
    await el('[href="#saved"]').click();
    await el('[data-pick^="microelectronics__"]').first().check();
    await el("#v2-experience").fill("Circuit design");
    await el('[data-do="generate"]').click();
    await el('[data-do="edit"]').first().waitFor();
    assert.deepEqual(errors, []);
    console.log("Microelectronics browse, scoring, reorder, favorite and draft passed");
  } finally { await browser.close(); }
}
run().catch((err) => { console.error(err); process.exitCode = 1; });
