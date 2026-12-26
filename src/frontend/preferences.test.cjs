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
      if (["/", "/app.css", "/api-client.js", "/workspace.js", "/app.js", "/assets/logo.svg"].includes(path))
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
        if (browse.at(-1).getAll("discipline").join() === "math") {
          const items = ["openalex_sample", "openalex_query_complete"].map((scope, i) => ({
            appointmentId: "math__" + i, advisor: {name: "导师" + i, school: "示例学院"},
            math: {programName: "数学项目", track: "pure", degree: "phd", delivery: "campus", scope}
          }));
          return ok({...rows, items, total: items.length});
        }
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
    const addFilter = key => page.locator("[data-add-filter]").selectOption(key);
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
    assert.ok(await el("direction").isVisible());
    await el("direction").fill("  ");
    await primary.click();
    assert.equal(calls.length, 0);
    assert.equal(await el("direction").getAttribute("aria-invalid"), "true");
    assert.ok(await el("direction").evaluate(input => document.activeElement === input));
    assert.match(await page.locator("#research-hint").innerText(), /未消耗额度/);
    await page.locator(".research-inputs summary").click();
    await el("summary").fill("robotics");
    assert.equal(await el("direction").getAttribute("aria-invalid"), null);
    assert.doesNotMatch(await hint.textContent(), /请先填写/);
    await el("summary").fill("");
    await el("direction").fill("robotics");
    await addFilter("first");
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
    assert.equal(await el("first").inputValue(), "s");
    await page.getByRole("button", { name: "移除首选院校" }).click();
    assert.equal(await el("first").count(), 0);
    await weight(0, 0);
    assert.ok(await primary.isDisabled());
    await el("discipline").nth(2).check();
    await el("discipline").nth(0).uncheck();
    await el("discipline").nth(1).uncheck();
    await page.locator(".v2-row").nth(1).waitFor();
    for (const meta of await page.locator(".v2-row .v2-meta").allTextContents()) {
      assert.equal(meta.trim(), "Math");
      assert.doesNotMatch(meta, /OpenAlex|样本|已完成查询/);
    }
    await page.locator(".name-button").first().click();
    assert.equal(await page.locator(".drawer").evaluate(el => getComputedStyle(el).position), "fixed");
    assert.match(await page.locator(".drawer").innerText(), /数学项目.*纯数学.*博士.*校内/);
    await page.locator('[data-action="close-panel"]').click();
    await addFilter("track");
    await el("track").selectOption("applied");
    await addFilter("mathDegree");
    await el("mathDegree").selectOption("ms");
    await addFilter("delivery");
    await el("delivery").selectOption("online");
    assert.equal(await el("year").count(), 0);
    await primary.click();
    await page.locator('[data-do="reorder"]:enabled').waitFor();
    assert.deepEqual(calls.at(-1).body.preferences.math, {track:"applied", degree:"ms", delivery:"online"});
    assert.deepEqual(calls.at(-1).body.weights, {semantic:55, program:20, activity:15, school:10});
    await el("discipline").nth(3).check();
    await el("discipline").nth(2).uncheck();
    assert.equal(await el("track").count(), 0);
    assert.equal(await page.locator('[data-add-filter] option[value="track"]').count(), 0);
    await addFilter("requiredTopics");
    await el("requiredTopics").nth(0).check();
    await addFilter("topics");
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
    await addFilter("modelOrganisms");
    await el("modelOrganisms").selectOption("小鼠");
    await el("preset").selectOption("facet");
    assert.match(await el("direction").getAttribute("placeholder"), /生物/);
    await el("direction").fill("");
    await page.locator(".research-inputs summary").click();
    await el("summary").fill("project summary only");
    await primary.click();
    await page.locator('[data-do="reorder"]:enabled').waitFor();
    assert.equal(calls.at(-1).body.direction, "");
    assert.equal(calls.at(-1).body.summary, "project summary only");
    assert.deepEqual(calls.at(-1).body.preferences.bio, {modelOrganisms:["小鼠"]});
    await page.evaluate(() => { location.hash = "#rank"; });
    await page.locator('[data-form="ai"]:not(:checked)').waitFor();
    assert.equal(await el("modelOrganisms").count(), 0);
    assert.equal(await el("direction").count(), 0);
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
    const page = await browser.newPage({ viewport: { width: 375, height: 740 } });
    page.setDefaultTimeout(4000);
    const paths = [];
    let attempts = 0;
    await page.route("**/*", route => {
      if(new URL(route.request().url()).pathname==="/api/v2/health") return route.fulfill({json:{data:{status:"ok"}}});
      const path = new URL(route.request().url()).pathname;
      if (["/", "/app.css", "/api-client.js", "/workspace.js", "/app.js", "/assets/logo.svg"].includes(path))
        return route.fulfill({ path: join(__dirname, "public", path === "/" ? "index.html" : path) });
      paths.push(path);
      if (path === "/api/v2/disciplines") {
        attempts++;
        if (attempts < 3) return route.fulfill({ status: 503, json: { error: attempts === 1
          ? { code: "service_unavailable", message: "no available snapshot" }
          : { code: "no_snapshot", message: "empty" } } });
        return route.fulfill({ json: { data: {
          items: attempts === 3 ? [] : [{ id: "cs", schools: {}, fields: [], presets: { balanced: [55,15,10,10,10] } }]
        } } });
      }
      if (path === "/api/v2/usage") return route.fulfill({ json: { data: { remaining: 3, limit: 3 } } });
      return route.abort();
    });
    await page.goto("http://127.0.0.1/#draft");
    for (let i = 0; i < 3; i++) {
      await page.getByRole("alert").waitFor();
      assert.equal(await page.locator(".missing-page h1").textContent(), "暂无导师数据");
      assert.equal(await page.title(), "暂无导师数据 · 交留");
      assert.equal(await page.evaluate(() => document.body.scrollWidth <= innerWidth), true);
      await page.getByRole("button", { name: "重试" }).click();
    }
    await page.locator('a[href="#saved"][aria-current="page"]').waitFor();
    assert.equal(attempts, 4);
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
    await folder("*").waitFor();
    assert.equal(await folder("").count(), 0);
    await page.getByText("未分组 · 1 位导师").waitFor();
    await folder("重点联系").click();
    await el('[aria-busy="false"] [data-pick]').waitFor();
    assert.equal(await el("[data-pick]").count(), 1);
    await bookmark();
    assert.equal(await el(".folder-choices input:checked").count(), 2);
    assert.equal(await el("[data-ungrouped]").isChecked(), false);
    await el("[data-ungrouped]").check();
    assert.equal(await el('.folder-choices input[name="folder"]:checked').count(), 0);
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
      if(new URL(route.request().url()).pathname==="/api/v2/health") return route.fulfill({json:{data:{status:"ok"}}});
      const req = route.request(), path = new URL(req.url()).pathname;
      const ok = data => route.fulfill({ json: { data } });
      if (["/", "/app.css", "/api-client.js", "/workspace.js", "/app.js", "/assets/logo.svg"].includes(path))
        return route.fulfill({ path: join(__dirname, "public", path === "/" ? "index.html" : path) });
      if (path === "/api/v2/disciplines") return ok({ items: [
        { id: "cs", fields: [], schools: {}, presets: { balanced: [55, 15, 10, 10, 10] } }
      ] });
      if (path === "/api/v2/advisors") return ok({items: [], total: 0, page: 1, pageSize: 30});
      if (path === "/api/v2/users/me") return ok({publicId:"u1", nickname:"小林 <L>", email:"lin@example.edu",
        emailVerifiedAt:"2026-12-01", isEduVerified:true, createdAt:"2026-11-01T08:00:00+08:00", lastLoginAt:"2026-12-21T09:00:00+08:00"});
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

test("页脚信息页独立打开，标题和正文与三个业务页面对齐", async () => {
  const { pathToFileURL } = require("node:url");
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(4000);
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    const url = pathToFileURL(join(__dirname, "demo.html")).href;
    await page.goto(url + "#privacy");
    await page.getByRole("heading", { name: "隐私政策" }).waitFor();
    assert.match(await page.locator(".info-page").innerText(), /外部模型/);
    const footer = page.locator(".site-footer");
    assert.match(await footer.locator("[data-icp]").textContent(), /ICP备案/);
    assert.equal(await footer.locator(".footer-brand a").getAttribute("href"),
      "https://github.com/ZhongchunChen/NIS3368-01");
    for (const width of [1440, 768, 390, 320]) {
      await page.setViewportSize({ width, height: 800 });
      let baseline;
      for (const [hash, title] of Object.entries({
        directory: "导师信息", saved: "我的收藏", profile: "账户信息", terms: "服务条款",
        privacy: "隐私政策", license: "开放源代码协议", about: "关于交留"
      })) {
        await page.locator(`a[href="#${hash}"]`).first().click();
        await page.getByRole("heading", {name: title, exact: true, level: 1}).waitFor();
        const bounds = await page.evaluate(() => {
          const heading = document.querySelector("h1").getBoundingClientRect();
          const content = document.querySelector(".page-intro + *").getBoundingClientRect();
          return [heading.x, heading.y + scrollY, content.x, content.width];
        });
        baseline ??= bounds;
        assert.deepEqual(bounds, baseline, hash + " at " + width);
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), hash + " overflow at " + width);
        if (hash === "about") {
          await page.getByRole("heading", {name: "数据来源"}).waitFor();
          assert.match(await page.locator(".info-page").innerText(), /院系名录.*DBLP.*OpenAlex.*PubMed/);
        }
        if (hash === "license") {
          assert.equal(await page.getByRole("link", { name: /MITNC-1.0/ }).getAttribute("href"),
            "https://github.com/the-shop/mitnc/blob/main/LICENSE");
        }
        if (hash === "saved") {
          assert.equal(await page.locator('input[type="file"]').count(), 0);
          assert.doesNotMatch(await page.locator("main").innerText(), /预览文字|读取本地 TXT|外部模型/);
        }
      }
    }
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
});

test("登录与注册须主动同意两份协议，阅读协议保留表单，统计区间采用学科年份", async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  try {
    const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
    context.setDefaultTimeout(4000);
    const page = await context.newPage();
    const periods = [];
    let registrations = 0;
    const nginx = require("node:fs").readFileSync(join(__dirname, "../nginx/nginx.conf"), "utf8");
    const csp = nginx.match(/add_header Content-Security-Policy "([^"]+)"/)[1];
    await context.route("**/*", route => {
      if(new URL(route.request().url()).pathname==="/api/v2/health") return route.fulfill({json:{data:{status:"ok"}}});
      const url = new URL(route.request().url());
      const path = url.pathname;
      const ok = data => route.fulfill({ json: { data } });
      if (path === "/") return route.fulfill({
        path: join(__dirname, "public/index.html"), headers: {"Content-Security-Policy": csp}
      });
      if (["/app.css", "/api-client.js", "/workspace.js", "/app.js", "/assets/logo.svg"].includes(path))
        return route.fulfill({ path: join(__dirname, "public", path) });
      if (path === "/api/v2/disciplines") return ok({ items: [
        { id: "math", name: "数学", schools: {}, fields: [], firstYear: 2019, lastYear: 2025,
          snapshotDate: "2026-12-24", presets: { balanced: [55, 20, 15, 10] } }
      ] });
      if (path === "/api/v2/advisors") {
        periods.push(url.searchParams.get("period"));
        return ok({ items: [], total: 0, page: 1, pageSize: 30 });
      }
      if (path.endsWith("/auth/recaptcha")) return ok({siteKey:"public"});
      if (path === "/recaptcha/api.js") return route.fulfill({contentType:"application/javascript",
        body:'const bundle=document.createElement("script");bundle.src="https://www.gstatic.cn/recaptcha/releases/test/recaptcha__zh_cn.js";document.head.append(bundle)'});
      if (path.endsWith("/recaptcha__zh_cn.js")) return route.fulfill({contentType:"application/javascript",
        body:'window.grecaptcha={render:(box,opts)=>opts.callback("test-response")};window.jiaoliuCaptchaReady()'});
      if (path.endsWith("/password-reset/request")) {
        assert.equal(route.request().postDataJSON().captcha,"test-response");
        return ok({accepted:true});
      }
      if (path.endsWith("/register/confirm")) return ok({ok:true});
      if (path === "/api/v2/auth/register") {
        registrations++;
        assert.equal(route.request().postDataJSON().captcha,"test-response");
        return ok({pending:true});
      }
      if (path === "/api/v2/usage" || path.endsWith("/quota")) return ok({ remaining: 3, limit: 3 });
      return route.abort();
    });
    await page.goto("http://127.0.0.1/");
    const ready = page.locator('[aria-busy="false"]');
    await ready.waitFor();
    assert.doesNotMatch(await ready.innerText(), /2026-12-24|七个完整年度/);
    await page.locator("[data-add-filter]").selectOption("period");
    const period = page.locator('[data-form="period"]');
    assert.deepEqual(await period.locator("option").allTextContents(), ["2019–2025 年", "2024–2025 年"]);
    assert.match(await page.locator("#period-help").innerText(), /发表年份/);
    assert.ok(await period.evaluate(select => {
      const arrow = getComputedStyle(select.parentElement, "::after");
      return parseFloat(arrow.right) >= 10 &&
        parseFloat(getComputedStyle(select).paddingRight) > parseFloat(arrow.right) + parseFloat(arrow.width);
    }));
    await period.selectOption("recent");
    await page.locator("#v2-search .primary").click();
    await ready.waitFor();
    assert.equal(periods.at(-1), "recent");
    await page.locator('[data-form="ai"]').check();
    await ready.waitFor();
    assert.equal(periods.at(-1), "all");
    await page.locator('[data-action="open-auth"]').click();
    const consent = page.locator("#auth-consent");
    await page.locator("#auth-email").fill("reader@example.org");
    await page.locator("#auth-password").fill("demo-password");
    await page.locator("#auth-form .primary").click();
    assert.equal(await consent.evaluate(el => el.validity.valueMissing), true);
    assert.equal(await page.locator(".auth-consent a").count(), 2);
    await consent.check();
    await page.locator('[data-value="register"]').click();
    assert.equal(await consent.isChecked(), false);
    await page.locator("#auth-email").fill("reader@example.org");
    await page.locator("#auth-password").fill("demo-password");
    const submit = page.locator("#auth-form .primary");
    await submit.click();
    assert.equal(await consent.evaluate(el => el.validity.valueMissing), true);
    assert.equal(registrations, 0);
    for (const [hash, name] of [["terms", "服务条款"], ["privacy", "隐私政策"]]) {
      await page.locator(`.auth-consent a[href="#${hash}"]`).click();
      const reader = page.getByRole("dialog", {name});
      await reader.getByRole("heading", {name, exact:true}).waitFor();
      assert.ok((await reader.locator(".info-page").innerText()).length > 200);
      if (hash === "terms") await reader.getByRole("button", {name:"返回表单"}).click();
      else await page.keyboard.press("Escape");
      await reader.waitFor({state:"hidden"});
      assert.equal(await consent.isChecked(), false);
      assert.equal(await page.locator("#auth-email").inputValue(), "reader@example.org");
      assert.equal(await page.locator("#auth-password").inputValue(), "demo-password");
    }
    await consent.check();
    await submit.click();
    await page.getByText("请查收注册邮件").waitFor();
    assert.equal(await page.evaluate(()=>window.jiaoliuApi.hasToken()),false);
    await page.evaluate(()=>location.hash="register-email/"+"c".repeat(64));
    await page.locator("#mail-page button").waitFor();
    assert.equal(await page.locator("dialog[open]").count(),0);
    assert.equal(await page.locator("#mail-page .auth-error").isVisible(),false);
    await page.getByText("确认创建账户").click();
    await page.getByText("注册成功，请使用邮箱和密码登录。").waitFor();
    assert.equal(await page.evaluate(()=>window.jiaoliuApi.hasToken()),false);
    assert.equal(registrations, 1);
    await page.click("#mail-page a");
    await page.locator('main [data-action="open-auth"]').click();
    await page.click('[data-action="forgot"]');
    await page.fill('#mail-page input[name="email"]',"a@example.org");
    await page.waitForSelector('#mail-page [data-token]', {state:'attached'});
    await page.click("#mail-page .primary");
    await page.getByText("若账户可用，请查收密码重置邮件。").waitFor();
    assert.equal(await page.locator("dialog[open]").count(),0);
  } finally {
    await browser.close();
  }
});

test("导师长列表保留侧栏位置，按学科限制筛选项，院校排名和主页跟随导师", async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1160, height: 650 } });
    page.setDefaultTimeout(4000);
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    const subject = { fields: ["系统"], schools: { yale: "Yale University" },
      common: ["semantic", "school"], presets: { balanced: [55,15,10,10,10] } };
    await page.route("**/*", route => {
      if(new URL(route.request().url()).pathname==="/api/v2/health") return route.fulfill({json:{data:{status:"ok"}}});
      const path = new URL(route.request().url()).pathname;
      const ok = data => route.fulfill({ json: {data} });
      if (["/", "/app.css", "/api-client.js", "/workspace.js", "/app.js", "/assets/logo.svg"].includes(path))
        return route.fulfill({ path: join(__dirname, "public", path === "/" ? "index.html" : path) });
      if (path === "/api/v2/disciplines") return ok({ items: [
        { ...subject, id: "cs", name: "计算机科学", fields: ["系统", "图形学"] },
        { ...subject, id: "bio", name: "生物学（Biology）", hasPublicationActivity: false }
      ] });
      if (path === "/api/v2/usage") return ok({ remaining: 3, limit: 3 });
      if (path === "/api/v2/advisors") return ok({total: 60,
        page: Number(new URL(route.request().url()).searchParams.get("page")), pageSize: 30,
        items: Array.from({length: 30}, (_, i) => ({
          appointmentId: (i % 2 ? "bio__" : "cs__") + i, schoolKey: "yale", schoolRank: i % 2 ? 2 : 21,
          advisor: { name: "Example " + i, school: "Yale University", directions: "Systems",
            publications: 13, citations: 123456, hasProfile: i !== 2, officialProfile: i === 1 ? "http://example.org" : "https://example.org/people" }
        })) });
      return route.abort();
    });
    await page.goto("http://127.0.0.1/");
    const search = page.locator("#v2-search");
    const add = search.locator("[data-add-filter]");
    const row = page.locator(".v2-row").first();
    await row.waitFor();
    for (const [button, number] of [["下一页", 2], ["上一页", 1]]) {
      await page.getByRole("button", {name: button}).click();
      await page.getByText(`第 ${number} / 2 页`).waitFor();
      assert.equal(await page.evaluate(() => window.scrollY), 0);
    }
    assert.match(await search.innerText(), /计算机科学 \(CS\)/);
    assert.match(await row.locator(".affiliation").innerText(), /Yale University \(CS#21, Bio#2\)/);
    assert.equal(await row.locator(".subject-code").innerText(), "CS");
    assert.equal(await row.locator(".row-actions a").getAttribute("href"), "https://example.org/people");
    assert.equal(await page.locator(".v2-row").nth(1).locator(".row-actions a").count(), 0);
    for (const index of [1, 2]) {
      const placeholder = page.locator(".v2-row").nth(index).getByRole("img", { name: "暂无校方个人主页" });
      assert.equal(await placeholder.count(), 1);
      assert.equal(await placeholder.evaluate(el => el.tabIndex), -1);
    }
    assert.equal(await search.locator(".filter-item").count(), 0);
    assert.equal(await add.locator('option[value="period"]').count(), 0);
    await add.selectOption("field");
    assert.deepEqual(await search.locator('[data-form="field"] option').allTextContents(), ["全部领域", "系统"]);
    await search.locator('[data-form="ai"]').check();
    await page.locator('[aria-busy="false"]').waitFor();
    await search.locator(".primary:enabled").waitFor();
    await search.locator(".primary").click();
    assert.match(await search.locator("#research-hint").innerText(), /未消耗额度/);
    assert.equal(await page.locator(".v2-row").count(), 30);
    assert.match(await page.locator(".result-head").innerText(), /60 位导师/);
    for (const key of ["school", "first", "other"]) await add.selectOption(key);
    await search.locator(".research-inputs summary").click();
    const scroll = page.locator(".filter-scroll");
    assert.ok(await scroll.evaluate(el => el.scrollHeight > el.clientHeight));
    await page.evaluate(() => window.scrollTo(0, 1000));
    const sidebar = await search.boundingBox();
    const header = page.locator(".header");
    assert.ok(sidebar.y >= (await header.boundingBox()).height && sidebar.y + sidebar.height <= 650);
    for (const width of [1280, 960, 900, 680, 651, 650, 480, 390, 360, 320]) {
      await page.setViewportSize({width, height: 650});
      await page.evaluate(() => window.scrollTo(0, 1000));
      assert.equal((await header.boundingBox()).y, 0);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "overflow " + width);
      const positions = await page.locator(".row-actions").evaluateAll(actions =>
        actions.slice(0, 3).map(el => [...el.children].map(node => node.getBoundingClientRect().x)));
      assert.deepEqual(positions[0], positions[1]);
      assert.deepEqual(positions[0], positions[2]);
      const metrics = await row.locator(".metrics").boundingBox();
      const buttons = await row.locator(".row-actions").boundingBox();
      assert.ok(metrics.x + metrics.width <= buttons.x && Math.abs(metrics.y - buttons.y) < 15, "alignment " + width);
    }
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
});

test("小屏账户编辑、反馈页和未知地址", async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  try {
    const page = await browser.newPage({viewport: {width: 360, height: 780}});
    page.setDefaultTimeout(4500);
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    await page.addInitScript(() => sessionStorage.setItem("jiaoliu-access-token", "test"));
    const user = { publicId:"a", nickname:"", email:"test@example.org" };
    const tickets = [];
    await page.route("**/*", route => {
      if(new URL(route.request().url()).pathname==="/api/v2/health") return route.fulfill({json:{data:{status:"ok"}}});
      const request = route.request(), path = new URL(request.url()).pathname;
      if (["/", "/app.css", "/api-client.js", "/workspace.js", "/app.js", "/assets/logo.svg"].includes(path))
        return route.fulfill({ path: join(__dirname, "public", path === "/" ? "index.html" : path) });
      const ok = data => route.fulfill({json:{data}});
      if (path === "/api/v2/disciplines") return ok({items:[{id:"cs", name:"CS", schools:{}, fields:[], common:[], presets:{balanced:[55,15,10,10,10]}}]});
      if (path.endsWith("/me")) return ok(user);
      if (path.includes("/session-reset/")) {
        assert.equal(request.headers().authorization,"Bearer test");
        return ok({ok:true});
      }
      if (path.endsWith("/email-verification/confirm")) {
        user.emailVerifiedAt = "2026-12-01";
        return ok({ok:true});
      }
      if (path.endsWith("/email-change/confirm")) {
        assert.equal(request.headers().authorization, "Bearer test");
        Object.assign(user,{ email:"new@sjtu.edu.cn", isEduVerified:true, campusSchool:"上海交通大学",
          emailChangeAvailableAt: new Date(Date.now() + 30 * 86400_000).toISOString() });
        return ok({ok:true});
      }
      if (path.endsWith("/nickname")) return ok(Object.assign(user,request.postDataJSON()));
      if (path.endsWith("/feedback")) {
        if (request.method() === "GET") return ok({items:tickets});
        tickets.push({...request.postDataJSON(),id:"123",status:"open"});
        return ok({id:"123"});
      }
      return ok({limit:3,remaining:3});
    });
    await page.goto("https://app.test/#feedback");
    await page.getByText("去验证邮箱").click();
    assert.equal(await page.locator('[aria-label="修改昵称"]').count(),0);
    assert.equal(await page.locator('[data-action="verify"]').count(),0);
    await page.evaluate(() => location.hash="verify-email/"+"a".repeat(64));
    await page.getByText("确认验证",{exact:true}).click();
    await page.getByText("邮箱已验证。").waitFor();
    await page.click('#mail-page a');
    const setName = page.getByRole("button", {name:"设置昵称"});
    await setName.click();
    assert.equal(await page.inputValue('dialog [name="nickname"]'), "");
    await page.fill('dialog [name="nickname"]', "甲");
    await page.click("dialog .primary");
    await page.getByText("昵称已更新。").waitFor();
    await page.reload();
    await page.locator(".profile-person h2", {hasText:"甲"}).waitFor();
    await page.click('[aria-label="修改昵称"]');
    assert.equal(await page.inputValue('dialog [name="nickname"]'), "甲");
    await page.fill('dialog [name="nickname"]', "");
    await page.click("dialog .primary");
    await page.getByText("昵称已更新。").waitFor();
    await page.click('[data-action="close-dialog"]');
    await setName.click();
    await page.fill('[name="nickname"]',"乙");
    await page.click("dialog .primary");
    await page.waitForSelector("dialog :text('昵称已更新。')");
    await page.click('[data-action="close-dialog"]');
    assert.equal(await page.textContent(".profile-person h2"),"乙");
    assert.equal(await page.locator('.profile-person [data-action="feedback"]').count(),0);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth),360);
    await page.click('a[href="#feedback"]');
    await page.fill('#feedback-form [name=subject]',"标题");
    await page.fill('#feedback-form [name=body]',"反馈内容");
    await page.click('#feedback-form .primary');
    await page.waitForSelector('#tickets button');
    assert.equal(tickets[0].subject,"标题");
    await page.click('a[href="#profile"]');
    await page.click('[aria-label="换绑邮箱"]');
    await page.fill('dialog [name=email]',"new@sjtu.edu.cn");
    await page.fill('dialog [name=currentPassword]',"password");
    await page.click('dialog .primary');
    await page.getByText("确认邮件已发送",{exact:true}).waitFor();
    assert.equal(user.email,"test@example.org");
    await page.evaluate(() => location.hash="change-email/"+"b".repeat(64));
    await page.getByText("确认换绑",{exact:true}).click();
    await page.getByText("邮箱已换绑，校园认证已更新。").waitFor();
    assert.equal(await page.locator("dialog[open]").count(),0);
    assert.match(await page.locator("#mail-page a").getAttribute("class"), /primary.*mail-back/);
    await page.click("#mail-page a");
    await page.getByText("上海交通大学").waitFor();
    assert.equal(await page.locator('[data-action="edit-email"]').isDisabled(), true);
    assert.equal(await page.evaluate(() => window.jiaoliuApi.hasToken()),true);
    await page.click('[data-action="account-reset"]');
    await page.getByText("重置邮件已发送").waitFor();
    await page.evaluate(()=>location.hash="account-reset/"+"c".repeat(64));
    await page.fill('[name="newPassword"]',"password");
    await page.getByText("确认重置").click();
    await page.locator("#mail-page [role=alert]", {hasText:"至少包含两类"}).waitFor();
    await page.fill('[name="newPassword"]',"ValidPass9");
    await page.getByText("确认重置").click();
    await page.getByText("密码已重置，请使用新密码登录。").waitFor();
    assert.equal(await page.evaluate(()=>window.jiaoliuApi.hasToken()),false);
    await page.evaluate(() => location.hash="missing-route");
    await page.waitForSelector(".missing-page");
    assert.deepEqual(errors,[]);
  } finally { await browser.close(); }
});

test("同源窗口共享会话，旧请求不能清除新登录，排名和退出按钮齐平", async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  try {
    const context = await browser.newContext();
    context.setDefaultTimeout(5000);
    const errors = [];
    context.on("page", page => page.on("pageerror", error => errors.push(error.message)));
    const user = { publicId: "alice", emailVerifiedAt:"2026-12-01", nickname: "小林", email: "lin@example.org" };
    let sequence = 0;
    let delayed;
    const previous = new Promise(resolve => { delayed = resolve; });
    await context.route("**/*", route => {
      if(new URL(route.request().url()).pathname==="/api/v2/health") return route.fulfill({json:{data:{status:"ok"}}});
      const req = route.request(), path = new URL(req.url()).pathname;
      if (["/", "/app.css", "/api-client.js", "/workspace.js", "/app.js", "/assets/logo.svg"].includes(path))
        return route.fulfill({path: join(__dirname, "public", path === "/" ? "index.html" : path)});
      const ok = data => route.fulfill({json: {data}});
      if (path.endsWith("/disciplines")) return ok({items: [{id:"cs", name:"计算机科学", fields:[], schools:{}, presets:{balanced:[55,15,10,10,10]}}]});
      if (path.endsWith("/auth/recaptcha")) return ok({siteKey:"public"});
      if (path === "/recaptcha/api.js") return route.fulfill({contentType:"application/javascript",
        body:'window.grecaptcha={render:(box,opts)=>opts.callback("test-response")};window.jiaoliuCaptchaReady()'});
      if (path.endsWith("/login")) return ok({accessToken:"access-" + ++sequence, user});
      if (path.endsWith("/logout")) return ok({loggedOut:true});
      if (path.endsWith("/feedback")) { delayed(route); return; }
      if (path.endsWith("/me")) {
        if (req.headers().authorization !== "Bearer access-" + sequence)
          return route.fulfill({status:401,json:{error:{message:"invalid"}}});
        return ok(user);
      }
      if (path.endsWith("/advisors")) return ok({items:[], total:0, page:1, pageSize:30});
      return ok({limit:3,remaining:2});
    });
    const open = async () => {
      const page = await context.newPage();
      await page.goto("https://app.test/#profile");
      return page;
    };
    const first = await open(), second = await open();
    const login = async page => {
      await page.click('[data-action="open-auth"]');
      await page.fill("#auth-email", user.email);
      await page.fill("#auth-password", "Password123!");
      await page.check("#auth-consent");
      await page.click("#auth-form .primary");
    };
    const signedIn = page => page.locator(".profile-person h2", {hasText:user.nickname}).waitFor();
    const signedOut = page => page.getByText("尚未登录").waitFor();
    await signedOut(second);
    await login(first);
    await signedIn(second);
    const third = await open();
    await signedIn(third);
    await third.locator(".quota-badge",{hasText:"2/3"}).waitFor();
    for (const width of [320, 768, 1366]) {
      await third.setViewportSize({width, height: 800});
      assert.equal(await third.locator(".quota-badge").isVisible(),true);
      assert.equal(await third.locator(".account-name").isVisible(),true);
      assert.equal(await third.evaluate(() => document.documentElement.scrollWidth),width);
      const selector = await third.locator("#ranking-provider").boundingBox();
      const logout = await third.locator('[data-action="logout"]').boundingBox();
      const reset = await third.locator('[data-action="account-reset"]').boundingBox();
      assert.equal(reset.y, logout.y);
      assert.ok(reset.x + reset.width <= logout.x && logout.x + logout.width <= width);
      assert.ok(selector.y + selector.height <= reset.y || selector.x + selector.width <= reset.x);
    }
    assert.equal(await third.evaluate(() => JSON.stringify(localStorage).includes("access-1")), false);
    await first.evaluate(() => { window.late = window.jiaoliuApi.feedback().catch(() => null); });
    const oldRequest = await previous;
    await second.click('[data-action="logout"]');
    await Promise.all([first,second,third].map(signedOut));
    await login(third);
    await signedIn(first);
    await oldRequest.fulfill({status:401,json:{error:{message:"expired"}}});
    await first.evaluate(() => window.late);
    assert.equal(await first.evaluate(() => sessionStorage.getItem("jiaoliu-access-token")), "access-2");
    await second.reload();
    await signedIn(second);
    await first.evaluate(() => { location.hash = "unknown"; });
    await first.getByRole("heading", {name:"找不到这个页面"}).waitFor();
    await first.getByRole("link", {name:"返回导师信息"}).click();
    await first.getByRole("heading", {name:"导师信息"}).waitFor();
    assert.deepEqual(errors,[]);
  } finally { await browser.close(); }
});

test("账户独立于导师目录，迟到的 503 不覆盖资料或阻止退出", async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(4000);
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    const user = { publicId: "account-only", emailVerifiedAt:"2026-12-01", nickname: "小明", email: "test@example.org" };
    await page.addInitScript(() => {
      sessionStorage.setItem("jiaoliu-access-token", "test");
      localStorage.setItem("jiaoliu:v2:account-only", JSON.stringify({
        ids: ["cs__abc"], groups: [["研究", ["cs__abc"]]]
      }));
    });
    let catalogs = 0, pending, remaining = 3;
    await page.route("**/*", route => {
      if(new URL(route.request().url()).pathname==="/api/v2/health") return route.fulfill({json:{data:{status:"ok"}}});
      const path = new URL(route.request().url()).pathname;
      if (["/", "/app.css", "/api-client.js", "/workspace.js", "/app.js", "/assets/logo.svg"].includes(path))
        return route.fulfill({ path: join(__dirname, "public", path === "/" ? "index.html" : path) });
      const ok = data => route.fulfill({json:{data}});
      if (path === "/api/v2/disciplines") {
        catalogs++;
        if (catalogs === 2) { pending = route; return; }
        return route.fulfill({status:503, json:{error:{code:"no_snapshot"}}});
      }
      if (path.endsWith("/me")) return ok(user);
      if (path.endsWith("/usage")) return ok({limit:5, remaining});
      if (path.endsWith("/logout")) return ok({});
      return route.abort();
    });
    await page.goto("https://app.test/#profile");
    await page.locator(".profile-person h2", {hasText:"小明"}).waitFor();
    assert.equal(catalogs, 0);
    assert.match(await page.innerText(".profile-stats"), /1 位收藏导师\s*1 个收藏夹/);
    await page.selectOption("#ranking-provider", "none");
    await page.click('a.nav-link[href="#directory"]');
    await page.getByRole("heading", {name:"暂无导师数据"}).waitFor();
    await page.click('[data-action=retry]');
    await page.click('a[href="#profile"]');
    await page.waitForSelector(".profile-person");
    await pending.fulfill({status:503, json:{error:{code:"no_snapshot"}}});
    remaining = 2;
    await page.click('[data-action=refresh-quota]');
    await page.locator(".quota-number strong", {hasText:"2"}).waitFor();
    assert.equal(await page.inputValue("#ranking-provider"), "none");
    await page.click('[data-action=logout]');
    await page.getByText("尚未登录").waitFor();
    assert.match(await page.innerText(".profile-stats"), /0 位收藏导师/);
    assert.equal(catalogs, 2);
    assert.deepEqual(errors, []);
  } finally { await browser.close(); }
});
