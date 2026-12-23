(() => {
  "use strict";

  const api = window.jiaoliuApi;
  const photos = new Map([["evelyn", "/assets/evelyn.png"], ["maya", "/assets/maya.png"]]);
  const advisors = new Map();

  let workspace;
  let navigation = [
    ["directory", "导师库"], ["rank", "学术排名"], ["match", "智能匹配"],
    ["draft", "套磁信"], ["saved", "我的收藏"]
  ];
  const iconPaths = {
    search: '<circle cx="10.8" cy="10.8" r="6.8"/><path d="m16 16 4.4 4.4"/>',
    chevron: '<path d="m6 9 6 6 6-6"/>',
    sort: '<path d="m8 9 4-4 4 4M8 15l4 4 4-4"/>',
    up: '<path d="m7 14 5-5 5 5"/>',
    down: '<path d="m7 10 5 5 5-5"/>',
    check: '<path d="m5 12 4 4L19 6"/>',
    external: '<path d="M13 4h7v7m-1-6-8 8M10 5H6a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-4"/>',
    write: '<path d="M15 20H5.5A2.5 2.5 0 0 1 3 17.5v-13A2.5 2.5 0 0 1 5.5 2H15a2 2 0 0 1 2 2v3M7 7h6m-6 4h3"/><path d="m11 17 1-3.8L19.9 5.3a1.6 1.6 0 0 1 2.3 2.3L14.3 15.5 11 17Z"/>',
    bookmark: '<path d="M6 4h12a1 1 0 0 1 1 1v15l-7-4.5L5 20V5a1 1 0 0 1 1-1Z"/>',
    close: '<path d="m6 6 12 12M18 6 6 18"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-8h.01"/>'
  };
  const main = document.querySelector("#main");
  const nav = document.querySelector("#navigation");
  const accountBar = document.querySelector("#account");
  const dialog = document.querySelector("#information");
  const announce = document.querySelector("#announcement");
  const initialProfile = {
    direction: "模型压缩、推理加速",
    summary: "研究大语言模型在低资源设备上的推理优化。"
  };
  const state = {
    page: getRoute(), panel: null, lastAdvisor: null, returnFocus: null,
    filters: { query: "", school: "", college: "", majors: [], sort: "relevance", page: 1 },
    college: { open: false, query: "" },
    choices: { schools: [], colleges: [], majors: [], fields: [], regions: [], periods: [] },
    directory: { items: [], total: 0, pageSize: 30, error: "", sequence: 0 },
    rank: { field: "大语言模型", region: "", period: "all", sort: "rank", ascending: true, page: 1, items: [], total: 0, pageSize: 30, error: "", sequence: 0 },
    match: { ...initialProfile, fileName: "", results: [], profile: null, note: "", pending: false },
    account: { user: null, quota: null, mode: "login", emailDraft: "", pending: false, error: "", dialogView: "" },
    drafts: new Map(), favorites: readFavorites()
  };

  function remember(items) {
    for (const advisor of items) advisors.set(advisor.id, advisor);
  }

  async function refreshDirectory(focus) {
    const view = state.directory;
    const sequence = ++view.sequence;
    view.error = "";
    try {
      const saved = state.page === "saved";
      const ids = saved ? [...state.favorites] : undefined;
      const { items, total, pageSize } = saved && !ids.length
        ? { items: [], total: 0, pageSize: 30 }
        : await api.advisors({ ...state.filters, ids });
      if (sequence !== view.sequence) return;
      view.items = items;
      view.total = total ?? items.length;
      view.pageSize = pageSize || 30;
      if (state.filters.page > 1 && !items.length && view.total) {
        state.filters.page = Math.ceil(view.total / view.pageSize);
        await refreshDirectory(focus);
        return;
      }
      remember(items);
    } catch (error) {
      if (sequence !== view.sequence) return;
      view.error = error.message;
      view.items = [];
      view.total = 0;
    }
    if (["directory", "draft", "saved"].includes(state.page)) {
      render();
      focus?.();
    }
  }

  async function refreshRank(focusId) {
    const view = state.rank;
    const sequence = ++view.sequence;
    view.error = "";
    try {
      const { items, total, pageSize } = await api.rankings(view);
      if (sequence !== view.sequence) return;
      view.items = items;
      view.total = total ?? items.length;
      view.pageSize = pageSize || 30;
      remember(items.filter(advisor => !advisors.has(advisor.id)));
    } catch (error) {
      if (sequence !== view.sequence) return;
      view.error = error.message;
      view.items = [];
      view.total = 0;
    }
    if (state.page === "rank") {
      render();
      if (focusId) document.getElementById(focusId)?.focus({ preventScroll: true });
    }
  }

  async function runMatch({ direction, summary }, renderForm = true) {
    const matching = state.match;
    if (matching.pending) return;
    matching.pending = true;
    matching.note = "";
    if (renderForm) render();
    try {
      const { items } = await api.match({ direction, summary });
      syncQuotaFromHeaders();
      matching.profile = { direction, summary };
      matching.results = items;
      remember(items.map(result => result.advisor));
      notify(`找到 ${items.length} 位相关导师。`);
    } catch (error) {
      syncQuotaFromHeaders();
      handleAuthOrQuotaError(error);
      matching.note = formatGenerationError(error);
    } finally {
      matching.pending = false;
      if (renderForm && state.page === "match") render();
      else renderAccountBar();
    }
  }

  async function boot() {
    try {
      const catalog = window.createWorkspace && await api.catalog().catch(() => null);
      if (catalog?.items?.length && catalog.workspaceEnabled !== false) {
        if (api.hasToken?.()) await restoreSession();
        navigation = [["directory", "导师信息"], ["saved", "我的收藏"]];
        workspace = window.createWorkspace({ catalog, state, main, api, render, remember, renderAdvisor, pagination,
          showPanel, draftFor, escapeHTML, option, notify, handleAuthOrQuotaError });
        workspace.identity(false);
        openPage(getRoute());
        return;
      }
      state.choices = await api.filters();
      if (state.choices.dataset === "faculty-snapshot") state.rank.field = state.choices.fields[0] || "";
      if (!state.choices.fields.includes(state.rank.field)) state.rank.field = state.choices.fields[0] || "";
      const tasks = [refreshDirectory(), refreshRank()];
      if (api.hasToken?.()) tasks.push(restoreSession());
      await Promise.all(tasks);
      openPage(getRoute());
    } catch (error) {
      main.innerHTML = `<p class="empty" role="alert">${escapeHTML(error.message)} <button class="text-button" type="button" data-action="retry">重试</button></p>`;
    }
  }

  function getRoute() {
    const value = location.hash.slice(1);
    if (workspace && value === "draft") return "saved";
    return navigation.some(([key]) => key === value) ? value : "directory";
  }

  function escapeHTML(value) {
    return String(value ?? "").replace(/[&<>"']/g, character => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    })[character]);
  }

  function icon(name) {
    return `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${iconPaths[name]}</svg>`;
  }

  function iconButton(action, glyph, label, id = "", pressed = null) {
    const stateAttribute = pressed === null ? "" : ` aria-pressed="${pressed}"`;
    const tooltip = action === "write" || action === "save" ? ` data-tip="${label}"` : "";
    return `<button class="icon-button ${action}" type="button" data-action="${action}" data-id="${escapeHTML(id)}" aria-label="${label}"${stateAttribute}${tooltip}>${icon(glyph)}</button>`;
  }

  function option(value, label, selected) {
    return `<option value="${escapeHTML(value)}"${value === selected ? " selected" : ""}>${escapeHTML(label)}</option>`;
  }

  function select(id, options, selected, label = "") {
    return `<div class="select-wrap"><select class="select" id="${id}"${label ? ` aria-label="${label}"` : ""}>${options.map(([key, title]) => option(key, title, selected)).join("")}</select>${icon("chevron")}</div>`;
  }

  function count(value) {
    return Number.isFinite(value) ? new Intl.NumberFormat("en-US").format(value) : "—";
  }

  function readFavorites() {
    try {
      const saved = JSON.parse(localStorage.getItem("jiaoliu-favorites") || "[]");
      return new Set(Array.isArray(saved) ? saved.filter(id => typeof id === "string" && /^[a-z0-9_-]{1,64}$/.test(id)) : []);
    } catch {
      return new Set();
    }
  }

  function notify(message) {
    announce.textContent = message;
  }

  function openPage(page) {
    if (workspace) return workspace.open(page);
    const needsDirectory = state.page === "saved" || page === "saved";
    state.page = page;
    state.college.open = false;
    state.panel = page === "draft" ? { type: "composer", id: state.lastAdvisor } : null;
    render();
    if (needsDirectory) {
      state.filters.page = 1;
      void refreshDirectory();
    }
  }

  function render() {
    nav.innerHTML = navigation.map(([key, title]) => {
      const active = key === state.page;
      return `<a class="nav-link${active ? " active" : ""}" href="#${key}"${active ? ' aria-current="page"' : ""}>${title}</a>`;
    }).join("");
    renderAccountBar();
    const page = workspace ? workspace.html() : state.page === "rank" ? renderRank() : state.page === "match" ? renderMatch() : renderDirectory();
    const drawerClass = state.panel?.type === "composer" ? " has-composer" : state.panel ? " has-drawer" : "";
    main.innerHTML = `<div class="workspace${drawerClass}"><div class="page">${page}</div>${state.panel ? renderPanel() : ""}</div>`;
  }

  function accountDisplayName(user) {
    return (user?.nickname || user?.email || "").trim();
  }

  function formatQuotaSummary(quota) {
    if (!quota || !Number.isFinite(quota.limit)) return "";
    return `今日 AI 配额 ${quota.remaining}/${quota.limit}`;
  }

  function syncQuotaFromHeaders() {
    const headerQuota = api.lastQuota?.();
    if (!headerQuota) return;
    state.account.quota = { ...(state.account.quota || {}), ...headerQuota };
  }

  function handleAuthOrQuotaError(error) {
    if (error?.status === 401 && state.account.user) {
      state.account.user = null;
      state.account.quota = null;
      api.clearToken?.();
      workspace?.identity();
    }
  }

  function formatGenerationError(error) {
    if (error?.status === 429 && !state.account.user) {
      return `${error.message} 登录账号后可获得独立每日 AI 配额。`;
    }
    return error?.message || "服务暂时不可用。";
  }

  function renderAccountBar() {
    if (!accountBar) return;
    const { user, quota, pending } = state.account;
    if (user) {
      const label = accountDisplayName(user);
      const badge = quota && Number.isFinite(quota.limit) ? `AI ${quota.remaining}/${quota.limit}` : "";
      accountBar.innerHTML = `<button class="account-chip" type="button" data-action="open-account" aria-label="查看账号与 AI 配额">
        <span class="account-name">${escapeHTML(label)}</span>${badge ? `<span class="quota-badge">${escapeHTML(badge)}</span>` : ""}
      </button><button class="outline account-action" type="button" data-action="logout"${pending ? " disabled" : ""}>退出</button>`;
      return;
    }
    const anonBadge = quota && Number.isFinite(quota.limit) ? `匿名 AI ${quota.remaining}/${quota.limit}` : "";
    accountBar.innerHTML = `${anonBadge ? `<span class="quota-badge muted">${escapeHTML(anonBadge)}</span>` : ""}<button class="outline account-action" type="button" data-action="open-auth">登录 / 注册</button>`;
  }

  function renderQuotaHint() {
    const { user, quota } = state.account;
    if (user) {
      const name = accountDisplayName(user);
      const summary = formatQuotaSummary(quota);
      return `<p class="supporting muted quota-hint">当前账号：${escapeHTML(name)}${summary ? ` · ${escapeHTML(summary)}` : ""} · <button class="text-button" type="button" data-action="open-account">账号与配额</button></p>`;
    }
    const prefix = quota && Number.isFinite(quota.limit) ? `当前匿名 IP ${escapeHTML(formatQuotaSummary(quota))}；` : "未登录时按 IP 共享每日 AI 配额；";
    return `<p class="supporting muted quota-hint">${prefix}<button class="text-button" type="button" data-action="open-auth">登录 / 注册</button>获取个人配额</p>`;
  }

  async function restoreSession() {
    try {
      const user = await api.me();
      state.account.user = user;
      state.account.quota = await api.quota().catch(() => state.account.quota);
    } catch {
      state.account.user = null;
      state.account.quota = null;
      api.clearToken?.();
    }
  }

  function renderAuthDialog() {
    const isRegister = state.account.mode === "register";
    const { pending, error, emailDraft } = state.account;
    showDialog(isRegister ? "注册账号" : "登录交留", `<div class="auth-tabs" role="tablist" aria-label="账号操作">
      <button class="auth-tab${!isRegister ? " active" : ""}" type="button" role="tab" aria-selected="${!isRegister}" data-action="auth-mode" data-value="login">登录</button>
      <button class="auth-tab${isRegister ? " active" : ""}" type="button" role="tab" aria-selected="${isRegister}" data-action="auth-mode" data-value="register">注册</button>
    </div>
    <p class="supporting muted">登录后可按个人账号独立计算每日 AI 匹配与套磁信配额，不与其他同网络用户共享。</p>
    <form class="auth-form" id="auth-form">
      <div><label class="input-label" for="auth-email">邮箱</label><input class="field" id="auth-email" type="email" autocomplete="email" maxlength="128" required value="${escapeHTML(emailDraft)}" placeholder="name@example.edu"></div>
      <div><label class="input-label" for="auth-password">密码</label><input class="field" id="auth-password" type="password" autocomplete="${isRegister ? "new-password" : "current-password"}" minlength="8" maxlength="72" required placeholder="8 至 72 位字符"></div>
      ${isRegister ? '<div><label class="input-label" for="auth-nickname">昵称（选填）</label><input class="field" id="auth-nickname" type="text" autocomplete="nickname" maxlength="64" placeholder="用于页面展示"></div>' : ""}
      ${error ? `<p class="auth-error" role="alert">${escapeHTML(error)}</p>` : ""}
      <button class="primary" type="submit"${pending ? " disabled" : ""}>${pending ? "正在提交…" : isRegister ? "注册并登录" : "登录"}</button>
    </form>`);
  }

  function renderAccountDialog() {
    const { user, quota, pending } = state.account;
    if (!user) {
      openAuthDialog("login");
      return;
    }
    const tierLabel = user.aiQuotaTier >= 2 || user.isEduVerified ? "校园认证版" : "基础版";
    const quotaBlock = quota && Number.isFinite(quota.limit)
      ? `<dl class="account-meta">
          <div><dt>配额等级</dt><dd>${escapeHTML(tierLabel)}</dd></div>
          <div><dt>今日剩余</dt><dd>${escapeHTML(`${quota.remaining} / ${quota.limit}`)}</dd></div>
          <div><dt>已使用</dt><dd>${escapeHTML(String(quota.used ?? Math.max(0, quota.limit - quota.remaining)))}</dd></div>
          ${quota.resetAt ? `<div><dt>下次重置</dt><dd>${escapeHTML(quota.resetAt)}</dd></div>` : ""}
        </dl>`
      : '<p class="supporting muted">配额状态将在下次 AI 调用或刷新后更新（本地演示服务不包含配额统计）。</p>';
    showDialog("账号与 AI 配额", `<div class="account-summary">
      <p><strong>${escapeHTML(accountDisplayName(user))}</strong></p>
      <p class="supporting muted">${escapeHTML(user.email)}</p>
      ${quotaBlock}
      <div class="editor-actions">
        <button class="outline" type="button" data-action="refresh-quota"${pending ? " disabled" : ""}>刷新配额</button>
        <button class="outline" type="button" data-action="logout"${pending ? " disabled" : ""}>退出登录</button>
      </div>
    </div>`);
  }

  function openAuthDialog(mode = "login") {
    state.account.mode = mode === "register" ? "register" : "login";
    state.account.error = "";
    state.account.dialogView = "auth";
    renderAuthDialog();
  }

  function openAccountDialog() {
    state.account.dialogView = "account";
    renderAccountDialog();
    if (state.account.user && api.quota) {
      void api.quota().then(quota => {
        state.account.quota = quota;
        renderAccountBar();
        if (state.account.dialogView === "account" && dialog.open) renderAccountDialog();
      }).catch(() => {});
    }
  }

  async function submitAuthForm() {
    if (state.account.pending) return;
    const emailInput = dialog.querySelector?.("#auth-email") || document.querySelector("#auth-email");
    const passwordInput = dialog.querySelector?.("#auth-password") || document.querySelector("#auth-password");
    const nicknameInput = dialog.querySelector?.("#auth-nickname") || document.querySelector("#auth-nickname");
    const email = (emailInput?.value || "").trim();
    const password = passwordInput?.value || "";
    const nickname = (nicknameInput?.value || "").trim();
    state.account.emailDraft = email;
    if (!email || !password) {
      state.account.error = "请填写邮箱和密码。";
      renderAuthDialog();
      return;
    }
    state.account.pending = true;
    state.account.error = "";
    renderAuthDialog();
    try {
      const result = state.account.mode === "register"
        ? await api.register({ email, password, nickname })
        : await api.login({ email, password });
      state.account.user = result.user;
      state.account.emailDraft = "";
      state.account.quota = await api.quota().catch(() => null);
      state.account.dialogView = "";
      if (typeof dialog.close === "function" && dialog.open) dialog.close();
      render();
      workspace?.identity();
      notify(`已登录账号 ${accountDisplayName(result.user)}。`);
    } catch (error) {
      state.account.error = error.status === 404
        ? "当前连接的是本地演示服务，暂不支持账号登录。"
        : (error.message || "登录失败，请稍后重试。");
      renderAuthDialog();
    } finally {
      state.account.pending = false;
      if (state.account.dialogView === "auth" && dialog.open) renderAuthDialog();
      renderAccountBar();
    }
  }

  async function performLogout() {
    if (state.account.pending) return;
    state.account.pending = true;
    renderAccountBar();
    try {
      await api.logout();
    } catch {
      api.clearToken?.();
    } finally {
      state.account.pending = false;
      state.account.user = null;
      state.account.quota = null;
      state.account.dialogView = "";
      if (typeof dialog.close === "function" && dialog.open) dialog.close();
      render();
      workspace?.identity();
      notify("已退出登录。");
    }
  }

  function availableColleges() {
    if (!state.filters.school) return state.choices.colleges;
    return [...new Set([...advisors.values()].filter(advisor => advisor.school === state.filters.school).map(advisor => advisor.college))];
  }

  function renderCollegeOptions() {
    const query = state.college.query.trim().toLowerCase();
    const options = ["", ...availableColleges()].filter(college => (college || "全部学院").toLowerCase().includes(query));
    if (!options.length) return '<p class="college-empty">未找到对应学院</p>';
    return options.map(college => {
      const selected = college === state.filters.college;
      return `<button class="college-option" type="button" data-action="college-option" data-value="${escapeHTML(college)}" aria-pressed="${selected}">${escapeHTML(college || "全部学院")}${selected ? icon("check") : ""}</button>`;
    }).join("");
  }

  function renderFilters() {
    const filters = state.filters;
    return `<aside class="filters" aria-label="筛选">
      <section class="filter-group">
        <label class="filter-label" for="school">院校</label>
        ${select("school", [["", "全部院校"], ...state.choices.schools.map(school => [school, school])], filters.school)}
      </section>
      <section class="filter-group" id="college-filter">
        <span class="filter-label" id="college-label">学院</span>
        <button type="button" class="field combo" id="college-trigger" data-action="college-toggle" aria-labelledby="college-label college-value" aria-controls="college-menu" aria-expanded="${state.college.open}">
          <span id="college-value">${escapeHTML(filters.college || "全部学院")}</span>${icon("chevron")}
        </button>
        <div id="college-menu" class="college-menu"${state.college.open ? "" : " hidden"}>
          <input type="search" class="field" id="college-query" placeholder="搜索学院" aria-label="搜索学院" value="${escapeHTML(state.college.query)}">
          <div class="college-options" id="college-options">${renderCollegeOptions()}</div>
        </div>
      </section>
      <section class="filter-group" aria-labelledby="major-label">
        <span class="filter-label" id="major-label">专业</span>
        <div class="major-options">
          ${state.choices.majors.map(major => `<label class="check"><input type="checkbox" name="major" value="${escapeHTML(major)}"${filters.majors.includes(major) ? " checked" : ""}><span>${escapeHTML(major)}</span></label>`).join("")}
        </div>
      </section>
    </aside>`;
  }

  function directoryResults() {
    const items = state.directory.items;
    return state.page === "saved" ? items.filter(advisor => state.favorites.has(advisor.id)) : items;
  }

  function pagination(scope, page, total, size) {
    const pages = Math.max(1, Math.ceil(total / size));
    if (pages < 2) return "";
    return `<nav class="pagination" aria-label="分页">
      <button class="outline" type="button" data-action="${scope}-page" data-value="${page - 1}"${page <= 1 ? " disabled" : ""}>上一页</button>
      <span>第 ${page} / ${pages} 页</span>
      <button class="outline" type="button" data-action="${scope}-page" data-value="${page + 1}"${page >= pages ? " disabled" : ""}>下一页</button>
    </nav>`;
  }

  function renderDirectory() {
    const savedPage = state.page === "saved";
    const results = directoryResults();
    const title = savedPage ? "我的收藏" : "导师库";
    const empty = savedPage && !state.favorites.size ? "还没有收藏导师。" : "没有找到符合条件的导师。";
    return `<section class="page-intro">
      <h1>${title}</h1>
      <form class="search" id="advisor-search">
        <div class="search-box">${icon("search")}
          <input type="search" id="search-query" maxlength="120" aria-label="搜索导师、院校或研究方向" placeholder="搜索导师、院校或研究方向" value="${escapeHTML(state.filters.query)}">
        </div>
        <button class="primary" type="submit">搜索</button>
      </form>
    </section>
    <div class="directory-grid">
      ${renderFilters()}
      <section class="results" aria-label="导师列表">
        <div class="result-head">
          <h2>${count(state.directory.total)} 位导师</h2>
          ${select("directory-sort", [["relevance", "排序：相关度"], ["citations", "排序：Google Scholar 引用"], ["publications", "排序：论文数"], ["name", "排序：姓名"]], state.filters.sort, "排序")}
        </div>
        ${state.directory.error ? `<p class="empty" role="alert">${escapeHTML(state.directory.error)} <button class="text-button" type="button" data-action="retry-directory">重试</button></p>` :
          results.length ? results.map(renderAdvisor).join("") : `<p class="empty">${empty} <button class="text-button" type="button" data-action="${savedPage && !state.favorites.size ? "go-directory" : "clear-filters"}">${savedPage && !state.favorites.size ? "浏览导师库" : "清除筛选"}</button></p>`}
        ${pagination("directory", state.filters.page, state.directory.total, state.directory.pageSize)}
        <footer class="result-footer"><button class="text-button" type="button" data-action="sources">数据来源与统计口径</button></footer>
      </section>
    </div>`;
  }

  function avatar(advisor) {
    const portrait = safeProfileAddress(advisor.portraitUrl) || (state.choices.dataset === "demo" ? photos.get(advisor.id) : "");
    return `<span class="avatar avatar-frame" aria-hidden="true">${escapeHTML(advisor.initials)}
      ${portrait ? `<img class="portrait" src="${escapeHTML(portrait)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : ""}
    </span>`;
  }

  function profileLink(advisor) {
    if (!advisor.hasProfile) return "";
    const address = safeProfileAddress(advisor.officialProfile);
    if (address) return `<a class="external" href="${escapeHTML(address)}" target="_blank" rel="noopener noreferrer">校方个人主页${icon("external")}</a>`;
    return `<button type="button" class="text-button external" data-action="profile" data-id="${escapeHTML(advisor.id)}">校方个人主页${icon("external")}</button>`;
  }

  function safeProfileAddress(value) {
    if (typeof value !== "string") return "";
    try {
      const address = new URL(value);
      return address.protocol === "https:" && !address.username && !address.password ? address.href : "";
    } catch {
      return "";
    }
  }

  function renderAdvisor(advisor) {
    const citation = !workspace && advisor.citationSources?.find(item => Number.isFinite(item.total));
    const selected = state.panel?.id === advisor.id;
    const saved = state.favorites.has(advisor.id);
    return `<article class="advisor-row${selected ? " selected" : ""}" aria-label="${escapeHTML(advisor.name)}">
      <div class="identity">
        <button class="avatar-button" type="button" data-action="detail" data-id="${escapeHTML(advisor.id)}" aria-label="查看 ${escapeHTML(advisor.name)} 的详情">${avatar(advisor)}</button>
        <div>
          <h3><button class="name-button" type="button" data-action="detail" data-id="${escapeHTML(advisor.id)}">${escapeHTML(advisor.name)}</button></h3>
          <p class="affiliation">${escapeHTML(advisor.school)}</p>
          <p class="research">${escapeHTML(advisor.directions)}</p>
          ${advisor.hasProfile ? `<p class="profile-line">${profileLink(advisor)}</p>` : ""}
        </div>
      </div>
      <dl class="metrics"><div><dt>${workspace ? advisor.multiSource ? "已发表" : "收录" : "论文"}</dt><dd>${count(advisor.publications)}</dd></div>${advisor.math || advisor.microelectronics ? "" : `<div><dt>${workspace ? "Scholar" : escapeHTML(citation?.provider ?? "引用")}</dt><dd>${count(citation?.total ?? advisor.citations)}</dd></div>`}</dl>
      <div class="row-actions">${workspace ? "" : iconButton("write", "write", "写套磁信", advisor.id)}${iconButton("save", "bookmark", saved ? "取消收藏" : "收藏导师", advisor.id, saved)}</div>
    </article>`;
  }

  function renderMatch() {
    const matching = state.match;
    return `<section class="match-page">
      <h1>智能匹配</h1>
      <div class="match-layout">
        <form class="match-form" id="match-form">
          <h2>申请资料</h2>
          <div class="match-inputs">
            <div><label class="input-label" for="match-direction">研究方向</label><input class="field" id="match-direction" maxlength="200" value="${escapeHTML(matching.direction)}" placeholder="例如 模型压缩、推理加速"></div>
            <div><label class="input-label" for="match-summary">项目或论文摘要</label><textarea class="field" id="match-summary" maxlength="4000" placeholder="填写希望用于匹配的项目或论文">${escapeHTML(matching.summary)}</textarea></div>
            <div>
              <span class="input-label" id="resume-label">简历（选填）</span>
              <input type="file" id="resume" class="visually-hidden" tabindex="-1" aria-labelledby="resume-label" accept=".pdf,.docx,.txt">
              <div class="file-line">
                <button class="outline" type="button" data-action="upload">上传简历</button>
                ${matching.fileName ? `<span class="supporting">${escapeHTML(matching.fileName)}</span> <button class="text-button supporting" type="button" data-action="remove-resume">移除</button>` : ""}
              </div>
            </div>
            <button class="primary" type="submit"${matching.pending ? " disabled" : ""}>${matching.pending ? "正在匹配…" : "开始匹配"}</button>
            <p><button class="text-button" type="button" data-action="privacy">查看将提交的内容</button></p>
            ${renderQuotaHint()}
            ${matching.note ? `<p class="supporting muted" role="status">${escapeHTML(matching.note)}</p>` : ""}
          </div>
        </form>
        <section class="match-results" aria-label="匹配结果">
          <h2>匹配结果</h2>
          ${matching.results.length ? matching.results.map(renderMatchResult).join("") : `<p class="empty">${matching.profile ? "暂未找到相关导师。可以补充关键词或论文摘要后重试。" : "填写申请资料后，点击「开始匹配」。"}</p>`}
        </section>
      </div>
    </section>`;
  }

  function renderMatchResult(result) {
    const { advisor, reason, evidence } = result;
    return `<article class="match-row" aria-label="${escapeHTML(advisor.name)}">
      <div class="identity">
        <button class="avatar-button" type="button" data-action="detail" data-id="${escapeHTML(advisor.id)}" aria-label="查看 ${escapeHTML(advisor.name)} 的详情">${avatar(advisor)}</button>
        <div>
          <h3><button class="name-button" type="button" data-action="detail" data-id="${escapeHTML(advisor.id)}">${escapeHTML(advisor.name)}</button></h3>
          <p class="affiliation">${escapeHTML(advisor.school)}</p><p class="research">${escapeHTML(advisor.directions)}</p>
        </div>
      </div>
      <div class="evidence">
        <p>${escapeHTML(reason)}</p>
        ${evidence.length ? `<p>相关论文 <button class="text-button" type="button" data-action="paper" data-id="${escapeHTML(advisor.id)}">${escapeHTML(evidence[0].title)}</button></p>` : ""}
      </div>
      <div class="row-actions">
        ${iconButton("write", "write", "写套磁信", advisor.id)}
        <button class="text-button" type="button" data-action="detail" data-id="${escapeHTML(advisor.id)}">查看导师</button>
      </div>
    </article>`;
  }

  function renderRank() {
    const columns = [["rank", "排名"], ["name", "导师"], ["school", "院校"], ["academicField", "研究方向"], ["publications", "论文数"], ["citations", "引用量"]];
    if (state.choices.dataset === "demo") columns.push(["rankScore", "综合评分"]);
    const activeState = state.rank;
    const rows = activeState.items;
    return `<section class="ranking"><h1>学术排名</h1>
      <div class="rank-filters">
        <div class="rank-filter"><label for="rank-field">研究领域</label>${select("rank-field", state.choices.fields.map(field => [field, field]), activeState.field)}</div>
        <div class="rank-filter"><label for="rank-region">地区</label>${select("rank-region", [["", "全部地区"], ...state.choices.regions.map(region => [region, region])], activeState.region)}</div>
        <div class="rank-filter"><label for="rank-period">统计年份</label>${select("rank-period", (state.choices.periods || []).map(period => [period.id, period.label]), activeState.period)}</div>
        <button class="text-button" type="button" data-action="ranking-rules">排名规则</button>
      </div>
      <div class="table-scroll"><table class="rank-table" aria-label="导师学术排名">
        <thead><tr>${columns.map(([key, title]) => {
          const active = key === activeState.sort;
          const order = active ? ` aria-sort="${activeState.ascending ? "ascending" : "descending"}"` : "";
          return `<th scope="col"${order}><button type="button" data-action="rank-sort" data-value="${key}">${title}${icon(active ? activeState.ascending ? "up" : "down" : "sort")}</button></th>`;
        }).join("")}</tr></thead>
        <tbody>${rows.map(advisor => `<tr><td class="numeric">${count(advisor.rank)}</td>
          <td><button class="text-button" type="button" data-action="detail" data-id="${escapeHTML(advisor.id)}">${escapeHTML(advisor.name)}</button></td>
          <td>${escapeHTML(advisor.school)}</td><td>${escapeHTML(advisor.academicField)}</td><td class="numeric">${count(advisor.publications)}</td>
          <td class="numeric">${count(advisor.citations)}</td>${state.choices.dataset === "demo" ? `<td class="numeric">${advisor.rankScore.toFixed(1)}</td>` : ""}</tr>`).join("")
          || `<tr><td colspan="${columns.length}">没有符合条件的导师。</td></tr>`}</tbody>
      </table></div>
      ${pagination("rank", activeState.page, activeState.total, activeState.pageSize)}
      ${activeState.error ? `<p class="empty" role="alert">${escapeHTML(activeState.error)} <button class="text-button" data-action="retry-rank">重试</button></p>` : ""}
      <p class="rank-source"><button class="text-button" type="button" data-action="sources">数据来源与统计口径</button></p>
    </section>`;
  }

  async function showPanel(type, id, trigger) {
    state.lastAdvisor = id;
    const panel = { type, id };
    state.panel = panel;
    state.returnFocus = trigger ? { action: trigger.dataset.action, id, className: trigger.classList[0] } : null;
    render();
    document.querySelector("#drawer-title").focus({ preventScroll: true });
    if (type === "detail" && !workspace) {
      try {
        remember([await api.advisor(id)]);
        if (state.panel === panel) render();
      } catch (error) {
        if (state.panel === panel) notify(error.message);
      }
    }
  }

  function closePanel() {
    const returnFocus = state.returnFocus;
    state.panel = null;
    state.returnFocus = null;
    render();
    if (returnFocus) {
      const candidates = main.querySelectorAll("[data-action][data-id]");
      const target = [...candidates].find(button => button.dataset.action === returnFocus.action
        && button.dataset.id === returnFocus.id && button.classList[0] === returnFocus.className);
      target?.focus({ preventScroll: true });
    }
  }

  function renderPanel() {
    const advisor = advisors.get(state.panel.id);
    const detail = state.panel.type === "detail";
    const title = detail ? "导师详情" : "套磁信";
    return `<aside class="drawer" aria-labelledby="drawer-title">
      <div class="drawer-head"><h2 id="drawer-title" tabindex="-1">${title}</h2>${iconButton("close-panel", "close", "关闭面板")}</div>
      ${advisor ? detail ? renderDetails(advisor) : renderComposer(advisor) : '<p class="empty">请在导师列表中选择一位导师，点击信纸笔图标开始起草。</p>'}
    </aside>`;
  }

  function renderDetails(advisor) {
    return `<div class="drawer-person identity">${avatar(advisor)}<div>
      <h3>${escapeHTML(advisor.name)}</h3><p class="affiliation">${escapeHTML(advisor.school)}</p>
      ${profileLink(advisor)}
    </div></div>
    ${advisor.microelectronics ? `<section class="detail-section"><h3>微电子方向依据</h3>
      <p>${advisor.microelectronics.tier === "label" ? "仅有短标签，请核对个人主页。" : "方向来自公开页面或个人署名论文。"}</p>
      <p>${advisor.microelectronics.sources.map((url, i) => plainLink("查看来源 " + (i+1), url)).join(" · ")}</p></section>` : ""}
    ${advisor.math ? `<section class="detail-section"><h3>数学项目</h3>
      <p>${escapeHTML(advisor.math.programName)} · ${plainLink("院系名录", advisor.math.sourceUrl)} · ${plainLink("项目申请说明", advisor.math.admissionsUrl)}</p>
      <p class="supporting">个人指导资格和当前招生情况尚未核实。论文只统计可归属到该导师的期刊成果。</p></section>` : ""}
    <section class="detail-section"><h3>研究方向</h3><p>${escapeHTML(advisor.directions)}</p></section>
    <section class="detail-section"><h3>近期论文</h3>${advisor.papers?.length
      ? `<ul class="detail-list">${advisor.papers.map(paper => `<li>${plainLink(paper.title, paper.url)} <span class="muted">${escapeHTML(paper.year)} · ${({published:"已发表",preprint:"预印本",other:"状态未定"})[paper.kind] || "历史收录"}</span></li>`).join("")}</ul>`
      : advisor.paper ? `<p><button class="text-button" type="button" data-action="paper" data-id="${escapeHTML(advisor.id)}">${escapeHTML(advisor.paper)}</button></p>` : "<p>未收录</p>"}</section>
    <section class="detail-section"><h3>招生信息</h3>${advisor.admissions?.length
      ? `<ul class="detail-list">${advisor.admissions.map(notice => `<li>${admissionsLine(notice)} ${notice.url ? plainLink("查看公示", notice.url) : ""}</li>`).join("")}</ul>`
      : "<p>未公开</p>"}</section>
    ${advisor.citationSources?.length ? `<section class="detail-section"><h3>各来源总引用</h3><ul class="detail-list">${advisor.citationSources.map(item => `<li>${plainLink(item.provider,item.url)} · ${count(item.total)} <span class="muted">${escapeHTML(item.observedAt)}${item.status === "retained" ? "（历史读数）" : ""}</span></li>`).join("")}</ul><p class="supporting muted">各索引收录范围不同。${advisor.microelectronics ? "微电子引用量暂不参与排序或匹配。" : "引用排序与匹配仅使用 Google Scholar。"}</p></section>` : advisor.citationObservedAt ? `<p class="supporting muted">引用量观测于 ${escapeHTML(advisor.citationObservedAt)}</p>` : ""}
    ${workspace ? iconButton("save","bookmark",state.favorites.has(advisor.id) ? "取消收藏" : "收藏导师",advisor.id,state.favorites.has(advisor.id)) : `<button class="primary detail-action" type="button" data-action="write" data-id="${escapeHTML(advisor.id)}">${icon("write")}写套磁信</button>`}`;
  }

  function plainLink(label, value) {
    const address = safeProfileAddress(value);
    return address ? `<a href="${escapeHTML(address)}" target="_blank" rel="noopener noreferrer">${escapeHTML(label)}</a>` : escapeHTML(label);
  }

  function admissionsLine(notice) {
    const basis = notice.yearBasis === "entry" ? "入学年" : "公告年份";
    const minimum = notice.plannedMin;
    const maximum = notice.plannedMax;
    let places = "名额未公开";
    if (minimum != null && maximum != null) places = minimum === maximum ? `${minimum} 人` : `${minimum}–${maximum} 人`;
    else if (minimum != null) places = `至少 ${minimum} 人`;
    else if (maximum != null) places = `至多 ${maximum} 人`;
    return `${escapeHTML(notice.year)} ${basis} · ${escapeHTML(notice.degree)} · ${places}`;
  }

  function draftFor(id) {
    if (!state.drafts.has(id)) state.drafts.set(id, { experience: "", subject: "", body: "", version: 0, status: "", pending: false });
    return state.drafts.get(id);
  }

  function isLowMatch(advisor) {
    if (!state.match.profile) return false;
    const matched = state.match.results.find(result => result.advisor.id === advisor.id);
    return !matched || matched.level === "limited";
  }

  function renderComposer(advisor) {
    const draft = draftFor(advisor.id);
    const warning = isLowMatch(advisor) ? `<div class="warning"><strong>${icon("info")}研究方向重合较少</strong><button class="text-button" type="button" data-action="match-information" data-id="${escapeHTML(advisor.id)}">查看匹配详情</button></div>` : "";
    const content = draft.version ? `<div><label class="input-label" for="draft-subject">主题</label><input class="field" id="draft-subject" value="${escapeHTML(draft.subject)}"></div>
      <div><label class="input-label" for="draft-body">正文</label><textarea class="field message" id="draft-body">${escapeHTML(draft.body)}</textarea></div>
      <div class="editor-actions"><button class="primary" type="button" data-action="copy-draft">复制邮件</button><button class="outline" type="submit"${draft.pending ? " disabled" : ""}>${draft.pending ? "正在生成…" : "重新生成"}</button></div>`
      : `<div><label class="input-label" for="draft-experience">想强调的经历</label><textarea class="field" id="draft-experience" maxlength="4000" placeholder="填写与导师研究相关的项目或论文">${escapeHTML(draft.experience)}</textarea></div>
      <button class="primary" type="submit"${draft.pending ? " disabled" : ""}>${draft.pending ? "正在生成…" : "生成草稿"}</button>`;
    return `<div class="drawer-person"><h3>${escapeHTML(advisor.name)}</h3>
      <p class="affiliation">${escapeHTML(advisor.school)} ${advisor.hasProfile ? ` · ${profileLink(advisor)}` : ""}</p>
    </div>${warning}<form class="editor" id="draft-form">${content}<p class="editor-status supporting" id="draft-status" role="status">${escapeHTML(draft.status)}</p>${renderQuotaHint()}</form>`;
  }

  async function createDraft(advisorId) {
    const draft = draftFor(advisorId);
    if (draft.pending) return;
    draft.pending = true;
    draft.status = "";
    render();
    try {
      const result = await api.draft({ advisorId, experience: draft.experience, variant: draft.version % 2 + 1 });
      syncQuotaFromHeaders();
      draft.subject = result.subject;
      draft.body = result.body;
      draft.version += 1;
      draft.status = draft.version > 1 ? "草稿已重新生成。" : "草稿已生成，可编辑主题和正文。";
    } catch (error) {
      syncQuotaFromHeaders();
      handleAuthOrQuotaError(error);
      draft.status = formatGenerationError(error);
    } finally {
      draft.pending = false;
      if (state.panel?.id === advisorId && state.panel.type === "composer") {
        render();
        document.querySelector("#draft-subject")?.focus({ preventScroll: true });
      } else {
        renderAccountBar();
      }
    }
  }

  async function copyDraft() {
    const draft = draftFor(state.panel.id);
    const content = `${draft.subject}\n\n${draft.body}`;
    try {
      await navigator.clipboard.writeText(content);
      draft.status = "邮件主题和正文已复制。";
    } catch {
      const temporary = document.createElement("textarea");
      temporary.value = content;
      temporary.setAttribute("readonly", "");
      temporary.className = "visually-hidden";
      document.body.append(temporary);
      temporary.select();
      let copied = false;
      try { copied = document.execCommand("copy"); } catch { copied = false; }
      temporary.remove();
      draft.status = copied ? "邮件主题和正文已复制。" : "请选中主题和正文手动复制。";
    }
    const status = document.querySelector("#draft-status");
    if (status) status.textContent = draft.status;
    document.querySelector('[data-action="copy-draft"]')?.focus({ preventScroll: true });
  }

  function showDialog(title, html) {
    dialog.innerHTML = `<header><h2 id="information-title">${title}</h2>${iconButton("close-dialog", "close", "关闭")}</header>${html}`;
    if (typeof dialog.showModal === "function" && !dialog.open) dialog.showModal();
  }

  function infoAction(action, id) {
    const advisor = advisors.get(id);
    switch (action) {
      case "sources":
        showDialog("数据来源与统计口径", state.choices.dataset === "faculty-snapshot"
          ? `<p>资料快照日期为 ${escapeHTML(state.choices.snapshotDate)}。论文数按收录记录去重，包含预印本及发表状态待核的条目。引用量按来源分别列出。未收录的数据用「—」展示。</p>`
          : "<p>本界面使用虚构导师、院校和示例数据。</p>");
        break;
      case "ranking-rules":
        showDialog("排名规则", state.choices.dataset === "faculty-snapshot"
          ? "<p>默认按所选年份内的去重论文记录数降序排列，包含预印本及发表状态待核的条目。点击表头可改变排序。引用量列为全时段观察值。</p>"
          : "<p>按研究领域列出示例导师，默认按综合评分从高到低排列。点击表头可按单列排序。</p>");
        break;
      case "profile":
        showDialog("校方个人主页", `<p><strong>${escapeHTML(advisor.name)}</strong> · ${escapeHTML(advisor.school)}</p><p>这条记录是虚构示例。接入真实导师档案后，此处直达对应的学校或院系个人主页。</p>`);
        break;
      case "paper":
        showDialog("代表论文", `<p><strong>${escapeHTML(advisor.paper)}</strong></p><p>${escapeHTML(advisor.name)} · ${escapeHTML(advisor.paperYear)} · 示例论文</p>`);
        break;
      case "privacy":
        showDialog("查看将提交的内容", `<ul><li>研究方向：${escapeHTML(state.match.direction || "未填写")}</li><li>项目或论文摘要：${escapeHTML(state.match.summary || "未填写")}</li></ul><p>附件仅在本页展示文件名。联调接口接收上面两项文本。</p>`);
        break;
      case "match-information":
        showDialog("匹配详情", `<p>${escapeHTML(advisor.name)} 的研究方向为：${escapeHTML(advisor.directions)}。</p><p>与当前填写的申请方向重合较少。可以结合相关论文继续判断，也可以直接起草邮件。</p>`);
        break;
    }
  }

  function toggleCollege() {
    state.college.open = !state.college.open;
    state.college.query = "";
    render();
    const target = state.college.open ? "#college-query" : "#college-trigger";
    document.querySelector(target)?.focus({ preventScroll: true });
  }

  function toggleSaved(id) {
    if (workspace) return workspace.save(id);
    const wasSaved = state.favorites.has(id);
    if (wasSaved) state.favorites.delete(id);
    else state.favorites.add(id);
    try {
      localStorage.setItem("jiaoliu-favorites", JSON.stringify([...state.favorites]));
    } catch {
      // 收藏仍可在当前页面使用。
    }
    if (state.page === "saved" && wasSaved && state.panel?.id === id) state.panel = null;
    render();
    const target = [...main.querySelectorAll('[data-action="save"]')].find(button => button.dataset.id === id);
    target?.focus({ preventScroll: true });
    notify(wasSaved ? "已取消收藏。" : "已收藏导师。");
    if (state.page === "saved") void refreshDirectory();
  }


  document.addEventListener("click", event => {
    const button = event.target.closest("[data-action]");
    if (!button) {
      if (state.college.open && !event.target.closest("#college-filter")) {
        state.college.open = false;
        const menu = document.querySelector("#college-menu");
        const trigger = document.querySelector("#college-trigger");
        if (menu) menu.hidden = true;
        trigger?.setAttribute("aria-expanded", "false");
      }
      return;
    }
    const { action, id, value } = button.dataset;
    switch (action) {
      case "detail": void showPanel("detail", id, button); break;
      case "write": if (workspace) break; void showPanel("composer", id, button); break;
      case "save": toggleSaved(id); break;
      case "close-panel": closePanel(); break;
      case "close-dialog":
        state.account.dialogView = "";
        if (typeof dialog.close === "function") dialog.close();
        break;
      case "open-auth": openAuthDialog("login"); break;
      case "open-account": openAccountDialog(); break;
      case "auth-mode": openAuthDialog(value); break;
      case "refresh-quota":
        if (state.account.user && api.quota) {
          void api.quota().then(quota => {
            state.account.quota = quota;
            renderAccountBar();
            if (state.account.dialogView === "account") renderAccountDialog();
          }).catch(error => {
            handleAuthOrQuotaError(error);
            renderAccountBar();
          });
        }
        break;
      case "logout": void performLogout(); break;
      case "college-toggle": toggleCollege(); break;
      case "college-option":
        state.filters.college = value;
        state.filters.page = 1;
        toggleCollege();
        void refreshDirectory(() => document.querySelector("#college-trigger")?.focus({ preventScroll: true }));
        break;
      case "clear-filters":
        state.filters = { query: "", school: "", college: "", majors: [], sort: "relevance", page: 1 };
        void refreshDirectory(() => document.querySelector("#search-query")?.focus());
        break;
      case "retry": void boot(); break;
      case "retry-directory": void refreshDirectory(); break;
      case "retry-rank": void refreshRank(); break;
      case "directory-page": if (workspace) return workspace.page(Number(value)); state.filters.page = Number(value); void refreshDirectory(); break;
      case "rank-page": state.rank.page = Number(value); void refreshRank(); break;
      case "go-directory": location.hash = "directory"; break;
      case "rank-sort":
        state.rank.ascending = state.rank.sort === value ? !state.rank.ascending : ["rank", "name", "school", "academicField"].includes(value);
        state.rank.sort = value;
        state.rank.page = 1;
        void refreshRank();
        break;
      case "upload": document.querySelector("#resume")?.click(); break;
      case "remove-resume":
        state.match.fileName = "";
        render();
        main.querySelector('[data-action="upload"]')?.focus();
        break;
      case "copy-draft": void copyDraft(); break;
      default: infoAction(action, id);
    }
  });

  dialog.addEventListener("submit", event => {
    if (event.target?.id === "auth-form") {
      event.preventDefault();
      void submitAuthForm();
    }
  });

  main.addEventListener("submit", event => {
    event.preventDefault();
    switch (event.target.id) {
      case "advisor-search":
        state.filters.query = document.querySelector("#search-query").value;
        state.filters.page = 1;
        void refreshDirectory(() => {
          notify(state.directory.error || `找到 ${directoryResults().length} 位导师。`);
          document.querySelector("#search-query")?.focus({ preventScroll: true });
        });
        break;
      case "match-form": {
        const { direction, summary } = state.match;
        void runMatch({ direction, summary });
        break;
      }
      case "draft-form":
        if (workspace) void workspace.queue([state.panel.id]);
        else void createDraft(state.panel.id);
        break;
    }
  });

  main.addEventListener("input", event => {
    const { id, value } = event.target;
    switch (id) {
      case "college-query":
        state.college.query = value;
        document.querySelector("#college-options").innerHTML = renderCollegeOptions();
        break;
      case "match-direction": state.match.direction = value; break;
      case "match-summary": state.match.summary = value; break;
      case "draft-experience": draftFor(state.panel.id).experience = value; break;
      case "draft-subject": draftFor(state.panel.id).subject = value; break;
      case "draft-body": draftFor(state.panel.id).body = value; break;
    }
  });

  main.addEventListener("change", event => {
    const { id, value, name, checked, files } = event.target;
    if (name === "major") {
      state.filters.majors = checked ? [...state.filters.majors, value] : state.filters.majors.filter(major => major !== value);
      state.filters.page = 1;
      void refreshDirectory(() => {
        [...main.querySelectorAll('[name="major"]')].find(input => input.value === value)?.focus({ preventScroll: true });
      });
      return;
    }
    switch (id) {
      case "school":
        state.filters.school = value;
        if (!availableColleges().includes(state.filters.college)) state.filters.college = "";
        state.college.open = false;
        break;
      case "directory-sort": state.filters.sort = value; break;
      case "rank-field": state.rank.field = value; state.rank.page = 1; void refreshRank(id); return;
      case "rank-region": state.rank.region = value; state.rank.page = 1; void refreshRank(id); return;
      case "rank-period": state.rank.period = value; state.rank.page = 1; void refreshRank(id); return;
      case "resume":
        state.match.fileName = files?.[0]?.name || "";
        state.match.note = "";
        render();
        return;
      default: return;
    }
    state.filters.page = 1;
    void refreshDirectory(() => document.getElementById(id)?.focus({ preventScroll: true }));
  });

  main.addEventListener("error", event => {
    if (event.target.classList?.contains("portrait")) event.target.hidden = true;
  }, true);

  document.addEventListener("keydown", event => {
    if (event.key !== "Escape" || dialog.open) return;
    if (state.college.open) toggleCollege();
    else if (state.panel) closePanel();
  });

  window.addEventListener("hashchange", () => openPage(getRoute()));
  document.querySelector(".skip").addEventListener("click", event => {
    event.preventDefault();
    main.focus();
  });
  void boot();
})();
