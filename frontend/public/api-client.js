(() => {
  "use strict";

  const base = "/api/v2";
  const legacy = "/api/v1";
  let detectedBase;

  // Static files may roll out before the API. Probe once using a safe read,
  // never replay a write against a second API version.
  function compatibleBase() {
    if (document.documentElement.dataset.apiBase === legacy) return legacy;
    if (!detectedBase) {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 3000);
      detectedBase = fetch(base + "/health", {
        method: "GET", credentials: "same-origin", redirect: "error", cache: "no-store", signal: controller.signal
      }).then(response => response.status === 404 ? legacy : base)
        .catch(() => { detectedBase = null; return base; })
        .finally(() => clearTimeout(timer));
    }
    return detectedBase;
  }
  const tokenStorageKey = "jiaoliu-access-token";
  const defaultTimeoutMs = 10_000;
  const aiTimeoutMs = 30_000;

  const revisionKey = "jiaoliu-session-revision";
  let channel, onSessionChange;
  let revision = "";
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

  function applyToken(token, nextRevision) {
    revision = nextRevision;
    latestQuota = null;
    memoryToken = typeof token === "string" ? token.trim() : "";
    try {
      if (typeof sessionStorage !== "undefined") {
        sessionStorage.setItem(revisionKey, revision);
        if (memoryToken) sessionStorage.setItem(tokenStorageKey, memoryToken);
        else sessionStorage.removeItem(tokenStorageKey);
      }
    } catch {
      // Ignore storage failures in restricted contexts.
    }
  }

  // Only a random revision goes into persistent storage. The bearer token stays
  // in this window's session and is exchanged only with live same-origin tabs.
  function currentRevision() {
    try { return localStorage.getItem(revisionKey) || ""; }
    catch { return null; }
  }

  function setToken(token) {
    const next = globalThis.crypto?.randomUUID?.() || Date.now() + "-" + Math.random();
    try { localStorage.setItem(revisionKey, next); } catch { /* private browsing */ }
    applyToken(token, next);
    channel?.postMessage({ type: "change", token: memoryToken, revision });
  }

  function clearToken() {
    if (readStoredToken()) setToken("");
    latestQuota = null;
  }

  function syncSession() {
    const latest = currentRevision();
    if (latest && latest !== revision && readStoredToken()) {
      applyToken("", latest);
      onSessionChange?.();
    }
    if (!readStoredToken()) channel?.postMessage({ type: "request" });
  }

  if (typeof BroadcastChannel !== "undefined") {
    try {
      revision = sessionStorage.getItem(revisionKey) || "";
      channel = new BroadcastChannel("jiaoliu-auth-v1");
      channel.onmessage = ({ data }) => {
        if (data?.type === "verified") {
          if (readStoredToken()) onSessionChange?.();
          return;
        }
        if (data?.type === "request") {
          const token = readStoredToken();
          if (token) channel.postMessage({ type: "reply", token, revision });
          return;
        }
        if (!["reply", "change"].includes(data?.type) || typeof data.token !== "string" ||
            typeof data.revision !== "string") return;
        const latest = currentRevision();
        if (latest !== null && data.revision !== latest) return;
        if (data.type === "reply" && readStoredToken()) return;
        if (data.token === readStoredToken() && data.revision === revision) return;
        applyToken(data.token, data.revision);
        onSessionChange?.();
      };
      syncSession();
      window.addEventListener("storage", event => {
        if (event.key === revisionKey && event.newValue !== revision) syncSession();
      });
      window.addEventListener("pageshow", event => { if (event.persisted) syncSession(); });
    } catch { /* Session storage or channels may be disabled by the browser. */ }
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

  async function request(route, { method, params, body, auth = true, requestKey, signal, timeoutMs = defaultTimeoutMs } = {}) {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params || {})) {
      const values = Array.isArray(value) ? value : [value];
      for (const item of values) {
        if (item !== "" && item != null) query.append(key, item);
      }
    }
    const startedAt = revision;
    const needsProbe = /^\/(?:auth|users|feedback)(?:\/|$)/.test(route) || (route === "/drafts" && body?.useAI);
    const prefix = needsProbe ? await compatibleBase() : base;
    let releaseId;
    if (startedAt !== revision) throw new Error("账户已切换，请重试。");
    if (prefix === legacy && route === "/drafts") {
      releaseId = body.releaseId;
      body = { advisorId: body.appointmentId.slice(4), experience: body.experience, variant: body.variant };
    }
    const url = `${prefix}${route}${query.size ? "?" + query.toString() : ""}`;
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
      const payload = await response.json();
      if ((auth || route === "/auth/login" || route === "/auth/register") && startedAt !== revision) throw new Error("账户已切换，请重试。");
      captureQuotaHeaders(response);
      if (!response.ok) {
        if (response.status === 401 && token) {
          clearToken();
          onSessionChange?.();
        }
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
    catalog: () => request("/disciplines", { auth: false }),
    usage: () => request("/usage"),
    browse: (params, signal) => request("/advisors", { params, signal }),
    personalize: (body, signal) => request("/matches", { body, signal, requestKey: globalThis.crypto?.randomUUID?.(), timeoutMs: 35000 }),
    reorder: (body, signal) => request("/matches/reorder", { body, signal }),
    releaseDraft: ({ appointmentId, releaseId, experience, variant }) => {
      const useAI = appointmentId.startsWith("cs__");
      return request("/drafts", {
        timeoutMs: aiTimeoutMs,
        body: { appointmentId, releaseId, experience, variant, ...(useAI ? { useAI } : {}) }
      });
    },
    captchaConfig: () => request("/auth/recaptcha", { auth:false }),
    register: ({email,password,nickname,captcha}) => request("/auth/register", {
      body: {email,password,nickname: nickname || undefined,captcha}, auth:false
    }),
    confirmRegistration: token => request("/auth/register/confirm", {body:{token},auth:false}),
    login: async ({ email, password, captcha }) => {
      const data = await request("/auth/login", { method: "POST", body: { email, password, captcha }, auth: false });
      if (data.accessToken) setToken(data.accessToken);
      return data;
    },
    logout: async () => {
      const token = readStoredToken();
      try {
        if (token) await request("/auth/logout", { method: "POST" });
      } finally {
        if (token === readStoredToken()) clearToken();
      }
    },
    verifyEmail: async (token, changing = false) => {
      const path = changing ? "/auth/email-change/confirm" : "/auth/email-verification/confirm";
      const result = await request(path, { body: { token }, auth: changing });
      channel?.postMessage({ type: "verified" });
      return result;
    },
    changeEmail: body => request("/users/me/email", { body }),
    setNickname: nickname => request("/users/me/nickname", { body: { nickname } }),
    requestReset: (email, captcha) => request("/auth/password-reset/request", { body: { email, captcha }, auth: false }),
    requestSessionReset: () => request("/auth/session-reset/request", {body:{}}),
    resetPassword: (token, newPassword, bound = false) => request(
      bound ? "/auth/session-reset/confirm" : "/auth/password-reset/confirm",
      {body:{token,newPassword}, auth:bound}),
    submitFeedback: body => request("/feedback", { body }),
    feedback: id => request(id ? "/feedback/" + encodeURIComponent(id) : "/feedback"),
    me: () => request("/users/me"),
    quota: async () => {
      const data = await request("/users/me/quota");
      latestQuota = data;
      return data;
    },
    hasToken: () => Boolean(readStoredToken()),
    onSessionChange: listener => { onSessionChange = listener; },
    clearToken,
    lastQuota: () => latestQuota
  });
})();
