(() => {
  "use strict";

  const api = window.jiaoliuApi;
  const advisors = new Map();

  let workspace;
  const navigation = [["directory", "导师信息"], ["saved", "我的收藏"]];
  const iconPaths = {
    user: '<circle cx="12" cy="8" r="4"/><path d="M4 21v-2a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v2"/>',
    folder: '<path d="M2 7V5a1 1 0 0 1 1-1h6l3 3h9a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1Z"/>',
    tray: '<path d="M3 14 6 5h12l3 9v5H3v-5h5l2 2h4l2-2h5"/>',
    plus: '<path d="M5 12h14M12 5v14"/>',
    external: '<path d="M13 4h7v7m-1-6-8 8M10 5H6a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-4"/>',
    bookmark: '<path d="M6 4h12a1 1 0 0 1 1 1v15l-7-4.5L5 20V5a1 1 0 0 1 1-1Z"/>',
    close: '<path d="m6 6 12 12M18 6 6 18"/>',
  };
  const main = document.querySelector("#main");
  const nav = document.querySelector("#navigation");
  const accountBar = document.querySelector("#account");
  const dialog = document.querySelector("#information");
  const announce = document.querySelector("#announcement");
  const state = {
    page: getRoute(), panel: null, returnFocus: null,
    account: { user: null, quota: null, mode: "login", emailDraft: "", pending: false, error: "", dialogView: "" },
    drafts: new Map(), favorites: new Set()
  };

  function remember(items) {
    for (const advisor of items) advisors.set(advisor.id, advisor);
  }

  async function boot() {
    try {
      main.innerHTML = '<p class="empty">正在读取导师数据…</p>';
      const catalog = await api.catalog();
      if (!Array.isArray(catalog?.items) || !catalog.items.length) {
        throw new Error("暂无可用学科，请稍后重试。");
      }
      if (api.hasToken?.()) await restoreSession();
      workspace = window.createWorkspace({ catalog, state, main, api, render, remember, renderAdvisor, pagination,
        showPanel, dialog, showDialog, icon, draftFor, escapeHTML, option, notify, handleAuthOrQuotaError });
      workspace.identity(false);
      workspace.open(getRoute());
    } catch (error) {
      main.innerHTML = `<p class="empty" role="alert">${escapeHTML(error.message)} <button class="text-button" type="button" data-action="retry">重试</button></p>`;
    }
  }

  function getRoute() {
    const value = location.hash.slice(1);
    if (value === "profile") return "profile";
    if (value === "draft") return "saved";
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
    const tooltip = action === "save" ? ` aria-haspopup="dialog" data-tip="${label}"` : "";
    return `<button class="icon-button ${action}" type="button" data-action="${action}" data-id="${escapeHTML(id)}" aria-label="${label}"${stateAttribute}${tooltip}>${icon(glyph)}</button>`;
  }

  function option(value, label, selected) {
    return `<option value="${escapeHTML(value)}"${value === selected ? " selected" : ""}>${escapeHTML(label)}</option>`;
  }

  function count(value) {
    return Number.isFinite(value) ? new Intl.NumberFormat("en-US").format(value) : "—";
  }

  function notify(message) {
    announce.textContent = message;
  }

  function render() {
    nav.innerHTML = navigation.map(([key, title]) => {
      const active = key === state.page;
      return `<a class="nav-link${active ? " active" : ""}" href="#${key}"${active ? ' aria-current="page"' : ""}>${title}</a>`;
    }).join("");
    renderAccountBar();
    const page = state.page === "profile" ? renderProfile() : workspace.html();
    document.title = (state.page === "profile" ? "账户信息" : state.page === "saved" ? "我的收藏" : "导师信息") + " · 交留";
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

  function handleAuthOrQuotaError(error) {
    if (error?.status === 401 && state.account.user) {
      state.account.user = null;
      state.account.quota = null;
      api.clearToken?.();
      workspace.identity();
    }
  }

  function renderAccountBar() {
    if (!accountBar) return;
    const { user, quota } = state.account;
    const label = user ? accountDisplayName(user) : "账户信息";
    const badge = Number.isFinite(quota?.limit) ? `AI ${quota.remaining}/${quota.limit}` : "";
    accountBar.innerHTML = `<a class="account-chip" href="#profile" aria-label="账户信息"
        ${state.page === "profile" ? 'aria-current="page"' : ""}>
        ${icon("user")}<span class="account-name">${escapeHTML(label)}</span>
        ${badge ? `<span class="quota-badge">${escapeHTML(badge)}</span>` : ""}
      </a>${state.page !== "profile" && !user && api.login && !quota?.preview ? '<button class="outline account-action" type="button" data-action="open-auth">登录 / 注册</button>' : ""}`;
  }

  function renderProfile() {
    const { user, quota, pending } = state.account;
    const preview = quota?.preview || !api.login;
    const label = user ? accountDisplayName(user) : preview ? "本地预览" : "访客";
    const date = value => {
      if (!value || !Number.isFinite(Date.parse(value))) return "—";
      return new Date(value).toLocaleString("zh-CN", {dateStyle:"medium", timeStyle:"short"});
    };
    const field = (name, value) => `<div><dt>${name}</dt><dd>${escapeHTML(value || "—")}</dd></div>`;
    const known = Number.isFinite(quota?.limit) && Number.isFinite(quota?.remaining);
    const used = known ? Math.max(0, quota.limit - quota.remaining) : 0;
    return `<section class="profile-page">
      <h1>账户信息</h1>
      <div class="profile-grid">
        <section class="profile-card profile-person">
          <div class="profile-heading">
            <span class="profile-avatar" aria-hidden="true">${user ? escapeHTML(Array.from(label)[0]) : icon("user")}</span>
            <div><h2>${escapeHTML(label)}</h2><p class="muted">${user ? escapeHTML(user.email) : preview ? "示例数据 · 模板起草" : "尚未登录"}</p></div>
          </div>
          ${user ? `<dl class="account-meta">
            ${field("昵称", user.nickname || "未设置")}
            ${field("校园邮箱认证", user.isEduVerified ? "已认证" : "未认证")}
            ${field("注册时间", date(user.createdAt))}
            ${field("最近登录", date(user.lastLoginAt))}
          </dl>
          <button type="button" class="outline" data-action="logout" ${pending ? "disabled" : ""}>退出登录</button>`
          : preview ? '<p class="muted">正式服务支持账号登录和个人配额。</p>'
          : `<p>登录后可使用个人 AI 配额，并在本浏览器中单独管理该账户的收藏。</p>
            <button type="button" class="primary" data-action="open-auth">登录 / 注册</button>`}
        </section>
        <section class="profile-card">
          <div class="profile-heading"><h2>今日 AI 配额</h2>
            ${preview ? "" : '<button type="button" class="text-button" data-action="refresh-quota">刷新配额</button>'}
          </div>
          ${known ? `<p class="quota-number"><strong>${quota.remaining}</strong> / ${quota.limit} 次可用</p>
            <progress aria-label="今日剩余配额" max="${Math.max(1, quota.limit)}" value="${quota.remaining}"></progress>
            <p>今日已用 ${used} 次 · ${quota.quotaScope === "ip" ? "同一 IP 共享" : "个人账户独享"}</p>
            <p class="muted supporting">下次重置 · ${escapeHTML(date(quota.resetAt))}</p>
            ${quota.ipMasked ? `<p class="muted supporting">当前网络 · ${escapeHTML(quota.ipMasked)}（已脱敏）</p>` : ""}
            ${quota.aiEnabled === false ? '<p class="muted">当前未启用外部 AI 服务。</p>' : ""}`
          : `<p class="muted">${preview ? "本地预览不消耗 AI 配额。" : "暂时无法获取配额，请刷新重试。"}</p>`}
        </section>
        <section class="profile-card profile-library">
          <div class="profile-heading"><h2>本机收藏与草稿</h2><a href="#saved">查看我的收藏 →</a></div>
          <div class="profile-stats"><span><strong>${state.favorites.size}</strong> 位收藏导师</span>
            <span><strong>${workspace.folderCount()}</strong> 个收藏夹</span>
            <span><strong>${[...state.drafts.values()].filter(d => d.version).length}</strong> 封本页草稿</span></div>
          <p class="muted supporting">收藏和分组保存在当前浏览器，按账户区分。个人经历与草稿仅在本页保留，刷新、退出或切换账户前请先复制。</p>
        </section>
      </div>
    </section>`;
  }

  function renderQuotaHint() {
    if (!api.login || state.account.quota?.preview) return "";
    const { user, quota } = state.account;
    if (user) {
      const name = accountDisplayName(user);
      const summary = formatQuotaSummary(quota);
      return `<p class="supporting muted quota-hint">当前账号：${escapeHTML(name)}${summary ? ` · ${escapeHTML(summary)}` : ""} · <a href="#profile">账户信息</a></p>`;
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

  function openAuthDialog(mode = "login") {
    state.account.mode = mode === "register" ? "register" : "login";
    state.account.error = "";
    state.account.dialogView = "auth";
    renderAuthDialog();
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
      workspace.identity();
      notify(`已登录账号 ${accountDisplayName(result.user)}。`);
    } catch (error) {
      state.account.error = error.status === 404
        ? "当前连接的是本地演示服务，暂不支持账号登录。"
        : (error.message || "登录失败，请稍后重试。");
      renderAuthDialog();
    } finally {
      state.account.pending = false;
      if (state.account.dialogView === "auth" && dialog.open) renderAuthDialog();
      if (state.page === "profile") render();
      else renderAccountBar();
    }
  }

  async function performLogout() {
    if (state.account.pending) return;
    state.account.pending = true;
    render();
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
      workspace.identity();
      notify("已退出登录。");
    }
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

  function avatar(advisor) {
    const portrait = safeProfileAddress(advisor.portraitUrl);
    return `<span class="avatar avatar-frame" aria-hidden="true">${escapeHTML(advisor.initials)}
      ${portrait ? `<img class="portrait" src="${escapeHTML(portrait)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : ""}
    </span>`;
  }

  function profileLink(advisor) {
    if (!advisor.hasProfile) return "";
    const address = safeProfileAddress(advisor.officialProfile);
    return address ? `<a class="external" href="${escapeHTML(address)}" target="_blank" rel="noopener noreferrer">校方个人主页${icon("external")}</a>` : "";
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
      <dl class="metrics"><div><dt>${advisor.multiSource ? "已发表" : "收录"}</dt><dd>${count(advisor.publications)}</dd></div>${advisor.math || advisor.microelectronics ? "" : `<div><dt>Scholar</dt><dd>${count(advisor.citations)}</dd></div>`}</dl>
      <div class="row-actions">${iconButton("save", "bookmark", saved ? "管理收藏" : "收藏导师", advisor.id, saved)}</div>
    </article>`;
  }

  function showPanel(type, id, trigger) {
    const panel = { type, id };
    state.panel = panel;
    state.returnFocus = trigger ? { action: trigger.dataset.action, id, className: trigger.classList[0] } : null;
    render();
    document.querySelector("#drawer-title").focus({ preventScroll: true });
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
      ${advisor ? detail ? renderDetails(advisor) : renderComposer(advisor) : '<p class="empty">导师信息暂不可用。</p>'}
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
      : `<p>${escapeHTML(advisor.paper || "未收录")}</p>`}</section>
    <section class="detail-section"><h3>招生信息</h3>${advisor.admissions?.length
      ? `<ul class="detail-list">${advisor.admissions.map(notice => `<li>${admissionsLine(notice)} ${notice.url ? plainLink("查看公示", notice.url) : ""}</li>`).join("")}</ul>`
      : "<p>未公开</p>"}</section>
    ${advisor.citationSources?.length ? `<section class="detail-section"><h3>各来源总引用</h3><ul class="detail-list">${advisor.citationSources.map(item => `<li>${plainLink(item.provider,item.url)} · ${count(item.total)} <span class="muted">${escapeHTML(item.observedAt)}${item.status === "retained" ? "（历史读数）" : ""}</span></li>`).join("")}</ul><p class="supporting muted">各索引收录范围不同。${advisor.microelectronics ? "微电子引用量暂不参与排序或匹配。" : "引用排序与匹配仅使用 Google Scholar。"}</p></section>` : advisor.citationObservedAt ? `<p class="supporting muted">引用量观测于 ${escapeHTML(advisor.citationObservedAt)}</p>` : ""}
    ${iconButton("save", "bookmark", state.favorites.has(advisor.id) ? "管理收藏" : "收藏导师", advisor.id, state.favorites.has(advisor.id))}`;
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
    if (!state.drafts.has(id)) state.drafts.set(id, { subject: "", body: "", version: 0, status: "", pending: false });
    return state.drafts.get(id);
  }

  function renderComposer(advisor) {
    const draft = draftFor(advisor.id);
    const content = `<div><label class="input-label" for="draft-subject">主题</label><input class="field" id="draft-subject" value="${escapeHTML(draft.subject)}"></div>
      <div><label class="input-label" for="draft-body">正文</label><textarea class="field message" id="draft-body">${escapeHTML(draft.body)}</textarea></div>
      <div class="editor-actions"><button class="primary" type="button" data-action="copy-draft">复制邮件</button><button class="outline" type="submit"${draft.pending ? " disabled" : ""}>${draft.pending ? "正在生成…" : "重新生成"}</button></div>`;
    return `<div class="drawer-person"><h3>${escapeHTML(advisor.name)}</h3>
      <p class="affiliation">${escapeHTML(advisor.school)} ${advisor.hasProfile ? ` · ${profileLink(advisor)}` : ""}</p>
    </div><form class="editor" id="draft-form">${content}<p class="editor-status supporting" id="draft-status" role="status">${escapeHTML(draft.status)}</p>${renderQuotaHint()}</form>`;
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

  document.addEventListener("click", event => {
    const button = event.target.closest("[data-action]");
    if (!button) return;
    const { action, id, value } = button.dataset;
    switch (action) {
      case "detail": void showPanel("detail", id, button); break;
      case "save": workspace.save(id); break;
      case "close-panel": closePanel(); break;
      case "close-dialog":
        state.account.dialogView = "";
        if (typeof dialog.close === "function") dialog.close();
        break;
      case "open-auth": openAuthDialog("login"); break;
      case "auth-mode": openAuthDialog(value); break;
      case "refresh-quota":
        button.disabled = true;
        void workspace.refreshUsage();
        break;
      case "logout": void performLogout(); break;
      case "retry": void boot(); break;
      case "directory-page": return workspace.page(Number(value));
      case "copy-draft": void copyDraft(); break;
    }
  });

  dialog.addEventListener("submit", event => {
    if (event.target?.id === "auth-form") {
      event.preventDefault();
      void submitAuthForm();
    }
  });

  main.addEventListener("submit", event => {
    if (event.target.id !== "draft-form") return;
    event.preventDefault();
    void workspace.queue([state.panel.id]);
  });

  main.addEventListener("input", event => {
    const { id, value } = event.target;
    switch (id) {
      case "draft-subject": draftFor(state.panel.id).subject = value; break;
      case "draft-body": draftFor(state.panel.id).body = value; break;
    }
  });

  main.addEventListener("error", event => {
    if (event.target.classList?.contains("portrait")) event.target.hidden = true;
  }, true);

  document.addEventListener("keydown", event => {
    if (event.key !== "Escape" || dialog.open) return;
    if (state.panel) closePanel();
  });

  window.addEventListener("hashchange", () => workspace?.open(getRoute()));
  document.querySelector(".skip").addEventListener("click", event => {
    event.preventDefault();
    main.focus();
  });
  void boot();
})();
