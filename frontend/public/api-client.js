(() => {
  "use strict";

  const base = (document.documentElement.dataset.apiBase || "/api/v1").replace(/\/$/, "");
  const tokenStorageKey = "jiaoliu-access-token";
  const defaultTimeoutMs = 10_000;
  const aiTimeoutMs = 30_000;

  let memoryToken = "";
  let latestQuota = null;

  function readStoredToken() {
    if (memoryToken) return memoryToken;
    try {
      if (typeof sessionStorage !== "undefined") {
        const stored = sessionStorage.getItem(tokenStorageKey);
        if (typeof stored === "string" && stored.trim()) {
          memoryToken = stored.trim();
          return memoryToken;
        }
      }
    } catch {
      // Fall back to in-memory token when sessionStorage is unavailable.
    }
    return "";
  }

  function setToken(token) {
    memoryToken = typeof token === "string" ? token.trim() : "";
    try {
      if (typeof sessionStorage !== "undefined") {
        if (memoryToken) sessionStorage.setItem(tokenStorageKey, memoryToken);
        else sessionStorage.removeItem(tokenStorageKey);
      }
    } catch {
      // Ignore storage failures in restricted contexts.
    }
  }

  function clearToken() {
    setToken("");
    latestQuota = null;
  }

  function captureQuotaHeaders(response) {
    const getHeader = response?.headers?.get?.bind(response.headers);
    if (!getHeader) return;
    const rawLimit = getHeader("X-Quota-Limit");
    const rawRemaining = getHeader("X-Quota-Remaining");
    if (rawLimit == null || rawRemaining == null) return;
    const limit = Number.parseInt(rawLimit, 10);
    const remaining = Number.parseInt(rawRemaining, 10);
    if (!Number.isFinite(limit) || !Number.isFinite(remaining)) return;
    const resetAt = getHeader("X-Quota-Reset") || "";
    latestQuota = {
      limit,
      remaining: Math.max(0, remaining),
      used: Math.max(0, limit - remaining),
      resetAt
    };
  }

  async function request(route, { method, params, body, auth = true, v2 = false, requestKey, releaseId, signal, timeoutMs = defaultTimeoutMs } = {}) {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params || {})) {
      const values = Array.isArray(value) ? value : [value];
      for (const item of values) {
        if (item !== "" && item != null) query.append(key, item);
      }
    }
    const url = `${v2 ? "/api/v2" : base}${route}${query.size ? "?" + query.toString() : ""}`;
    const headers = { Accept: "application/json" };
    const token = auth ? readStoredToken() : "";
    if (token) headers.Authorization = `Bearer ${token}`;

    const controller = new AbortController();
    if (releaseId) headers["X-Release-ID"] = releaseId;
    if (requestKey) headers["Idempotency-Key"] = requestKey;
    if (signal) signal.addEventListener("abort", () => controller.abort(), { once: true });
    const timeout = setTimeout(() => controller.abort(), timeoutMs);
    const options = { headers, credentials: "same-origin", redirect: "error", signal: controller.signal };
    if (method) options.method = method;
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      options.method = method || "POST";
      options.body = JSON.stringify(body);
    }
    try {
      const response = await fetch(url, options);
      captureQuotaHeaders(response);
      const payload = await response.json();
      if (!response.ok) {
        if (response.status === 401 && token) clearToken();
        const err = new Error(payload.error?.message || "服务暂时不可用。");
        err.status = response.status;
        err.retryAfter = Number(response.headers?.get?.("Retry-After")) || 0;
        err.code = payload.error?.code || "";
        throw err;
      }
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
    catalog: () => request("/disciplines", { v2: true }),
    usage: () => request("/usage", { v2: true }),
    browse: (params, signal) => request("/advisors", { params, signal, v2: true }),
    personalize: (body, signal) => request("/matches", { body, signal, v2: true, requestKey: globalThis.crypto?.randomUUID?.(), timeoutMs: 35000 }),
    reorder: (body, signal) => request("/matches/reorder", { body, signal, v2: true }),
    filters: () => request("/filters"),
    advisors: ({ query, school, college, majors, sort, page, ids }) => request("/advisors", { params: { q: query, school, college, major: majors, sort, page, id: ids } }),
    advisor: id => request("/advisors/" + encodeURIComponent(id)),
    rankings: ({ field, region, period, sort, ascending, page }) => request("/rankings", {
      params: { field, region, period, sort, order: ascending === false ? "desc" : "asc", page }
    }),
    match: ({ direction, summary }) => request("/matches", { body: { direction, summary }, timeoutMs: aiTimeoutMs }),
    releaseDraft: ({ appointmentId, releaseId, experience, variant }) => request("/drafts", { v2: true, body: { appointmentId, releaseId, experience, variant } }),
    draft: ({ advisorId, experience, variant, releaseId }) => request("/drafts", { releaseId, body: { advisorId, experience, variant }, timeoutMs: aiTimeoutMs }),
    register: async ({ email, password, nickname }) => {
      const payload = { email, password };
      if (nickname) payload.nickname = nickname;
      const data = await request("/auth/register", { method: "POST", body: payload, auth: false });
      if (data.accessToken) setToken(data.accessToken);
      return data;
    },
    login: async ({ email, password }) => {
      const data = await request("/auth/login", { method: "POST", body: { email, password }, auth: false });
      if (data.accessToken) setToken(data.accessToken);
      return data;
    },
    logout: async () => {
      try {
        if (readStoredToken()) await request("/auth/logout", { method: "POST" });
      } finally {
        clearToken();
      }
    },
    me: () => request("/users/me"),
    quota: async () => {
      const data = await request("/users/me/quota");
      latestQuota = data;
      return data;
    },
    hasToken: () => Boolean(readStoredToken()),
    clearToken,
    lastQuota: () => latestQuota
  });
})();
