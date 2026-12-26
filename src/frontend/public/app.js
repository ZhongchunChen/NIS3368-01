(() => {
  "use strict";

  const api = window.jiaoliuApi;
  const advisors = new Map();

  let workspace;
  const navigation = [["directory", "导师信息"], ["saved", "我的收藏"]];
  const iconPaths = {
    edit: '<path d="M14 5l5 5M4 20l5-1L21 7a2 2 0 0 0 0-3l-1-1a2 2 0 0 0-3 0L5 15Z"/>',
    user: '<circle cx="12" cy="8" r="4"/><path d="M4 21v-2a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v2"/>',
    folder: '<path d="M2 7V5a1 1 0 0 1 1-1h6l3 3h9a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1Z"/>',
    tray: '<path d="M3 14 6 5h12l3 9v5H3v-5h5l2 2h4l2-2h5"/>',
    plus: '<path d="M5 12h14M12 5v14"/>',
    noProfile: '<path d="M3 3l18 18M7 3h12a2 2 0 0 1 2 2v12M3 7v12a2 2 0 0 0 2 2h12M14 7h3v3"/>',
    external: '<path d="M13 4h7v7m-1-6-8 8M10 5H6a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-4"/>',
    bookmark: '<path d="M6 4h12a1 1 0 0 1 1 1v15l-7-4.5L5 20V5a1 1 0 0 1 1-1Z"/>',
    close: '<path d="m6 6 12 12M18 6 6 18"/>',
    github: '<path fill="currentColor" stroke="none" d="M12 .5C5.37.5 0 5.87 0 12.5c0 5.3 3.44 9.8 8.21 11.39.6.11.82-.26.82-.58v-2.04c-3.34.73-4.04-1.61-4.04-1.61-.55-1.39-1.33-1.76-1.33-1.76-1.09-.74.08-.73.08-.73 1.2.08 1.84 1.24 1.84 1.24 1.07 1.84 2.81 1.31 3.49 1 .11-.78.42-1.31.76-1.61-2.67-.3-5.47-1.33-5.47-5.93 0-1.31.47-2.38 1.24-3.22-.12-.3-.54-1.52.12-3.18 0 0 1.01-.32 3.3 1.23a11.5 11.5 0 0 1 6 0c2.29-1.55 3.3-1.23 3.3-1.23.66 1.66.24 2.88.12 3.18.77.84 1.24 1.91 1.24 3.22 0 4.61-2.81 5.63-5.48 5.92.43.37.82 1.1.82 2.22v3.29c0 .32.22.7.83.58A12.01 12.01 0 0 0 24 12.5C24 5.87 18.63.5 12 .5Z"/>',
  };
  const main = document.querySelector("#main");
  const nav = document.querySelector("#navigation");
  const accountBar = document.querySelector("#account");
  const dialog = document.querySelector("#information");
  const announce = document.querySelector("#announcement");
  const repository = "https://github.com/ZhongchunChen/NIS3368-01";
  const infoPages = {
    terms: {
      title: "服务条款",
      sections: [
        ["服务范围", "交留提供导师检索、研究方向匹配、收藏和套磁信起草。你可以以访客身份使用，也可以注册账户并验证邮箱后使用个人 AI 配额。"],
        ["数据与匹配", "导师资料按学科和快照日期更新。论文和引用的收录范围因来源而异，短标签可能无法完整反映研究方向。项目开放申请不代表导师正在招生，申请前请核对院系公告和导师主页。匹配分数反映当前筛选条件和权重，不代表录取概率。"],
        ["使用约定", "请使用有权提供的材料，如实描述个人经历。请勿冒用身份、批量发送骚扰邮件或干扰服务运行。"],
        ["起草与发送", "生成结果可能包含错误。请核对导师姓名、研究成果和个人经历，再复制到自己的邮箱发送。交留不会代发邮件。"],
        ["配额与可用性", "访客和未验证邮箱的用户按 IP 共享每日配额，邮箱验证后按账户计算。额度按北京时间每日重置。模型不可用时，匹配和起草可能改用关键词或模板。"],
      ],
    },
    privacy: {
      title: "隐私政策",
      sections: [
        ["账户与用量", "交留使用邮箱、昵称和登录记录管理账户。服务使用 IP 地址或账户标识进行限流和配额统计。账户页显示经过掩码处理的网络地址。"],
        ["验证码和邮件", "使用站内图片验证码时，服务会将验证信息与当前网络地址关联，提交一次或三分钟后失效。申请注册、找回密码或换绑邮箱时，邮件服务商会处理收件地址和确认邮件。请勿转发确认链接。"],
        ["浏览器中的数据", "同一浏览器会话中的本站窗口共享登录状态，在任一窗口退出会同步退出其他窗口。收藏与分组按访客或账户保存在当前浏览器，退出后仍会保留。你可以取消收藏、删除分组，或通过浏览器清除本站数据。"],
        ["匹配与起草", "提交匹配时，服务会接收研究方向、项目摘要和偏好。起草时会提交个人经历输入框中的文字。语义检索、推荐理由和部分草稿可能使用外部模型。系统会尝试遮盖邮箱、电话号码等信息，仍请在提交前移除敏感内容。"],
        ["模型服务", "使用 AI 搜索时，通义将查询文字转成向量，以便与导师公开研究资料匹配。生成推荐理由和部分草稿时，DeepSeek 会处理相关的输入和导师研究资料。只使用目录筛选时，无需提供个人经历。"],
        ["结果保存", "为支持分页和重排，服务端会将匹配候选、评分特征和推荐理由等缓存最多 15 分钟。个人经历和草稿在前端仅保留于当前页面，刷新、退出或切换账户前请复制需要的内容。"],
      ],
    },
    license: {
      title: "开放源代码协议",
      sections: [
        ["项目代码", '交留的项目代码采用 <a href="https://github.com/the-shop/mitnc/blob/main/LICENSE">MIT + NO CLAUDE License（MITNC-1.0）</a>。可在 <a href="' + repository + '">GitHub 仓库</a> 查阅源代码。'],
        ["第三方组件", "项目使用 Gin、GORM、FastAPI、Chroma 等组件。各组件的许可条件和版权声明见相应项目随附的许可证文件。"],
        ["数据与资料", "导师资料、论文信息和院校标识来自不同来源。使用这些内容时，请分别查看原始来源的使用条件。"],
      ],
    },
    about: {
      title: "关于交留",
      sections: [
        ["交留是什么", "交留帮助准备申请美国研究生项目的学生查找导师、比较研究方向，并整理联系计划。当前覆盖计算机科学、数学、微电子与生物学。"],
        ["从研究方向到导师名单", "在「导师信息」中选择学科，输入关键词，点击「添加筛选条件」选择院校或领域。启用 AI 搜索后，还可以添加研究方向、项目摘要或首选院校，再调整匹配权重。"],
        ["整理收藏与起草", "收藏导师后，可以按申请项目或研究主题建立收藏夹。在「我的收藏」中跨组勾选导师，填写个人经历，逐封生成、编辑并复制邮件。"],
        ["数据来源", "导师任职、研究方向和招生信息主要来自院系名录、导师主页、实验室网站和公开招生公告。计算机科学与微电子的论文记录综合 DBLP、OpenAlex、Crossref 等来源。数学项目使用院系公布的项目信息，并通过 OpenAlex 匹配论文。生物学论文来自院校和导师页面，部分记录附有 PubMed 链接。"],
        ["统计与更新", "各学科独立更新。论文数按所选区间内的发表年份统计，数学的完整统计期为最近七个完整自然年。Google Scholar、OpenAlex 和 Semantic Scholar 的引用量分别展示，不合并计算。缺失的数值以「—」表示。"],
        ["信息反馈", '如果发现信息有误，欢迎在 <a href="' + repository + '/issues">GitHub Issues</a> 提供导师页面和公开来源。'],
      ],
    },
  };
  const isInfoPage = page => Object.hasOwn(infoPages, page);
  const pageTitles = { ...Object.fromEntries(navigation), profile: "账户信息", feedback: "意见反馈", missing: "404" };
  const footer = document.querySelector(".site-footer") || main.insertAdjacentElement("afterend", document.createElement("footer"));
  const logoSrc = document.querySelector?.('link[rel="icon"]')?.getAttribute?.("href") || "/assets/logo.svg";
  footer.className = "site-footer";
  footer.innerHTML = `
    <div class="footer-inner">
      <div class="footer-brand"><span class="footer-logo"><img class="brand-mark" src="${escapeHTML(logoSrc)}" alt="" width="20" height="20"><strong>交留</strong></span>
        <a class="footer-github" href="${repository}" target="_blank" rel="noopener noreferrer">${icon("github")}<span>GitHub</span></a>
        <span data-icp hidden>ICP备案号待补充</span>
      </div>
      <nav aria-label="网站信息"><a href="#feedback">意见反馈</a>${Object.entries(infoPages).map(([key, page]) =>
        `<a href="#${key}">${page.title}</a>`).join("")}</nav>
    </div>`;

  function renderInfo(page) {
    return `<article class="info-page">${page.sections.map(([title, text]) =>
      `<section><h2>${title}</h2><p>${text}</p></section>`).join("")}</article>`;
  }

  // Keep the registration fields intact even when a new tab cannot load.
  function readAgreement(key) {
    const page = infoPages[key];
    const reader = document.createElement("dialog");
    reader.className = "policy-reader";
    reader.setAttribute("aria-labelledby", "policy-title");
    reader.innerHTML = `<header><h2 id="policy-title">${page.title}</h2>
      <button type="button" class="outline" autofocus>返回表单</button></header>${renderInfo(page)}`;
    reader.querySelector("button").onclick = () => reader.close();
    reader.addEventListener("close", () => reader.remove(), {once:true});
    document.body.append(reader);
    reader.showModal();
  }

  let mailAction;
  const state = {
    page: getRoute(), panel: null, returnFocus: null,
    account: { user: null, quota: null, mode: "login", emailDraft: "", pending: false, error: "", dialogView: "" },
    drafts: new Map(), favorites: new Set()
  };

  const libraryKey = () => "jiaoliu:v2:" + (state.account.user?.emailVerifiedAt ? state.account.user.publicId : "visitor");
  function readLibrary() {
    const storageKey = libraryKey();
    let favorites = new Set();
    const groups = new Map();
    const valid = (id) => typeof id === "string" && /^[a-z0-9_-]{1,96}$/.test(id);
    const upgrade = (id) => (id.includes("__") ? id : "cs__" + id);
    try {
      const data = JSON.parse(localStorage.getItem(storageKey) || "{}");
      favorites = new Set((data.ids || []).filter(valid).map(upgrade));
      for (const [key, ids] of data.groups || []) {
        if (typeof key === "string" && key.length <= 32) {
          // Earlier versions allowed custom folders named 全部 or 未分组.
          let name = key;
          for (let i = 1; ["全部", "未分组"].includes(name) || groups.has(name); i++)
            name = key.slice(0, 24) + " (" + i + ")";
          groups.set(
            name,
            new Set(
              ids
                .filter(valid)
                .map(upgrade)
                .filter((id) => favorites.has(id)),
            ),
          );
        }
      }
    } catch {
      notify("本机收藏不可用，仍可在本页收藏。");
    }
    return { favorites, groups };
  }

  function remember(items) {
    for (const advisor of items) advisors.set(advisor.id, advisor);
  }

  const loader = '<section class="catalog-loader" role="status"><strong>正在加载导师数据…</strong><i></i><i></i><i></i></section>';
  const needsCatalog = page => page === "directory" || page === "saved";
  let loadingCatalog = false;
  function showCatalogError(error) {
    const route = getRoute();
    if (!needsCatalog(route)) return;
    state.page = route;
    renderNavigation();
    const empty = error.code === "no_snapshot" ||
      (error.status === 503 && error.message === "no available snapshot");
    const title = empty ? "暂无导师数据" : "导师数据加载失败";
    const hint = empty ? "导师信息尚未发布，请稍后再试。" : "暂时无法获取导师信息，请稍后重试。";
    document.title = title + " · 交留";
    main.innerHTML = `<section class="missing-page" role="alert">
      <strong>${error.status === 503 || empty ? "503" : icon("tray")}</strong>
      <h1>${title}</h1>
      <p>${hint}</p>
      <button class="primary" type="button" data-action="retry">重试</button>
    </section>`;
  }

  async function boot() {
    if (loadingCatalog) return;
    loadingCatalog = true;
    try {
      main.innerHTML = loader;
      const catalog = await api.catalog();
      if (!Array.isArray(catalog?.items)) return showCatalogError({});
      if (!catalog.items.length) return showCatalogError({ code: "no_snapshot" });
      if (!needsCatalog(getRoute())) return;
      if (api.hasToken?.() && !state.account.user) await restoreSession();
      if (!needsCatalog(getRoute())) return;
      workspace = window.createWorkspace({ catalog, state, main, api, render, remember, renderAdvisor, pagination,
        showPanel, dialog, showDialog, icon, draftFor, escapeHTML, option, notify, handleAuthOrQuotaError,
        libraryKey, readLibrary, refreshUsage });
      workspace.identity(false);
      workspace.open(getRoute(), state.account.dialogView === "action");
    } catch (error) {
      showCatalogError(error);
    } finally {
      loadingCatalog = false;
    }
  }

  async function openAccountPage(page) {
    if (api.hasToken?.() && !state.account.user) {
      main.innerHTML = '<p class="empty" role="status">正在读取账户…</p>';
      await restoreSession();
    }
    if (workspace || getRoute() !== page) return;
    render();
    void refreshUsage();
  }

  function navigate(keepDialog = false) {
    const page = getRoute();
    if (page !== "mail-action") mailAction = null;
    if (dialog.open && ["mail-action","forgot-password"].includes(page)) dialog.close();
    if (!workspace) state.page = page;
    if (!workspace && dialog.open && !keepDialog && state.account.dialogView !== "action") dialog.close();
    if (workspace) workspace.open(page, keepDialog);
    else if (page === "feedback" || page === "profile") void openAccountPage(page);
    else if (!needsCatalog(page)) render();
    else if (!loadingCatalog) void boot();
    else main.innerHTML = loader;
    window.scrollTo(0, 0);
  }

  function getRoute() {
    const value = location.hash.slice(1);
    if (value === "mail-action" || value === "forgot-password") return value;
    if (value === "profile" || isInfoPage(value)) return value;
    if (/^feedback(?:\/[a-z0-9_-]{1,255})?$/i.test(value)) return "feedback";
    if (["", "match", "rank", "main"].includes(value)) return "directory";
    if (value === "draft") return "saved";
    return navigation.some(([key]) => key === value) ? value : "missing";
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

  function renderNavigation() {
    nav.innerHTML = navigation.map(([key, title]) => {
      const active = key === state.page;
      return `<a class="nav-link${active ? " active" : ""}" href="#${key}"${active ? ' aria-current="page"' : ""}>${title}</a>`;
    }).join("");
    renderAccountBar();
  }

  function render() {
    if (!workspace && needsCatalog(state.page)) return renderNavigation();
    renderNavigation();
    if (state.page === "mail-action" || state.page === "forgot-password") return renderMailPage();
    const info = isInfoPage(state.page) ? infoPages[state.page] : null;
    const title = info?.title || pageTitles[state.page];
    const page = info ? renderInfo(info) : state.page === "profile" ? renderProfile() :
      state.page === "feedback" ? renderFeedback() :
      state.page === "missing" ? `<section class="missing-page">
        <strong>404</strong>
        <h1>找不到这个页面</h1>
        <p>链接可能已失效，请检查网址或返回导师列表。</p>
        <a class="primary" href="#directory">返回导师信息</a>
      </section>` : workspace.html();
    document.title = title + " · 交留";
    for (const link of document.querySelectorAll(".site-footer nav a")) {
      if (link.hash === "#" + state.page) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
    const intro = state.page === "missing" ? "" : `<header class="page-intro"><h1>${title}</h1></header>`;
    const drawerClass = state.panel?.type === "composer" ? " has-composer" : state.panel ? " has-drawer" : "";
    const scrollTop = main.querySelector?.(".filter-scroll")?.scrollTop || 0;
    main.innerHTML = `<div class="workspace${drawerClass}"><div class="page">${intro}${page}</div>${state.panel ? renderPanel() : ""}</div>`;
    const scroll = main.querySelector?.(".filter-scroll");
    if (scroll) scroll.scrollTop = scrollTop;
    if (state.page === "feedback" && state.account.user?.emailVerifiedAt) void loadTickets();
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
      refreshIdentity();
    }
  }

  function renderAccountBar() {
    if (!accountBar) return;
    const { user, quota } = state.account;
    const label = user ? accountDisplayName(user) : "账户信息";
    const badge = Number.isFinite(quota?.limit) ? `AI ${quota.remaining}/${quota.limit}` : "";
    accountBar.innerHTML = `<a class="account-chip" data-signed-in="${Boolean(user)}" href="#profile" aria-label="账户信息"
        ${state.page === "profile" ? 'aria-current="page"' : ""}>
        ${icon("user")}<span class="account-name">${escapeHTML(label)}</span>
        ${badge ? `<span class="quota-badge">${escapeHTML(badge)}</span>` : ""}
      </a>${workspace && state.page !== "profile" && !user && api.login && !quota?.preview ? '<button class="outline account-action" type="button" data-action="open-auth">登录 / 注册</button>' : ""}`;
  }

  function renderProfile() {
    const library = workspace ? null : readLibrary();
    const { user, quota } = state.account;
    const preview = quota?.preview || !api.login;
    const nickname = user?.nickname?.trim() || "";
    const nicknameField = !user?.emailVerifiedAt ? escapeHTML(nickname || "未设置")
      : nickname ? escapeHTML(nickname) + iconButton("edit-nickname", "edit", "修改昵称")
      : '<button class="text-button" type="button" data-action="edit-nickname">设置昵称</button>';
    const label = user ? accountDisplayName(user) : preview ? "本地预览" : "访客";
    const date = value => {
      if (!value || !Number.isFinite(Date.parse(value))) return "—";
      return new Date(value).toLocaleString("zh-CN", {dateStyle:"medium", timeStyle:"short"});
    };
    const emailCooldownAt = user?.emailChangeAvailableAt ? Date.parse(user.emailChangeAvailableAt) : NaN;
    const emailCooling = Number.isFinite(emailCooldownAt) && emailCooldownAt > Date.now();
    const emailChangeLabel = emailCooling ? `30 天内已换绑，${date(user.emailChangeAvailableAt)} 后可换绑` : "换绑邮箱";
    const editEmailButton = `<button class="icon-button edit-email" type="button" data-action="edit-email" aria-label="${escapeHTML(emailChangeLabel)}" title="${escapeHTML(emailChangeLabel)}"${emailCooling ? " disabled" : ""}>${icon("edit")}</button>`;
    const field = (name, value) => `<div><dt>${name}</dt><dd>${escapeHTML(value || "—")}</dd></div>`;
    const known = Number.isFinite(quota?.limit) && Number.isFinite(quota?.remaining);
    const used = known ? Math.max(0, quota.limit - quota.remaining) : 0;
    return `<section class="profile-page">
      <div class="profile-grid">
        <section class="profile-card profile-person">
          <div class="profile-heading">
            <span class="profile-avatar" aria-hidden="true">${user ? escapeHTML(Array.from(label)[0]) : icon("user")}</span>
            <div><h2>${escapeHTML(label)}</h2><p class="muted">${user ? escapeHTML(user.email) : preview ? "示例数据 · 模板起草" : "尚未登录"}</p></div>
          </div>
          ${user ? `<dl class="account-meta">
            <div><dt>昵称</dt><dd>${nicknameField}</dd></div>
            <div><dt>邮箱验证</dt><dd><span class="email-status">${user.emailVerifiedAt ? "已验证" : "未验证"}</span>
              ${editEmailButton}</dd></div>
            ${field("校园邮箱认证", !user.emailVerifiedAt ? "待验证邮箱" : user.isEduVerified ? (user.campusSchool || "已认证") : "未匹配学校")}
            ${field("注册时间", date(user.createdAt))}
            ${field("最近登录", date(user.lastLoginAt))}
          </dl>
          ${user.emailVerifiedAt ? "" : '<p class="supporting muted">当前使用访客权限。请打开邮件中的链接完成验证，系统会根据邮箱后缀自动识别学校。</p>'}
          ${renderRankingSettings(true)}`
          : preview ? '<p class="muted">正式服务支持账号登录和个人配额。</p>'
          : `<p>登录后可使用个人 AI 配额，管理账户收藏。</p>
            <button type="button" class="primary" data-action="open-auth">登录 / 注册</button>`}
        </section>
        <section class="profile-card">
          <div class="profile-heading"><h2>今日 AI 配额</h2>
            ${preview ? "" : '<button type="button" class="text-button" data-action="refresh-quota">刷新配额</button>'}
          </div>
          ${known ? `<p class="quota-number"><strong>${quota.remaining}</strong> / ${quota.limit} 次可用</p>
            <progress aria-label="今日剩余配额" max="${Math.max(1, quota.limit)}" value="${quota.remaining}"></progress>
            <p>今日已用 ${used} 次 · ${quota.quotaScope === "ip" ? "访客配额" : "个人配额"}</p>
            <p class="muted supporting">下次重置 · ${escapeHTML(date(quota.resetAt))}</p>
            ${quota.ipMasked ? `<p class="muted supporting">当前网络 · ${escapeHTML(quota.ipMasked)}</p>` : ""}
            ${quota.aiEnabled === false ? '<p class="muted">当前未启用外部 AI 服务。</p>' : ""}`
          : `<p class="muted">${preview ? "本地预览不消耗 AI 配额。" : "暂时无法获取配额，请刷新重试。"}</p>`}
        </section>
        <section class="profile-card profile-library">
          <div class="profile-heading"><h2>收藏与草稿</h2><a href="#saved">查看我的收藏</a></div>
          <div class="profile-stats"><span><strong>${library ? library.favorites.size : state.favorites.size}</strong> 位收藏导师</span>
            <span><strong>${library ? library.groups.size : workspace.folderCount()}</strong> 个收藏夹</span>
            <span><strong>${[...state.drafts.values()].filter(d => d.version).length}</strong> 封草稿</span></div>
        </section>
        ${user ? "" : renderRankingSettings()}
      </div>
    </section>`;
  }

  // A direct profile visit can save a preference before any subjects are loaded.
  function profileRankings() {
    if (workspace) return workspace.rankingOptions();
    const providers = [
      ["usnews_grad", "U.S. News 研究生院排名"], ["csrankings", "CSRankings 开源顶会榜"],
      ["gras", "软科世界一流学科 (GRAS)"], ["qs_subject", "QS 学科排名"],
      ["openalex", "OpenAlex 开源科研产出榜"],
    ].map(([id, name]) => ({ id, name }));
    let current = "usnews_grad";
    try {
      const saved = localStorage.getItem(libraryKey() + ":ranking");
      if (saved === "none" || providers.some(p => p.id === saved)) current = saved;
    } catch { /* Storage is optional. */ }
    return { current, providers };
  }

  function renderRankingSettings(signedIn = false) {
    const info = profileRankings();
    const choices = [...info.providers.map(p => [p.id, p.name]), ["none", "不显示排名"]];
    const active = info.providers.find(p => p.id === info.current);
    const hint = info.current === "none"
      ? "导师列表中不显示院校排名，也不展示按院校排名排序。"
      : (active?.scopeNote || "仅在所选榜单覆盖当前学科时展示排名；未覆盖学科不会静默切换其他榜单。");
    return `<div class="ranking-setting">
      <label for="ranking-provider">导师列表展示排名</label>
      <div class="profile-actions"><span class="select-wrap">
        <select class="field" id="ranking-provider">
          ${choices.map(([v, label]) => option(v, label, info.current)).join("")}
        </select></span>
        ${signedIn ? `<button type="button" class="outline" data-action="account-reset">重置密码</button>
        <button type="button" class="outline danger" data-action="logout" ${state.account.pending ? "disabled" : ""}>退出登录</button>` : ""}
      </div>
      <p class="muted supporting">${escapeHTML(hint)}</p>
    </div>`;
  }

  function renderQuotaHint() {
    if (!api.login || state.account.quota?.preview) return "";
    const { user, quota } = state.account;
    if (user && !user.emailVerifiedAt) return '<p class="supporting muted quota-hint">当前使用访客配额 · <a href="#profile">验证邮箱</a></p>';
    if (user) {
      const name = accountDisplayName(user);
      const summary = formatQuotaSummary(quota);
      return `<p class="supporting muted quota-hint">当前账号：${escapeHTML(name)}${summary ? ` · ${escapeHTML(summary)}` : ""} · <a href="#profile">账户信息</a></p>`;
    }
    const prefix = quota && Number.isFinite(quota.limit) ? `访客${escapeHTML(formatQuotaSummary(quota))} · ` : "";
    return `<p class="supporting muted quota-hint">${prefix}<button class="text-button" type="button" data-action="open-auth">登录 / 注册</button>获取个人配额</p>`;
  }

  let sessionGeneration = 0;
  let usageRequest = 0;
  async function refreshUsage() {
    const request = ++usageRequest;
    const generation = sessionGeneration;
    const quota = await api.usage().catch(() => null);
    if (request !== usageRequest || generation !== sessionGeneration) return;
    state.account.quota = quota;
    renderAccountBar();
    if (state.page === "profile" || (workspace && needsCatalog(state.page) && !main.contains(document.activeElement))) render();
  }

  function refreshIdentity() {
    if (workspace) return workspace.identity();
    render();
    void refreshUsage();
  }

  let restoring;
  function restoreSession() {
    if (restoring?.generation === sessionGeneration) return restoring.promise;
    const generation = sessionGeneration;
    const promise = loadSession().finally(() => {
      if (restoring?.generation === generation) restoring = null;
    });
    restoring = {generation, promise};
    return promise;
  }

  async function loadSession() {
    const generation = sessionGeneration;
    try {
      const user = await api.me();
      if (generation !== sessionGeneration) return;
      state.account.user = user;
    } catch {
      if (generation !== sessionGeneration) return;
      state.account.user = null;
      state.account.quota = null;
    }
  }

  async function syncAccount() {
    const generation = ++sessionGeneration;
    state.account.user = state.account.quota = null;
    state.account.emailDraft = "";
    state.account.pending = false;
    if (dialog.open) dialog.close();
    if (workspace) workspace.identity(false, false);
    render();
    if (api.hasToken()) await restoreSession();
    if (generation !== sessionGeneration) return;
    refreshIdentity();
  }
  api.onSessionChange?.(syncAccount);

  let captchaScript;
  async function mountCaptcha(box) {
    delete box.dataset.token;
    box.textContent = "正在加载人机验证…";
    try {
      const { siteKey, provider, id } = await api.captchaConfig();
      if (!box.isConnected) return;
      if (provider === "image" && /^[a-f0-9]{48}$/.test(id)) {
        box.innerHTML = `<label class="input-label" for="captcha-digits">图片验证码</label>
          <div class="captcha-row"><img width="180" height="60" alt="六位数字验证码">
          <button type="button" class="text-button">换一张</button></div>
          <input class="field" id="captcha-digits" inputmode="numeric" pattern="[0-9]{6}" maxlength="6"
            autocomplete="off" required placeholder="输入图中 6 位数字，3 分钟内有效">`;
        const image = box.querySelector("img");
        const input = box.querySelector("input");
        image.onerror = () => { image.alt = "加载失败，请换一张"; };
        image.src = "/api/v2/auth/captcha/" + id;
        box.querySelector("button").onclick = () => void mountCaptcha(box);
        input.oninput = () => {
          if (/^[0-9]{6}$/.test(input.value)) box.dataset.token = id + "." + input.value;
          else delete box.dataset.token;
        };
        return;
      }
      if (!siteKey) throw Error("人机验证暂未配置。");
      if (!window.grecaptcha?.render) {
        captchaScript ??= new Promise((resolve, reject) => {
          const script = document.createElement("script");
          // The entry script can load even when the localized bundle is blocked.
          const fail = () => {
            clearTimeout(timer);
            script.remove();
            captchaScript = null;
            reject(new Error("人机验证加载失败，请检查网络或浏览器拦截设置后重新打开表单。"));
          };
          const timer = setTimeout(fail, 15000);
          window.jiaoliuCaptchaReady = () => { clearTimeout(timer); resolve(); };
          script.src = "https://www.recaptcha.net/recaptcha/api.js?onload=jiaoliuCaptchaReady&render=explicit&hl=zh-CN";
          script.onerror = fail;
          document.head.append(script);
        });
        await captchaScript;
      }
      if (!box.isConnected) return;
      box.textContent = "";
      window.grecaptcha.render(box, {
        sitekey: siteKey, size: box.clientWidth < 304 ? "compact" : "normal",
        callback: token => { box.dataset.token = token; },
        "expired-callback": () => { delete box.dataset.token; },
        "error-callback": () => { delete box.dataset.token; }
      });
    } catch (error) {
      if (!box.isConnected) return;
      box.textContent = error.message || "无法加载人机验证。";
      const retry = document.createElement("button");
      retry.type = "button";
      retry.className = "text-button";
      retry.textContent = "重试";
      retry.onclick = () => void mountCaptcha(box);
      box.append(retry);
    }
  }

  const passwordRule = "密码需为 8–30 个字符，数字、字母、特殊符号至少包含两类。";
  function validPassword(value) {
    const n = Array.from(value).length;
    return n >= 8 && n <= 30 && [/\p{Nd}/u, /\p{L}/u, /[\p{P}\p{S}]/u].filter(re => re.test(value)).length >= 2;
  }

  function renderAuthDialog() {
    const isRegister = state.account.mode === "register";
    const { pending, error, emailDraft } = state.account;
    showDialog(isRegister ? "注册账号" : "登录交留", `<div class="auth-tabs" role="tablist" aria-label="账号操作">
      <button class="auth-tab${!isRegister ? " active" : ""}" type="button" role="tab" aria-selected="${!isRegister}" data-action="auth-mode" data-value="login">登录</button>
      <button class="auth-tab${isRegister ? " active" : ""}" type="button" role="tab" aria-selected="${isRegister}" data-action="auth-mode" data-value="register">注册</button>
    </div>
    <p class="supporting muted">${isRegister ? "请在收到邮件后确认注册，确认前不会创建账户。" : "登录后可使用个人 AI 匹配与套磁信配额。"}</p>
    <form class="auth-form" id="auth-form">
      <div><label class="input-label" for="auth-email">邮箱</label><input class="field" id="auth-email" type="email" autocomplete="email" maxlength="128" required value="${escapeHTML(emailDraft)}" placeholder="name@example.edu"></div>
      <div><label class="input-label" for="auth-password">密码</label><input class="field" id="auth-password" type="password" autocomplete="${isRegister ? "new-password" : "current-password"}" required placeholder="请输入密码">${isRegister ? `<small class="supporting muted">${passwordRule}</small>` : ""}</div>
      ${isRegister ? '<div><label class="input-label" for="auth-nickname">昵称（选填）</label><input class="field" id="auth-nickname" type="text" autocomplete="nickname" maxlength="64" placeholder="用于页面展示"></div>' : ""}
      <div id="captcha" role="status">正在加载人机验证…</div>
      <label class="auth-consent">
        <input type="checkbox" id="auth-consent" required>
        <span>我已阅读并同意<a href="#terms" target="_blank" rel="noopener">《服务条款》</a>和<a href="#privacy" target="_blank" rel="noopener">《隐私政策》</a></span>
      </label>
      ${error ? `<p class="auth-error" role="alert">${escapeHTML(error)}</p>` : ""}
      <button class="primary" type="submit"${pending ? " disabled" : ""}>${pending ? "正在提交…" : isRegister ? "发送注册确认邮件" : "登录"}</button>
    </form>${isRegister ? "" : '<button type="button" class="text-button" data-action="forgot">忘记密码？</button>'}`);
    const box = dialog.querySelector("#captcha");
    if (!pending && box) void mountCaptcha(box);
  }

  function actionForm(title, fields, button, submit) {
    state.account.dialogView = "action";
    showDialog(title, `<form class="auth-form">${fields}
      <p role="alert" class="auth-error"></p><button class="primary">${button}</button></form>`);
    const form = dialog.querySelector("form");
    form.onsubmit = async event => {
      event.preventDefault();
      const send = form.querySelector("button");
      if (send.disabled) return;
      send.disabled = true;
      try {
        const message = await submit(Object.fromEntries(new FormData(form)));
        if (form.isConnected && dialog.open) showDialog(title, `<p>${escapeHTML(message)}</p>`);
      } catch (error) {
        form.querySelector("[role=alert]").textContent = error.message;
        send.disabled = false;
      }
    };
  }

  function openMailLink() {
    const match = /^#(register-email|verify-email|change-email|reset-password|account-reset)\/(.*)$/.exec(location.hash);
    if (!match) return;
    history.replaceState(null, "", location.pathname + location.search + "#mail-action");
    mailAction = { kind:match[1], token:match[2] };
  }

  function showReceipt(title, message) {
    mailAction = { title, message };
    if (state.page === "mail-action") render();
    else location.hash = "mail-action";
    if (dialog.open) dialog.close();
    state.account.dialogView = "";
  }

  function renderMailPage() {
    const forgot = state.page === "forgot-password";
    const action = forgot ? "forgot" : mailAction;
    const existing = main.querySelector("#mail-page");
    if (existing && existing.actionState === action && !action?.message) return;
    if (action?.message) {
      document.title = action.title + " · 交留";
      main.innerHTML = `<section id="mail-page" class="profile-card"><h1>${escapeHTML(action.title)}</h1><p>${escapeHTML(action.message)}</p><a class="primary mail-back" href="#profile">返回账户信息</a></section>`;
      return;
    }
    const {kind, token} = action || {};
    const reset = kind === "reset-password" || kind === "account-reset";
    const bound = kind === "account-reset" || kind === "change-email";
    const invalid = !forgot && !/^[0-9a-f]{64}$/.test(token || "");
    const [title, hint, button] = invalid ? ["链接无效", "请从邮件重新打开链接。"] :
      forgot ? ["找回密码","请输入注册邮箱并完成人机验证。","申请重置链接"] :
      reset ? ["重置密码", bound ? "请在发起申请时的登录会话中设置新密码。" : "请为账户设置新密码。","确认重置"] :
      kind === "register-email" ? ["确认注册","确认后将创建账户。如非本人申请，请勿确认。","确认创建账户"] :
      kind === "change-email" ? ["换绑邮箱","请在申请换绑时的登录会话中确认。确认后将使用新邮箱登录，校园认证同步更新。","确认换绑"] :
      ["邮箱验证","请确认此邮箱属于你本人。","确认验证"];
    document.title = title + " · 交留";
    main.innerHTML = `<section id="mail-page" class="profile-card">
      <h1>${title}</h1><p>${hint}</p>
      ${invalid ? "" : `<form class="auth-form">
      ${forgot ? '<label>注册邮箱<input class="field" type="email" name="email" autocomplete="email" required></label><div id="captcha" role="status">正在加载人机验证…</div>' : ""}
      ${reset ? `<label>新密码<input class="field" name="newPassword" type="password" autocomplete="new-password" required></label><small class="muted">${passwordRule}</small>` : ""}
      <p role="alert" class="auth-error"></p><button class="primary">${button}</button></form>`}
      <a class="${invalid ? "primary" : "outline"} mail-back" href="#profile">返回账户信息</a></section>`;
    const page = main.querySelector("#mail-page");
    page.actionState = action;
    if (invalid) return;
    const form = page.querySelector("form");
    if (forgot) void mountCaptcha(form.querySelector("#captcha"));
    form.onsubmit = async event => {
      event.preventDefault();
      const send = form.querySelector(".primary"), error = form.querySelector("[role=alert]");
      if (send.disabled) return;
      send.disabled = true;
      error.textContent = "";
      try {
        let message;
        if (bound && !api.hasToken()) throw new Error("未找到原登录会话，请在发起申请的浏览器中打开链接。");
        if (forgot) {
          const box = form.querySelector("#captcha");
          if (!box.dataset.token) throw new Error("请先完成人机验证。");
          await api.requestReset(form.elements.email.value.trim(),box.dataset.token);
          message = "若账户可用，请查收密码重置邮件。";
        } else if (reset) {
          const password = form.elements.newPassword.value;
          if (!validPassword(password)) throw new Error(passwordRule);
          await api.resetPassword(token,password,bound);
          if (bound) api.clearToken();
          if (bound || api.hasToken()) void syncAccount();
          message = "密码已重置，请使用新密码登录。";
        } else if (kind === "register-email") {
          await api.confirmRegistration(token);
          message = "注册成功，请使用邮箱和密码登录。";
        } else {
          await api.verifyEmail(token,kind === "change-email");
          if (api.hasToken()) void syncAccount();
          message = bound ? "邮箱已换绑，校园认证已更新。" : "邮箱已验证。";
        }
        if (mailAction === action && action) action.token = "";
        page.querySelector("p").textContent = message;
        form.remove();
        page.querySelector(".mail-back")?.classList?.replace("outline", "primary");
      } catch (err) {
        error.textContent = err.message;
        send.disabled = false;
        if (forgot && form.querySelector("#captcha").dataset.token) {
          const box = document.createElement("div");
          box.id = "captcha";
          form.querySelector("#captcha").replaceWith(box);
          void mountCaptcha(box);
        }
      }
    };
  }

  const ticketStatus = { open: "待处理", processing: "处理中", waiting: "待用户回复", resolved: "已解决" };

  function renderFeedback() {
    if (!api.submitFeedback) return '<p class="empty">离线演示暂不支持提交反馈。</p>';
    if (!state.account.user) return '<section class="profile-card"><p>登录后可以提交意见、查看反馈进度。</p><button class="primary" data-action="open-auth">登录 / 注册</button></section>';
    if (!state.account.user.emailVerifiedAt) return '<section class="profile-card"><p>验证邮箱后可以提交意见、查看反馈进度。</p><a href="#profile">去验证邮箱</a></section>';
    const appointment = location.hash.split("/")[1] || "";
    return `<div class="profile-grid"><form id="feedback-form" class="profile-card" data-appointment="${escapeHTML(appointment)}">
      <h2>提交反馈</h2>
      <label>分类<select class="field" name="category">
        <option value="suggestion">功能建议</option><option value="account">账号问题</option>
        <option value="correction" ${appointment ? "selected" : ""}>导师信息勘误</option><option value="other">其他</option>
      </select></label>
      ${appointment ? `<p>关联任职 · ${escapeHTML(appointment)}</p>` : ""}
      <label>主题<input class="field" name="subject" maxlength="180" required></label>
      <label>内容<textarea class="field" name="body" rows="5" maxlength="4000" required></textarea></label>
      <button class="primary">提交反馈</button><p role="status"></p></form>
      <section class="profile-card"><h2>我的反馈</h2><div id="tickets">正在读取…</div></section></div>`;
  }

  async function submitFeedback(form) {
    const send = form.querySelector("button");
    if (send.disabled) return;
    send.disabled = true;
    const status = form.querySelector("[role=status]");
    try {
      const result = await api.submitFeedback({ ...Object.fromEntries(new FormData(form)), appointment_id: form.dataset.appointment });
      if (!form.isConnected) return;
      form.reset();
      status.textContent = "已收到反馈，工单号 " + result.id;
      void loadTickets();
    } catch (error) { status.textContent = error.message; }
    finally { send.disabled = false; }
  }

  let ticketRequest = 0;
  async function loadTickets() {
    const history = main.querySelector("#tickets");
    if (!history) return;
    const request = ++ticketRequest;
    try {
      const { items } = await api.feedback();
      if (request !== ticketRequest) return;
      history.innerHTML = items.map(item => `<p><button type="button" class="text-button" data-action="ticket" data-id="${escapeHTML(item.id)}">${escapeHTML(item.subject)} · ${ticketStatus[item.status]}</button></p>`).join("");
      if (!items.length) history.textContent = "暂无反馈记录。";
    } catch { if (request === ticketRequest) history.textContent = "暂时无法加载历史反馈。"; }
  }

  async function viewTicket(id) {
    const current = main.querySelector("#tickets");
    try {
      const { items } = await api.feedback(id);
      if (!current?.isConnected) return;
      showDialog("反馈详情", `<h3>${escapeHTML(items[0].subject)} · ${ticketStatus[items[0].status]}</h3>` +
        items.map(m => `<p><b>${m.source === "support" ? "客服" : "我"}</b> · ${escapeHTML(m.created_at)}</p><p class="ticket-body">${escapeHTML(m.body)}</p>`).join("") +
        '<button class="outline" data-action="close-dialog">返回反馈</button>');
    } catch (error) { notify(error.message); }
  }

  function openAuthDialog(mode = "login") {
    state.account.mode = mode === "register" ? "register" : "login";
    state.account.error = "";
    state.account.dialogView = "auth";
    renderAuthDialog();
  }

  async function submitAuthForm() {
    if (state.account.pending) return;
    const consent = dialog.querySelector("#auth-consent");
    if (!consent?.checked) {
      consent?.reportValidity();
      return;
    }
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
    if (state.account.mode === "register" && !validPassword(password)) {
      passwordInput.setCustomValidity(passwordRule);
      passwordInput.reportValidity();
      passwordInput.addEventListener("input", () => passwordInput.setCustomValidity(""), {once:true});
      return;
    }
    const captcha = dialog.querySelector("#captcha")?.dataset?.token;
    if (!captcha) {
      const box = dialog.querySelector("#captcha");
      if (box && !box.textContent) notify("请先完成人机验证。");
      return;
    }
    const registering = state.account.mode === "register";
    const generation = sessionGeneration;
    state.account.pending = true;
    state.account.error = "";
    renderAuthDialog();
    try {
      if (registering) {
        await api.register({email,password,nickname,captcha});
        if (generation !== sessionGeneration) return;
        showReceipt("请查收注册邮件", `确认链接已发往 ${email}。请在 30 分钟内确认注册，然后登录。`);
        return;
      }
      const result = await api.login({email,password,captcha});
      if (generation !== sessionGeneration) return;
      ++sessionGeneration;
      state.account.user = result.user;
      state.account.emailDraft = "";
      state.account.quota = null;
      state.account.dialogView = "";
      if (typeof dialog.close === "function" && dialog.open) dialog.close();
      refreshIdentity();
      notify(`已登录账号 ${accountDisplayName(result.user)}。`);
    } catch (error) {
      if (generation !== sessionGeneration) return;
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
    const generation = sessionGeneration;
    render();
    try {
      await api.logout();
    } catch {
      // The API client also clears the local session on a network failure.
    } finally {
      if (generation !== sessionGeneration) return;
      ++sessionGeneration;
      state.account.pending = false;
      state.account.user = null;
      state.account.quota = null;
      state.account.dialogView = "";
      if (typeof dialog.close === "function" && dialog.open) dialog.close();
      refreshIdentity();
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

  function profileLink(advisor, compact = false) {
    const address = advisor.hasProfile && safeProfileAddress(advisor.officialProfile);
    if (compact && !address) {
      return `<span class="icon-button profile-missing" role="img" aria-label="暂无校方个人主页" title="暂无校方个人主页">${icon("noProfile")}</span>`;
    }
    if (compact && address) return `<a class="icon-button" aria-label="${escapeHTML(advisor.name)} 的校方个人主页" title="校方个人主页" href="${escapeHTML(address)}" target="_blank" rel="noopener noreferrer">${icon("external")}</a>`;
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
          <p class="affiliation">${escapeHTML(advisor.school)}${advisor.schoolRanks ? ` (${escapeHTML(advisor.schoolRanks)})` : ""}</p>
          <p class="research">${escapeHTML(advisor.directions)}</p>
        </div>
      </div>
      <dl class="metrics"><div><dt>${advisor.multiSource ? "已发表" : "收录"}</dt><dd>${count(advisor.publications)}</dd></div>${advisor.math || advisor.microelectronics ? "" : `<div><dt>Scholar</dt><dd>${count(advisor.citations)}</dd></div>`}</dl>
      <div class="row-actions">${profileLink(advisor, true)}${iconButton("save", "bookmark", saved ? "管理收藏" : "收藏导师", advisor.id, saved)}</div>
    </article>`;
  }

  function showPanel(type, id, trigger) {
    // Keep the clicked row in place when the new column wraps earlier rows.
    const rowTop = type === "detail" ? trigger?.closest(".advisor-row")?.getBoundingClientRect().top : null;
    const panel = { type, id };
    state.panel = panel;
    state.returnFocus = trigger ? { action: trigger.dataset.action, id, className: trigger.classList[0] } : null;
    render();
    if (rowTop != null) {
      const row = main.querySelector(".advisor-row.selected");
      if (row) window.scrollBy(0, row.getBoundingClientRect().top - rowTop);
    }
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
      <h3>${escapeHTML(advisor.name)}</h3><p class="affiliation">${escapeHTML(advisor.school)}${advisor.schoolRanks ? ` (${escapeHTML(advisor.schoolRanks)})` : ""}</p>
      ${profileLink(advisor)}
      ${api.submitFeedback ? `<button class="text-button" data-action="feedback" data-id="${escapeHTML(advisor.id)}">信息勘误</button>` : ""}
    </div></div>
    ${advisor.subjectDetail && !advisor.math && !advisor.microelectronics ? `<p class="supporting muted">${escapeHTML(advisor.subjectDetail)}</p>` : ""}
    ${advisor.microelectronics ? `<section class="detail-section"><h3>微电子方向依据</h3>
      <p>${escapeHTML(advisor.subjectDetail)}</p>
      <p>${advisor.microelectronics.tier === "label" ? "方向来自研究标签。" : "方向来自公开页面或个人署名论文。"}</p>
      <p>${advisor.microelectronics.sources.map((url, i) => plainLink("查看来源 " + (i+1), url)).join(" · ")}</p></section>` : ""}
    ${advisor.math ? `<section class="detail-section"><h3>数学项目</h3>
      <p>${escapeHTML(advisor.subjectDetail)}</p>
      <p>${plainLink("院系名录", advisor.math.sourceUrl)} · ${plainLink("项目申请说明", advisor.math.admissionsUrl)}</p>
      <p class="supporting">论文只统计可归属到该导师的期刊成果。</p></section>` : ""}
    <section class="detail-section"><h3>研究方向</h3><p>${escapeHTML(advisor.directions)}</p></section>
    <section class="detail-section"><h3>近期论文</h3>${advisor.papers?.length
      ? `<ul class="detail-list">${advisor.papers.map(paper => `<li>${plainLink(paper.title, paper.url)} <span class="muted">${escapeHTML(paper.year)} · ${({published:"已发表",preprint:"预印本",other:"状态未定"})[paper.kind] || "历史收录"}</span></li>`).join("")}</ul>`
      : `<p>${escapeHTML(advisor.paper || "未收录")}</p>`}</section>
    <section class="detail-section"><h3>招生信息</h3>${advisor.admissions?.length
      ? `<ul class="detail-list">${advisor.admissions.map(notice => `<li>${admissionsLine(notice)} ${notice.url ? plainLink("查看公示", notice.url) : ""}</li>`).join("")}</ul>`
      : "<p>未公开</p>"}</section>
    ${advisor.citationSources?.length ? `<section class="detail-section"><h3>各来源总引用</h3><ul class="detail-list">${advisor.citationSources.map(item => `<li>${plainLink(item.provider,item.url)} · ${count(item.total)} <span class="muted">${escapeHTML(item.observedAt)}${item.status === "retained" ? "（历史读数）" : ""}</span></li>`).join("")}</ul><p class="supporting muted">${advisor.microelectronics ? "微电子引用量暂不参与排序或匹配。" : "引用排序与匹配仅使用 Google Scholar。"}</p></section>` : advisor.citationObservedAt && !advisor.subjectDetail ? `<p class="supporting muted">引用量观测于 ${escapeHTML(advisor.citationObservedAt)}</p>` : ""}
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
      <p class="affiliation">${escapeHTML(advisor.school)} ${advisor.hasProfile ? ` · ${profileLink(advisor)}
      ${api.submitFeedback ? `<button class="text-button" data-action="feedback" data-id="${escapeHTML(advisor.id)}">信息勘误</button>` : ""}` : ""}</p>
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
    // The reCAPTCHA challenge iframe is appended to body, outside the dialog.
    if (!dialog.open && state.account.dialogView === "auth" && dialog.show) dialog.show();
    else if (typeof dialog.showModal === "function" && !dialog.open) dialog.showModal();
  }

  document.addEventListener("click", event => {
    const agreement = event.target.closest(".auth-consent a");
    if (["#terms", "#privacy"].includes(agreement?.hash) && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
      event.preventDefault();
      readAgreement(agreement.hash.slice(1));
      return;
    }
    const button = event.target.closest("[data-action]");
    if (!button || button.disabled) return;
    const { action, id, value } = button.dataset;
    switch (action) {
      case "detail": void showPanel("detail", id, button); break;
      case "save": workspace.save(id); break;
      case "close-panel": closePanel(); break;
      case "close-dialog":
        state.account.dialogView = "";
        if (typeof dialog.close === "function") dialog.close();
        break;
      case "feedback": location.hash = id ? "feedback/" + id : "feedback"; break;
      case "edit-nickname": {
        const current = state.account.user.nickname?.trim() || "";
        actionForm(current ? "修改昵称" : "设置昵称", `<label>昵称<input name="nickname" class="field" autocomplete="nickname" maxlength="64" value="${escapeHTML(current)}"></label>`, "保存", async ({nickname}) => {
          state.account.user = await api.setNickname(nickname.trim());
          render();
          return "昵称已更新。";
        });
        break;
      }
      case "edit-email":
        actionForm("换绑邮箱", `<p>确认链接将发往新邮箱，请使用当前登录会话打开。确认前原邮箱仍有效。成功换绑后需等 30 天才能再次换绑。</p>
          <label>新邮箱<input class="field" type="email" name="email" maxlength="128" required></label>
          <label>当前密码<input class="field" type="password" autocomplete="current-password" name="currentPassword" required></label>`, "发送确认邮件", async input => {
          await api.changeEmail(input);
          showReceipt("确认邮件已发送", `请在 30 分钟内用当前浏览器打开 ${input.email.trim()} 中的确认链接，期间请保持登录。`);
        });
        break;
      case "ticket": void viewTicket(id); break;
      case "forgot":
        location.hash = "forgot-password";
        break;
      case "account-reset":
        button.disabled = true;
        api.requestSessionReset().then(() => {
          showReceipt("重置邮件已发送", "请在 15 分钟内使用当前浏览器打开邮件链接，期间请保持登录。");
        }, error => showReceipt("发送失败", error.message)).finally(() => { button.disabled = false; });
        break;
      case "open-auth": openAuthDialog("login"); break;
      case "auth-mode": openAuthDialog(value); break;
      case "refresh-quota":
        button.disabled = true;
        void refreshUsage();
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
    if (event.target.id === "feedback-form") {
      event.preventDefault();
      return void submitFeedback(event.target);
    }
    if (event.target.id !== "draft-form") return;
    event.preventDefault();
    void workspace.queue([state.panel.id]);
  });

  main.addEventListener("change", event => {
    if (event.target.id === "ranking-provider") {
      if (workspace) workspace.setRanking(event.target.value);
      else {
        try { localStorage.setItem(libraryKey() + ":ranking", event.target.value); }
        catch { return notify("无法保存排名偏好。"); }
        render();
      }
      notify(event.target.value === "none" ? "已关闭导师列表排名显示。" : "已更新导师列表排名来源。");
    }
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
    if (document.querySelector("dialog.policy-reader[open]")) return;
    if (event.key === "Escape" && dialog.open && !dialog.matches(":modal")) dialog.close();
    if (event.key !== "Escape" || dialog.open) return;
    if (state.panel) closePanel();
  });

  window.addEventListener("hashchange", () => { openMailLink(); navigate(); });
  openMailLink();
  document.querySelector(".skip").addEventListener("click", event => {
    event.preventDefault();
    main.focus();
  });
  navigate();
  if (!["profile","feedback"].includes(state.page) && api.hasToken?.()) void syncAccount();
})();
