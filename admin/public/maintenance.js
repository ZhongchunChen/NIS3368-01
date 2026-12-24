"use strict";

// Loaded after admin.js. Only render server values through esc() or textContent.
const maintenance = (() => {
  const fields = {name:"姓名", title:"职称", officialProfile:"校方主页", directions:"研究方向"};
  const states = {source:"使用来源", active:"人工修订", conflict:"来源有变更", aligned:"来源已一致", orphan:"任职缺失或变更", missing:"资料不全"};
  const subjects = {cs:"计算机", math:"数学", microelectronics:"微电子", bio:"生物"};
  const issues = {
    stale:"快照过旧", no_snapshot:"暂无可读快照", invalid_date:"快照日期异常", duplicate_profile:"不同人员共用主页",
    low_profiles:"主页覆盖不足一半", low_research:"研究方向覆盖不足一半", roster_loss:"任职数明显减少", history_unavailable:"历史数据不可读"
  };
  const names = Object.freeze({quality:"数据质量", advisors:"导师修订", corrections:"修订线索", rankings:"学科排名"});
  const sections = role => role==="ops" ? ["rankings"] : Object.keys(names);
  const tabs = () => '<div class="tools sections">'+sections(session.Role).map(k=>
    `<button data-page="${k}" ${k===page?'aria-current="page"':""}>${names[k]}</button>`).join("")+"</div>";
  const options = (list, current) => Object.entries(list).map(([k,v])=>
    `<option value="${esc(k)}" ${k===current?"selected":""}>${esc(v)}</option>`).join("");
  const search = () => `<form id="search">
    <label>查找 <input type="search" name="q" maxlength="255" placeholder="姓名、院校或任职 ID" value="${esc(filters.q||"")}"></label>
    <label>学科 <select name="discipline"><option value="">全部</option>${options(subjects,filters.discipline)}</select></label>
    <label>状态 <select name="state"><option value="">全部</option>${options(states,filters.state)}</select></label>
    <button class="primary">查询</button></form>`;
  function quality(data) {
    const cards = ["conflict","orphan","active","aligned"].map(key=>
      `<button class="panel" data-filter="${key}">${states[key]}（字段）<strong>${esc(data.revisions[key]||0)}</strong></button>`);
    const coverage = (rows, school=false) => table(rows.map(m=>{
      const ratio = k => m.total ? `${Math.round(m[k]*100/m.total)}% (${m[k]}/${m.total})` : null;
      return {"学科":subjects[m.discipline_id], ...(school?{"学校":m.school}:{}), "快照日期":m.day||null, "任职数":m.total,
        "上期":m.previous,"职称":ratio("titles"),"校方主页":ratio("profiles"),"研究方向":ratio("research"),"附有论文":ratio("papers")};
    }));
    const alerts = data.alerts.map(a=>({"学科":subjects[a.discipline_id],"学校":a.school||null,"异常":issues[a.issue]||a.issue,"涉及任职":a.affected||null}));
    return `<div class="grid">${cards.join("")}</div><h2>原始快照覆盖率</h2>${coverage(data.totals)}
      <small>按任职统计，人工修订不改变原始覆盖率。无上期数据时留空。</small>
      <h2>待排查异常 · ${alerts.length}</h2>${alerts.length?table(alerts):"<p>未发现异常。</p>"}
      <small>计算机快照超过 3 天、其他学科超过 10 天会提示过旧。上期至少 5 人且减少 25% 以上，或整校缺失时提示复核。</small>
      <details><summary>逐校覆盖率</summary>${coverage(data.schools,true)}</details>`;
  }
  function listing(data) {
    return `<p>共 ${esc(data.total)} 条任职 · 以采集值列示</p>`+table(data.items.map(item=>({
      ...item, discipline_id:subjects[item.discipline_id], missing:item.missing.map(k=>fields[k]).join("、")||null,
      status:states[item.status]||item.status
    })));
  }
  async function inspect(id,ticket="",historyPage=0) {
    const detail=await api("advisors?"+new URLSearchParams({id,page:historyPage}));
    const item=detail.item;
    const actionable=detail.fields.filter(f=>item.status!=="orphan"||f.state!=="source");
    const tableRows=actionable.map(f=>({"字段":fields[f.field],"原始基线":f.state==="source"?null:f.base||"（空）",
      "最新采集":f.source||"（空）","人工值":f.state==="source"?null:f.manual||"（空）","状态":states[f.state]}));
    popup(`<h2>${esc(item.name||item.appointment_id)} · ${esc(item.school||subjects[item.discipline_id])}</h2>
      <small>${esc(item.appointment_id)}</small>${table(tableRows)}
      <p>来源变更时保留人工值，确认后可沿用或改回最新采集值。任职缺失或学校变化时停止应用修订。</p>
      ${actionable.length?`<form class="stack" id="revision">
        <label>字段<select name="Field">${actionable.map(f=>`<option value="${esc(f.field)}">${fields[f.field]}</option>`).join("")}</select></label>
        <label>处理方式<select name="Action"></select></label>
        <label>修订值<textarea name="Value" rows="3"></textarea></label>
        <label>依据链接<input type="url" name="Evidence" placeholder="https://" maxlength="2048" pattern="https://.+"></label>
        <label>原因<input name="Reason" maxlength="80" required></label>
        ${ticket?`<small>关联反馈 · ${esc(ticket)}</small>`:""}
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
      Value.disabled=Action.value!=="set";
      Value.required=Field.value!=="officialProfile"&&!Value.disabled;
      Value.maxLength=({directions:400,officialProfile:2048})[Field.value]||160;
      Value.placeholder=Field.value==="officialProfile"?"https://… 或留空移除错误链接":"修订后的完整内容";
      Evidence.required=Action.value!=="release";
      Value.value=Action.value==="release"?selected().source:selected().state==="source"?selected().source:selected().manual;
    }
    function chooseField(){
      const {state}=selected();
      Action.innerHTML=options({
        ...(state!=="orphan"?{set:"写入新值"}:{}),...(state==="conflict"?{keep:"保留人工值并更新基线"}:{}),
        ...(state!=="source"?{release:"撤销修订，使用采集值"}:{})
      },state==="conflict"?"keep":state==="aligned"?"release":"set");
      chooseAction();
    }
    Field.onchange=chooseField;
    Action.onchange=chooseAction;
    chooseField();
    form.onsubmit=async event=>{
      event.preventDefault();
      event.stopPropagation();
      if(form.dataset.busy)return;
      const input=Object.fromEntries(new FormData(form));
      const field=selected();
      const submit=form.querySelector("button");
      form.dataset.busy="1";
      submit.disabled=true;
      try {
        await api("advisors",{...input,Target:id,Ticket:ticket,Source:field.source,Revision:field.revision,SourceVersion:detail.version});
        dialog.close();
        notify("修订已保存。主站目录将在一分钟内更新。");
        await load();
      }catch(error){report(error);}
      finally{submit.disabled=false;delete form.dataset.busy;}
    };
  }
  return {names,sections,tabs,search,quality,listing,inspect};
})();
