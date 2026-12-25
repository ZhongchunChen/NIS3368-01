"use strict";

// Loaded after admin.js. Only render server values through esc() or textContent.
const maintenance = (() => {
  const fields = {name:"姓名", title:"职称", officialProfile:"校方主页", portraitUrl:"头像链接", directions:"研究方向"};
  const states = {source:"使用来源", active:"人工修订", conflict:"来源有变更", aligned:"来源已一致", orphan:"任职缺失或变更", missing:"资料不全"};
  const subjects = {cs:"计算机", math:"数学", microelectronics:"微电子", bio:"生物"};
  const severities = {critical:"严重", warning:"告警", info:"提示"};
  const dimensions = {timeliness:"时效性", completeness:"完整性", uniqueness:"唯一性", consistency:"一致性", continuity:"连续性"};
  const issues = {
    stale:"快照过旧", no_snapshot:"暂无可读快照", invalid_date:"快照日期异常", duplicate_profile:"不同人员共用主页",
    duplicate_name:"同校同名待核", low_profiles:"主页覆盖不足一半", low_research:"研究方向覆盖不足一半",
    low_papers:"论文归属覆盖偏低", roster_loss:"任职数明显减少", roster_surge:"任职数异常激增",
    publication_year_outlier:"论文年份异常", citation_discrepancy:"跨源引用量差异显著",
    revision_conflict:"来源变更与人工值冲突", revision_orphan:"人工修订对应任职缺失或迁校",
    history_unavailable:"历史数据不可读"
  };
  const names = Object.freeze({quality:"数据质量", advisors:"导师修订", corrections:"修订线索", rankings:"学科排名", campus:"校园域名"});
  let knownSchools = {};

  const sections = role => role==="ops" ? ["rankings","campus"] : Object.keys(names);
  const tabs = () => '<div class="tools sections">'+sections(session.Role).map(k=>
    `<button data-page="${k}" ${k===page?'aria-current="page"':""}>${names[k]}</button>`).join("")+"</div>";
  const options = (list, current) => Object.entries(list).map(([k,v])=>
    `<option value="${esc(k)}" ${k===current?"selected":""}>${esc(v)}</option>`).join("");

  function search(currentPage = "advisors") {
    if (currentPage === "corrections") {
      const ticketStates = {open:"待处理", processing:"处理中", waiting:"待用户回复", resolved:"已解决"};
      return `<form id="search">
        <label>处理状态 <select name="status"><option value="">全部线索</option>${options(ticketStates, filters.status)}</select></label>
        <button class="primary">筛选</button></form>`;
    }
    if (currentPage === "campus") {
      return `<form id="search">
        <label>检索域名或学校 <input type="search" name="q" maxlength="160" placeholder="如 sjtu.edu.cn 或 上海交通大学" value="${esc(filters.q||"")}"></label>
        <button class="primary">查询</button>
        <button type="button" data-campus-edit="" data-campus-school="">新增校园域名</button></form>`;
    }
    const schoolOpts = Object.keys(knownSchools).length
      ? `<select name="school"><option value="">全部院校</option>${options(knownSchools, filters.school)}</select>`
      : `<input type="search" name="school" maxlength="128" placeholder="学校代码或名称" value="${esc(filters.school||"")}">`;
    return `<form id="search">
      <label>查找 <input type="search" name="q" maxlength="255" placeholder="姓名、院校或任职 ID" value="${esc(filters.q||"")}"></label>
      <label>学科 <select name="discipline"><option value="">全部</option>${options(subjects,filters.discipline)}</select></label>
      <label>院校 ${schoolOpts}</label>
      <label>治理状态 <select name="state"><option value="">全部</option>${options(states,filters.state)}</select></label>
      <label>缺失字段 <select name="missing"><option value="">不限</option>${options(fields,filters.missing)}</select></label>
      <button class="primary">查询</button></form>`;
  }

  function drillButton(alert) {
    if (alert.samples && alert.samples.length === 1) {
      return `<button data-inspect="${esc(alert.samples[0])}">核对任职</button>`;
    }
    const attrs = [`data-drill=""`, `data-drill-discipline="${esc(alert.discipline_id)}"`];
    if (alert.school) attrs.push(`data-drill-school="${esc(alert.school)}"`);
    if (alert.issue === "low_profiles") attrs.push(`data-drill-missing="officialProfile"`);
    else if (alert.issue === "low_research") attrs.push(`data-drill-missing="directions"`);
    else if (alert.issue === "revision_conflict") attrs.push(`data-drill-state="conflict"`);
    else if (alert.issue === "revision_orphan") attrs.push(`data-drill-state="orphan"`);
    if (["no_snapshot","history_unavailable"].includes(alert.issue)) return "—";
    return `<button ${attrs.join(" ")}>定位排查</button>`;
  }

  function scoreCards(data) {
    if (!Array.isArray(data.scores) || !data.scores.length) return "";
    const ov = data.overall || {};
    const banner = `<section class="panel ${ov.critical_alerts>0?"alert":""}">
      <div class="tools" style="justify-content:space-between">
        <div><strong>全站数据质量综合评分 · ${esc(ov.score ?? 0)} 分（等级 ${esc(ov.grade || "N/A")}）</strong>
          <small>已启用学科 ${esc(ov.active_disciplines ?? 0)} 个 · 在库任职 ${esc(ov.total_appointments ?? 0)} 条 · 严重异常 ${esc(ov.critical_alerts ?? 0)} 项 · 告警 ${esc(ov.warning_alerts ?? 0)} 项 · 提示 ${esc(ov.info_alerts ?? 0)} 项</small></div>
      </div></section>`;
    const items = data.scores.map(s => {
      const uplift = s.total > 0 && s.governed_completeness > s.raw_completeness
        ? `（治理提升 +${(s.governed_completeness - s.raw_completeness).toFixed(1)}）` : "";
      const gradeClass = s.grade === "A" ? "grade-a" : s.grade === "B" ? "grade-b" : s.grade === "C" ? "grade-c" : "grade-d";
      return `<section class="panel">
        <div class="tools" style="justify-content:space-between">
          <span>${esc(subjects[s.discipline_id] || s.discipline_id)}</span>
          <span class="badge ${gradeClass}">${esc(s.grade)} · ${esc(s.score)}</span>
        </div>
        <small>快照 ${esc(s.day || "未入库")} · 任职 ${esc(s.total)}</small>
        <p class="metrics-line">完整性 ${esc(s.governed_completeness)}${esc(uplift)} · 时效性 ${esc(s.timeliness)}<br>唯一性 ${esc(s.uniqueness)} · 一致性 ${esc(s.consistency)} · 连续性 ${esc(s.continuity)}</p>
      </section>`;
    });
    return banner + `<h2>五维数据质量评估</h2><div class="grid">${items.join("")}</div>`;
  }

  function quality(data) {
    const rev = data.revisions || {};
    const cards = ["conflict","orphan","active","aligned"].map(key=>
      `<button class="panel" data-filter="${key}">${states[key]}（字段）<strong>${esc(rev[key]||0)}</strong></button>`);
    const coverage = (rows, school=false) => table((rows||[]).map(m=>{
      const ratio = (k, gk) => {
        if (!m.total) return null;
        const base = `${Math.round(m[k]*100/m.total)}% (${m[k]}/${m.total})`;
        if (gk && m[gk] != null && m[gk] !== m[k]) {
          return `${base} → 治理后 ${Math.round(m[gk]*100/m.total)}%`;
        }
        return base;
      };
      return {"学科":subjects[m.discipline_id]||m.discipline_id, ...(school?{"学校":m.school}:{}), "快照日期":m.day||null, "任职数":m.total,
        "上期":m.previous,"职称":ratio("titles","governed_titles"),"校方主页":ratio("profiles","governed_profiles"),
        "研究方向":ratio("research","governed_research"),"头像":ratio("portraits","governed_portraits"),"附有论文":ratio("papers")};
    }));
    const rawAlerts = data.alerts || [];
    const alertsTable = rawAlerts.length ? `<div class="scroll"><table><thead><tr>
      <th>级别</th><th>维度</th><th>学科</th><th>学校</th><th>异常项</th><th>涉及任职</th><th>样本</th><th>操作</th>
      </tr></thead><tbody>${rawAlerts.map(a => {
        const sev = a.severity || "warning";
        return `<tr>
          <td><span class="badge sev-${esc(sev)}">${esc(severities[sev]||sev)}</span></td>
          <td>${esc(dimensions[a.dimension]||a.dimension||"—")}</td>
          <td>${esc(subjects[a.discipline_id]||a.discipline_id)}</td>
          <td>${esc(a.school||"—")}</td>
          <td>${esc(issues[a.issue]||a.issue)}</td>
          <td>${esc(a.affected||"—")}</td>
          <td>${(a.samples||[]).map(id=>`<button data-inspect="${esc(id)}">${esc(id)}</button>`).join(" ")||"—"}</td>
          <td>${drillButton(a)}</td>
        </tr>`;
      }).join("")}</tbody></table></div>` : "<p>未发现异常。</p>";

    return `${scoreCards(data)}<h2>人工治理状态汇总</h2><div class="grid">${cards.join("")}</div>
      <h2>异常检测中心 · ${rawAlerts.length}</h2>${alertsTable}
      <small>检测覆盖时效性（CS 超 3 天、其他超 10 天）、连续性（名录骤降 ≥25% 或激增 ≥50%）、唯一性（共用主页、同校同名）、完整性（主页/方向/论文覆盖偏低）与一致性（论文年份越界、跨源引用悬殊、修订冲突与孤立修订）。</small>
      <h2>快照与治理覆盖率</h2>${coverage(data.totals)}
      <small>按任职统计；当人工修订补充或纠正缺失字段时，同时列出治理后有效覆盖率。</small>
      <details><summary>逐校覆盖率明细</summary>${coverage(data.schools,true)}</details>`;
  }

  function listing(data) {
    if (data.schools && typeof data.schools === "object") {
      knownSchools = Object.fromEntries(Object.entries(data.schools).sort((a,b)=>String(a[1]).localeCompare(String(b[1]))));
      const schoolContainer = document.querySelector('#search [name="school"]');
      if (schoolContainer && schoolContainer.tagName === "INPUT" && Object.keys(knownSchools).length) {
        const sel = document.createElement("select");
        sel.name = "school";
        sel.innerHTML = `<option value="">全部院校</option>${options(knownSchools, filters.school)}`;
        schoolContainer.replaceWith(sel);
      }
    }
    return `<p>共 ${esc(data.total)} 条任职 · 以采集原始值列示，已生效人工修订见“已修订字段”</p>`+table((data.items||[]).map(item=>({
      ...item,
      discipline_id:subjects[item.discipline_id]||item.discipline_id,
      missing:(item.missing||[]).map(k=>fields[k]||k).join("、")||null,
      corrected:(item.corrected||[]).map(k=>fields[k]||k).join("、")||null,
      status:states[item.status]||item.status
    })));
  }

  function campus(rows) {
    return `<p>已授权高校邮箱域名用于注册与换绑后的校园认证及二级 AI 配额核定。每个子域名须单独按完整小写域名登记。</p>` + table(rows||[]);
  }

  function campusForm(domain = "", school = "") {
    const editing = Boolean(domain);
    popup(`<form class="stack" id="change"><h2>${editing ? "修改校园域名归属学校" : "新增校园域名"}</h2>
      <input type="hidden" name="Action" value="upsert">
      ${editing ? `<p>${esc(domain)}</p><input type="hidden" name="Target" value="${esc(domain)}">`
        : `<label>高校邮箱域名（完整小写 ASCII，不含 @）<input name="Target" required maxlength="253" placeholder="如 sjtu.edu.cn 或 mit.edu" pattern="[a-z0-9.-]+"></label>`}
      <label>学校名称<input name="Value" required maxlength="160" value="${esc(school)}" placeholder="如 上海交通大学"></label>
      <label>操作原因<input name="Reason" required maxlength="80"></label>
      <label>新的动态口令<input name="Code" type="password" required autocomplete="one-time-code" pattern="[0-9]{6}"></label>
      <p role="alert"></p><button class="primary">${editing ? "保存修改" : "确认新增"}</button></form>`);
  }

  function campusDelete(domain) {
    popup(`<form class="stack" id="change"><h2>移除校园域名</h2><p>${esc(domain)}</p>
      <small>移除后新验证的该域邮箱不再自动获得校园配额；不影响既有审计记录。</small>
      <input type="hidden" name="Action" value="delete"><input type="hidden" name="Target" value="${esc(domain)}">
      <label>操作原因<input name="Reason" required maxlength="80"></label>
      <label>新的动态口令<input name="Code" type="password" required autocomplete="one-time-code" pattern="[0-9]{6}"></label>
      <p role="alert"></p><button class="primary">确认移除</button></form>`);
  }

  async function inspect(id,ticket="",historyPage=0) {
    const detail=await api("advisors?"+new URLSearchParams({id,page:historyPage}));
    const item=detail.item;
    const actionable=detail.fields.filter(f=>item.status!=="orphan"||f.state!=="source");
    const tableRows=actionable.map(f=>({"字段":fields[f.field]||f.field,"原始基线":f.state==="source"?null:f.base||"（空）",
      "最新采集":f.source||"（空）","人工值":f.state==="source"?null:f.manual||"（空）","状态":states[f.state]}));
    popup(`<h2>${esc(item.name||item.appointment_id)} · ${esc(item.school||subjects[item.discipline_id])}</h2>
      <small>${esc(item.appointment_id)}</small>${table(tableRows)}
      <p>来源变更时保留人工值，确认后可沿用或改回最新采集值。任职缺失或学校变化时停止应用修订。</p>
      ${actionable.length?`<form class="stack" id="revision">
        <label>字段<select name="Field">${actionable.map(f=>`<option value="${esc(f.field)}">${fields[f.field]||esc(f.field)}</option>`).join("")}</select></label>
        <label>处理方式<select name="Action"></select></label>
        <label>修订值<textarea name="Value" rows="3"></textarea></label>
        <label>依据链接<input type="url" name="Evidence" placeholder="https://" maxlength="2048" pattern="https://.+"></label>
        <label>原因<input name="Reason" maxlength="80" required></label>
        ${ticket?`<small>关联反馈 · ${esc(ticket)}</small><label class="inline-check"><input type="checkbox" name="ResolveTicket" value="1"> 同步将该勘误反馈标为已解决</label>`:""}
        <label>新的动态口令<input name="Code" type="password" required autocomplete="one-time-code" pattern="[0-9]{6}"></label>
        <p role="alert"></p><button class="primary">确认修订</button></form>`:""}
      <h2>修订历史</h2>${table(detail.history)}
      <div class="tools">${historyPage>0?'<button data-history="-1">上一页</button>':""}
      ${detail.history.length===50?'<button data-history="1">下一页</button>':""}</div>`);
    for(const button of dialog.querySelectorAll("[data-history]")) {
      button.onclick=()=>inspect(id,ticket,historyPage+Number(button.dataset.history)).catch(report);
    }
    const form=dialog.querySelector("#revision");
    if(!form)return;
    const {Field,Action,Value,Evidence}=form.elements;
    const selected=()=>actionable.find(f=>f.field===Field.value);
    function chooseAction() {
      const urlField=["officialProfile","portraitUrl"].includes(Field.value);
      Value.disabled=Action.value!=="set";
      Value.required=!urlField&&!Value.disabled;
      Value.maxLength=({directions:400,officialProfile:2048,portraitUrl:2048})[Field.value]||160;
      Value.placeholder=urlField?"https://… 或留空移除错误链接":"修订后的完整内容";
      Evidence.required=Action.value!=="release";
      Value.value=Action.value==="release"?selected().source:selected().state==="source"?selected().source:selected().manual;
    }
    function chooseField(){
      const {state}=selected();
      const defaultAction=state==="conflict"?"keep":(state==="aligned"||state==="orphan")?"release":"set";
      Action.innerHTML=options({
        ...(state!=="orphan"?{set:"写入新值"}:{}),...(state==="conflict"?{keep:"保留人工值并更新基线"}:{}),
        ...(state!=="source"?{release:"撤销修订，使用采集值"}:{})
      },defaultAction);
      chooseAction();
    }
    Field.onchange=chooseField;
    Action.onchange=chooseAction;
    chooseField();
    form.onsubmit=async event=>{
      event.preventDefault();
      event.stopPropagation();
      if(form.dataset.busy)return;
      const raw=Object.fromEntries(new FormData(form));
      const resolveTicket=Boolean(raw.ResolveTicket);
      delete raw.ResolveTicket;
      const field=selected();
      const submit=form.querySelector("button");
      form.dataset.busy="1";
      submit.disabled=true;
      try {
        await api("advisors",{...raw,ResolveTicket:resolveTicket,Target:id,Ticket:ticket,Source:field.source,Revision:field.revision,SourceVersion:detail.version});
        dialog.close();
        notify("修订已保存。主站目录将在一分钟内更新。");
        await load();
      }catch(error){report(error);}
      finally{submit.disabled=false;delete form.dataset.busy;}
    };
  }
  return {names,sections,tabs,search,quality,listing,campus,campusForm,campusDelete,inspect};
})();
