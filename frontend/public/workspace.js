"use strict";

// Shared directory, personalized search, favorites and draft queue.
window.createWorkspace = function createWorkspace(ui) {
  const {
    catalog,
    state,
    main,
    api,
    render,
    remember,
    renderAdvisor,
    pagination,
    showPanel, dialog, showDialog, icon,
    draftFor,
    escapeHTML: esc,
    option,
    notify,
    handleAuthOrQuotaError,
  } = ui;
  const metrics = {
    semantic: "研究契合",
    admission: "招生匹配",
    activity: "科研活跃",
    citations: "学术影响",
    school: "院校偏好",
    program: "项目契合",
    topic: "细分方向",
    bioFacet: "生物研究偏好",
  };
  const bioOptions = {
    subfields: ["subfields", "偏好子领域"],
    modelOrganisms: ["model_organisms", "模式生物"],
    biologicalSystems: ["biological_systems", "生物系统"],
    researchMethods: ["research_methods", "研究方法"],
    diseaseFocus: ["disease_focus", "疾病方向"],
  };
  const mixedBalanced = [55, 15, 10, 10, 10];
  const initial = () => ({
    q: "",
    school: "",
    field: "",
    requiredTopics: [], topics: [],
    period: "all",
    sort: catalog.items.length === 1 && catalog.items[0].id === "cs" && catalog.items[0].hasSchoolRank !== false ? "rank" : "name",
    order: "asc",
    discipline: catalog.items.length === 1 ? [catalog.items[0].id] : [],
    ai: false,
    direction: "",
    summary: "",
    strictAdmission: false,
    degree: "",
    year: "",
    track: "", mathDegree: "", delivery: "",
    first: "",
    other: "",
    preset: "balanced",
    weights: [...(catalog.items.length > 1 ? mixedBalanced : catalog.items[0].presets.balanced)],
  });
  const empty = () => ({ items: [], total: 0, page: 1, pageSize: 30 });
  let form = initial(),
    result = empty(),
    controller,
    loading = false,
    message = "",
    usage;
  let groups = new Map(),
    selected = new Set(),
    names = new Map(),
    group = "",
    experience = "";
  let epoch = 0,
    running = false,
    paused = false,
    retryAt = 0,
    storageKey;
  const saved = () => state.page === "saved";
  const subjects = () =>
    catalog.items.filter((item) => !form.discipline.length || form.discipline.includes(item.id));
  const subject = () => {
    const current = subjects();
    return {
      ...current[0],
      ...(current.length > 1 ? {
        metrics: ["semantic", "admission", "activity", "citations", "school"],
        presets: { balanced: mixedBalanced, research: [80,5,5,5,5], activity: [35,10,35,15,5] },
      } : {}),
      schools: Object.assign({}, ...current.map((x) => x.schools)),
      fields: current[0].fields.filter((f) => current.every((x) => x.fields.includes(f))),
    };
  };
  const bioOnly = () => subjects().length === 1 && subject().id === "bio";
  const bioPreferences = () => Object.fromEntries(
    Object.keys(bioOptions).filter(key => form[key]).map(key => [key, [form[key]]])
  );
  const microOnly = () => subjects().length === 1 && subject().id === "microelectronics";
  const common = (key) => subjects().length === 1
    ? key !== "citations" || subject().hasComparableCitations !== false
    : subjects().every((x) => x.common.includes(key));
  const mathOnly = () => subjects().length === 1 && subject().id === "math";
  const metricKeys = () => subject().metrics || Object.keys(metrics).slice(0, 5);
  const periodLabel = () => subjects().length > 1 ? "各学科统计期" : mathOnly() ? "七个完整年度" : "快照五年";
  const weights = () =>
    Object.fromEntries(metricKeys().map((k, i) => [k, common(k) ? form.weights[i] : 0]));
  const activeWeights = () => {
    const w = weights();
    if ("admission" in w && (!form.degree || !form.year)) w.admission = 0;
    if (mathOnly() && !form.track && !form.mathDegree && !form.delivery) w.program = 0;
    if (bioOnly() && !Object.keys(bioPreferences()).length) w.bioFacet = 0;
    if (microOnly() && !form.topics.length) w.topic = 0;
    if (!form.first && !form.other) w.school = 0;
    return w;
  };
  function weightProblem(reordering) {
    const w = activeWeights();
    if (!Object.values(w).some((v) => v > 0)) return "请给至少一个有可用条件的指标设置正权重。";
    if (reordering && result.matchId && (w.semantic === 0) !== (result.mode === "structured"))
      return "研究权重跨过零值，候选范围会变化。请点击「开始匹配」重新搜索。";
    return "";
  }
  function weightHint() {
    const problem = weightProblem(true);
    if (problem) return problem;
    const w = activeWeights();
    if (w.semantic === 0) return "按结构化条件评分，免费。调权只重排本次候选。";
    if (w.school > w.semantic)
      return "院校偏好只影响候选内排序。必须包含指定院校时，请在上方「院校」筛选后重新匹配。";
    return "先按研究方向召回最多 100 位候选，再按偏好排序。免费调权不会增加候选。";
  }
  function updateWeightControls() {
    const hint = main.querySelector("#v2-weight-hint");
    if (!hint) return;
    hint.textContent = weightHint();
    main.querySelector('[data-do="reorder"]').disabled = loading || !result.matchId || !!weightProblem(true);
    main.querySelector("#v2-search .primary").disabled = loading || !!weightProblem(false);
  }
  const list = () =>
    [...state.favorites].filter(
      (id) =>
        catalog.items.some((d) => id.startsWith(d.id + "__")) &&
        (!group || (group === "*" ? ![...groups.values()].some((ids) => ids.has(id)) : groups.get(group)?.has(id))),
    );

  function persist() {
    try {
      localStorage.setItem(
        storageKey,
        JSON.stringify({
          ids: [...state.favorites],
          groups: [...groups].map(([key, ids]) => [key, [...ids]]),
        }),
      );
      return true;
    } catch {
      notify("仅本次页面内保存收藏。");
      return false;
    }
  }

  function identity(start = true) {
    ++epoch;
    if (dialog.open && dialog.querySelector(".folder-form")) dialog.close();
    controller?.abort();
    form = initial();
    result = empty();
    message = "";
    usage = null;
    state.panel = null;
    state.drafts.clear();
    state.favorites = new Set();
    groups.clear();
    selected.clear();
    names.clear();
    experience = "";
    group = "";
    running = paused = loading = false;
    storageKey = "jiaoliu:v2:" + (state.account.user?.publicId || "visitor");
    const valid = (id) => typeof id === "string" && /^[a-z0-9_-]{1,96}$/.test(id);
    const upgrade = (id) => (id.includes("__") ? id : "cs__" + id);
    try {
      const data = JSON.parse(localStorage.getItem(storageKey) || "{}");
      state.favorites = new Set((data.ids || []).filter(valid).map(upgrade));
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
                .filter((id) => state.favorites.has(id)),
            ),
          );
        }
      }
      const legacy = JSON.parse(localStorage.getItem("jiaoliu-favorites") || "[]");
      if (Array.isArray(legacy) && legacy.length && confirm("将浏览器中的旧收藏归入当前身份的未分组收藏？")) {
        legacy.filter(valid).forEach((id) => state.favorites.add("cs__" + id));
        if (persist()) localStorage.removeItem("jiaoliu-favorites");
      }
    } catch {
      notify("本机收藏不可用，仍可在本页收藏。");
    }
    void refreshUsage();
    if (start && state.page !== "profile") void load();
    else if (start) render();
  }
  async function refreshUsage() {
    const generation = epoch;
    try {
      const value = await api.usage();
      if (generation !== epoch) return;
      usage = state.account.quota = value;
    } catch (error) {
      if (generation !== epoch) return;
      usage = state.account.quota = null;
      if (error.status === 401 && state.account.user) {
        handleAuthOrQuotaError(error);
        return;
      }
    }
    if (state.page === "profile" || !main.contains(document.activeElement)) render();
  }
  function open(page) {
    if (dialog.open) dialog.close();
    state.page = page;
    if (page === "profile") {
      controller?.abort();
      state.panel = null;
      render();
      return;
    }
    state.panel = null;
    if (catalog.matchingEnabled !== false && location.hash === "#match") form.ai = true;
    if (location.hash === "#rank") {
      const comparable = subjects().length === 1 && subject().hasPublicationActivity !== false;
      Object.assign(form, { sort: comparable ? "publications" : "name", order: comparable ? "desc" : "asc", ai: false });
    }
    result = empty();
    void load();
  }
  const folderTitle = () => group === "" ? "全部" : group === "*" ? "未分组" : group;

  function folders() {
    const ungrouped = [...state.favorites].filter(id => ![...groups.values()].some(ids => ids.has(id))).length;
    const entry = (key, label, count, symbol) =>
      `<li><button type="button" data-do="folder" data-val="${esc(key)}" ${key === group ? 'aria-current="true"' : ""}>
        ${icon(symbol)}<span>${esc(label)}</span><small>${count}</small></button></li>`;
    return `<div class="folder-heading"><h3>收藏夹</h3>
        <button type="button" class="folder-new" data-do="add" aria-label="新建收藏夹">${icon("plus")}新建</button></div>
      <ul class="folder-list" aria-label="收藏夹列表">
        ${entry("", "全部", state.favorites.size, "bookmark")}
        ${entry("*", "未分组", ungrouped, "tray")}
        ${[...groups].map(([key, ids]) => entry(key, key, ids.size, "folder")).join("")}
      </ul>
      ${groups.has(group) ? `<div class="folder-tools">
        <button type="button" data-do="rename">重命名</button>
        <button type="button" class="danger" data-do="delete">删除收藏夹</button>
      </div>` : ""}`;
  }

  function validName(input, existing) {
    const name = input.value.trim();
    const error = !name ? "请输入收藏夹名称。" : ["*", "全部", "未分组"].includes(name)
      ? "这个名称由系统使用，请换一个。" : existing.has(name) ? "已有同名收藏夹。" : "";
    input.setCustomValidity(error);
    input.oninput = () => input.setCustomValidity("");
    return input.reportValidity() ? name : null;
  }

  function changeFolder(action) {
    const previous = group;
    const remove = action === "delete";
    const rename = action === "rename";
    const title = remove ? "删除收藏夹" : rename ? "重命名收藏夹" : "新建收藏夹";
    showDialog(title, `<form class="folder-form">
      ${remove ? `<p>删除「${esc(previous)}」？其中的导师仍会保留在「全部」和其他收藏夹中。</p>`
        : `<label>收藏夹名称<input class="field" name="folder" maxlength="32" required autofocus
            value="${rename ? esc(previous) : ""}" placeholder="例如，优先联系"></label>`}
      <div class="folder-footer"><button type="button" class="outline" data-action="close-dialog">取消</button>
        <button class="primary ${remove ? "remove-folder" : ""}">${remove ? "确认删除" : "保存"}</button></div>
    </form>`);
    const editor = dialog.querySelector("form");
    editor.onsubmit = event => {
      event.preventDefault();
      if (remove) {
        groups.delete(previous);
        group = "";
      } else {
        const field = editor.elements.folder;
        if (rename && field.value.trim() === previous) return dialog.close();
        const name = validName(field, groups);
        if (!name) return;
        if (rename) groups = new Map([...groups].map(([key, ids]) => [key === previous ? name : key, ids]));
        else groups.set(name, new Set());
        group = name;
      }
      dialog.close();
      persist();
      state.panel = null;
      void load();
    };
  }

  function save(id) {
    const existing = state.favorites.has(id);
    const pending = new Map([...groups].map(([key, ids]) => [key, ids.has(id)]));
    const choice = (key, checked) => `<label><input type="checkbox" name="folder" value="${esc(key)}"
        ${checked ? "checked" : ""}>${icon("folder")}<span>${esc(key)}</span></label>`;
    showDialog(existing ? "管理收藏" : "收藏导师", `<form class="folder-form">
      <p class="muted">${esc(names.get(id))} · 可选择多个收藏夹</p>
      <div class="folder-choices">
        <label><input type="checkbox" checked disabled>${icon("bookmark")}<span>全部</span><small>默认收藏</small></label>
        ${[...pending].map(([key, checked]) => choice(key, checked)).join("")}
      </div>
      <div class="folder-create">
        <input class="field" name="newFolder" aria-label="新收藏夹名称" maxlength="32" placeholder="新收藏夹名称">
        <button type="button" class="outline" data-create>新建</button>
      </div>
      <div class="folder-footer">
        ${existing ? '<button type="button" class="danger" data-unsave>取消收藏</button>' : ""}
        <button type="button" class="outline" data-action="close-dialog">取消</button>
        <button class="primary" type="submit">保存</button>
      </div></form>`);
    const editor = dialog.querySelector("form");
    const input = editor.elements.newFolder;
    const choices = editor.querySelector(".folder-choices");
    function add() {
      const name = validName(input, pending);
      if (!name) return false;
      pending.set(name, true);
      choices.insertAdjacentHTML("beforeend", choice(name, true));
      choices.scrollTop = choices.scrollHeight;
      input.value = "";
      input.focus();
      return true;
    }
    editor.querySelector("[data-create]").onclick = add;
    input.onkeydown = event => {
      if (event.key === "Enter" && !event.isComposing) {
        event.preventDefault();
        add();
      }
    };
    function finish() {
      dialog.close();
      if (persist()) notify(state.favorites.has(id) ? "收藏已保存。" : "已取消收藏。");
      if (saved()) {
        if (!list().includes(id)) state.panel = null;
        void load(Math.min(result.page, Math.ceil(list().length / 30) || 1));
      } else render();
    }
    if (existing) editor.querySelector("[data-unsave]").onclick = () => {
      state.favorites.delete(id);
      selected.delete(id);
      groups.forEach(ids => ids.delete(id));
      finish();
    };
    editor.onsubmit = event => {
      event.preventDefault();
      if (input.value.trim() && !add()) return;
      state.favorites.add(id);
      for (const box of choices.querySelectorAll('input[name="folder"]')) {
        if (!groups.has(box.value)) groups.set(box.value, new Set());
        const members = groups.get(box.value);
        if (box.checked) members.add(id);
        else members.delete(id);
      }
      finish();
    };
  }

  async function load(page = 1, action = "browse") {
    controller?.abort();
    controller = new AbortController();
    const { signal } = controller;
    loading = true;
    message = "";
    render();
    try {
      let data;
      if (saved()) {
        const all = list(),
          ids = all.slice((page - 1) * 30, page * 30);
        data = ids.length ? await api.browse({ id: ids }, signal) : empty();
        data.page = page;
        data.total = all.length;
      } else if (action === "match") {
        const p = {
          ...(mathOnly() ? {math: { track: form.track, degree: form.mathDegree, delivery: form.delivery }}
            : {degree: form.degree, entryYear: Number(form.year)}),
          ...(bioOnly() ? {bio: bioPreferences()} : {}),
          ...(microOnly() ? {topics: form.topics} : {}),
          firstSchools: form.first ? [form.first] : [],
          otherSchools: form.other ? [form.other] : [],
        };
        if (form.strictAdmission && !p.degree) throw Error("限定招生时请填写目标学位和入学年。");
        if (!!p.degree !== !!p.entryYear || (form.first && form.first === form.other))
          throw Error("请同时填写学位和入学年，且首选、备选院校不能相同。");
        if (weightProblem(false)) throw Error(weightProblem(false));
        if (activeWeights().semantic && !form.direction.trim() && !form.summary.trim())
          throw Error("请输入研究方向或项目摘要。");
        data = await api.personalize(
          {
            releaseId: catalog.releaseId,
            disciplineIds: form.discipline,
            filters: {
              ...(form.strictAdmission ? {degree: p.degree, entryYear: p.entryYear} : {}),
              query: form.q,
              schoolKeys: form.school ? [form.school] : [],
              fieldCodes: microOnly() ? form.requiredTopics : form.field ? [form.field] : [],
            },
            direction: form.direction,
            summary: form.summary,
            preferences: p,
            weights: weights(),
          },
          signal,
        );
      } else if (action === "reorder") {
        if (weightProblem(true)) {
          message = weightProblem(true);
          return;
        }
        data = await api.reorder({ matchId: result.matchId, weights: weights(), page }, signal);
      } else {
        const { q, school, field, period, sort, order, discipline } = form;
        data = await api.browse({ q, school, field: microOnly() ? form.requiredTopics : field, period, sort, order, discipline, page }, signal);
      }
      if (signal.aborted) return;
      if (data.releaseId && data.releaseId !== catalog.releaseId) throw Error("数据已更新，请刷新页面。");
      for (const row of data.items) row.advisor.id = row.appointmentId;
      result = data;
      for (const item of data.items) names.set(item.advisor.id, item.advisor.name);
      remember(data.items.map((x) => ({ ...x.advisor, math: x.math, microelectronics: x.microelectronics, multiSource: x.multiSource })));
    } catch (error) {
      if (signal.aborted) return;
      if (error.status === 401 && state.account.user) {
        handleAuthOrQuotaError(error);
        return;
      }
      message = error.code === "scope_too_large"
        ? "筛选范围超过 2 万条任职，请先限定学科、院校或研究领域。"
        : [409, 410].includes(error.status)
          ? "匹配会话或数据版本已变化，请刷新页面并重新搜索。"
          : error.message;
      if (action !== "reorder" || [409, 410].includes(error.status)) result = empty();
    } finally {
      if (!signal.aborted) {
        loading = false;
        render();
        if (action === "match") void refreshUsage();
      }
    }
  }

  const control = (key, title, choices) => `<label>${title}<select class="field" data-form="${key}">
    ${choices.map(([v, label]) => option(v, label, form[key])).join("")}</select></label>`;
  const button = (key, label, disabled = false, value = "", primary = false) =>
    `<button type="button" class="${primary ? "primary" : "outline"}" data-do="${key}" data-val="${esc(value)}"${disabled ? " disabled" : ""}>${esc(label)}</button>`;
  function topicOptions(key, title, hint) {
    const { fields, topicNames } = subject();
    return `<fieldset><legend>${title}</legend><small>${hint}</small>
      ${fields.map((code) => `<label class="v2-toggle">
        <input type="checkbox" data-form="${key}" value="${esc(code)}" ${form[key].includes(code) ? "checked" : ""}>
        ${esc(topicNames?.[code] || code)}</label>`).join("")}</fieldset>`;
  }
  function filters() {
    const schools = [["", "不限"], ...Object.entries(subject().schools)];
    return `<form id="v2-search" class="v2-stack">
      <h3>筛选条件</h3>
      <fieldset><legend>学科</legend>${catalog.items.map((d) => `<label class="v2-toggle"><input type="checkbox" data-form="discipline" value="${esc(d.id)}" ${form.discipline.includes(d.id) ? "checked" : ""}> ${esc(d.name)}</label>`).join("")}
      ${catalog.items.length > 1 ? "<small>不勾选表示全部学科。跨学科仅比较已校准指标。</small>" : ""}</fieldset>
      <label>关键词<input type="search" maxlength="120" class="field" data-form="q" value="${esc(form.q)}" placeholder="导师、学校或研究主题"></label>
      ${control("school", "院校", schools)}
      ${microOnly() ? topicOptions("requiredTopics", "限定方向", "至少命中一项，不选则不限。") : control("field", "领域", [["", "全部领域"], ...subject().fields.map((x) => [x, x])])}
      ${
        !form.ai
          ? control("period", "统计区间", [
              ["all", periodLabel()],
              ["recent", "最近两年"],
            ])
          : ""
      }
      <label class="v2-toggle"><input type="checkbox" data-form="ai" ${catalog.matchingEnabled === false ? "disabled" : ""} ${form.ai ? "checked" : ""}> 启用 AI 搜索${catalog.matchingEnabled === false ? "（暂时停用）" : ""}</label>
      ${
        form.ai
          ? `<h3>推荐偏好</h3>
        <label>研究方向<input class="field" data-form="direction" maxlength="200" value="${esc(form.direction)}"></label>
        <label>项目摘要<textarea class="field" data-form="summary" maxlength="4000">${esc(form.summary)}</textarea></label>
        ${bioOnly() ? Object.entries(bioOptions).map(([key, [kind, title]]) => {
          const options = subject().bioFacets?.[kind] || [];
          return options.length ? control(key, title, [["", "不限"], ...options.map(x => [x, x])]) : "";
        }).join("") : ""}
        ${microOnly() ? topicOptions("topics", "偏好方向", "按命中比例评分，并统计这些方向的近期成果。未命中仍可入选。") +
          '<p class="supporting">引用量按来源分开展示，暂不参与评分。短标签需要复核。</p>' : ""}
        ${mathOnly() ? `
        ${control("track", "数学方向", [["", "不限"], ["pure", "纯数学"], ["applied", "应用数学"]])}
        ${control("mathDegree", "项目学位", [["", "不限"], ["phd", "博士"], ["ms", "硕士"]])}
        ${control("delivery", "授课方式", [["", "不限"], ["campus", "校内"], ["online", "线上"]])}
        <p class="supporting">项目契合按已选条件的命中比例计分。项目开放申请不代表导师正在招生。</p>`
        : common("admission") ? `${control("degree", "目标学位", [
          ["", "不限"],
          ["phd", "博士"],
          ["ms", "硕士"],
          ["summer", "暑期项目"],
        ])}
        <label>入学年<input class="field" type="number" min="1900" max="2200" data-form="year" value="${esc(form.year)}"></label>
        <label class="v2-toggle"><input type="checkbox" data-form="strictAdmission" ${form.strictAdmission ? "checked" : ""}> 只看明确招收该学位和入学年的导师</label>
        ` : ""}
        ${control("first", "首选院校", schools)}${control("other", "备选院校", schools)}
        ${control("preset", "权重预设", [
          ["balanced", "均衡"],
          ["research", "研究优先"],
          bioOnly() ? ["facet", "生物研究偏好优先"] : ["activity", "科研活跃优先"],
          ["custom", "自定义"],
        ])}
        ${metricKeys().map((k) => metrics[k])
          .map(
            (name, i) => `<label>${name} <output>${common(metricKeys()[i]) ? form.weights[i] : 0}</output>
          <input type="range" min="0" max="100" data-weight="${i}" value="${common(metricKeys()[i]) ? form.weights[i] : 0}" ${common(metricKeys()[i]) ? "" : "disabled"}></label>`,
          )
          .join("")}
        <p id="v2-weight-hint" class="supporting" aria-live="polite">${esc(weightHint())}</p>
        ${button("reorder", "仅调权重排 · 免费", loading || !result.matchId || !!weightProblem(true))}
        <p class="supporting">未填写的偏好不计分。语义检索会将脱敏后的方向和摘要发送给模型服务，每次匹配最多消耗 1 次额度。</p>`
          : ""
      }
      <button class="primary" ${loading || (form.ai && weightProblem(false)) ? "disabled" : ""}>${form.ai ? "开始匹配" : "搜索"}</button>
      ${button("reset", "恢复默认")}
    </form>`;
  }

  function collection() {
    const folder = groups.get(group);
    const included = folder ? [...selected].filter(id => folder.has(id)).length : 0;
    return `<section class="v2-stack">${folders()}
      ${[...state.favorites].some((id) => !catalog.items.some((d) => id.startsWith(d.id + "__"))) ? '<p class="supporting">部分收藏所属学科未开放，已保留收藏，暂时无法起草。</p>' : ""}
      <h3 class="queue-title">套磁信 · 已选 ${selected.size} 人</h3>
      <p class="supporting">${esc([...selected].map((id) => names.get(id)).join("、")) || "可跨组勾选，按勾选顺序逐封生成。"}</p>
      ${folder && selected.size && !running ? `<div class="v2-actions">
        ${button("join", "加入本夹（" + (selected.size - included) + "）", included === selected.size)}
        ${button("leave", "移出本夹（" + included + "）", !included)}
      </div>` : ""}
      ${button("clear", "清空选择", running || !selected.size)}
      <label>个人经历<textarea class="field" rows="6" maxlength="4000" id="v2-experience" placeholder="填写研究经历，或读取本地 TXT">${esc(experience)}</textarea></label>
      <input type="file" accept=".txt,text/plain" aria-label="读取本地 TXT" id="v2-file">
      <p class="supporting">仅提交上方预览文字。生成服务可能调用外部模型，请删除敏感信息。草稿仅保存在本页，需自行复制发送。</p>
      ${running ? button("pause", paused ? "本封结束后暂停" : "暂停队列", paused) : button("generate", "确认名单并起草", !selected.size, "", true)}
    </section>`;
  }
  function item(row) {
    const a = row.advisor,
      draft = state.drafts.get(a.id);
    const discipline = row.disciplineId || a.id.split("__")[0];
    const label = catalog.items.find(d => d.id === discipline)?.name;
    const subjectBadge = label && discipline !== "microelectronics" ? `<span>${esc(label)}</span>` : "";
    const meta = saved()
      ? `<label><input type="checkbox" data-pick="${esc(a.id)}" ${selected.has(a.id) ? "checked" : ""} ${running ? "disabled" : ""}> 选择 ${esc(a.name)}</label>
      ${draft?.version ? button("edit", "编辑草稿", running, a.id) : ""}
      <span>${esc(draft?.status)}</span>`
      : discipline !== "cs" ? "" : `<span>院校排名 ${row.schoolRank ? "#" + esc(row.schoolRank) : "—"} · 引用观测 ${esc(a.citationObservedAt || "—")}</span>`;
    const micro = row.microelectronics;
    const labels = micro && catalog.items.find((x) => x.id === "microelectronics")?.topicNames;
    const tier = micro && {both:"主页与论文印证", direct:"页面证据", papers:"论文证据", label:"短标签待复核"}[micro.tier];
    const badge = micro ? `<span>微电子 · ${esc(tier)} · ${esc(micro.topics.map((x) => labels?.[x] || x).join("、"))}</span>` : "";
    const m = row.math;
    const role = {core:"核心教职", affiliate:"关联教职", emeritus:"荣休", other_appointment:"其他任职"}[m?.role] || "任职待核实";
    const program = m ? `<span>${esc(m.programName)} · ${esc(role)} · ${m.track === "pure" ? "纯数学" : "应用数学"} · ${m.degree === "ms" ? "硕士" : "博士"} · ${m.delivery === "online" ? "线上" : "校内"} · OpenAlex ${m.scope === "openalex_sample" ? "样本" : "已完成查询"} · 招生未核实</span>` : "";
    const score = Number.isFinite(row.matchScore)
      ? `<details class="v2-score">
      <summary>匹配 ${row.matchScore.toFixed(1)} 分 · 覆盖率 ${Math.round(row.coverage * 100)}%</summary>
      ${row.scoreBreakdown
        .map(
          (p) =>
            `<p>${esc(metrics[p.metricId])} · ${
              p.value == null
                ? "数据不足"
                : "权重 " +
                  (100 * p.effectiveWeight).toFixed(1) +
                  "% · 贡献 " +
                  p.contribution.toFixed(1) +
                  " 分"
            }</p>`,
        )
        .join("")}
      <p>${esc(row.reason)}</p><p class="supporting">${esc(row.evidence)}</p></details>`
      : "";
    return `<div class="v2-row"><div class="v2-meta">${subjectBadge}${meta}${badge}${program}</div>${renderAdvisor({ ...a, math: m, microelectronics: row.microelectronics, multiSource: row.multiSource })}${score}</div>`;
  }
  function html() {
    const sorts =
      subjects().length > 1 || subject().hasPublicationActivity === false
        ? [["name", "姓名"]]
        : (subject().hasSchoolRank === false || mathOnly()) ? [["name", "姓名"], ["publications", microOnly() ? "已发表论文数" : "收录论文数"]] : [
            ["rank", "院校排名"],
            ["name", "姓名"],
            ["publications", "论文数"],
            ["citations", "引用量"],
          ];
    const quota = usage?.preview ? "本地预览 · 仅使用模板起草" : usage
      ? `${esc(usage.ipMasked)} · ${usage.quotaScope === "ip" ? "访客" : "个人"}剩余 ${usage.remaining}/${usage.limit} 次 · ${esc(usage.resetAt?.slice(0, 10))} 重置`
      : "用量未知";
    const mode = { keywords: "关键词降级 · 免费", structured: "结构化评分 · 免费", semantic: "语义匹配" }[
      result.mode
    ];
    return `<section class="page-intro"><h1>${saved() ? "我的收藏" : "导师信息"}</h1></section>
      <div class="directory-grid"><aside class="filters v2-side">${saved() ? collection() : filters()}</aside>
      <section class="results" aria-label="导师列表" aria-busy="${loading}">
      <div class="result-head v2-actions"><h2>${saved() ? esc(folderTitle()) + " · " : ""}${result.total} 位导师</h2>
        ${!saved() && !result.matchId ? sorts.map(([k, title]) => button("sort", title + (k === form.sort ? (form.order === "asc" ? " ↑" : " ↓") : " ↕"), loading, k)).join("") : ""}
      </div>
      <div class="v2-status" role="status">${saved() || subjects().length > 1 ? "按各学科快照统计" : esc(subject().snapshotDate || catalog.snapshotDate)} · ${saved() ? "全部统计期" : !form.ai && form.period === "recent" ? "最近两年" : periodLabel()}
        ${mode ? ` · ${mode} · 筛选 ${result.filteredTotal} 条任职 · 评分 ${result.evaluatedTotal} 条 · 保留 ${result.candidateCount} 条候选` : ""}
        <p id="v2-message">${loading ? "正在读取…" : esc(message)}</p></div>
      ${result.items.map(item).join("") || (!loading ? '<p class="empty">暂无符合条件的导师</p>' : "")}
      ${pagination("directory", result.page, result.total, result.pageSize)}
      </section></div>`;
  }
  async function queue(ids) {
    if (running || !saved() || !ids.length || Date.now() < retryAt) return;
    const batch = [...new Set(ids)].filter((id) => state.favorites.has(id));
    const maxCost = batch.filter((id) => id.startsWith("cs__")).length;
    const generation = epoch;
    running = true;
    paused = false;
    const text = experience;
    try {
      const fresh = await api.usage();
      if (generation !== epoch || !saved()) return;
      usage = state.account.quota = fresh;
      if (fresh.aiEnabled && maxCost > fresh.remaining) throw Error("剩余额度不足，请减少选择。");
      if (
        !confirm(
          `按顺序为 ${batch.map((id) => names.get(id)).join("、")} 生成 ${batch.length} 封草稿，最多消耗 ${fresh.aiEnabled ? maxCost : 0} 次额度。已有草稿会被替换，不会自动发送。继续吗？`,
        )
      )
        return;
      for (const id of batch) {
        if (generation !== epoch || paused || !saved() || !state.favorites.has(id)) break;
        const draft = draftFor(id);
        draft.pending = true;
        draft.status = "生成中…";
        render();
        try {
          const args = { releaseId: catalog.releaseId, experience: text, variant: (draft.version % 2) + 1 };
          const data = id.startsWith("cs__")
            ? await api.draft({ ...args, advisorId: id.slice(4) })
            : await api.releaseDraft({ ...args, appointmentId: id });
          if (generation !== epoch) return;
          Object.assign(draft, {
            subject: data.subject,
            body: data.body,
            version: draft.version + 1,
            status: data.mode === "ai-template" ? "AI 草稿" : "模板草稿",
          });
          selected.delete(id);
          await refreshUsage();
        } finally {
          draft.pending = false;
          if (draft.status === "生成中…") draft.status = "未确认完成";
        }
      }
      if (generation === epoch)
        message = selected.size ? "已暂停，未完成项仍保留勾选。" : "起草完成，可逐封编辑。";
    } catch (error) {
      if (generation !== epoch) return;
      if (error.status === 401 && state.account.user) {
        handleAuthOrQuotaError(error);
        return;
      }
      retryAt = Date.now() + 1000 * (error.retryAfter || 0);
      message =
        error.message +
        (error.retryAfter ? ` 请等待 ${error.retryAfter} 秒。` : " 已停止队列，请核对用量后再操作。");
      void refreshUsage();
    } finally {
      if (generation === epoch) {
        running = false;
        render();
      }
    }
  }
  main.addEventListener("submit", (event) => {
    if (event.target.id !== "v2-search") return;
    event.preventDefault();
    if (!loading) void load(1, form.ai ? "match" : "browse");
  });
  main.addEventListener("click", (event) => {
    const target = event.target.closest("[data-do]");
    if (!target) return;
    const { do: action, val } = target.dataset;
    switch (action) {
      case "sort":
        form.order =
          form.sort === val
            ? form.order === "asc"
              ? "desc"
              : "asc"
            : ["name", "rank"].includes(val)
              ? "asc"
              : "desc";
        form.sort = val;
        return void load();
      case "reset":
        form = initial();
        result = empty();
        return void load();
      case "reorder":
        return void load(1, "reorder");
      case "edit":
        return void showPanel("composer", val, target);
      case "generate":
        return void queue([...selected]);
      case "pause":
        paused = true;
        return render();
      case "clear":
        selected.clear();
        return render();
      case "folder":
        group = val;
        state.panel = null;
        return void load();
      case "join":
      case "leave": {
        const folder = groups.get(group);
        if (!folder || running) return;
        for (const id of selected) {
          if (action === "join") folder.add(id);
          else folder.delete(id);
        }
        persist();
        return void load();
      }
      case "add":
      case "rename":
      case "delete":
        return changeFolder(action);
    }
  });
  main.addEventListener("input", ({ target: t }) => {
    if (t.id === "v2-experience") experience = t.value;
    if (t.dataset.weight !== undefined) {
      if (loading) {
        controller?.abort();
        loading = false;
      }
      form.weights[Number(t.dataset.weight)] = Number(t.value);
      t.parentElement.querySelector("output").textContent = t.value;
      form.preset = "custom";
      main.querySelector('[data-form="preset"]').value = "custom";
      updateWeightControls();
    }
    const key = t.dataset.form;
    if (!key) return;
    form[key] =
      ["discipline", "requiredTopics", "topics"].includes(key)
        ? [...main.querySelectorAll(`[data-form="${key}"]:checked`)].map((x) => x.value)
        : key === "ai" || key === "strictAdmission"
          ? t.checked
          : t.value;
    if (loading) {
      controller?.abort();
      loading = false;
      main.querySelector("#v2-search .primary").disabled = false;
    }
    if (key === "preset") {
      if (subject().presets[t.value]) form.weights = [...subject().presets[t.value]];
      render();
      return;
    }
    if (key === "discipline") {
      for (const key of Object.keys(bioOptions)) delete form[key];
      form.requiredTopics = [];
      form.topics = [];
      form.field = form.school = form.first = form.other = "";
      form.degree = form.year = form.track = form.mathDegree = form.delivery = "";
      form.strictAdmission = false;
      form.preset = "balanced";
      form.weights = [...subject().presets.balanced];
      form.sort = "name";
      form.order = "asc";
    }
    if (key === "ai" || key === "discipline") {
      result = empty();
      void load();
      return;
    }
    if (form.ai) updateWeightControls();
    if (result.matchId) {
      result.matchId = null;
      const reweight = main.querySelector('[data-do="reorder"]');
      if (reweight) reweight.disabled = true;
      main.querySelector("#v2-message").textContent = "条件有变，请重新匹配。";
    }
  });
  main.addEventListener("change", async ({ target: t }) => {
    if (t.dataset.pick) {
      if (t.checked) selected.add(t.dataset.pick);
      else selected.delete(t.dataset.pick);
      render();
    }
    if (t.id === "v2-file" && t.files[0]) {
      const f = t.files[0],
        generation = epoch;
      try {
        if (!/\.txt$/i.test(f.name) || f.size > 16000) throw Error("请选择 4000 字以内的 TXT。");
        const text = await f.text();
        if (generation !== epoch) return;
        if (text.length > 4000 || text.includes("\0")) throw Error("请检查文件编码或减少文字。");
        experience = text;
      } catch (e) {
        message = e.message;
      }
      render();
    }
  });
  window.addEventListener("beforeunload", (event) => {
    if (experience || running || state.drafts.size) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
  return { identity, open, html, save, queue, refreshUsage, folderCount: () => groups.size, page: (n) => {
    if (!saved() && result.mode && !result.matchId) return notify("条件有变，请重新匹配。");
    return load(n, result.matchId ? "reorder" : "browse");
  } };
};
