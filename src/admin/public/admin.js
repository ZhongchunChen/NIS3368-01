"use strict";
const main = document.querySelector("main"), nav = document.querySelector("nav");
const identity = document.querySelector("#identity"), dialog = document.querySelector("dialog");
const notice = document.querySelector("#notice");
const titles = {overview:"概览",runtime:"运行看板", users:"用户", tickets:"反馈与勘误", review:"待核邮件", maintenance:"数据维护",
  "mail-jobs":"邮件投递", suppressions:"抑制名单", audit:"审计", accounts:"管理员"};
const pages = {support:["overview","users","tickets","review"], accounts:["overview","users"],
  ops:["overview","runtime","mail-jobs","suppressions","maintenance"], data:["overview","maintenance"], audit:["audit"], owner:Object.keys(titles)};
const labels = {service:"服务",requests:"请求数",client_errors:"4xx",server_errors:"5xx",error_percent:"5xx 错误率 (%)",availability_percent:"可用性 (%)",mean_ms:"平均延迟 / ms",p95:"P95",
  hour_start:"小时",day_key:"日期",semantic:"语义匹配",keywords:"关键词降级",structured:"结构化评分",fallback_percent:"语义降级率 (%)",age_seconds:"距今 (秒)",
  phase:"阶段",scheduled:"方式",batch:"批次",appointment_id:"任职 ID",missing:"缺失字段",corrected:"已修订字段",field_name:"字段",revision:"版本",revisions:"已修订次数",decision:"决定",evidence_url:"依据链接",
  base_value:"采集基线",manual_value:"人工值",source_version:"来源版本",ticket_id:"关联反馈",id:"编号",name:"账号",role:"角色",enabled:"启用",public_id:"用户 ID",email:"邮箱",status:"状态",
  email_verified_at:"邮箱验证时间",is_edu_verified:"校园认证",ai_quota_tier:"配额等级",created_at:"创建时间",updated_at:"更新时间",
  category:"分类",subject:"主题",assignee:"负责人",advisor_appointment_id:"导师任职",correction:"待修订",body:"正文",
  template_type:"模板",masked:"收件地址",attempts:"尝试次数",failure:"投递结果",expires_at:"过期时间",next_attempt_at:"计划时间",
  reason:"原因",actor:"操作者",target:"对象",action:"动作",request_id:"请求 ID",result:"结果",before_state:"操作前",after_state:"操作后",
  domain:"校园域名",school:"学校",domains:"授权域名数",total:"总计",delay_seconds:"最久等待（秒）",metric:"指标",amount:"值",day:"日期",
  release_id:"版本摘要",provider:"榜单",discipline_id:"学科",edition_year:"年份",subject_label:"口径",origin:"来源",
  row_count:"院校数",diff_summary:"变更摘要",observed_at:"采集时间",published_at:"发布时间",published_by:"发布人",
  mode:"方式",requested_by:"申请人",request_reason:"申请原因",error_message:"错误",approved_by:"审核人"};
const statusNames = {open:"待处理", processing:"处理中", waiting:"待用户回复", resolved:"已解决",1:"正常",2:"封禁",
  sent:"已发送",pending:"等待",sending:"发送中",running:"执行中",staged:"待审发布",published:"已发布",superseded:"已替代",rejected:"已驳回",
  failed:"失败",unknown:"待对账",cancelled:"已取消",suppressed:"已抑制",bounced:"退信",complaint:"投诉"};
const actions = {detail:"查看", block:"封禁",unblock:"解封",sync:"同步缓存",claim:"认领",note:"内部备注",reply:"公开回复",
  close:"取消",resolve:"解决",reopen:"重开",category:"修改分类",correction:"标记待修订",contact:"查看联系邮箱",
  retry:"立即重试",release:"解除抑制",role:"调整角色",disable:"停用",dismiss:"核实后归档",
  "trigger-ranking":"手动触发排名更新",publish:"发布版本",reject:"驳回版本"};
const esc = value => String(value ?? "—").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
let session, page, filters, offset, idle, version = 0, timer;
function notify(message) {
  clearTimeout(timer);
  notice.textContent = message;
  timer = setTimeout(()=>notice.textContent="",8000);
}
function clear() {
  session = null; version++; clearTimeout(idle);
  dialog.close(); dialog.replaceChildren(); nav.replaceChildren(); identity.replaceChildren();
  notice.textContent = ""; filters = {};
  main.innerHTML = `<form id="login" class="stack panel"><h1>管理员登录</h1>
    <label>管理账号<input name="Name" autocomplete="username" required></label>
    <label>密码<input type="password" name="Password" autocomplete="current-password" required></label>
    <label>动态口令或恢复码<input type="password" name="Code" autocomplete="one-time-code" required></label>
    <button class="primary">登录</button></form>`;
}
async function api(path, body, method = body ? "POST" : "GET") {
  const current = version;
  const response = await fetch("/ops/v1/"+path, {method, body:JSON.stringify(body), cache:"no-store", redirect:"error",
    headers:{"Content-Type":"application/json","X-CSRF-Token":session?.CSRF || ""}});
  const data = response.ok ? await response.json() : null;
  if (version !== current) throw Error("页面已切换");
  if (response.status===401) clear();
  if (!response.ok) throw Error(({401:"登录失败或会话已失效",403:"权限不足或口令无效，请使用下一枚动态口令",
    429:"请求过于频繁或发信已达上限",409:"操作未完成，请刷新后重试"})[response.status] || "服务暂时不可用");
  if (session) schedule();
  return data;
}
function schedule() {
  clearTimeout(idle);
  idle = setTimeout(clear, Math.min(900000, session.Until*1000-Date.now()));
}
function enter(data) {
  session = data; schedule();
  identity.innerHTML = `${esc(data.Name)} · ${esc(data.Role)} <button data-logout>退出</button>`;
  nav.innerHTML = pages[data.Role].map(k=>`<button data-page="${k}">${titles[k]}</button>`).join("");
  return selectPage(pages[data.Role][0]);
}
function selectPage(next) {
  page=next==="maintenance"?maintenance.sections(session.Role)[0]:next; offset=0; filters={};
  for(const button of nav.children) button.toggleAttribute("aria-current",button.dataset.page===(Object.hasOwn(maintenance.names,page)?"maintenance":page));
  return load();
}
function buttons(list,target) {
  return list.map(action=>`<button data-action="${action}" data-target="${esc(target)}">${actions[action]}</button>`).join("");
}
function controls(row) {
  switch(page) {
    case "users": return ["accounts","owner"].includes(session.Role) ? buttons([Number(row.status)===1?"block":"unblock","sync"],row.public_id) : "";
    case "tickets": return buttons(["detail","claim"],row.id);
    case "review": return buttons(["dismiss"],row.id);
    case "suppressions": return buttons(["release"],row.email_hash);
    case "mail-jobs": return row.status==="pending" && row.attempts>0 ? buttons(["retry"],row.id) : "";
    case "advisors": return row.appointment_id?`<button data-inspect="${esc(row.appointment_id)}">核对与修订</button>`:"";
    case "corrections": return row.advisor_appointment_id?`<button data-inspect="${esc(row.advisor_appointment_id)}" data-ticket="${esc(row.id)}">核对与修订</button>`:"";
    case "rankings": return row.status==="staged" && row.release_id ? buttons(["publish","reject"],row.release_id) : "";
    case "campus": return row.domain?`<button data-campus-edit="${esc(row.domain)}" data-campus-school="${esc(row.school||"")}">修改学校</button><button data-campus-delete="${esc(row.domain)}">移除</button>`:"";
    case "accounts": return row.name!==session.Name && Number(row.enabled) ? buttons(["role","disable"],row.name) : "";
    default: return "";
  }
}
function cell(k,value) {
  if(k==="status") return esc(statusNames[value] || value);
  if(["enabled","correction","is_edu_verified"].includes(k)) return Number(value)?"是":"否";
  if(typeof value==="string" && /^\d{4}-\d\d-\d\dT/.test(value) && (k.endsWith("_at")||["day","hour_start","day_key"].includes(k))) return esc(value.slice(0,19).replace("T"," "));
  return esc(value);
}
function table(rows) {
  if(!rows.length) return "<p>暂无记录</p>";
  const keys=Object.keys(rows[0]).filter(k=>!["email_hash","school_key"].includes(k));
  const edit=rows.some(controls);
  return `<div class="scroll"><table><thead><tr>${keys.map(k=>`<th>${esc(k==="name"&&page==="advisors"?"姓名":labels[k]||k)}</th>`).join("")}${edit?"<th>操作</th>":""}</tr></thead>
    <tbody>${rows.map(row=>`<tr>${keys.map(k=>`<td>${cell(k,row[k])}</td>`).join("")}${edit?`<td>${controls(row)}</td>`:""}</tr>`).join("")}</tbody></table></div>`;
}
function overview(data) {
  const metrics=Object.fromEntries((data.metrics||[]).map(x=>[x.metric,x]));
  const cards=[["待处理反馈",data.tickets.find(x=>x.status==="open")?.total||0]];
  if(data.mail) cards.push(["失败邮件",data.mail.find(x=>x.status==="failed")?.total||0],["抑制地址",data.suppressed[0].total],
    ["今日检索降级率",data.degradation[0].percent_today==null?"—":data.degradation[0].percent_today+"%"]);
  let html=`<div class="grid">${cards.map(([k,v])=>`<section class="panel">${k}<strong>${esc(v)}</strong></section>`).join("")}</div><h2>反馈进度</h2>`+table(data.tickets);
  if(!data.mail) return html;
  const rows=Object.entries(data.snapshots).map(([subject,items])=>{
    const [last,prev]=items||[];
    const total=metrics[subject+"_total"]?.amount, indexed=metrics[subject+"_indexed"]?.amount;
    return {"学科":subject, "最近快照":last?.day?.slice(0,10),"任职数":last?.total,"较上期":prev?last.total-prev.total:null,
      "最近同步向量覆盖":Number(total)>0?`${indexed} / ${total}`:null};
  });
  const health = key => metrics[key] && Date.now()-Date.parse(metrics[key].updated_at)<125000 && Number(metrics[key].amount)>0 ? "正常" : "无近期心跳";
  return html+`<h2>服务状态</h2><p>会话缓存 · ${data.sessions?"正常":"异常"}　吊销缓存 · ${data.revocations?"正常":"异常"}　
    应用 · ${health("app")}　AI · ${health("ai")}　邮件 · ${health("worker")}</p>
    <h2>学科目录</h2>${table(rows)}<h2>邮件队列</h2>${table(data.mail)}<h2>校园域名</h2>${table(data.campus)}
    <details><summary>今日观测记录</summary>${table(data.metrics)}</details>`;
}
function search() {
  if(["advisors","corrections","campus"].includes(page))return maintenance.search(page);
  const fields={users:["query"],audit:["actor","target","result","request_id","from","to"],tickets:["category","status"]}[page];
  if(!fields) return "";
  const names={query:"完整邮箱或用户 ID",from:"开始日期",to:"结束日期",...labels};
  return `<form id="search">${fields.map(k=>`<label>${names[k]} <input type="${["from","to"].includes(k)?"date":"text"}" name="${k}" value="${esc(filters[k]||"")}" ${k==="query"?"required":""}></label>`).join("")}<button class="primary">查询</button></form>`;
}
async function load() {
  version++;
  const managed=Object.hasOwn(maintenance.names,page);
  main.innerHTML=`<h1>${managed?titles.maintenance:titles[page]}</h1>${managed?maintenance.tabs():""}${search()}`;
  if(page==="users"&&!filters.query) return;
  const params=new URLSearchParams({...filters,page:offset});
  const data=page==="users"?await api("users",filters):await api((page==="review"?"tickets?review=1&":page+"?")+params);
  if(page==="runtime") {
    main.insertAdjacentHTML("beforeend",runtimePanel(data));
  } else if(page==="advisors"||page==="quality") {
    main.insertAdjacentHTML("beforeend",page==="advisors"?maintenance.listing(data):maintenance.quality(data));
  } else if(page==="campus") {
    main.insertAdjacentHTML("beforeend",maintenance.campus(data));
  } else if(page==="rankings") {
    main.insertAdjacentHTML("beforeend",`<div class="tools">${buttons(["trigger-ranking"],"rankings")}</div>
      <h2>排名版本（已发布 / 待审）</h2>${table(data.releases||[])}
      <h2>手动更新任务队列</h2>${table(data.jobs||[])}`);
  } else {
    main.insertAdjacentHTML("beforeend",page==="overview"?overview(data):table(data));
  }
  if(page==="corrections"&&data.length) {
    const link=document.createElement("a");link.download="corrections.json";link.textContent="导出本页 JSON";
    link.href="data:application/json;charset=utf-8,"+encodeURIComponent(JSON.stringify(data,null,2));main.append(link);
  }
  const more = page==="advisors"?data.total>(offset+1)*50:page==="rankings"?[data.releases,data.jobs].some(list=>list?.length===50):data.length===50;
  main.insertAdjacentHTML("beforeend",`<div class="tools">${offset?'<button data-step="-1">上一页</button>':""}<button data-step="0">刷新</button>${more?'<button data-step="1">下一页</button>':""}</div>`);
}
function popup(html) {
  dialog.innerHTML='<div class="tools"><button data-cancel>返回</button></div>'+html;
  if(!dialog.open) dialog.showModal();
}
async function actionForm(action,target) {
  if(action==="detail") {
    const data=await api("tickets?id="+encodeURIComponent(target));
    const a=data.advisor;
    const sources=[a?.advisor.officialProfile,a?.math?.sourceUrl,...(a?.bio?.sources||[]),...(a?.microelectronics?.sources||[])].filter(Boolean);
    popup(`<h2>反馈 · ${esc(target)}</h2><div class="thread"><section>${data.messages.map(m=>`<article class="${m.source==="note"?"note":""}">
      <small>${esc(({user:"用户",support:"客服",note:"内部备注",email:"邮件"})[m.source])} · ${cell("created_at",m.created_at)}</small>
      <p>${esc(m.body)}</p></article>`).join("")}</section><aside>${a?`<h2>${esc(a.advisor.name)}</h2><p>${esc(a.advisor.school)}</p><p>${esc(a.research)}</p>
      <h3>来源</h3>${sources.map(s=>`<p>${esc(s)}</p>`).join("")}` : esc(data.appointment||"未关联导师")}</aside></div>
      <div class="tools">${buttons(["claim","category","note","reply","contact","resolve","reopen",...(data.appointment?["correction"]:[])],target)}</div>`);
    return;
  }
  if(action==="trigger-ranking") {
    popup(`<form class="stack" id="change"><h2>手动触发排名更新</h2>
      <p>提交任务至队列，由 data-update 手动消费并生成待审版本，核对 Diff 后再确认发布。</p>
      <input type="hidden" name="Action" value="trigger"><input type="hidden" name="Target" value="ranking-job">
      <label>榜单来源<select name="Provider">
        <option value="csrankings">CSRankings（开源顶会，仅 CS）</option>
        <option value="openalex">OpenAlex（开源科研产出，四学科）</option>
        <option value="gras">GRAS 软科（结构化接口，四学科）</option>
        <option value="usnews_grad">U.S. News 研究生院（需 CSV 导入）</option>
        <option value="qs_subject">QS 学科排名（需 CSV 导入）</option>
      </select></label>
      <label>学科<select name="Discipline">
        <option value="cs">计算机科学 (CS)</option><option value="math">数学 (Math)</option>
        <option value="microelectronics">微电子 (Micro / EE)</option><option value="bio">生物学 (Bio)</option>
      </select></label>
      <label>榜单年份<input name="Year" type="number" min="2020" max="2100" value="2026" required></label>
      <label>更新方式<select name="Mode">
        <option value="collect">自动拉取（CSRankings / OpenAlex / GRAS）</option>
        <option value="csv_import">核对 CSV 导入（USN / QS / 人工修订）</option>
      </select></label>
      <label>CSV 内容（仅 CSV 导入时填写，表头需含 school,rank）<textarea rows="6" name="Body" maxlength="204800" placeholder="school,rank,source_url&#10;Massachusetts Institute of Technology,1,https://..."></textarea></label>
      <label>操作原因<input name="Reason" required maxlength="80"></label>
      <label>新的动态口令<input name="Code" type="password" required autocomplete="one-time-code" pattern="[0-9]{6}"></label>
      <p role="alert"></p><button class="primary">提交更新任务</button></form>`);
    return;
  }
  const high=["block","unblock","sync","release","role","disable","publish","reject"].includes(action);
  const values={category:["account","correction","suggestion","other"],role:Object.keys(pages)}[action];
  popup(`<form class="stack" id="change"><h2>${actions[action]}</h2><p>${esc(target)}</p>
    <input type="hidden" name="Target" value="${esc(target)}"><input type="hidden" name="Action" value="${action}">
    ${values?`<select name="Value">${values.map(value=>`<option>${value}</option>`).join("")}</select>`:""}
    ${["note","reply"].includes(action)?`<label>${action==="note"?"仅内部可见":"对用户可见，已验证邮箱将收到回复"}<textarea rows="6" required name="Body" maxlength="4000"></textarea></label>`:""}
    ${high||["contact","dismiss"].includes(action)?'<label>操作原因<input name="Reason" required maxlength="80"></label>':""}
    ${high?'<label>新的动态口令<input name="Code" type="password" required autocomplete="one-time-code" pattern="[0-9]{6}"></label>':""}
    <p role="alert"></p><button class="primary">确认${actions[action]}</button></form>`);
}
function report(error) {
  const alert=dialog.querySelector("[role=alert]");
  if(dialog.open&&alert) alert.textContent=error.message;
  else notify(error.message);
}
document.addEventListener("click",async event=>{
  const button=event.target.closest("button");
  if(!button) return;
  const d=button.dataset;
  try {
    if("logout" in d) {await api("session",{},"DELETE");clear();}
    if("cancel" in d) dialog.close();
    if(d.page) await selectPage(d.page);
    if(d.inspect) await maintenance.inspect(d.inspect,d.ticket);
    if(d.filter) {page="advisors";offset=0;filters={state:d.filter};await load();}
    if("drill" in d) {
      page="advisors";offset=0;
      filters={
        ...(d.drillDiscipline?{discipline:d.drillDiscipline}:{}),
        ...(d.drillSchool?{school:d.drillSchool}:{}),
        ...(d.drillState?{state:d.drillState}:{}),
        ...(d.drillMissing?{missing:d.drillMissing}:{})
      };
      await load();
    }
    if("campusEdit" in d) maintenance.campusForm(d.campusEdit,d.campusSchool||"");
    if(d.campusDelete) maintenance.campusDelete(d.campusDelete);
    if(d.step) {offset+=Number(d.step);await load();}
    if(d.action) await actionForm(d.action,d.target);
  } catch(error) {report(error);}
});
document.addEventListener("submit",async event=>{
  event.preventDefault();
  const form=event.target,input=Object.fromEntries(new FormData(form));
  if(form.dataset.busy) return;
  form.dataset.busy="1";
  try {
    if(form.id==="login") await enter(await api("session",input));
    if(form.id==="search") {filters=input;offset=0;await load();}
    if(form.id==="change") {
      if(input.Year!==undefined) input.Year=Number(input.Year);
      const path=({users:"status",review:"tickets"})[page]||page;
      const result=await api(path,input);
      if(result.address) {popup(`<h2>联系邮箱</h2><p>${esc(result.address)}</p>`);return;}
      dialog.close();notify(result.warning||"操作成功");await load();
    }
  } catch(error) {report(error);}
  finally {delete form.dataset.busy;}
});
dialog.addEventListener("close",()=>dialog.replaceChildren());
window.addEventListener("pagehide",clear);
window.addEventListener("DOMContentLoaded",()=>api("session").then(enter).catch(clear));
