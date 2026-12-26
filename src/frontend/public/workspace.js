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
    handleAuthOrQuotaError, readLibrary, libraryKey, refreshUsage,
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
    q: "", filters: [],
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
    message = "";
  let groups = new Map(),
    selected = new Set(),
    names = new Map(),
    group = "*",
    experience = "";
  let epoch = 0,
    running = false,
    paused = false,
    retryAt = 0,
    storageKey,
    rankingProvider = "usnews_grad";
  const rankingProviders = () => {
    if (Array.isArray(catalog.rankingProviders) && catalog.rankingProviders.length) return catalog.rankingProviders;
    return catalog.items.some(d => d.id === "cs" && d.hasSchoolRank !== false)
      ? [{ id: "usnews_grad", name: "U.S. News 研究生院排名", shortName: "USN", disciplines: ["cs"], scopeNote: "美国研究生项目同行评议榜" }]
      : [];
  };
  const validRanking = (value) => value === "none" || rankingProviders().some(p => p.id === value);
  const subjectHasRanking = () => {
    if (rankingProvider === "none" || subjects().length !== 1) return false;
    const cur = subject();
    if (Array.isArray(cur.rankingProviders)) return cur.rankingProviders.includes(rankingProvider);
    return cur.id === "cs" && cur.hasSchoolRank !== false && rankingProvider === "usnews_grad";
  };
  function setRanking(next) {
    if (!validRanking(next)) return;
    rankingProvider = next;
    try {
      if (storageKey) localStorage.setItem(storageKey + ":ranking", next);
    } catch {
      // Ignore restricted storage contexts.
    }
    if (form.sort === "rank" && !subjectHasRanking()) {
      form.sort = "name";
      form.order = "asc";
    }
    if (["directory", "saved"].includes(state.page)) void load();
    else render();
  }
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
  const showPeriod = () => !form.ai && subjects().every(d => d.hasPublicationActivity !== false);
  function periodControl() {
    const active = subjects();
    if (!showPeriod()) return "";
    const { firstYear, lastYear } = subject();
    const dated = active.length === 1 && Number.isInteger(firstYear) && Number.isInteger(lastYear);
    const full = dated ? `${firstYear}–${lastYear} 年` : "完整统计期";
    const recent = dated ? `${Math.max(firstYear, lastYear - 1)}–${lastYear} 年` : "最近两年";
    const hint = active.length > 1
      ? "各学科分别统计所选年份内的论文数。“最近两年”指各学科统计期的最后两年。"
      : "按发表年份统计论文数，并用于论文数排序。" + (dated ? "" : "“最近两年”指统计期的最后两年。");
    return `<div class="period-control">
      ${control("period", "统计区间", [["all", full], ["recent", recent]], "period-help")}
      <p class="supporting muted" id="period-help">${hint}</p>
    </div>`;
  }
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
  const hasResearch = () => Boolean(form.direction.trim() || form.summary.trim());
  const researchExamples = {
    cs: "如计算机视觉",
    math: "如偏微分方程",
    microelectronics: "如模拟集成电路设计",
    bio: "如细胞生物学",
  };
  function researchHint() {
    if (!activeWeights().semantic) return "研究契合权重为 0，本次只按其他条件评分。";
    return hasResearch() ? "可同时填写方向和摘要。请隐去个人信息。" : "研究方向和项目摘要至少填一项。";
  }
  function promptForResearch() {
    const section = main.querySelector(".research-inputs");
    const input = section.querySelector('details[open] textarea') || section.querySelector("input");
    section.querySelector("[aria-invalid]")?.removeAttribute("aria-invalid");
    input.setAttribute("aria-invalid", "true");
    section.querySelector("#research-hint").textContent = "请填方向或摘要。本次未消耗额度。";
    input.focus({preventScroll: true});
    section.scrollIntoView({block: "nearest"});
  }
  function weightHint() {
    const problem = weightProblem(true);
    if (problem) return problem;
    const w = activeWeights();
    if (w.semantic === 0) return "按结构化条件评分，免费。调权只重排本次候选。";
    if (!hasResearch()) return "请先填写研究方向或项目摘要。只按其他条件排序时，将研究契合调至 0。";
    if (w.school > w.semantic)
      return "院校偏好只影响候选内排序。必须包含指定院校时，请在上方「院校」筛选后重新匹配。";
    return "先按研究方向召回最多 100 位候选，再按偏好排序。免费调权不会增加候选。";
  }
  function updateWeightControls() {
    const hint = main.querySelector("#v2-weight-hint");
    if (!hint) return;
    hint.textContent = weightHint();
    const section = main.querySelector(".research-inputs");
    const invalid = section.querySelector("[aria-invalid]");
    if (!invalid || hasResearch() || !activeWeights().semantic) {
      invalid?.removeAttribute("aria-invalid");
      const note = section.querySelector("#research-hint");
      const text = researchHint();
      if (note.textContent !== text) note.textContent = text;
    }
    main.querySelector('[data-do="reorder"]').disabled = loading || !result.matchId || !!weightProblem(true);
    main.querySelector("#v2-search .primary").disabled = loading || !!weightProblem(false);
  }
  const list = () =>
    [...state.favorites].filter(
      (id) =>
        catalog.items.some((d) => id.startsWith(d.id + "__")) &&
        (group === "*" ? ![...groups.values()].some((ids) => ids.has(id)) : groups.get(group)?.has(id)),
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

  function identity(start = true, fetchUsage = true) {
    ++epoch;
    if (dialog.open && dialog.querySelector(".folder-form")) dialog.close();
    controller?.abort();
    form = initial();
    result = empty();
    message = "";
    state.panel = null;
    state.drafts.clear();
    selected.clear();
    names.clear();
    experience = "";
    group = "*";
    running = paused = loading = false;
    storageKey = libraryKey();
    const defaultProvider = rankingProviders().some(p => p.id === "usnews_grad")
      ? "usnews_grad"
      : (rankingProviders()[0]?.id || "none");
    rankingProvider = defaultProvider;
    try {
      const savedRanking = localStorage.getItem(storageKey + ":ranking");
      if (savedRanking && validRanking(savedRanking)) rankingProvider = savedRanking;
    } catch {
      // Ignore storage read failures.
    }
    if (form.sort === "rank" && !subjectHasRanking()) {
      form.sort = "name";
      form.order = "asc";
    }
    ({ favorites: state.favorites, groups } = readLibrary());
    try {
      const legacy = JSON.parse(localStorage.getItem("jiaoliu-favorites") || "[]");
      const valid = (id) => typeof id === "string" && /^[a-z0-9_-]{1,96}$/.test(id);
      if (Array.isArray(legacy) && legacy.length && confirm("将浏览器中的旧收藏归入当前身份的未分组收藏？")) {
        legacy.filter(valid).forEach((id) => state.favorites.add("cs__" + id));
        if (persist()) localStorage.removeItem("jiaoliu-favorites");
      }
    } catch {
      notify("本机收藏不可用，仍可在本页收藏。");
    }
    if (fetchUsage) void refreshUsage();
    if (start && ["directory", "saved"].includes(state.page)) void load();
    else if (start) render();
  }
  function open(page, keepDialog = false) {
    if (dialog.open && !keepDialog) dialog.close();
    state.page = page;
    if (!["directory", "saved"].includes(page)) {
      controller?.abort();
      state.panel = null;
      render();
      return;
    }
    state.panel = null;
    const previous = availableFilters();
    if (catalog.matchingEnabled !== false && location.hash === "#match") form.ai = true;
    if (location.hash === "#rank") {
      const comparable = subjects().length === 1 && subject().hasPublicationActivity !== false;
      Object.assign(form, { sort: comparable ? "publications" : "name", order: comparable ? "desc" : "asc", ai: false });
    }
    reconcileFilters(previous);
    result = empty();
    void load();
  }
  const folderTitle = () => group === "*" ? "未分组" : group;

  function folders() {
    const ungrouped = [...state.favorites].filter(id => ![...groups.values()].some(ids => ids.has(id))).length;
    const entry = (key, label, count, symbol) =>
      `<li><button type="button" data-do="folder" data-val="${esc(key)}" ${key === group ? 'aria-current="true"' : ""}>
        ${icon(symbol)}<span>${esc(label)}</span><small>${count}</small></button></li>`;
    return `<div class="folder-heading"><h3>收藏夹</h3>
        <button type="button" class="folder-new" data-do="add" aria-label="新建收藏夹">${icon("plus")}新建</button></div>
      <ul class="folder-list" aria-label="收藏夹列表">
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
      ${remove ? `<p>删除「${esc(previous)}」？导师会保留在其他收藏夹中，没有分组的导师将移至「未分组」。</p>`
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
        group = "*";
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
        <label><input type="checkbox" data-ungrouped>${icon("tray")}<span>未分组</span></label>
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
    const ungrouped = choices.querySelector("[data-ungrouped]");
    function syncChoices() {
      ungrouped.checked = !choices.querySelector('input[name="folder"]:checked');
    }
    choices.onchange = event => {
      if (event.target === ungrouped && ungrouped.checked) {
        for (const box of choices.querySelectorAll('input[name="folder"]')) box.checked = false;
      }
      syncChoices();
    };
    syncChoices();
    function add() {
      const name = validName(input, pending);
      if (!name) return false;
      pending.set(name, true);
      choices.insertAdjacentHTML("beforeend", choice(name, true));
      syncChoices();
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
    if (action === "match" && activeWeights().semantic && !hasResearch()) {
      promptForResearch();
      return false;
    }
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
        const { q, school, field, sort, order, discipline } = form;
        const period = showPeriod() ? form.period : "all";
        if (!form.ai && !!form.degree !== !!Number(form.year)) throw Error("请同时填写目标学位和入学年。");
        const admission = !form.ai && form.degree ? { degree: form.degree, entryYear: form.year } : {};
        const rankingParam = rankingProviders().length && rankingProvider && rankingProvider !== "usnews_grad" ? { ranking: rankingProvider } : {};
        data = await api.browse({ q, school, ...admission, ...rankingParam, field: microOnly() ? form.requiredTopics : field, period, sort, order, discipline, page }, signal);
      }
      if (signal.aborted) return;
      if (data.releaseId && data.releaseId !== catalog.releaseId) throw Error("数据已更新，请刷新页面。");
      const ranks = new Map();
      for (const row of data.items) {
        row.advisor.id = row.appointmentId;
        if (rankingProvider === "none") continue;
        const rv = row.rankings?.[rankingProvider];
        const display = rv?.display || row.schoolRankDisplay || (Number.isInteger(row.schoolRank) && row.schoolRank > 0 ? String(row.schoolRank) : "");
        if (!display) continue;
        const school = row.schoolKey || row.advisor.school;
        if (!ranks.has(school)) ranks.set(school, new Map());
        const id = row.disciplineId || row.appointmentId.split("__")[0];
        const label = rv?.subjectLabel || row.schoolRankLabel || shortName(id);
        ranks.get(school).set(label, display);
      }
      for (const row of data.items) {
        const values = rankingProvider === "none" ? null : ranks.get(row.schoolKey || row.advisor.school);
        row.advisor.schoolRanks = values ? [...values].map(([label, rank]) => label + "#" + rank).join(", ") : "";
      }
      result = data;
      for (const item of data.items) names.set(item.advisor.id, item.advisor.name);
      remember(data.items.map((x) => ({ ...x.advisor, subjectDetail: subjectDetail(x), math: x.math, microelectronics: x.microelectronics, multiSource: x.multiSource })));
      return true;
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

  const control = (key, title, choices, description) => `<label>${title}<span class="select-wrap">
    <select class="field" data-form="${key}"${description ? ` aria-describedby="${description}"` : ""}>
    ${choices.map(([v, label]) => option(v, label, form[key])).join("")}</select></span></label>`;
  const button = (key, label, disabled = false, value = "", primary = false) =>
    `<button type="button" class="${primary ? "primary" : "outline"}" data-do="${key}" data-val="${esc(value)}"${disabled ? " disabled" : ""}>${esc(label)}</button>`;
  function topicOptions(key, title, hint) {
    const { fields, topicNames } = subject();
    return `<fieldset><legend>${title}</legend><small>${hint}</small>
      ${fields.map((code) => `<label class="v2-toggle">
        <input type="checkbox" data-form="${key}" value="${esc(code)}" ${form[key].includes(code) ? "checked" : ""}>
        ${esc(topicNames?.[code] || code)}</label>`).join("")}</fieldset>`;
  }
  const abbreviations = { cs: "CS", math: "Math", microelectronics: "Micro", bio: "Bio" };
  const shortName = id => abbreviations[id] || id;
  const disciplineName = d => d.name.replace(/（[^）]*）$/, "") + " (" + shortName(d.id) + ")";

  // Field availability and value cleanup share the same definitions.
  function availableFilters() {
    const current = subject();
    const schools = [["", "不限"], ...Object.entries(current.schools)];
    const fields = new Map();
    const add = (key, title, html, keys = [key]) => fields.set(key, {title, html, keys});
    const select = (key, title, options) => add(key, title, () => control(key, title, options));
    if (schools.length > 1) select("school", "院校", schools);
    if (microOnly() && current.fields.length) {
      add("requiredTopics", "限定方向", () => topicOptions("requiredTopics", "限定方向", "至少命中一项"));
    } else if (current.fields.length) {
      select("field", "领域", [["", "全部领域"], ...current.fields.map(x => [x, x])]);
    }
    if (showPeriod()) add("period", "统计区间", periodControl);
    if (common("admission") && metricKeys().includes("admission") && subjects().every(d => d.hasAdmissionFilter !== false)) {
      add("degree", "学位与入学年", () => `${control("degree", "目标学位", [
        ["", "不限"], ["phd", "博士"], ["ms", "硕士"], ["summer", "暑期项目"]
      ])}
      <label>入学年<input class="field" type="number" min="1900" max="2200" data-form="year" value="${esc(form.year)}"></label>
      ${form.ai ? `<label class="v2-toggle"><input type="checkbox" data-form="strictAdmission" ${form.strictAdmission ? "checked" : ""}>只看明确招生的导师</label>` : ""}`,
      ["degree", "year", "strictAdmission"]);
    }
    if (!form.ai) return fields;
    if (schools.length > 1 && common("school")) {
      select("first", "首选院校", schools);
      select("other", "备选院校", schools);
    }
    if (mathOnly()) {
      select("track", "数学方向", [["", "不限"], ["pure", "纯数学"], ["applied", "应用数学"]]);
      select("mathDegree", "项目学位", [["", "不限"], ["phd", "博士"], ["ms", "硕士"]]);
      select("delivery", "授课方式", [["", "不限"], ["campus", "校内"], ["online", "线上"]]);
    }
    if (microOnly() && current.fields.length) {
      add("topics", "偏好方向", () => topicOptions("topics", "偏好方向", "按命中比例评分，未命中仍可入选。"));
    }
    if (bioOnly()) {
      for (const [key, [kind, title]] of Object.entries(bioOptions)) {
        const values = current.bioFacets?.[kind] || [];
        if (values.length) select(key, title, [["", "不限"], ...values.map(x => [x, x])]);
      }
    }
    return fields;
  }

  function removeFilter(key, definition) {
    const defaults = initial();
    for (const field of definition.keys) form[field] = defaults[field] ?? "";
    form.filters = form.filters.filter(item => item !== key);
  }

  function reconcileFilters(previous) {
    const allowed = availableFilters();
    const current = subject();
    for (const item of form.filters) {
      if (!allowed.has(item)) removeFilter(item, previous.get(item));
    }
    for (const item of ["first", "other", "school"]) {
      if (!Object.hasOwn(current.schools, form[item])) form[item] = "";
    }
    if (!current.fields.includes(form.field)) form.field = "";
    if (!form.ai) {
      form.strictAdmission = false;
      form.direction = form.summary = "";
    }
  }

  function filterList() {
    const fields = availableFilters();
    const unused = [...fields].filter(([key]) => !form.filters.includes(key));
    return `<div class="filter-list">
      ${form.filters.map(key => {
        const field = fields.get(key);
        return `<div class="filter-item">${field.html()}
          <button type="button" data-do="remove-filter" data-val="${esc(key)}" aria-label="移除${esc(field.title)}">${icon("close")}</button>
        </div>`;
      }).join("")}
      ${unused.length ? `<label class="filter-add">${icon("plus")}添加筛选条件
        <select aria-label="添加筛选条件" data-add-filter>
          <option value="" disabled selected>选择筛选项目</option>
          ${unused.map(([key, field]) => option(key, field.title, "")).join("")}
        </select></label>` : ""}
    </div>`;
  }

  function filters() {
    return `<form id="v2-search" class="v2-stack">
      <div class="filter-scroll v2-stack">
        <fieldset class="discipline-list"><legend>学科</legend>
          ${catalog.items.map(d => `<label><input type="checkbox" data-form="discipline" value="${esc(d.id)}" ${form.discipline.includes(d.id) ? "checked" : ""}> ${esc(disciplineName(d))}</label>`).join("")}
        </fieldset>
        <label>${form.ai ? "关键词筛选（选填）" : "关键词"}<input type="search" maxlength="120" class="field" data-form="q" value="${esc(form.q)}" placeholder="导师、学校或研究主题"></label>
        ${filterList()}
        <label class="v2-toggle"><input type="checkbox" data-form="ai" ${catalog.matchingEnabled === false ? "disabled" : ""} ${form.ai ? "checked" : ""}> 启用 AI 搜索${catalog.matchingEnabled === false ? "（暂时停用）" : ""}</label>
        ${form.ai ? `<div class="weight-controls v2-stack">
        <div class="research-inputs">
          <label>研究方向<input class="field" data-form="direction" maxlength="200" value="${esc(form.direction)}"
            aria-describedby="research-hint" placeholder="${researchExamples[form.discipline.length === 1 ? form.discipline[0] : ""] || "如机器学习、计算生物学"}"></label>
          <details ${form.summary ? "open" : ""}>
            <summary>项目摘要</summary>
            <textarea class="field" rows="4" data-form="summary" maxlength="4000" aria-label="项目摘要"
              aria-describedby="research-hint" placeholder="简述研究问题、方法或项目目标">${esc(form.summary)}</textarea>
          </details>
          <p id="research-hint" class="supporting muted" role="status">${esc(researchHint())}</p>
        </div>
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
        <p class="supporting">未填写的偏好不计分。每次匹配最多消耗 1 次额度。</p></div>`
          : ""
      }
      </div>
      <div class="search-actions"><button class="primary" ${loading || (form.ai && weightProblem(false)) ? "disabled" : ""}>${form.ai ? "开始匹配" : "搜索"}</button>
      ${button("reset", "重置")}</div>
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
      <label>个人经历<textarea class="field" rows="6" maxlength="4000" id="v2-experience" placeholder="填写研究经历">${esc(experience)}</textarea></label>
      ${running ? button("pause", paused ? "本封结束后暂停" : "暂停队列", paused) : button("generate", "确认名单并起草", !selected.size, "", true)}
    </section>`;
  }
  function subjectDetail(row) {
    const { microelectronics: micro, math: m, advisor } = row;
    if (micro) {
      const labels = catalog.items.find(x => x.id === "microelectronics")?.topicNames;
      const tier = {both:"主页与论文印证", direct:"页面证据", papers:"论文证据", label:"短标签"}[micro.tier];
      return [tier, micro.topics.map(x => labels?.[x] || x).join("、")].filter(Boolean).join(" · ");
    }
    if (m) {
      const role = {core:"核心教职", affiliate:"关联教职", emeritus:"荣休", other_appointment:"其他任职"}[m.role] || "任职类型未知";
      return [m.programName, role, m.track === "pure" ? "纯数学" : "应用数学",
        m.degree === "ms" ? "硕士" : "博士", m.delivery === "online" ? "线上" : "校内"].join(" · ");
    }
    return (row.disciplineId || advisor.id.split("__")[0]) === "cs" && advisor.citationObservedAt
      ? "引用观测 " + advisor.citationObservedAt : "";
  }
  function item(row) {
    const a = row.advisor,
      draft = state.drafts.get(a.id);
    const discipline = row.disciplineId || a.id.split("__")[0];
    const subjectBadge = `<span class="subject-code">${esc(shortName(discipline))}</span>`;
    const meta = saved()
      ? `<label><input type="checkbox" aria-label="选择 ${esc(a.name)}" data-pick="${esc(a.id)}" ${selected.has(a.id) ? "checked" : ""} ${running ? "disabled" : ""}></label>
      ${draft?.version ? button("edit", "编辑草稿", running, a.id) : ""}
      <span>${esc(draft?.status)}</span>`
      : "";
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
    return `<div class="v2-row"><div class="v2-meta">${subjectBadge}${meta}</div>${renderAdvisor({ ...a, math: row.math, microelectronics: row.microelectronics, multiSource: row.multiSource })}${score}</div>`;
  }
  function html() {
    const sorts = [["name", "姓名"]];
    if (subjects().length === 1) {
      if (subjectHasRanking()) sorts.unshift(["rank", "院校排名"]);
      if (subject().hasPublicationActivity !== false) {
        sorts.push(["publications", microOnly() ? "已发表论文数" : mathOnly() ? "收录论文数" : "论文数"]);
      }
      if (subject().id === "cs" && subject().hasComparableCitations !== false) {
        sorts.push(["citations", "引用量"]);
      }
    }
    const mode = { keywords: "关键词降级 · 免费", structured: "结构化评分 · 免费", semantic: "语义匹配" }[
      result.mode
    ];
    return `<div class="directory-grid"><aside class="filters v2-side">${saved() ? collection() : filters()}</aside>
      <section class="results" aria-label="导师列表" aria-busy="${loading}">
      <div class="result-head v2-actions"><h2>${saved() ? esc(folderTitle()) + " · " : ""}${loading && !result.items.length ? "正在加载导师数据…" : result.total + " 位导师"}</h2>
        ${!saved() && !result.matchId ? sorts.map(([k, title]) => button("sort", title + (k === form.sort ? (form.order === "asc" ? " ↑" : " ↓") : " ↕"), loading, k)).join("") : ""}
        ${mode ? `<span class="supporting muted">${mode}</span>` : ""}
      </div>
      <p id="v2-message" role="status">${loading ? (result.items.length ? "正在读取…" : "") : esc(message)}</p>
      ${result.items.map(item).join("") || (loading ? '<div class="catalog-loader" aria-hidden="true"><i></i><i></i><i></i></div>' : '<p class="empty">暂无符合条件的导师</p>')}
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
      state.account.quota = fresh;
      if (fresh.aiEnabled && maxCost > fresh.remaining) throw Error("剩余额度不足，请减少选择。");
      if (
        !confirm(
          `按顺序为 ${batch.map((id) => names.get(id)).join("、")} 生成 ${batch.length} 封草稿，最多消耗 ${fresh.aiEnabled ? maxCost : 0} 次额度。已有草稿会被替换。继续吗？`,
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
          const data = await api.releaseDraft({ ...args, appointmentId: id });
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
        (error.retryAfter ? ` 请等待 ${error.retryAfter} 秒。` : " 队列已停止。");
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
      case "remove-filter":
        if (loading) {
          controller?.abort();
          loading = false;
        }
        removeFilter(val, availableFilters().get(val));
        if (result.matchId) {
          result.matchId = null;
          message = "条件有变，请重新匹配。";
        }
        render();
        main.querySelector("[data-add-filter]")?.focus({preventScroll: true});
        return;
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
    const previous = key === "discipline" || key === "ai" ? availableFilters() : null;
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
      form.preset = "balanced";
      form.weights = [...subject().presets.balanced];
      form.sort = "name";
      form.order = "asc";
    }
    if (previous) {
      reconcileFilters(previous);
      if (key === "discipline" || result.matchId) result = empty();
      void load();
      if (key === "ai" && form.ai) main.querySelector(".research-inputs")?.scrollIntoView({block: "nearest"});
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
  main.addEventListener("change", ({ target: t }) => {
    if (t.hasAttribute("data-add-filter")) {
      const key = t.value;
      if (form.filters.includes(key) || !availableFilters().has(key)) return;
      form.filters.push(key);
      render();
      main.querySelector(".filter-item:last-of-type :is(input, select, textarea)")?.focus();
      return;
    }
    if (t.dataset.pick) {
      if (t.checked) selected.add(t.dataset.pick);
      else selected.delete(t.dataset.pick);
      render();
    }
  });
  window.addEventListener("beforeunload", (event) => {
    if (experience || running || state.drafts.size) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
  return { identity, open, html, save, queue,
    rankingOptions: () => ({ current: rankingProvider, providers: rankingProviders() }),
    setRanking,
    folderCount: () => groups.size, page: async (n) => {
    if (!saved() && result.mode && !result.matchId) return notify("条件有变，请重新匹配。");
    if (await load(n, result.matchId ? "reorder" : "browse")) window.scrollTo(0, 0);
  } };
};
