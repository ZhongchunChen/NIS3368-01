"use strict";

const http = require("node:http");
const fs = require("node:fs/promises");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const demoCatalog = require("./catalog.cjs");

const previewDirectory = require("./preview.js");
const api = "/api/v1";
const academicFields = ["大语言模型", "自然语言处理", "多模态", "人工智能"];
const pageSize = 30;
const directorySorts = ["relevance", "citations", "publications", "name"];
const rankSorts = ["rank", "name", "school", "academicField", "publications", "citations", "rankScore"];
const distinct = values => [...new Set(values.filter(Boolean))].sort((a, b) => a.localeCompare(b));

function makeSchema(catalog, snapshot) {
  const periods = snapshot
    ? [{ id: "all", label: `${snapshot.firstYear}–${snapshot.lastYear}` },
      { id: "recent", label: `${snapshot.lastYear - 1}–${snapshot.lastYear}` }]
    : [{ id: "all", label: "2021–2025" }, { id: "recent", label: "2024–2025" }];
  return {
    schools: distinct(catalog.map(advisor => advisor.school)),
    colleges: snapshot ? distinct(catalog.map(advisor => advisor.college)) : ["计算机学院", "信息学院", "工程学院"],
    majors: snapshot ? distinct(catalog.flatMap(advisor => advisor.majors)) : ["计算机科学与技术", "软件工程", "人工智能"],
    fields: snapshot ? ["全部方向", ...academicFields] : academicFields,
    regions: distinct(catalog.map(advisor => advisor.region)),
    periods, dataset: snapshot ? "faculty-snapshot" : "demo", snapshotDate: snapshot?.snapshotDate ?? null
  };
}

function loadSnapshot(file) {
  const snapshot = JSON.parse(readFileSync(file, "utf8"));
  if (!/^\d{4}-\d{2}-\d{2}$/.test(snapshot.snapshotDate)
    || !Number.isInteger(snapshot.firstYear) || snapshot.lastYear !== snapshot.firstYear + 4
    || !Array.isArray(snapshot.advisors) || !snapshot.advisors.length
    || snapshot.advisors.some(advisor => !/^[a-z0-9_-]{1,64}$/.test(advisor.id)
      || !Array.isArray(advisor.majors) || !Array.isArray(advisor.languages) || !Array.isArray(advisor.tags))
    || new Set(snapshot.advisors.map(advisor => advisor.id)).size !== snapshot.advisors.length) {
    throw new Error("Invalid faculty catalogue. Re-run import_faculty.py.");
  }
  return snapshot;
}
const assets = new Map([
  ["/", ["index.html", "text/html; charset=utf-8"]],
  ["/app.css", ["app.css", "text/css; charset=utf-8"]],
  ["/workspace.js", ["workspace.js", "text/javascript; charset=utf-8"]],
  ["/app.js", ["app.js", "text/javascript; charset=utf-8"]],
  ["/api-client.js", ["api-client.js", "text/javascript; charset=utf-8"]],
  ["/assets/logo.svg", ["assets/logo.svg", "image/svg+xml"]],
  ["/assets/evelyn.png", ["assets/evelyn.png", "image/png"]],
  ["/assets/maya.png", ["assets/maya.png", "image/png"]]
]);
const securityHeaders = {
  "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; form-action 'self'",
  "X-Content-Type-Options": "nosniff",
  "X-Frame-Options": "DENY",
  "Referrer-Policy": "no-referrer",
  "Cache-Control": "no-store"
};

class RequestError extends Error {
  constructor(status, code, message) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

function respond(res, status, payload, type = "application/json; charset=utf-8", headers = securityHeaders) {
  res.writeHead(status, { ...headers, "Content-Type": type });
  res.end(type.startsWith("application/json") ? JSON.stringify(payload) : payload);
}

function paramsFor(url, names) {
  for (const key of url.searchParams.keys()) {
    if (!names.includes(key)) throw new RequestError(400, "unknown_parameter", "请求包含未定义的查询参数。");
  }
  return url.searchParams;
}

function enumParam(params, name, values, fallback = "") {
  const items = params.getAll(name);
  if (!items.length) return fallback;
  if (items.length !== 1 || !values.includes(items[0])) {
    throw new RequestError(400, "invalid_parameter", `${name} 不是可用的筛选值。`);
  }
  return items[0];
}

function validateText(value, name, size, singleLine = false) {
  if (typeof value !== "string" || value.length > size
    || /\p{Cc}/u.test(singleLine ? value : value.replace(/[\r\n\t]/g, ""))) {
    throw new RequestError(400, "invalid_field", `${name} 必须为不超过 ${size} 字符的文本。`);
  }
  return value.trim();
}

async function readRecord(req, names) {
  if (!/^application\/json(?:\s*;\s*charset=utf-8)?$/i.test(req.headers["content-type"] || "")) {
    req.resume();
    throw new RequestError(415, "unsupported_media_type", "请提交 JSON 请求。");
  }
  const maxBytes = 16_384;
  if (Number(req.headers["content-length"]) > maxBytes) {
    req.resume();
    throw new RequestError(413, "body_too_large", "请求超过 16 KiB。");
  }
  const chunks = [];
  let bytes = 0;
  for await (const chunk of req.iterator({ destroyOnReturn: false })) {
    const buffer = Buffer.from(chunk);
    bytes += buffer.length;
    if (bytes > maxBytes) {
      req.resume();
      throw new RequestError(413, "body_too_large", "请求超过 16 KiB。");
    }
    chunks.push(buffer);
  }
  let record;
  try {
    const json = new TextDecoder("utf-8", { fatal: true }).decode(Buffer.concat(chunks));
    record = JSON.parse(json);
  } catch {
    throw new RequestError(400, "invalid_json", "请求正文不是有效的 UTF-8 JSON。");
  }
  if (!record || Object.getPrototypeOf(record) !== Object.prototype || Object.keys(record).some(key => !names.includes(key))) {
    throw new RequestError(400, "invalid_body", "请求字段与接口约定不符。");
  }
  return record;
}

function advisorById(catalog, id) {
  const advisor = catalog.find(item => item.id === id);
  if (!advisor) throw new RequestError(404, "advisor_not_found", "没有找到这位导师。");
  return advisor;
}

function publicAdvisor({ id, name, initials, school, college, majors, region, directions,
  academicField, publications, citations, paper, paperYear, hasProfile, officialProfile, portraitUrl,
  papers, admissions, citationObservedAt, citationSources }) {
  return {
    id, name, initials, school, college, majors, region, directions, academicField, publications,
    citations, paper, paperYear, hasProfile, officialProfile, portraitUrl, papers, admissions, citationObservedAt, citationSources
  };
}

function paginate(items, params) {
  const raw = params.get("page") ?? "1";
  if (!/^[1-9]\d{0,3}$/.test(raw)) throw new RequestError(400, "invalid_parameter", "分页参数无效。");
  const page = Number(raw);
  return { items: items.slice((page - 1) * pageSize, page * pageSize), total: items.length, page, pageSize };
}

function compare(a, b, key, direction) {
  const left = a[key];
  const right = b[key];
  if (left == null || right == null) return (left == null ? 1 : 0) - (right == null ? 1 : 0);
  const order = typeof left === "number" ? left - right : left.localeCompare(right);
  return order * direction;
}

function advisorList(catalog, schema, url) {
  const params = paramsFor(url, ["q", "school", "college", "major", "sort", "page", "id"]);
  const q = validateText(params.get("q") || "", "q", 120, true).toLowerCase().split(/\s+/).filter(Boolean);
  const school = enumParam(params, "school", schema.schools);
  const college = enumParam(params, "college", schema.colleges);
  const majors = params.getAll("major");
  if (new Set(majors).size !== majors.length || majors.some(major => !schema.majors.includes(major))) {
    throw new RequestError(400, "invalid_parameter", "专业筛选值无效。");
  }
  const sort = enumParam(params, "sort", directorySorts, "relevance");
  const ids = new Set(params.getAll("id"));
  if ([...ids].some(id => !/^[a-z0-9_-]{1,64}$/.test(id))) throw new RequestError(400, "invalid_parameter", "导师 ID 无效。");
  const items = catalog.filter(advisor => {
    if (ids.size && !ids.has(advisor.id)) return false;
    if (school && school !== advisor.school || college && college !== advisor.college) return false;
    if (majors.length && !majors.some(major => advisor.majors.includes(major))) return false;
    const data = [advisor.name, advisor.school, advisor.college, advisor.directions, advisor.paper, advisor.searchEvidence, ...advisor.majors, ...advisor.tags].join(" ").toLowerCase();
    return q.every(term => data.includes(term));
  });
  if (sort !== "relevance") items.sort((a, b) => compare(a, b, sort, sort === "name" ? 1 : -1));
  return paginate(items.map(publicAdvisor), params);
}

function academicRankings(catalog, schema, url) {
  const params = paramsFor(url, ["field", "region", "period", "sort", "order", "page"]);
  const field = enumParam(params, "field", schema.fields, schema.fields[0]);
  const region = enumParam(params, "region", schema.regions);
  const period = enumParam(params, "period", ["all", "recent"], "all");
  const sort = enumParam(params, "sort", rankSorts, "rank");
  const order = enumParam(params, "order", ["asc", "desc"], "asc");
  const snapshot = schema.dataset === "faculty-snapshot";
  const items = catalog.filter(advisor => advisor.languages.includes(field) && (!region || advisor.region === region))
    .map(advisor => {
      if (!snapshot) return period === "recent" ? { ...advisor, ...advisor.recent } : advisor;
      return { ...advisor, publications: period === "recent" ? advisor.recentPublications : advisor.publications, rankScore: null };
    })
    .sort((a, b) => compare(a, b, snapshot ? "publications" : "rankScore", -1) || a.name.localeCompare(b.name))
    .map((advisor, index) => ({
      ...publicAdvisor(advisor), rank: snapshot && advisor.publications == null ? null : index + 1,
      rankScore: advisor.rankScore
    }))
    .sort((a, b) => compare(a, b, sort, order === "asc" ? 1 : -1));
  return { ...paginate(items, params), period, dataset: schema.dataset };
}

function matchProfile(catalog, schema, record) {
  const direction = validateText(record.direction ?? "", "direction", 200, true);
  const summary = validateText(record.summary ?? "", "summary", 4000);
  if (!(direction || summary)) throw new RequestError(400, "empty_profile", "请填写研究方向或项目摘要。");
  const input = `${direction} ${summary}`.toLowerCase();
  const terms = [...new Set(input.match(/[a-z][a-z-]{2,}/g) ?? [])]
    .filter(word => !["the", "and", "for", "with", "from", "using", "research", "project"].includes(word));
  const snapshot = schema.dataset === "faculty-snapshot";
  const items = catalog.map(advisor => {
    const matches = advisor.tags.filter(tag => input.includes(tag.toLowerCase()));
    if (snapshot) {
      const evidenceWords = new Set(advisor.searchEvidence.match(/[a-z][a-z-]{2,}/g) ?? []);
      matches.push(...terms.filter(word => evidenceWords.has(word)));
    }
    return { advisor, matches: [...new Set(matches)] };
  })
    .filter(({ matches }) => matches.length > 0).sort((a, b) => b.matches.length - a.matches.length).slice(0, 30)
    .map(({ advisor, matches }) => ({
      advisor: publicAdvisor(advisor),
      level: matches.length >= 2 ? "related" : "limited",
      reason: snapshot ? `研究资料中匹配到的术语：${matches.slice(0, 3).join("、")}。`
        : matches.length >= 2 ? advisor.reason : "研究方向有一定关联，应用场景可能不同。",
      evidence: advisor.papers?.filter(paper => matches.some(term => paper.title.toLowerCase().includes(term.toLowerCase()))).slice(0, 2)
        ?? (matches.length >= 2 ? [{ title: advisor.paper, year: advisor.paperYear }] : [])
    }));
  return { items, mode: snapshot ? "snapshot-keywords" : "demo-keywords" };
}

function createDraft(catalog, record) {
  const id = validateText(record.advisorId, "advisorId", 64, true);
  const experience = validateText(record.experience ?? "", "experience", 4000);
  const variant = record.variant ?? 1;
  if (!Number.isInteger(variant) || ![1, 2].includes(variant)) {
    throw new RequestError(400, "invalid_field", "variant 必须为 1 或 2。");
  }
  const advisor = advisorById(catalog, id);
  const lastName = advisor.name.split(" ").at(-1);
  const subject = variant === 1 ? `Prospective PhD student in ${advisor.outreach}` : `PhD research enquiry — ${advisor.outreach}`;
  const opening = variant === 1 ? `I am interested in your work on ${advisor.outreach}.` : `I am writing to ask about PhD opportunities related to ${advisor.outreach}.`;
  const background = experience || "[Add a sentence about your relevant research or project.]";
  return {
    advisorId: advisor.id, subject,
    body: `Dear Professor ${lastName},\n\n${opening} ${background}\n\nMay I ask if you are considering new PhD students?\n\nBest regards,\n[Your name]`,
    mode: "demo-template"
  };
}

function createHandler({ port = 4173, generationLimit = 25, now = Date.now, snapshot = null } = {}) {
  const catalog = snapshot?.advisors ?? demoCatalog;
  const schema = makeSchema(catalog, snapshot);
  const preview = previewDirectory(catalog.map(a => ({
    ...publicAdvisor(a), languages: a.languages, tags: a.tags,
    recent: a.recent, recentPublications: a.recentPublications
  })), schema.snapshotDate);
  const headers = snapshot ? { ...securityHeaders,
    "Content-Security-Policy": securityHeaders["Content-Security-Policy"].replace("img-src 'self'", "img-src 'self' https:")
  } : securityHeaders;
  const hosts = new Set([`127.0.0.1:${port}`, `localhost:${port}`]);
  const budgets = new Map();
  return async (req, res) => {
    try {
      const host = req.headers.host;
      if (!hosts.has(host)) throw new RequestError(403, "invalid_host", "请求主机未获允许。");
      if (typeof req.url !== "string" || req.url.length > 4096 || !req.url.startsWith("/") || req.url.startsWith("//") || req.url.includes("\\")) {
        throw new RequestError(400, "invalid_url", "请求地址格式无效。");
      }
      const url = new URL(req.url, `http://${host}`);
      const asset = assets.get(url.pathname);
      if (req.method === "GET" && asset) {
        const body = await fs.readFile(path.join(__dirname, "public", asset[0]));
        respond(res, 200, body, asset[1], headers);
        return;
      }
      const advisorId = /^\/api\/v1\/advisors\/([a-z0-9_-]{1,64})$/.exec(url.pathname)?.[1];
      const v2AppointmentId = /^\/api\/v2\/advisors\/(cs__[a-z0-9_-]{1,64})$/.exec(url.pathname)?.[1];
      const getRoutes = new Map([
        ["/api/v2/health", () => ({status:"ok"})],
        ["/api/v2/disciplines", () => preview.catalog],
        ["/api/v2/usage", () => preview.usage],
        ["/api/v2/advisors", () => {
          const params = paramsFor(url, ["q", "school", "field", "period", "sort", "order", "discipline", "page", "page_size", "id", "degree", "entryYear", "ranking"]);
          const page = params.get("page") || "1";
          if (!/^[1-9]\d{0,3}$/.test(page)) throw new RequestError(400, "invalid_parameter", "分页参数无效。");
          return preview.browse({ ...Object.fromEntries(params), id: params.getAll("id"), page: Number(page) });
        }],
        [`${api}/health`, () => ({ status: "ok", mode: schema.dataset, snapshotDate: schema.snapshotDate })],
        [`${api}/filters`, () => schema],
        [`${api}/advisors`, () => advisorList(catalog, schema, url)],
        [`${api}/rankings`, () => academicRankings(catalog, schema, url)]
      ]);
      if (req.method === "GET" && (advisorId || v2AppointmentId || getRoutes.has(url.pathname))) {
        let data;
        if (advisorId) {
          data = publicAdvisor(advisorById(catalog, advisorId));
        } else if (v2AppointmentId) {
          const result = preview.browse({ id: [v2AppointmentId], page: 1 });
          if (!result.items.length) throw new RequestError(404, "advisor_not_found", "没有找到这位导师。");
          data = result.items[0];
        } else {
          data = getRoutes.get(url.pathname)();
        }
        respond(res, 200, { data });
        return;
      }
      const isMatch = url.pathname === `${api}/matches`;
      const versionedDraft = url.pathname === "/api/v2/drafts";
      const isDraft = versionedDraft || url.pathname === `${api}/drafts`;
      if (isMatch || isDraft) {
        if (req.method !== "POST") throw new RequestError(405, "method_not_allowed", "此接口要求 POST。");
        if (req.headers.origin !== `http://${host}` || req.headers["sec-fetch-site"] === "cross-site") {
          req.resume();
          throw new RequestError(403, "invalid_origin", "请求来源未获允许。");
        }
        const client = req.socket.remoteAddress || "localhost";
        const instant = now();
        const previous = budgets.get(client);
        const budget = previous && instant - previous.start < 60_000 ? previous : { start: instant, count: 0 };
        if (budget.count >= generationLimit) throw new RequestError(429, "rate_limited", "请求过于频繁，请稍后再试。");
        budget.count += 1;
        budgets.set(client, budget);
        if (versionedDraft) {
          const { appointmentId, releaseId, experience, variant } = await readRecord(req, ["appointmentId","releaseId","experience","variant","useAI"]);
          if (releaseId !== preview.catalog.releaseId) throw new RequestError(409, "stale", "资料已更新");
          if (typeof appointmentId !== "string" || !appointmentId.startsWith("cs__")) throw new RequestError(404, "not_found", "未知任职");
          const draft = createDraft(catalog, {advisorId:appointmentId.slice(4),experience,variant});
          return respond(res, 200, {data:{...draft,advisorId:appointmentId}});
        }
        const record = await readRecord(req, isMatch ? ["direction", "summary"] : ["advisorId", "experience", "variant"]);
        respond(res, 200, { data: isMatch ? matchProfile(catalog, schema, record) : createDraft(catalog, record) });
        return;
      }
      if (asset || advisorId || v2AppointmentId || getRoutes.has(url.pathname)) {
        throw new RequestError(405, "method_not_allowed", "此接口要求 GET。");
      }
      if (req.method === "GET" && !url.pathname.startsWith("/api/") && req.headers.accept?.includes("text/html")) {
        const page = await fs.readFile(path.join(__dirname, "public", "404.html"));
        return respond(res, 404, page, "text/html; charset=utf-8", headers);
      }
      throw new RequestError(404, "not_found", "找不到对应资源。");
    } catch (error) {
      if (res.headersSent || res.destroyed) return;
      if (error instanceof RequestError) {
        respond(res, error.status, { error: { code: error.code, message: error.message } });
        return;
      }
      respond(res, 500, { error: { code: "internal_error", message: "服务暂时不可用。" } });
    }
  };
}

if (require.main === module) {
  const port = Number(process.env.PORT || 4173);
  if (!Number.isInteger(port) || port < 1024 || port > 65535) {
    process.stderr.write("PORT must be an integer from 1024 to 65535.\n");
    process.exitCode = 1;
  } else {
    try {
      const snapshot = process.env.JIAOLIU_CATALOG ? loadSnapshot(process.env.JIAOLIU_CATALOG) : null;
      const server = http.createServer({ requestTimeout: 15_000, headersTimeout: 10_000, maxHeaderSize: 8192 }, createHandler({ port, snapshot }));
      server.on("error", error => { process.stderr.write(`Server startup failed: ${error.code}\n`); process.exitCode = 1; });
      server.listen(port, "127.0.0.1", () => process.stdout.write(`交留前后端联调  http://127.0.0.1:${port}/\n`));
    } catch (error) {
      process.stderr.write(`Unable to start faculty catalogue: ${error.code || "invalid_snapshot"}\n`);
      process.exitCode = 1;
    }
  }
}

module.exports = { createHandler, loadSnapshot };
