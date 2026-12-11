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

test("I01 真实前端适配器通过接口读取、匹配和生成", async () => {
  const handler = createHandler();
  let sentBody;
  const context = {
    document: { documentElement: { dataset: { apiBase: core } } }, window: {}, URLSearchParams,
    AbortController, setTimeout, clearTimeout,
    fetch: async (url, options) => {
      sentBody = options.body ? JSON.parse(options.body) : null;
      const result = await request(url, { method: options.method, body: sentBody ?? undefined, handler });
      return { ok: result.status >= 200 && result.status < 300, json: async () => result.json };
    }
  };
  vm.runInNewContext(fs.readFileSync(__dirname + "/public/api-client.js", "utf8"), context);
  const adapter = context.window.jiaoliuApi;
  assert.equal((await adapter.filters()).schools.length, 3);
  assert.equal((await adapter.advisors({ majors: ["人工智能", "软件工程"] })).items.length, 3);
  const match = await adapter.match({ direction: "量化", summary: "模型压缩", fileName: "synthetic.pdf" });
  assert.equal(match.items[0].advisor.id, "evelyn");
  assert.deepEqual(Object.keys(sentBody), ["direction", "summary"]);
  const draft = await adapter.draft({ advisorId: "evelyn", variant: 1, experience: "I study A < B.", resume: "synthetic.pdf" });
  assert.deepEqual(Object.keys(sentBody), ["advisorId", "experience", "variant"]);
  assert.match(draft.body, /I study A < B\./);
  await assert.rejects(adapter.advisor("missing"), /没有找到这位导师/);
});

test("I02 界面从后端绘制匹配结果和低匹配草稿，并转义纯文本", async () => {
  const handler = createHandler();
  const elements = new Map();
  const element = () => ({
    innerHTML: "", textContent: "", value: "",
    events: new Map(), addEventListener(name, fn) { this.events.set(name, fn); },
    focus() {}, querySelectorAll() { return []; }
  });
  const querySelector = selector => {
    if (!elements.has(selector)) elements.set(selector, element());
    return elements.get(selector);
  };
  const document = Object.assign(element(), { querySelector, documentElement: { dataset: { apiBase: core } } });
  const window = element();
  const location = { hash: "" };
  const context = {
    document, window, location, URL, URLSearchParams, AbortController, setTimeout, clearTimeout,
    localStorage: { getItem: () => "[]" },
    fetch: async (url, options) => {
      const body = options.body ? JSON.parse(options.body) : undefined;
      const result = await request(url, { method: options.method, body, handler });
      return { ok: result.status < 400, json: async () => result.json };
    }
  };
  for (const name of ["api-client.js", "app.js"]) {
    vm.runInNewContext(fs.readFileSync(__dirname + "/public/" + name, "utf8"), context);
  }
  const flush = async () => {
    for (let step = 0; step < 3; step += 1) await new Promise(resolve => setImmediate(resolve));
  };
  await flush();
  const main = querySelector("#main");
  assert.match(main.innerHTML, /3 位导师/);
  location.hash = "#match";
  window.events.get("hashchange")();
  const submit = id => main.events.get("submit")({ target: { id }, preventDefault() {} });
  submit("match-form");
  await flush();
  assert.match(main.innerHTML, /Efficient Quantization for Language Models/);
  document.events.get("click")({
    target: { closest: () => ({ dataset: { action: "write", id: "daniel" }, classList: ["write"] }) }
  });
  assert.match(main.innerHTML, /研究方向重合较少/);
  main.events.get("input")({ target: { id: "draft-experience", value: "I compared A < B & C > D." } });
  submit("draft-form");
  await flush();
  assert.match(main.innerHTML, /Dear Professor Park/);
  assert.match(main.innerHTML, /A &lt; B &amp; C &gt; D/);
});
