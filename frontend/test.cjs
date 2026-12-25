"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const { Readable } = require("node:stream");
const test = require("node:test");
const vm = require("node:vm");
const { createHandler } = require("./server.cjs");

const host = "127.0.0.1:4173";
const origin = "http://" + host;
const core = "/api/v1";
const at = (route, params) => core + route + "?" + new URLSearchParams(params);

async function request(url, { method = "GET", body, headers = {}, handler = createHandler(), raw } = {}) {
  const chunks = raw ?? (body === undefined ? [] : [Buffer.from(JSON.stringify(body))]);
  const req = Object.assign(Readable.from(chunks), {
    url, method, headers: { host, origin, "content-type": "application/json", ...headers },
    socket: { remoteAddress: "127.0.0.1" }
  });
  const res = {
    writeHead(status, responseHeaders) {
      this.status = status;
      this.headers = responseHeaders;
      this.headersSent = true;
    },
    end(result) { this.result = result; }
  };
  await handler(req, res);
  const json = res.headers["Content-Type"].startsWith("application/json") ? JSON.parse(res.result) : null;
  return { status: res.status, headers: res.headers, body: res.result, json };
}

const post = (route, body, config) => request(core + route, { method: "POST", body, ...config });
const ids = response => response.json.data.items.map(item => item.id);
const matchIds = response => response.json.data.items.map(item => item.advisor.id);

const functional = [
  ["F01 前端首页引用适配层", async () => assert.match((await request("/")).body.toString(), /\/api-client\.js/)],
  ["F02 样式文件可读取", async () => assert.match((await request("/app.css")).body.toString(), /\.workspace/)],
  ["F03 头像资源可读取", async () => assert.equal((await request("/assets/evelyn.png")).headers["Content-Type"], "image/png")],
  ["F04 健康检查", async () => assert.equal((await request(core + "/health")).json.data.status, "ok")],
  ["F05 学院筛选字典", async () => assert.ok((await request(core + "/filters")).json.data.colleges.includes("计算机学院"))],
  ["F06 专业筛选字典", async () => assert.ok((await request(core + "/filters")).json.data.majors.includes("人工智能"))],
  ["F07 默认导师列表", async () => assert.equal((await request(core + "/advisors")).json.data.total, 3)],
  ["F08 搜索姓名", async () => assert.deepEqual(ids(await request(at("/advisors", { q: "dAnIeL" }))), ["daniel"])],
  ["F09 空搜索结果", async () => assert.deepEqual(ids(await request(at("/advisors", { q: "unknown" }))), [])],
  ["F10 按院校筛选", async () => assert.deepEqual(ids(await request(at("/advisors", { school: "Westmere Institute" }))), ["daniel"])],
  ["F11 按学院筛选", async () => assert.deepEqual(ids(await request(at("/advisors", { college: "信息学院" }))), ["maya"])],
  ["F12 组合学院与专业", async () => assert.deepEqual(ids(await request(at("/advisors", { college: "计算机学院", major: "人工智能" }))), ["evelyn"])],
  ["F13 按姓名排序", async () => assert.deepEqual(ids(await request(at("/advisors", { sort: "name" }))), ["daniel", "evelyn", "maya"])],
  ["F14 详情保留论文信息", async () => assert.match((await request(core + "/advisors/daniel")).json.data.paper, /Language Models/)],
  ["F15 未知导师返回 404", async () => assert.equal((await request(core + "/advisors/unknown")).status, 404)],
  ["F16 榜单按研究领域筛选", async () => assert.deepEqual(ids(await request(at("/rankings", { field: "多模态" }))), ["maya"])],
  ["F17 榜单按地区筛选", async () => assert.deepEqual(ids(await request(at("/rankings", { region: "英国" }))), ["daniel"])],
  ["F18 切换统计年份", async () => assert.equal((await request(at("/rankings", { period: "recent" }))).json.data.items[0].citations, 1370)],
  ["F19 匹配返回候选及论文依据", async () => {
    const result = await post("/matches", { direction: "模型压缩 量化", summary: "" });
    assert.deepEqual(matchIds(result), ["evelyn"]);
    assert.equal(result.json.data.items[0].evidence.length, 1);
  }],
  ["F20 单个方向返回重合较少", async () => {
    const result = await post("/matches", { direction: "自然语言处理" });
    assert.equal(result.json.data.items[0].level, "limited");
  }],
  ["F21 低匹配可独立生成草稿", async () => {
    assert.equal((await post("/matches", { direction: "自然语言处理" })).json.data.items[0].level, "limited");
    assert.match((await post("/drafts", { advisorId: "daniel" })).json.data.body, /Dear Professor Park/);
  }],
  ["F22 两种草稿模板可切换", async () => {
    const first = await post("/drafts", { advisorId: "daniel", experience: "My research project.", variant: 1 });
    const second = await post("/drafts", { advisorId: "daniel", experience: "My research project.", variant: 2 });
    assert.notEqual(first.json.data.subject, second.json.data.subject);
    assert.match(second.json.data.body, /My research project/);
  }]
];

const security = [
  ["S01 校验 Host", async () => assert.equal((await request(core + "/health", { headers: { host: "other.example" } })).status, 403)],
  ["S02 生成拒绝其他来源", async () => assert.equal((await post("/drafts", { advisorId: "daniel" }, { headers: { origin: "https://other.example" } })).status, 403)],
  ["S03 匹配拒绝缺失来源", async () => assert.equal((await post("/matches", { direction: "量化" }, { headers: { origin: undefined } })).status, 403)],
  ["S04 拒绝未约定的媒体类型", async () => assert.equal((await post("/matches", {}, { headers: { "content-type": "text/plain" } })).status, 415)],
  ["S05 拒绝多余的联系方式字段", async () => {
    const result = await post("/drafts", { advisorId: "daniel", contact: "synthetic-contact" });
    assert.equal(result.status, 400);
    assert.doesNotMatch(result.body, /synthetic-contact/);
  }],
  ["S06 拒绝过长研究方向", async () => assert.equal((await post("/matches", { direction: "a".repeat(201) })).status, 400)],
  ["S07 对流式请求执行体积上限", async () => assert.equal((await post("/matches", undefined, { raw: [Buffer.alloc(16_385)] })).status, 413)],
  ["S08 校验排序参数白名单", async () => assert.equal((await request(at("/advisors", { sort: "other" }))).status, 400)],
  ["S09 公开接口仅暴露公开字段", async () => {
    const result = await request(core + "/advisors/evelyn");
    for (const key of ["tags", "recent", "outreach"]) assert.equal(Object.hasOwn(result.json.data, key), false);
  }],
  ["S10 限流返回 429 并在窗口后恢复", async () => {
    let instant = 0;
    const handler = createHandler({ generationLimit: 1, now: () => instant });
    assert.equal((await post("/matches", { direction: "量化" }, { handler })).status, 200);
    assert.equal((await post("/matches", { direction: "量化" }, { handler })).status, 429);
    instant = 60_001;
    assert.equal((await post("/matches", { direction: "量化" }, { handler })).status, 200);
  }],
  ["S11 固定响应标头与缓存策略", async () => {
    const result = await request("/");
    assert.match(result.headers["Content-Security-Policy"], /script-src 'self'/);
    assert.match(result.headers["Content-Security-Policy"], /frame-ancestors 'none'/);
    assert.equal(result.headers["X-Content-Type-Options"], "nosniff");
    assert.equal(result.headers["Cache-Control"], "no-store");
  }],
  ["S12 静态路径仅允许公开资源", async () => assert.equal((await request("/server.cjs")).status, 404)]
];

for (const [name, run] of [...functional, ...security]) test(name, run);

test("I01 前端通过学科目录读取任职并使用 CS 草稿接口", async () => {
  const handler = createHandler();
  let sentBody;
  const context = {
    document: { documentElement: { dataset: { apiBase: "/api/v2" } } }, window: {}, URLSearchParams,
    AbortController, setTimeout, clearTimeout,
    fetch: async (url, options) => {
      sentBody = options.body ? JSON.parse(options.body) : null;
      const result = await request(url, { method: options.method, body: sentBody ?? undefined, handler });
      return { ok: result.status >= 200 && result.status < 300, json: async () => result.json };
    }
  };
  vm.runInNewContext(fs.readFileSync(__dirname + "/public/api-client.js", "utf8"), context);
  const adapter = context.window.jiaoliuApi;
  assert.equal((await adapter.catalog()).items[0].id, "cs");
  const rows = await adapter.browse({discipline: ["cs"], q: "量化"});
  assert.equal(rows.items[0].appointmentId, "cs__evelyn");
  assert.ok(!Object.hasOwn(rows.items[0].advisor, "searchEvidence"));
  const draft = await adapter.releaseDraft({ appointmentId: "cs__evelyn", releaseId:(await adapter.catalog()).releaseId, variant: 1, experience: "I study A < B.", resume: "synthetic.pdf" });
  assert.deepEqual(Object.keys(sentBody), ["appointmentId","releaseId","experience","variant","useAI"]);
  assert.match(draft.body, /I study A < B\./);
});

test("I02 学科目录失败时隐藏原始报错，重试成功后只显示双导航", async () => {
  const handler = createHandler();
  const elements = new Map();
  const element = () => ({
    innerHTML: "", textContent: "", value: "",
    events: new Map(), addEventListener(name, fn) { this.events.set(name, fn); },
    contains() { return false; }, focus() {}, querySelectorAll() { return []; }
  });
  const querySelector = selector => {
    if (!elements.has(selector)) elements.set(selector, element());
    return elements.get(selector);
  };
  const document = Object.assign(element(), { querySelector, documentElement: { dataset: { apiBase: core } } });
  const window = Object.assign(element(), { scrollTo() {} });
  const location = { hash: "" };
  const requests = [];
  const context = {
    document, window, location, URL, URLSearchParams, AbortController, setTimeout, clearTimeout,
    localStorage: { getItem: () => "[]" },
    fetch: async (url, options) => {
      requests.push(url);
      if (requests.length === 1) return { ok: false, status: 503,
        json: async () => ({error: {message: "<无法读取> & 失败"}}) };
      const body = options.body ? JSON.parse(options.body) : undefined;
      const result = await request(url, { method: options.method, body, handler });
      return { ok: result.status < 400, json: async () => result.json };
    }
  };
  for (const name of ["api-client.js", "workspace.js", "app.js"]) {
    vm.runInNewContext(fs.readFileSync(__dirname + "/public/" + name, "utf8"), context);
  }
  const flush = async () => {
    for (let step = 0; step < 3; step += 1) await new Promise(resolve => setImmediate(resolve));
  };
  await flush();
  const main = querySelector("#main");
  assert.deepEqual(requests, ["/api/v2/disciplines"]);
  assert.doesNotMatch(main.innerHTML, /无法读取/);
  assert.match(main.innerHTML, /导师数据加载失败/);
  assert.match(main.innerHTML, /<strong>503<\/strong>/);
  assert.match(main.innerHTML, /data-action="retry"/);
  location.hash = "#rank";
  window.events.get("hashchange")();
  document.events.get("click")({ target: { closest: () => ({ dataset: { action: "retry" } }) } });
  await flush();
  assert.match(main.innerHTML, /3 位导师/);
  assert.match(querySelector("#navigation").innerHTML, /导师信息.*我的收藏/);
  assert.equal(querySelector("#navigation").innerHTML.match(/href=/g).length, 2);
  assert.ok(requests.every(url => url.startsWith("/api/v2/")));
  assert.ok(requests.some(url => url.includes("sort=publications")));
  location.hash = "#draft";
  window.events.get("hashchange")();
  await flush();
  assert.match(main.innerHTML, /收藏夹/);
});

test("I03 适配器支持注册、登录、携带 Bearer 令牌、配额头与登出清理", async () => {
  const storage = new Map();
  const seenAuth = [];
  const seenTimeouts = [];
  const sessionStorage = {
    getItem: key => (storage.has(key) ? storage.get(key) : null),
    setItem: (key, val) => storage.set(key, String(val)),
    removeItem: key => storage.delete(key)
  };
  const context = {
    document: { documentElement: { dataset: { apiBase: core } } },
    window: {},
    URLSearchParams,
    AbortController,
    sessionStorage,
    setTimeout: (fn, ms) => { seenTimeouts.push(ms); return setTimeout(fn, ms); },
    clearTimeout,
    fetch: async (url, options) => {
      seenAuth.push({ url, auth: options.headers?.Authorization || "" });
      const makeHeaders = map => ({ get: name => map[name] ?? null });
      if (url.endsWith("/auth/register")) return {ok:true,status:200,headers:makeHeaders({}),json:async()=>({data:{pending:true}})};
      if (url.endsWith("/auth/login")) {
        return {
          ok: true, status: 201, headers: makeHeaders({}),
          json: async () => ({
            data: {
              accessToken: "jwt-demo-token",
              tokenType: "Bearer",
              expiresIn: 7200,
              user: { publicId: "u-1", email: "alice@example.edu", nickname: "Alice", aiQuotaTier: 1 }
            }
          })
        };
      }
      if (url.endsWith("/users/me/quota")) {
        return {
          ok: true, status: 200, headers: makeHeaders({}),
          json: async () => ({ data: { date: "2026-12-11", tier: 1, limit: 3, used: 1, remaining: 2, resetAt: "2026-12-12T00:00:00+08:00" } })
        };
      }
      if (url.endsWith("/matches")) {
        return {
          ok: true, status: 200,
          headers: makeHeaders({ "X-Quota-Limit": "3", "X-Quota-Remaining": "1", "X-Quota-Reset": "2026-12-12T00:00:00+08:00" }),
          json: async () => ({ data: { items: [], mode: "ai-semantic" } })
        };
      }
      if (url.endsWith("/auth/logout")) {
        return { ok: true, status: 200, headers: makeHeaders({}), json: async () => ({ data: { loggedOut: true } }) };
      }
      return { ok: false, status: 404, headers: makeHeaders({}), json: async () => ({ error: { code: "not_found", message: "not found" } }) };
    }
  };
  vm.runInNewContext(fs.readFileSync(__dirname + "/public/api-client.js", "utf8"), context);
  const adapter = context.window.jiaoliuApi;
  assert.equal(adapter.hasToken(), false);
  await adapter.register({ email: "alice@example.edu", password: "Password123!", nickname: "Alice" });
  assert.equal(adapter.hasToken(), false);
  await adapter.login({email:"alice@example.edu",password:"Password123!",captcha:"test"});
  assert.equal(adapter.hasToken(), true);
  assert.equal(storage.get("jiaoliu-access-token"), "jwt-demo-token");
  const quota = await adapter.quota();
  assert.equal(quota.remaining, 2);
  await adapter.personalize({ direction: "NLP", summary: "LLM systems" });
  assert.equal(adapter.lastQuota().remaining, 1);
  assert.equal(seenAuth.find(item => item.url.endsWith("/matches")).auth, "Bearer jwt-demo-token");
  assert.ok(seenTimeouts.includes(35_000));
  assert.ok(seenTimeouts.includes(10_000));
  await adapter.logout();
  assert.equal(adapter.hasToken(), false);
  assert.equal(storage.has("jiaoliu-access-token"), false);
});

test("I04 账号弹窗支持登录、配额展示、HTML 转义与登出", async () => {
  const handler = createHandler();
  const elements = new Map();
  const element = () => ({
    innerHTML: "", textContent: "", value: "", open: false,
    events: new Map(),
    addEventListener(name, fn) { this.events.set(name, fn); },
    showModal() { this.open = true; },
    close() { this.open = false; },
    contains() { return false; }, focus() {},
    querySelectorAll() { return []; },
    querySelector(sel) { return elements.get(sel) || null; }
  });
  const querySelector = selector => {
    if (!elements.has(selector)) elements.set(selector, element());
    return elements.get(selector);
  };
  const document = Object.assign(element(), { querySelector, documentElement: { dataset: { apiBase: core } } });
  const window = Object.assign(element(), { scrollTo() {} });
  const location = { hash: "" };
  const context = {
    document, window, location, URL, URLSearchParams, AbortController, setTimeout, clearTimeout,
    localStorage: { getItem: () => "[]" },
    fetch: async (url, options) => {
      if (url.endsWith("/auth/login")) {
        return {
          ok: true, status: 200, headers: { get: () => null },
          json: async () => ({
            data: {
              accessToken: "jwt-ui-token",
              tokenType: "Bearer",
              expiresIn: 7200,
              user: { publicId: "u-2", email: "user@example.edu", nickname: "<Bob & Co>", aiQuotaTier: 1 }
            }
          })
        };
      }
      if (url.endsWith("/users/me/quota") || url.endsWith("/usage")) {
        return {
          ok: true, status: 200, headers: { get: () => null },
          json: async () => ({ data: { date: "2026-12-11", tier: 1, limit: 3, used: 0, remaining: 3, resetAt: "2026-12-12T00:00:00+08:00" } })
        };
      }
      if (url.endsWith("/auth/logout")) {
        return { ok: true, status: 200, headers: { get: () => null }, json: async () => ({ data: { loggedOut: true } }) };
      }
      const body = options.body ? JSON.parse(options.body) : undefined;
      const result = await request(url, { method: options.method, body, handler });
      return { ok: result.status < 400, status: result.status, headers: { get: () => null }, json: async () => result.json };
    }
  };
  for (const name of ["api-client.js", "workspace.js", "app.js"]) {
    vm.runInNewContext(fs.readFileSync(__dirname + "/public/" + name, "utf8"), context);
  }
  const flush = async () => {
    for (let step = 0; step < 4; step += 1) await new Promise(resolve => setImmediate(resolve));
  };
  await flush();
  const account = querySelector("#account");
  assert.match(account.innerHTML, /登录 \/ 注册/);
  document.events.get("click")({ target: { closest: () => ({ dataset: { action: "open-auth" } }) } });
  const dialog = querySelector("#information");
  assert.equal(dialog.open, true);
  querySelector("#auth-email").value = "user@example.edu";
  querySelector("#auth-password").value = "Password123!";
  querySelector("#auth-consent").checked = true;
  querySelector("#captcha").dataset={token:"test"};
  dialog.events.get("submit")({ target: { id: "auth-form" }, preventDefault() {} });
  await flush();
  assert.equal(dialog.open, false);
  assert.match(account.innerHTML, /&lt;Bob &amp; Co&gt;/);
  assert.match(account.innerHTML, /AI 3\/3/);
  document.events.get("click")({ target: { closest: () => ({ dataset: { action: "logout" } }) } });
  await flush();
  assert.match(account.innerHTML, /登录 \/ 注册/);
});

test("I05 用户设置可切换多榜单排名来源或关闭排名显示", async () => {
  const elements = new Map();
  const storage = new Map();
  const calls = [];
  const element = () => ({
    innerHTML: "", textContent: "", value: "", open: false,
    events: new Map(),
    addEventListener(name, fn) {
      if (!this.events.has(name)) this.events.set(name, []);
      this.events.get(name).push(fn);
    },
    emit(name, event) {
      for (const fn of this.events.get(name) || []) fn(event);
    },
    showModal() { this.open = true; },
    close() { this.open = false; },
    contains() { return false; }, focus() {},
    querySelectorAll() { return []; },
    querySelector(sel) { return elements.get(sel) || null; }
  });
  const querySelector = selector => {
    if (!elements.has(selector)) elements.set(selector, element());
    return elements.get(selector);
  };
  const document = Object.assign(element(), { querySelector, documentElement: { dataset: { apiBase: core } } });
  const window = Object.assign(element(), { scrollTo() {} });
  const location = { hash: "" };
  const context = {
    document, window, location, URL, URLSearchParams, AbortController, setTimeout, clearTimeout,
    localStorage: {
      getItem: k => storage.get(k) ?? null,
      setItem: (k, v) => storage.set(k, String(v)),
      removeItem: k => storage.delete(k)
    },
    fetch: async (url) => {
      calls.push(url);
      if (url.endsWith("/disciplines")) {
        return {
          ok: true, status: 200, headers: { get: () => null },
          json: async () => ({
            data: {
              releaseId: "rel-rank-1",
              rankingProviders: [
                { id: "usnews_grad", name: "U.S. News 研究生院排名", shortName: "USN", disciplines: ["cs"], scopeNote: "USN" },
                { id: "gras", name: "软科 GRAS", shortName: "GRAS", disciplines: ["cs", "microelectronics"], scopeNote: "GRAS EE" }
              ],
              items: [{
                id: "microelectronics", name: "微电子", hasSchoolRank: true, rankingProviders: ["gras"],
                hasComparableCitations: false, hasPublicationActivity: true,
                schools: { yale: "Yale University" }, fields: ["eda"],
                metrics: ["semantic", "topic", "activity", "admission", "school"],
                common: ["semantic", "school"], presets: { balanced: [40, 25, 15, 10, 10] },
                snapshotDate: "2026-12-24", firstYear: 2022, lastYear: 2026
              }]
            }
          })
        };
      }
      if (url.endsWith("/usage")) {
        return { ok: true, status: 200, headers: { get: () => null }, json: async () => ({ data: { limit: 3, remaining: 3, quotaScope: "ip" } }) };
      }
      const isNone = url.includes("ranking=none");
      return {
        ok: true, status: 200, headers: { get: () => null },
        json: async () => ({
          data: {
            releaseId: "rel-rank-1", total: 1, page: 1, pageSize: 30,
            items: [{
              appointmentId: "microelectronics__m1", disciplineId: "microelectronics", schoolKey: "yale",
              ...(isNone ? {} : {
                schoolRank: 51, schoolRankDisplay: "51-75", schoolRankLabel: "EE",
                rankings: { gras: { provider: "gras", editionYear: 2026, rankMin: 51, rankMax: 75, display: "51-75", subjectLabel: "EE" } }
              }),
              advisor: { id: "m1", name: "Mei Lin", initials: "ML", school: "Yale University", directions: "EDA", publications: 5 }
            }]
          }
        })
      };
    }
  };
  for (const name of ["api-client.js", "workspace.js", "app.js"]) {
    vm.runInNewContext(fs.readFileSync(__dirname + "/public/" + name, "utf8"), context);
  }
  const flush = async () => {
    for (let step = 0; step < 5; step += 1) await new Promise(resolve => setImmediate(resolve));
  };
  await flush();
  const main = querySelector("#main");
  // Navigate to profile to switch to GRAS.
  location.hash = "#profile";
  window.emit("hashchange");
  await flush();
  assert.match(main.innerHTML, /id="ranking-provider"/);
  assert.match(main.innerHTML, /不显示排名/);
  main.emit("change", { target: { id: "ranking-provider", value: "gras", hasAttribute: () => false, dataset: {} } });
  await flush();
  location.hash = "#directory";
  window.emit("hashchange");
  await flush();
  assert.match(main.innerHTML, /Yale University \(EE#51-75\)/);
  assert.match(main.innerHTML, /院校排名/);

  // Switch to none -> hides both rank suffix and rank sort button.
  location.hash = "#profile";
  window.emit("hashchange");
  await flush();
  main.emit("change", { target: { id: "ranking-provider", value: "none", hasAttribute: () => false, dataset: {} } });
  await flush();
  location.hash = "#directory";
  window.emit("hashchange");
  await flush();
  assert.doesNotMatch(main.innerHTML, /EE#51-75/);
  assert.doesNotMatch(main.innerHTML, /院校排名/);
  assert.ok(calls.some(u => u.includes("ranking=none")));
});

test("I06 品牌 SVG Logo、页脚 GitHub 图标、换绑冷却禁用态与 mail-action 返回按钮", async () => {
  const logoRes = await request("/assets/logo.svg");
  assert.equal(logoRes.status, 200);
  assert.equal(logoRes.headers["Content-Type"], "image/svg+xml");
  assert.match(logoRes.body.toString(), /<svg[\s\S]*viewBox="0 0 32 32"/);

  const elements = new Map();
  const storage = new Map([["jiaoliu-access-token", "tok-cool"]]);
  let profile = {
    publicId: "u-cool", email: "user@sjtu.edu.cn", nickname: "测试",
    emailVerifiedAt: "2026-12-01T00:00:00Z", isEduVerified: true, campusSchool: "上海交通大学",
    emailChangeAvailableAt: new Date(Date.now() + 15 * 86400_000).toISOString(),
    createdAt: "2026-11-01T00:00:00Z"
  };
  const element = () => ({
    innerHTML: "", textContent: "", value: "", open: false, checked: false,
    className: "", dataset: {}, events: new Map(),
    addEventListener(name, fn) {
      if (!this.events.has(name)) this.events.set(name, []);
      this.events.get(name).push(fn);
    },
    emit(name, event) { for (const fn of this.events.get(name) || []) fn(event); },
    showModal() { this.open = true; }, close() { this.open = false; },
    contains() { return false; }, focus() {},
    querySelectorAll() { return []; },
    querySelector(sel) {
      if (sel === "#mail-page" && !this.innerHTML.includes('id="mail-page"')) return null;
      if (!elements.has(sel)) elements.set(sel, element());
      return elements.get(sel);
    }
  });
  const querySelector = selector => {
    if (!elements.has(selector)) elements.set(selector, element());
    return elements.get(selector);
  };
  const document = Object.assign(element(), { querySelector, documentElement: { dataset: { apiBase: core } } });
  const window = Object.assign(element(), { scrollTo() {} });
  const location = { hash: "#profile", pathname: "/", search: "" };
  const history = { replaceState(_s, _t, url) { location.hash = String(url).slice(String(url).indexOf("#")); } };
  const context = {
    document, window, location, history, URL, URLSearchParams, AbortController, setTimeout, clearTimeout,
    sessionStorage: {
      getItem: k => storage.get(k) ?? null,
      setItem: (k, v) => storage.set(k, String(v)),
      removeItem: k => storage.delete(k)
    },
    localStorage: {
      getItem: () => null, setItem() {}, removeItem() {}
    },
    fetch: async (url) => {
      if (url.endsWith("/users/me")) {
        return { ok: true, status: 200, headers: { get: () => null }, json: async () => ({ data: profile }) };
      }
      if (url.endsWith("/auth/recaptcha")) {
        return { ok: true, status: 200, headers: { get: () => null }, json: async () => ({ data: { siteKey: "test-key" } }) };
      }
      return { ok: true, status: 200, headers: { get: () => null }, json: async () => ({ data: { limit: 5, remaining: 5, quotaScope: "account" } }) };
    }
  };
  for (const name of ["api-client.js", "workspace.js", "app.js"]) {
    vm.runInNewContext(fs.readFileSync(__dirname + "/public/" + name, "utf8"), context);
  }
  const flush = async () => {
    for (let step = 0; step < 6; step += 1) await new Promise(resolve => setImmediate(resolve));
  };
  await flush();

  const footer = querySelector(".site-footer");
  assert.match(footer.innerHTML, /class="brand-mark" src="\/assets\/logo\.svg"/);
  assert.match(footer.innerHTML, /class="footer-github"[\s\S]*<svg[\s\S]*<span>GitHub<\/span>/);

  const main = querySelector("#main");
  assert.match(main.innerHTML, /data-action="edit-email"[^>]*30 天内已换绑[^>]*disabled>/);

  // Forgot-password renders secondary outline back button alongside form submit.
  location.hash = "#forgot-password";
  window.emit("hashchange");
  await flush();
  assert.match(main.innerHTML, /class="outline mail-back" href="#profile">返回账户信息<\/a>/);

  // Invalid mail link renders primary back button.
  location.hash = "#verify-email/invalid";
  window.emit("hashchange");
  await flush();
  assert.match(main.innerHTML, /class="primary mail-back" href="#profile">返回账户信息<\/a>/);
});

test("浏览器未知路径显示 404 页面，API 保留 JSON", async () => {
  const headers = {accept:"text/html"};
  const page = await request("/missing", {headers});
  assert.equal(page.status, 404);
  assert.match(String(page.body), /返回导师信息/);
  assert.equal((await request("/api/v1/missing",{headers})).json.error.code,"not_found");
});

test("API rollout probes once and never replays a failed write", async () => {
  for(const probe of [200,404,503]){
    const calls=[];
    const context={document:{documentElement:{dataset:{apiBase:"/api/v2"}}},window:{},URLSearchParams,AbortController,setTimeout,clearTimeout,
      fetch:async(url,options)=>{
        calls.push({url,method:options.method});
        if(url==="/api/v2/health")return {status:probe};
        return {ok:false,status:404,json:async()=>({error:{code:"missing"}})};
      }};
    vm.runInNewContext(fs.readFileSync(__dirname+"/public/api-client.js","utf8"),context);
    const api=context.window.jiaoliuApi;
    await assert.rejects(api.register({email:"x@example.test",password:"unknown1"}));
    await assert.rejects(api.releaseDraft({appointmentId:"cs__a",releaseId:"test",experience:"test",variant:1}));
    const prefix=probe===404?"/api/v1":"/api/v2";
    assert.deepEqual(calls,[{url:"/api/v2/health",method:"GET"},
      {url:prefix+"/auth/register",method:"POST"},{url:prefix+"/drafts",method:"POST"}]);
  }
});
