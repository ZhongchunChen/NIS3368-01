// Chromium contract test. All network requests are fulfilled from local fixtures.
const assert = require("node:assert/strict");
const { join } = require("node:path");
const { test } = require("node:test");
const { chromium } = require("playwright-core");

test("偏好只在可用范围生效，重排失败保留原匹配", async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(4000);
    const errors = [], calls = [], browse = [];
    page.on("pageerror", (e) => errors.push(e.message));
    const subject = { id: "cs", name: "计算机", schools: { s: "示例学院" }, fields: [],
      common: ["school", "semantic"], presets: { balanced: [55, 15, 10, 10, 10], research: [80, 5, 5, 5, 5] } };
    const rows = { items: [], total: 0, page: 1, pageSize: 30, releaseId: "r1" };
    let fail = true;
    await page.route("**/*", async (route) => {
      const request = route.request(), path = new URL(request.url()).pathname;
      if (["/", "/app.css", "/api-client.js", "/workspace.js", "/app.js"].includes(path))
        return route.fulfill({ path: join(__dirname, "public", path === "/" ? "index.html" : path) });
      const ok = (data) => route.fulfill({ json: { data } });
      if (path === "/api/v2/disciplines") return ok({ releaseId: "r1", snapshotDate: "2026-12-07",
        items: [subject, { ...subject, id: "history", name: "历史" },
          { ...subject, id: "math", name: "数学", metrics: ["semantic", "program", "activity", "school"],
            presets: {balanced: [55, 20, 15, 10]} },
          { ...subject, id:"microelectronics", name:"微电子", fields:["analog","eda"],
            topicNames:{analog:"模拟电路",eda:"芯片验证"}, hasSchoolRank:false,hasComparableCitations:false,
            metrics:["semantic","admission","activity","citations","school","topic"],
            presets:{balanced:[40,10,15,5,5,25]} },
          { ...subject, id:"bio", name:"生物学", hasSchoolRank:false, hasPublicationActivity:false,
            bioFacets:{model_organisms:["小鼠"]}, metrics:["semantic","admission","school","bioFacet"],
            presets:{balanced:[50,10,15,25],facet:[35,5,10,50]} }] });
      if (path === "/api/v2/usage") return ok({ remaining: 3, limit: 3, ipMasked: "127.0.0.0/24" });
      if (path === "/api/v2/advisors") {
        browse.push(new URL(request.url()).searchParams);
        return ok(rows);
      }
      if (request.method() !== "POST") return route.abort();
      const body = request.postDataJSON();
      calls.push({ path, body });
      if (path.endsWith("/reorder") && fail) {
        fail = false;
        return route.fulfill({ status: 503, json: { error: { message: "临时不可用" } } });
      }
      return ok({ ...rows, matchId: "example", mode: body.weights.semantic ? "semantic" : "structured",
        filteredTotal: 300, candidateCount: 100, evaluatedTotal: 100 });
    });
    await page.goto("http://127.0.0.1/#match");
    const el = (key) => page.locator('[data-form="' + key + '"]');
    const weight = (i, n) => page.locator('[data-weight="' + i + '"]').evaluate((input, value) => {
      input.value = value;
      input.dispatchEvent(new Event("input", { bubbles: true }));
    }, n);
    const primary = page.locator("#v2-search .primary");
    const reorder = page.locator('[data-do="reorder"]');
    const hint = page.locator("#v2-weight-hint");
    await page.locator("#v2-search .primary:enabled").waitFor();
    assert.equal(await page.locator('[data-form="discipline"]:checked').count(), 0);
    assert.equal(browse[0].get("sort"), "name");
    assert.deepEqual(browse[0].getAll("discipline"), []);
    await el("discipline").first().check();
    await page.locator("#v2-search .primary:enabled").waitFor();
    await el("direction").fill("robotics");
    await el("first").selectOption("s");
    await weight(4, 90);
    assert.match(await hint.textContent(), /指定院校/);
    await primary.click();
    await page.locator('[data-do="reorder"]:enabled').waitFor();
    assert.equal(calls[0].body.releaseId, "r1");
    assert.deepEqual(calls[0].body.filters.schoolKeys, []);
    assert.deepEqual(calls[0].body.preferences.firstSchools, ["s"]);
    await weight(0, 0);
    assert.ok(await reorder.isDisabled());
    assert.match(await hint.textContent(), /候选范围/);
    await weight(0, 55);
    await reorder.click();
    await page.getByText("临时不可用", { exact: true }).waitFor();
    await reorder.click();
    await page.locator('[data-do="reorder"]:enabled').waitFor();
    assert.deepEqual(calls.map((x) => x.path), ["/api/v2/matches", "/api/v2/matches/reorder", "/api/v2/matches/reorder"]);
    await el("discipline").nth(1).check();
    await page.locator("#v2-search .primary:enabled").waitFor();
    assert.ok(await page.locator('[data-weight="2"]').isDisabled());
    await weight(0, 0);
    assert.ok(await primary.isDisabled());
    await el("discipline").nth(2).check();
    await el("discipline").nth(0).uncheck();
    await el("discipline").nth(1).uncheck();
    await el("track").selectOption("applied");
    await el("mathDegree").selectOption("ms");
    await el("delivery").selectOption("online");
    assert.equal(await el("year").count(), 0);
    await primary.click();
    await page.locator('[data-do="reorder"]:enabled').waitFor();
    assert.deepEqual(calls.at(-1).body.preferences.math, {track:"applied", degree:"ms", delivery:"online"});
    assert.deepEqual(calls.at(-1).body.weights, {semantic:55, program:20, activity:15, school:10});
    await el("discipline").nth(3).check();
    await el("discipline").nth(2).uncheck();
    await el("requiredTopics").nth(0).check();
    await el("topics").nth(0).check();
    await el("topics").nth(1).check();
    assert.equal(await page.getByText(/院校排名/).count(), 0);
    assert.ok(await page.locator('[data-weight="3"]').isDisabled());
    await primary.click();
    await page.locator('[data-do="reorder"]:enabled').waitFor();
    assert.deepEqual(calls.at(-1).body.preferences.topics, ["analog", "eda"]);
    assert.deepEqual(calls.at(-1).body.filters.fieldCodes, ["analog"]);
    assert.equal(calls.at(-1).body.weights.topic, 25);
    assert.equal(calls.at(-1).body.weights.citations, 0);
    await el("topics").nth(0).uncheck();
    assert.ok(await reorder.isDisabled());
    await el("discipline").nth(4).check();
    await el("discipline").nth(3).uncheck();
    await el("modelOrganisms").selectOption("小鼠");
    await el("preset").selectOption("facet");
    await primary.click();
    await page.locator('[data-do="reorder"]:enabled').waitFor();
    assert.deepEqual(calls.at(-1).body.preferences.bio, {modelOrganisms:["小鼠"]});
    assert.equal(calls.at(-1).body.weights.bioFacet, 50);
    await page.locator('[data-do="reset"]').click();
    await page.locator('[aria-busy="false"]').first().waitFor();
    assert.deepEqual(browse.at(-1).getAll("discipline"), []);
    assert.equal(browse.at(-1).get("sort"), "name");
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
});

test("离线演示与本地联调共用双导航，套磁信只能从收藏起草", async () => {
  const { createServer } = require("node:http");
  const { once } = require("node:events");
  const { pathToFileURL } = require("node:url");
  const { createHandler } = require("./server.cjs");
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  let handler;
  const server = createServer((req, res) => handler(req, res));
  try {
    server.listen(0, "127.0.0.1");
    await once(server, "listening");
    const { port } = server.address();
    handler = createHandler({ port });
    for (const url of [pathToFileURL(join(__dirname, "demo.html")).href, "http://127.0.0.1:" + port]) {
      const page = await browser.newPage();
      const errors = [];
      page.on("pageerror", error => errors.push(error.message));
      page.on("dialog", dialog => dialog.accept());
      page.setDefaultTimeout(4000);
      await page.goto(url);
      await page.locator(".advisor-row").first().waitFor();
      assert.deepEqual(await page.locator("#navigation a").allTextContents(), ["导师信息", "我的收藏"]);
      await page.locator(".name-button").first().click();
      assert.equal(await page.locator('[data-action="write"]').count(), 0);
      await page.locator('.drawer [data-action="save"]').click();
      await page.locator('.folder-form [type="submit"]').click();
      await page.locator('[data-action="close-panel"]').click();
      await page.locator('a[href="#saved"]').click();
      await page.locator("[data-pick]").check();
      await page.locator("#v2-experience").fill("A < B & C > D");
      await page.locator('[data-do="generate"]').click();
      await page.locator('[data-do="edit"]').click();
      assert.match(await page.locator("#draft-body").inputValue(), /A < B & C > D/);
      assert.deepEqual(errors, []);
      await page.close();
    }
  } finally {
    server.closeAllConnections();
    server.close();
    await browser.close();
  }
});

test("空目录可重试，重试后按旧链接打开收藏且不请求旧页面接口", async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(4000);
    const paths = [];
    let attempts = 0;
    await page.route("**/*", route => {
      const path = new URL(route.request().url()).pathname;
      if (["/", "/app.css", "/api-client.js", "/workspace.js", "/app.js"].includes(path))
        return route.fulfill({ path: join(__dirname, "public", path === "/" ? "index.html" : path) });
      paths.push(path);
      if (path === "/api/v2/disciplines") return route.fulfill({ json: { data: {
        items: ++attempts === 1 ? [] : [{ id: "cs", schools: {}, fields: [], presets: { balanced: [55,15,10,10,10] } }]
      } } });
      if (path === "/api/v2/usage") return route.fulfill({ json: { data: { remaining: 3, limit: 3 } } });
      return route.abort();
    });
    await page.goto("http://127.0.0.1/#draft");
    await page.getByRole("alert").waitFor();
    await page.getByRole("button", { name: "重试" }).click();
    await page.locator('a[href="#saved"][aria-current="page"]').waitFor();
    assert.equal(attempts, 2);
    assert.ok(!paths.some(path => path.startsWith("/api/v1/")));
  } finally {
    await browser.close();
  }
});

test("多选收藏、分组管理和取消收藏互相独立", async () => {
  const { pathToFileURL } = require("node:url");
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
    page.setDefaultTimeout(4000);
    const el = s => page.locator(s);
    const folder = key => el(`[data-do="folder"][data-val="${key}"]`);
    const save = () => el(".folder-form .primary").click();
    const bookmark = () => el('.advisor-row [data-action="save"]').first().click();
    await page.goto(pathToFileURL(join(__dirname, "demo.html")).href);
    await bookmark();
    assert.ok(await el(".folder-choices input").first().isChecked());
    for (const name of ["重点联系", "第二组 & <研究>"]) {
      await el("[name=newFolder]").fill(name);
      await el("[data-create]").click();
    }
    await save();
    await el('.advisor-row [data-action="save"]').nth(1).click();
    await save();
    await el('#navigation [href="#saved"]').click();
    await page.reload();
    await folder("重点联系").click();
    await el('[aria-busy="false"] [data-pick]').waitFor();
    assert.equal(await el("[data-pick]").count(), 1);
    await bookmark();
    assert.equal(await el(".folder-choices input:checked").count(), 3);
    await el('.folder-choices input[value="重点联系"]').uncheck();
    await page.keyboard.press("Escape");
    await bookmark();
    assert.ok(await el('.folder-choices input[value="重点联系"]').isChecked());
    await el('.folder-choices input[value="重点联系"]').uncheck();
    await save();
    await page.getByText("重点联系 · 0 位导师").waitFor();
    await folder("第二组 & <研究>").click();
    await el("[data-do=rename]").click();
    await el(".folder-form [name=folder]").fill("新名称");
    await save();
    await folder("新名称").waitFor();
    await el("[data-do=delete]").click();
    await save();
    await folder("*").click();
    await page.getByText("未分组 · 2 位导师").waitFor();
    await el("[data-pick]").first().check();
    await folder("重点联系").click();
    await el("[data-do=join]").click();
    await page.getByText("重点联系 · 1 位导师").waitFor();
    assert.ok(await el("[data-pick]").isChecked());
    await el("[data-do=leave]").click();
    await page.getByText("重点联系 · 0 位导师").waitFor();
    await folder("*").click();
    await page.getByText("未分组 · 2 位导师").waitFor();
    assert.equal(await el("[data-pick]:checked").count(), 1);
    await bookmark();
    await el("[data-unsave]").click();
    await page.getByText("未分组 · 1 位导师").waitFor();
    assert.equal(await el(".folder-list").count(), 1);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  } finally {
    await browser.close();
  }
});

test("账户信息页显示登录资料、用量与本机统计，退出后不再展示个人数据", async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(4000);
    let remaining = 4;
    await page.addInitScript(() => {
      sessionStorage.setItem("jiaoliu-access-token", "example");
      localStorage.setItem("jiaoliu:v2:u1", JSON.stringify({ ids: ["cs__a"], groups: [["目标", ["cs__a"]]] }));
    });
    await page.route("**/*", route => {
      const req = route.request(), path = new URL(req.url()).pathname;
      const ok = data => route.fulfill({ json: { data } });
      if (["/", "/app.css", "/api-client.js", "/workspace.js", "/app.js"].includes(path))
        return route.fulfill({ path: join(__dirname, "public", path === "/" ? "index.html" : path) });
      if (path === "/api/v2/disciplines") return ok({ items: [
        { id: "cs", fields: [], schools: {}, presets: { balanced: [55, 15, 10, 10, 10] } }
      ] });
      if (path === "/api/v2/advisors") return ok({items: [], total: 0, page: 1, pageSize: 30});
      if (path === "/api/v1/users/me") return ok({publicId:"u1", nickname:"小林 <L>", email:"lin@example.edu",
        isEduVerified:true, createdAt:"2026-11-01T08:00:00+08:00", lastLoginAt:"2026-12-21T09:00:00+08:00"});
      if (path === "/api/v2/usage" || path.endsWith("/quota"))
        return ok({remaining, limit: 5, quotaScope: req.headers().authorization ? "account" : "ip", ipMasked: "127.0.0.0/24"});
      if (path.endsWith("/logout")) return ok({loggedOut:true});
      return route.abort();
    });
    await page.goto("http://127.0.0.1/");
    await page.locator('[href="#profile"]').click();
    assert.equal(new URL(page.url()).hash, "#profile");
    await page.getByRole("heading", {name:"账户信息"}).waitFor();
    const profile = page.locator(".profile-page");
    assert.match(await profile.textContent(), /小林 <L>/);
    assert.match(await profile.textContent(), /已认证/);
    assert.match(await profile.textContent(), /1 位收藏导师/);
    remaining = 2;
    await page.locator("[data-action=refresh-quota]").click();
    await page.locator("progress[value='2']").waitFor();
    await page.setViewportSize({width: 320, height: 700});
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await page.locator("[data-action=logout]").click();
    await page.getByText("尚未登录").waitFor();
    assert.doesNotMatch(await profile.textContent(), /lin@example|小林/);
    assert.match(await profile.textContent(), /0 位收藏导师/);
  } finally {
    await browser.close();
  }
});
