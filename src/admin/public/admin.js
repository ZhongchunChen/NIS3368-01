"use strict";
const main = document.querySelector("main"), nav = document.querySelector("nav");
const identity = document.querySelector("#identity"), dialog = document.querySelector("dialog");
const notice = document.querySelector("#notice");
const themeButton = document.querySelector("#theme-toggle");
function setTheme(dark) {
  document.documentElement.dataset.theme=dark?"dark":"light";
  themeButton.textContent=dark?"☀":"☾";
  themeButton.title=dark?"切换到浅色模式":"切换到深色模式";
  themeButton.setAttribute("aria-label",themeButton.title);
}
if(themeButton) {
  let dark=false;
  try {dark=localStorage.getItem("admin-theme")==="dark";} catch {} // Storage may be disabled.
  setTheme(dark);
  themeButton.addEventListener("click",()=>{
    setTheme(document.documentElement.dataset.theme!=="dark");
    try {localStorage.setItem("admin-theme",document.documentElement.dataset.theme);} catch {}
  });
}
const titles = {overview:"概览",people:"用户管理",maintenance:"数据维护",mail:"邮件管理",audit:"操作审计",
  users:"用户列表",blocked:"封禁用户",accounts:"管理员列表",suppressions:"邮箱黑名单",
  quality:"数据质量",advisors:"导师修订",tickets:"反馈与勘误",corrections:"修订线索",rankings:"学科排名",campus:"校园域名",
  "mail-jobs":"邮件投递",review:"待核邮件"};
const groups = {overview:["overview"],people:["users","accounts","blocked","suppressions"],
  maintenance:["quality","advisors","tickets","corrections","rankings","campus"],mail:["mail-jobs","review"],audit:["audit"]};
const pages = {support:["overview","users","tickets","review"], accounts:["overview","users"],
  ops:["overview","mail-jobs","suppressions","rankings","campus"], data:["overview","quality","advisors","corrections","rankings","campus"],
  audit:["audit"],owner:Object.values(groups).flat()};
const roles={owner:"系统所有者",accounts:"账号管理员",support:"客服",data:"数据管理员",ops:"运维管理员",audit:"审计员"};
const categories={suggestion:"功能建议",account:"账号问题",correction:"导师信息勘误",other:"其他"};
const ticketStates={open:"待处理",processing:"处理中",waiting:"待用户回复",resolved:"已解决"};
function visible(group) {
  return groups[group].filter(k=>pages[session.Role].includes(k));
}
function groupOf(key) {
  return Object.keys(groups).find(group=>groups[group].includes(key));
}
const blacklistHint=`<section class="blacklist-hint" aria-label="邮箱黑名单说明">
  <p>黑名单仅暂停向这些邮箱发送邮件，不影响账号登录。移出后可恢复投递。</p>
  <h2>自动加入黑名单的两种情况</h2>
  <ul>
    <li><strong>永久退信（Hard Bounce）</strong>：收件方永久拒收。明确提示“邮箱不存在”（5.1.1）时只记录退信，不加入黑名单。</li>
    <li><strong>用户投诉（Complaint）</strong>：收件人将邮件举报为垃圾邮件。</li>
  </ul>
  <p class="note">当前云端使用 QQ 邮箱 SMTP，尚未接入退信与投诉回执，暂时无法根据这两类回执自动加入黑名单。手动加入的地址仍会被拦截。</p>
</section>`;
function sections(group) {
  const items=visible(group);
  if(items.length===1) return page==="suppressions"?blacklistHint:"";
  const feedback=items.includes("tickets") && items.includes("corrections");
  const button=(k,title,active)=>`<button data-page="${k}" ${active?'aria-current="page"':""}>${title}</button>`;
  let html='<div class="tools sections">'+items.filter(k=>!feedback||k!=="corrections").map(k=>{
    const title=k==="users"&&session.Role!=="owner"?"用户查询":k==="corrections"?"反馈与勘误":titles[k];
    return button(k,title,k===page||(feedback&&k==="tickets"&&page==="corrections"));
  }).join("")+"</div>";
  if(feedback&&["tickets","corrections"].includes(page)) {
    html+=`<div class="tools ticket-views"><button data-feedback ${page==="tickets"?'aria-current="page"':""}>全部反馈</button>${button("corrections","修订线索",page==="corrections")}</div>`;
  }
  if(page==="corrections") html+="<p>修订线索只显示已标记为待修订的反馈。核对导师资料后，可在提交修订时同步解决工单。</p>";
  if(page==="suppressions") html+=blacklistHint;
  return html;
}
const labels = {service:"服务",requests:"请求数",client_errors:"4xx",server_errors:"5xx",error_percent:"5xx 错误率 (%)",availability_percent:"可用性 (%)",mean_ms:"平均延迟 / ms",p95:"P95",
  hour_start:"小时",day_key:"日期",semantic:"语义匹配",keywords:"关键词降级",structured:"结构化评分",fallback_percent:"语义降级率 (%)",age_seconds:"距今 (秒)",
  phase:"阶段",scheduled:"方式",batch:"批次",appointment_id:"任职 ID",missing:"缺失字段",corrected:"已修订字段",field_name:"字段",revision:"版本",revisions:"已修订次数",decision:"决定",evidence_url:"依据链接",
  base_value:"采集基线",manual_value:"人工值",source_version:"来源版本",ticket_id:"关联反馈",id:"编号",name:"账号",role:"角色",enabled:"启用",totp_enabled:"动态口令已配置",nickname:"昵称",public_id:"用户 ID",email:"邮箱",status:"状态",
  email_verified_at:"邮箱验证时间",is_edu_verified:"校园认证",ai_quota_tier:"AI 配额",created_at:"创建时间",updated_at:"更新时间",
  category:"分类",subject:"主题",assignee:"负责人",advisor_appointment_id:"导师任职",correction:"待修订",body:"正文",
  template_type:"模板",masked:"收件地址",attempts:"尝试次数",failure:"投递结果",expires_at:"过期时间",next_attempt_at:"计划时间",
  reason:"原因",actor:"操作者",target:"对象",action:"动作",request_id:"请求 ID",result:"结果",before_state:"操作前",after_state:"操作后",
  domain:"校园域名",school:"学校",domains:"授权域名数",total:"总计",delay_seconds:"最久等待（秒）",metric:"指标",amount:"值",day:"日期",
  release_id:"版本摘要",provider:"榜单",discipline_id:"学科",edition_year:"年份",subject_label:"口径",origin:"来源",
  row_count:"院校数",diff_summary:"变更摘要",observed_at:"采集时间",published_at:"发布时间",published_by:"发布人",
  mode:"方式",requested_by:"申请人",request_reason:"申请原因",error_message:"错误",approved_by:"审核人"};
const statusNames = {...ticketStates,1:"正常",2:"封禁",running:"运行中",
  sent:"已发送",pending:"等待",sending:"发送中",running:"执行中",staged:"待审发布",published:"已发布",superseded:"已替代",rejected:"已驳回",
  failed:"失败",unknown:"待对账",cancelled:"已取消",suppressed:"黑名单拦截",bounced:"退信",complaint:"投诉"};
const actions = {"user-detail":"详情",detail:"查看", block:"封禁",unblock:"解封",sync:"同步缓存",claim:"认领",note:"内部备注",reply:"公开回复",
  close:"取消",resolve:"解决",reopen:"重开",category:"修改分类",correction:"标记待修订",contact:"查看联系邮箱",
  retry:"立即重试",release:"移出黑名单",role:"调整角色",disable:"停用",dismiss:"核实后归档",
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
  main.innerHTML = `<form id="login" class="stack"><h1>管理员登录</h1>
    <label>管理账号<input name="Name" autocomplete="username" required></label>
    <label>密码<input type="password" name="Password" autocomplete="current-password" required></label>
    <label>动态口令或恢复码<input type="password" name="Code" autocomplete="one-time-code" aria-describedby="code-help" required></label>
    <small id="code-help">使用 Google Authenticator 的 6 位口令或一枚恢复码。</small>
    <button class="primary">登录</button></form>`;
}
async function api(path, body, method = body ? "POST" : "GET") {
  const current = version;
  const response = await fetch("/ops/v1/"+path, {method, body:JSON.stringify(body), cache:"no-store", redirect:"error",
    headers:{"Content-Type":"application/json","X-CSRF-Token":session?.CSRF || ""}});
  const data = response.ok ? await response.json() : null;
  if (version !== current) throw new DOMException("页面已切换","AbortError");
  if (response.status===401) clear();
  if (path==="accounts" && body?.Action==="create") {
    if(response.status===409) throw Error("该管理账号已存在，请换一个账号名。");
    if(response.status===400) throw Error("请检查账号格式、角色、密码长度和操作原因。");
  }
  if (!response.ok) throw Error(({401:"登录失败或会话已失效",403:"权限不足或口令无效，请使用下一枚动态口令",
    429:"请求过于频繁或发信已达上限",409:"操作未完成，请刷新后重试"})[response.status] || "服务暂时不可用");
  if (session && path!=="runtime?watch=1") schedule();
  return data;
}
function schedule() {
  clearTimeout(idle);
  idle = setTimeout(clear, Math.min(900000, session.Until*1000-Date.now()));
}
function enter(data) {
  session = data; schedule();
  identity.innerHTML = `<span title="${esc(data.Name)} · ${esc(roles[data.Role])}">${esc(data.Name)}<small>${esc(roles[data.Role])}</small></span><button data-logout>退出</button>`;
  nav.innerHTML = Object.keys(groups).filter(k=>visible(k).length).map(k=>`<button data-page="${k}">${titles[k]}</button>`).join("");
  return selectPage(pages[data.Role][0]);
}
function selectPage(next,initial={}) {
  const target=Object.hasOwn(groups,next)?visible(next)[0]:next;
  if(!pages[session.Role].includes(target)) return;
  page=target; offset=0; filters=initial;
  for(const button of nav.children) {
    if(button.dataset.page===groupOf(page)) button.setAttribute("aria-current","page");
    else button.removeAttribute("aria-current");
  }
  return load();
}
function buttons(list,target,caption="") {
  return list.map(action=>`<button data-action="${action}" data-target="${esc(target)}" data-caption="${esc(caption)}">${actions[action]}</button>`).join("");
}
function controls(row) {
  switch(page) {
    case "users": case "blocked":
      if(session.Role==="support") return "";
      return buttons([...(session.Role==="owner"?["user-detail"]:[]),Number(row.status)===1?"block":"unblock","sync"],row.public_id);
    case "tickets": return buttons(["detail","claim"],row.id);
    case "review": return buttons(["dismiss"],row.id);
    case "suppressions": return buttons(["release"],row.email_hash,row.masked);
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
  if(k==="status" && isDirectory()) return `<span class="badge ${Number(value)===1?"grade-a":"grade-d"}">${esc(statusNames[value]||value)}</span>`;
  if(k==="status") return esc(statusNames[value] || value);
  if(k==="school"||k==="nickname") return esc(value||"—");
  if(k==="reason"&&page==="suppressions") return esc(({hard_bounce:"永久退信",complaint:"用户投诉",manual:"手动加入"})[value]||value);
  if(k==="failure"&&value==="mailbox_not_found") return "邮箱不存在";
  if(k==="role") return esc(roles[value]||value);
  if(k==="category") return esc(categories[value]||value);
  if(k==="ai_quota_tier") return Number(value)===2?"校园版":"基础版";
  if(k==="is_edu_verified") return Number(value)?"已认证":"未认证";
  if(["enabled","correction","totp_enabled"].includes(k)) return Number(value)?"是":"否";
  if(typeof value==="string" && /^\d{4}-\d\d-\d\dT/.test(value) && (k.endsWith("_at")||["day","hour_start","day_key"].includes(k))) return esc(value.slice(0,19).replace("T"," "));
  return esc(value);
}
function table(rows,columns) {
  if(!rows.length) return "<p>暂无记录</p>";
  const keys=columns||Object.keys(rows[0]).filter(k=>!["email_hash","school_key"].includes(k));
  const edit=rows.some(controls);
  return `<div class="scroll"><table><thead><tr>${keys.map(k=>`<th>${esc(k==="name"&&page==="advisors"?"姓名":k==="created_at"&&isDirectory()?"注册时间":labels[k]||k)}</th>`).join("")}${edit?"<th>操作</th>":""}</tr></thead>
    <tbody>${rows.map(row=>`<tr>${keys.map(k=>`<td>${cell(k,row[k])}</td>`).join("")}${edit?`<td>${controls(row)}</td>`:""}</tr>`).join("")}</tbody></table></div>`;
}
function isDirectory() {
  return session?.Role==="owner" && (page==="users"||page==="blocked");
}
function selectFilter(name,title,options) {
  const value=String(filters[name]??"");
  const entries=Object.entries(options).sort(([a],[b])=>Number(b==="")-Number(a===""));
  return `<label>${title}<select name="${name}">${entries.map(([key,label])=>
    `<option value="${esc(key)}" ${key===value?"selected":""}>${esc(label)}</option>`).join("")}</select></label>`;
}
function directorySearch(nicknames) {
  return `<form id="search" class="directory-search">
    <label>查找用户<input type="search" name="query" value="${esc(filters.query||"")}" maxlength="128" placeholder="${nicknames?"昵称、":""}完整邮箱或用户 ID"></label>
    <label>学校<input type="search" name="school" value="${esc(filters.school||"")}" maxlength="160" placeholder="学校名称"></label>
    ${selectFilter("edu","校园认证",{"":"全部","1":"已认证","0":"未认证"})}
    ${page==="blocked"?"":selectFilter("status","账号状态",{"":"全部","1":"正常","2":"封禁"})}
    ${selectFilter("size","每页",{"20":"20 条","50":"50 条","100":"100 条"})}
    <button class="primary">查询</button><button type="button" data-reset>重置</button></form>`;
}
function directoryPanel(data) {
  const stats=[["注册用户总数",data.summary.total],["今日新增",data.summary.today],["校园认证用户",data.summary.campus],["封禁用户",data.summary.blocked]];
  const columns=["nickname","email","school","is_edu_verified","status","created_at","public_id"];
  return `<div class="grid directory-stats">${stats.map(([k,v])=>`<section class="panel">${k}<strong>${esc(v)}</strong></section>`).join("")}</div>
    ${data.nicknames===false?'<p role="status">管理库尚未授权读取昵称，当前可用完整邮箱或用户 ID 查找。</p>':""}
    ${directorySearch(data.nicknames!==false)}
    <div class="directory"><p>共 ${esc(data.total)} 位${page==="blocked"?"封禁":""}用户 · 按注册时间从新到旧排列</p>
    ${data.items.length?table(data.items,columns):'<p class="panel">没有符合条件的用户。</p>'}</div>`;
}
async function userDetail(id) {
  const {items,quota}=await api("user-directory",{detail:id});
  if(!items.length) return notify("该用户已不在列表中，请刷新。");
  const user=items[0];
  const info=["public_id","nickname","email","school","is_edu_verified","email_verified_at","created_at","status","ai_quota_tier"];
  popup(`<h2>用户详情</h2><dl class="user-detail">${info.map(k=>
    `<dt>${k==="created_at"?"注册时间":labels[k]}</dt><dd>${cell(k,user[k])}</dd>`).join("")}
    <dt>今日 AI 用量</dt><dd>${quota?`已用 ${esc(quota.used)} / ${esc(quota.limit)} 次，剩余 ${esc(quota.remaining)} 次`:"暂不可用"}</dd></dl>
    <div class="tools">${buttons([Number(user.status)===1?"block":"unblock","sync"],user.public_id)}</div>`);
}
function search() {
  if(isDirectory()) return "";
  if(["advisors","campus"].includes(page))return maintenance.search(page);
  if(page==="mail-jobs") {
    const states=Object.fromEntries(["pending","sending","sent","failed","unknown","bounced","complaint","suppressed","cancelled"].map(k=>[k,statusNames[k]]));
    return `<form id="search">${selectFilter("status","投递状态",{"":"全部状态",...states})}
      <button class="primary">筛选</button><button type="button" data-reset>重置</button></form>`;
  }
  if(["tickets","corrections"].includes(page)) return `<form id="search">
    ${page==="tickets"?selectFilter("category","分类",{"":"全部分类",...categories}):""}
    ${selectFilter("status","处理状态",{"":"全部状态",...ticketStates})}
    <button class="primary">筛选</button><button type="button" data-reset>重置</button></form>`;
  const fields={users:["query"],audit:["actor","target","result","request_id","from","to"]}[page];
  if(!fields) return "";
  const names={query:"完整邮箱或用户 ID",from:"开始日期",to:"结束日期",...labels};
  return `<form id="search">${fields.map(k=>`<label>${names[k]} <input type="${["from","to"].includes(k)?"date":"text"}" name="${k}" value="${esc(filters[k]||"")}" ${k==="query"?"required":""}></label>`).join("")}<button class="primary">查询</button></form>`;
}
// Fetch the full summary only when expanded. The editable list is paginated.
function maintenanceSummary() {
  const campus=page==="campus";
  const details=document.createElement("details");
  details.id="maintenance-summary";
  details.innerHTML=`<summary>${campus?"校园域名统计":"排名任务统计"}</summary><div></div>`;
  const body=details.querySelector("div");
  details.ontoggle=async()=>{
    if(!details.open||!details.isConnected||body.dataset.loaded) return;
    body.dataset.loaded="1";
    body.textContent="正在加载统计…";
    try {
      const rows=await api(campus?"campus?summary=1":"rankings?summary=1");
      if(!Array.isArray(rows)) throw Error("统计暂不可用");
      const count=rows.reduce((n,row)=>n+Number(campus?row.domains:row.total),0);
      const title=campus?`共 ${rows.length} 所学校，${count} 个授权域名`:`共 ${count} 个手动更新任务`;
      body.innerHTML=`<small>${esc(title)}</small>`+table(rows,campus?["school","domains"]:["status","total","delay_seconds"]);
    }catch(error){
      delete body.dataset.loaded;
      body.textContent="统计暂不可用，收起后重新展开可重试。";
    }
  };
  main.append(details);
}
async function load() {
  version++;
  if(page==="overview") return loadDashboard();
  const group=groupOf(page);
  const single=visible(group).length===1 && page!==group;
  const heading=single?(page==="users"?"用户查询":titles[page]):titles[group];
  main.innerHTML=`<h1>${heading}</h1>${sections(group)}${search()}`;
  let data;
  if(isDirectory()) {
    main.insertAdjacentHTML("beforeend",'<p role="status" class="loading">正在加载用户列表…</p>');
    const current=version;
    try {
      data=await api("user-directory",{...filters,status:page==="blocked"?"2":filters.status||"",page:offset,size:Number(filters.size||20)});
    } catch(error) {
      if(current===version) main.querySelector(".loading").outerHTML='<p role="alert">用户列表加载失败，请检查管理服务和数据库权限。</p><button data-step="0">重试</button>';
      throw error;
    }
    offset=data.page;
    main.querySelector(".loading").remove();
  } else if(page==="users") {
    if(!filters.query) {
      main.insertAdjacentHTML("beforeend","<p>当前角色仅支持输入完整邮箱或用户 ID 精确查询。</p>");
      return;
    }
    data=await api("users",filters);
  } else {
    const params=new URLSearchParams({...filters,page:offset});
    data=await api((page==="review"?"tickets?review=1&":page+"?")+params);
  }
  if(isDirectory()) {
    main.insertAdjacentHTML("beforeend",directoryPanel(data));
  } else if(page==="suppressions") {
    main.insertAdjacentHTML("beforeend",`<div class="blacklist">${table(data,["masked","reason","created_at"])}</div>`);
  } else if(page==="accounts") {
    main.insertAdjacentHTML("beforeend",`<div class="tools"><button class="primary" data-add-admin>新增管理员</button></div>${table(data)}`);
  } else if(page==="advisors"||page==="quality") {
    main.insertAdjacentHTML("beforeend",page==="advisors"?maintenance.listing(data):maintenance.quality(data));
  } else if(page==="campus") {
    maintenanceSummary();
    main.insertAdjacentHTML("beforeend",maintenance.campus(data));
  } else if(page==="rankings") {
    maintenanceSummary();
    main.insertAdjacentHTML("beforeend",`<div class="tools">${buttons(["trigger-ranking"],"rankings")}</div>
      <h2>排名版本（已发布 / 待审）</h2>${table(data.releases||[])}
      <h2>手动更新任务队列</h2>${table(data.jobs||[])}`);
  } else {
    main.insertAdjacentHTML("beforeend",table(data));
  }
  if(page==="corrections"&&data.length) {
    const link=document.createElement("a");link.download="corrections.json";link.textContent="导出本页 JSON";
    link.href="data:application/json;charset=utf-8,"+encodeURIComponent(JSON.stringify(data,null,2));main.append(link);
  }
  const progress=isDirectory()?`<span>第 ${offset+1} / ${Math.max(1,Math.ceil(data.total/data.size))} 页</span>`:"";
  const more = isDirectory()?data.total>(offset+1)*data.size:page==="advisors"?data.total>(offset+1)*50:page==="rankings"?[data.releases,data.jobs].some(list=>list?.length===50):data.length===50;
  main.insertAdjacentHTML("beforeend",`<div class="tools pager">${progress}${offset?'<button data-step="-1">上一页</button>':""}<button data-step="0">刷新</button>${more?'<button data-step="1">下一页</button>':""}</div>`);
}
function popup(html) {
  dialog.innerHTML='<div class="tools"><button data-cancel>返回</button></div>'+html;
  if(!dialog.open) dialog.showModal();
}
function newAdminForm() {
  if(session.Role!=="owner" || page!=="accounts") return;
  popup(`<form class="stack" id="new-admin" autocomplete="off">
    <h2>新增管理员</h2>
    <label>管理账号<input name="Target" required maxlength="64" pattern="[a-zA-Z0-9_.\\-]{1,64}" autocapitalize="none" spellcheck="false"
      placeholder="仅限英文字母、数字、点、下划线和连字符"></label>
    <label>角色<select name="Value" required><option value="">请选择角色</option>
      ${Object.entries(roles).map(([id,title])=>`<option value="${id}">${title}（${id}）</option>`).join("")}</select></label>
    <small>系统所有者拥有全部权限，包括新增、停用管理员和变更角色。</small>
    <label>新管理员密码<input name="Password" type="password" required autocomplete="new-password" placeholder="12–72 字节"></label>
    <label>确认密码<input name="Confirm" type="password" required autocomplete="new-password"></label>
    <label>操作原因<input name="Reason" required maxlength="80" placeholder="写入操作审计，请勿填写密码或验证码"></label>
    <label>你的动态验证码<input name="Code" type="password" inputmode="numeric" autocomplete="one-time-code" required pattern="[0-9]{6}"
      placeholder="请输入当前登录账号的新 6 位动态验证码"></label>
    <p role="alert"></p><button class="primary">创建管理员</button>
  </form>`);
}
async function createAdmin(form,input) {
  if(session.Role!=="owner" || page!=="accounts") return;
  if(input.Target===session.Name) throw Error("该账号已被你使用。");
  const bytes=new TextEncoder().encode(input.Password).length;
  if(!input.Password.trim()||bytes<12||bytes>72) throw Error("密码须为 12–72 字节，不能全为空格。");
  if(input.Password!==input.Confirm) throw Error("两次输入的密码不一致。");
  if(!input.Reason.trim()) throw Error("请填写操作原因。");
  delete input.Confirm;
  const submit=form.querySelector("button"),cancel=dialog.querySelector("[data-cancel]");
  submit.disabled=cancel.disabled=true;
  submit.textContent="正在创建…";
  let result;
  try {
    result=await api("accounts",{...input,Action:"create"});
  } finally {
    form.elements.Code.value="";
    submit.disabled=cancel.disabled=false;
    submit.textContent="创建管理员";
  }
  form.reset();
  dialog.innerHTML=`<section id="admin-setup">
    <h2>已创建管理员 · ${esc(input.Target)}</h2>
    <p>以下信息仅显示一次。请交给新管理员妥善保管，关闭后无法再次查看。</p>
    <h3>绑定 Google Authenticator</h3>
    <p>在验证器中选择“输入设置密钥”，账号填 ${esc(input.Target)}，密钥类型选“基于时间”。</p>
    <label class="stack">设置密钥<input readonly spellcheck="false" value="${esc(result.setupKey)}"></label>
    <h3>一次性恢复码</h3>
    <p>验证器不可用时，登录可使用其中一枚恢复码。每枚只能用一次，请离线保存。</p>
    <pre>${result.recoveryCodes.map(esc).join("\n")}</pre>
    <button class="primary" data-setup-done>我已保存，返回管理员列表</button></section>`;
  dialog.scrollTop=0;
  dialog.querySelector("[data-setup-done]").focus({preventScroll:true});
}
async function actionForm(action,target,caption) {
  if(action==="user-detail") return userDetail(target);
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
  const values={category:categories,role:roles}[action];
  popup(`<form class="stack" id="change"><h2>${actions[action]}</h2><p>${esc(caption||target)}</p>
    <input type="hidden" name="Target" value="${esc(target)}"><input type="hidden" name="Action" value="${action}">
    ${values?`<select name="Value">${Object.entries(values).map(([value,title])=>`<option value="${value}">${title}</option>`).join("")}</select>`:""}
    ${["note","reply"].includes(action)?`<label>${action==="note"?"仅内部可见":"对用户可见，已验证邮箱将收到回复"}<textarea rows="6" required name="Body" maxlength="4000"></textarea></label>`:""}
    ${high||["contact","dismiss"].includes(action)?'<label>操作原因<input name="Reason" required maxlength="80"></label>':""}
    ${high?'<label>新的动态口令<input name="Code" type="password" required autocomplete="one-time-code" pattern="[0-9]{6}"></label>':""}
    <p role="alert"></p><button class="primary">确认${actions[action]}</button></form>`);
}
function report(error) {
  if(error.name==="AbortError") return;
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
    if("addAdmin" in d) newAdminForm();
    if("setupDone" in d) {dialog.replaceChildren();dialog.close();offset=0;await load();}
    if(d.page) await selectPage(d.page,d.status?{status:d.status}:{});
    if("feedback" in d) await selectPage("tickets");
    if("reset" in d) {filters={};offset=0;await load();}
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
    if(d.action) await actionForm(d.action,d.target,d.caption);
  } catch(error) {report(error);}
});
document.addEventListener("submit",async event=>{
  event.preventDefault();
  const form=event.target,input=Object.fromEntries(new FormData(form));
  if(form.dataset.busy) return;
  form.dataset.busy="1";
  try {
    if(form.id==="login") await enter(await api("session",input));
    if(form.id==="new-admin") await createAdmin(form,input);
    if(form.id==="search") {filters=input;offset=0;await load();}
    if(form.id==="change") {
      if(input.Year!==undefined) input.Year=Number(input.Year);
      const path=({users:"status",blocked:"status",review:"tickets"})[page]||page;
      const result=await api(path,input);
      if(result.address) {popup(`<h2>联系邮箱</h2><p>${esc(result.address)}</p>`);return;}
      dialog.close();notify(result.warning||"操作成功");await load();
    }
  } catch(error) {report(error);}
  finally {delete form.dataset.busy;}
});
dialog.addEventListener("cancel",event=>{
  if(dialog.querySelector("#new-admin[data-busy],#admin-setup")) event.preventDefault();
});
dialog.addEventListener("close",()=>dialog.replaceChildren());
window.addEventListener("pagehide",clear);
window.addEventListener("DOMContentLoaded",()=>api("session").then(enter).catch(clear));
