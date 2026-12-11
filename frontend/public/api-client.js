(() => {
  "use strict";

  const base = (document.documentElement.dataset.apiBase || "/api/v1").replace(/\/$/, "");

  async function request(route, { params, body } = {}) {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params || {})) {
      const values = Array.isArray(value) ? value : [value];
      for (const item of values) {
        if (item !== "" && item != null) query.append(key, item);
      }
    }
    const url = `${base}${route}${query.size ? "?" + query.toString() : ""}`;
    const headers = { Accept: "application/json" };
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 10_000);
    const options = { headers, credentials: "same-origin", redirect: "error", signal: controller.signal };
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      options.method = "POST";
      options.body = JSON.stringify(body);
    }
    try {
      const response = await fetch(url, options);
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error?.message || "服务暂时不可用。");
      if (!payload.data || typeof payload.data !== "object") throw new Error("服务返回的数据格式异常。");
      return payload.data;
    } catch (error) {
      if (error.name === "AbortError") throw new Error("请求超时，请稍后重试。");
      if (error instanceof SyntaxError || error instanceof TypeError) throw new Error("连接服务失败，请稍后重试。");
      throw error;
    } finally {
      clearTimeout(timeout);
    }
  }

  window.jiaoliuApi = Object.freeze({
    filters: () => request("/filters"),
    advisors: ({ query, school, college, majors, sort, page, ids }) => request("/advisors", { params: { q: query, school, college, major: majors, sort, page, id: ids } }),
    advisor: id => request("/advisors/" + encodeURIComponent(id)),
    rankings: ({ field, region, period, sort, ascending, page }) => request("/rankings", {
      params: { field, region, period, sort, order: ascending === false ? "desc" : "asc", page }
    }),
    match: ({ direction, summary }) => request("/matches", { body: { direction, summary } }),
    draft: ({ advisorId, experience, variant }) => request("/drafts", { body: { advisorId, experience, variant } })
  });
})();
