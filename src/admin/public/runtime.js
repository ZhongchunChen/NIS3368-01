"use strict";

// Overview is available to more roles than the operations metrics. Keep the two
// requests independent so an unavailable monitor cannot hide the work queue.
async function loadDashboard() {
  const current=version;
  const expanded=new Set([...main.querySelectorAll("details[open][id]")].map(el=>el.id));
  const monitor=["owner","ops"].includes(session.Role);
  const refresh=main.querySelector(".dashboard-head button");
  if(refresh) refresh.disabled=true;
  else main.innerHTML='<h1>概览</h1><p role="status">正在加载概览…</p>';
  const [overview,runtime]=await Promise.allSettled([api("overview"),...(monitor?[api("runtime")]:[])]);
  if(current!==version) return;
  const missing=[];
  if(overview.status==="rejected") missing.push("概览");
  if(runtime?.status==="rejected") missing.push("运行指标");
  const timestamp=new Date().toLocaleTimeString("zh-CN",{hour12:false});
  main.innerHTML=`<div class="dashboard-head"><h1>概览</h1><small>刷新于 ${esc(timestamp)}</small><button data-step="0">刷新</button></div>
    ${missing.length?`<p role="alert">${missing.join("和")}暂时不可用，请稍后刷新。</p>`:""}
    ${dashboard(overview.value||{},runtime?.value)}`;
  for(const el of main.querySelectorAll("details[id]")) el.open=expanded.has(el.id);
  if(runtime?.value) watchCollection(current,overview.value||{},runtime.value);
}

function watchCollection(current,overview,runtime) {
  if(current!==version || !runtime.latest?.some(row=>Number(row.watching) || row.phase==="collecting" ||
      (["collected","pending"].includes(row.phase) && row.age_seconds<900))) return;
  setTimeout(async()=>{
    if(current!==version) return;
    if(document.hidden) return watchCollection(current,overview,runtime);
    try {
      const update=await api("runtime?watch=1");
      if(current!==version) return;
      const changed=JSON.stringify(update.collection)!==JSON.stringify(runtime.collection) ||
        update.latest.some((row,i)=>row.phase!==runtime.latest[i]?.phase);
      Object.assign(runtime,update);
      main.querySelector("#collection-notice")?.remove();
      if(changed) {
        const expanded=[...main.querySelectorAll("details[open][id]")].map(el=>el.id);
        main.querySelector(".dashboard").outerHTML=dashboard(overview,runtime);
        for(const el of main.querySelectorAll("details[id]")) el.open=expanded.includes(el.id);
      }
    } catch {
      if(current===version && !main.querySelector("#collection-notice"))
        main.querySelector(".dashboard-head").insertAdjacentHTML("afterend",
          '<p id="collection-notice" role="status">暂时无法更新采集状态，正在显示上次结果。稍后会自动重试。</p>');
    }
    watchCollection(current,overview,runtime);
  },60000);
}

const subjects={cs:"计算机",math:"数学",microelectronics:"微电子",bio:"生物"};
const phases={collecting:"采集中",collection_interrupted:"采集中断",collected:"采集完成",collection_failed:"采集失败",invalid:"校验失败",
  pending:"待入库",import_failed:"入库失败",imported:"已入库"};
const serviceNames={backend:"主站",admin:"管理站",ai:"AI 服务"};

function healthStrip(data,gauges) {
  if(data.sessions==null&&data.revocations==null&&!Object.keys(gauges).length) return "";
  function state(key) {
    const item=gauges[key];
    if(!item || !(item.age_seconds>=0 && item.age_seconds<125)) return "无近期心跳";
    return Number(item.amount)>0?"正常":"异常";
  }
  const items=[["主站",state("app")],["AI",state("ai")],["邮件",state("worker")],["Redis",state("redis")],
    ["会话缓存",data.sessions?"正常":"异常"],["吊销缓存",data.revocations?"正常":"异常"]];
  return `<div class="health-strip" aria-label="服务状态">${items.map(([name,status])=>
    `<span class="${status==="正常"?"ok":"problem"}">${name} <b>${status}</b></span>`).join("")}</div>`;
}

function dashboardWarnings(runtime,today) {
  const warnings=[];
  for(const item of runtime.latest||[]) {
    const subject=subjects[item.discipline_id]||item.discipline_id;
    if(["collection_failed","invalid","import_failed"].includes(item.phase)) warnings.push(`${subject} · ${phases[item.phase]}`);
    if(item.phase==="collection_interrupted")
      warnings.push(`${subject} · 采集中断${Number(item.watching)?"，至少 5 分钟未收到心跳":""}`);
    if(["pending","collected"].includes(item.phase)&&item.age_seconds>=86400)
      warnings.push(`${subject} · 超过一天没有新进度`);
  }
  for(const service of runtime.services||[]) {
    if(service.requests>=20 && service.server_errors/service.requests>=0.05)
      warnings.push(`${serviceNames[service.service]||service.service} · 近 24 小时服务端错误率达到 5%`);
  }
  if(today && Number(today.semantic)+Number(today.keywords)>=10 && Number(today.fallback_percent)>=50)
    warnings.push(`今日语义匹配降级率偏高（${today.fallback_percent}%）`);
  const mail=runtime.mail||[];
  if(mail.some(item=>item.status==="pending"&&item.delay_seconds>600)) warnings.push("有邮件等待投递超过 10 分钟");
  if(mail.some(item=>item.status==="unknown"&&item.total>0)) warnings.push("存在待对账邮件");
  if(mail.some(item=>item.status==="failed"&&item.total>0)) warnings.push("存在投递失败邮件，请排查退信或通道配置");
  const rankings=runtime.ranking_jobs||[];
  if(rankings.some(item=>item.status==="failed"&&item.total>0)) warnings.push("存在失败的手动排名更新任务");
  if(rankings.some(item=>item.status==="staged"&&item.total>0)) warnings.push("存在待审核发布的排名版本");
  if(runtime.tickets_backlog?.some(item=>item.status==="open"&&item.delay_seconds>86400)) warnings.push("存在超过 24 小时未认领的用户反馈");
  if(!warnings.length) return "";
  return `<section class="dashboard-alerts"><strong>需要关注 · ${warnings.length}</strong>
    <ul>${warnings.map(item=>`<li>${esc(item)}</li>`).join("")}</ul></section>`;
}

function subjectOverview(snapshots,gauges,latest) {
  const bySubject=Object.fromEntries((latest||[]).map(item=>[item.discipline_id,item]));
  const rows=[];
  for(const [id,name] of Object.entries(subjects)) {
    const [last,prev]=snapshots?.[id]||[];
    const indexed=gauges[id+"_indexed"]?.amount,total=gauges[id+"_total"]?.amount;
    const event=bySubject[id];
    if(!snapshots && total==null && !event) continue;
    const change=last&&prev?last.total-prev.total:null;
    const coverage=total>0&&indexed!=null?`${indexed} / ${total}（${+(100*indexed/total).toFixed(1)}%）`:null;
    rows.push({"学科":name,"最近快照":last?.day?.slice(0,10),"任职数":last?.total,"较上期":change>0?"+"+change:change,
      "向量覆盖":coverage,...(latest?{"采集进度":phases[event?.phase]}:{})});
  }
  if(!rows.length) return "";
  return `<section class="subject-overview"><h2>学科数据概况</h2>${table(rows)}</section>`;
}

function dashboard(overview,runtime) {
  const metrics=new Map();
  for(const item of overview.metrics||[]) {
    metrics.set(item.metric,{...item,age_seconds:Math.floor((Date.now()-Date.parse(item.updated_at))/1000)});
  }
  for(const item of runtime?.signals||[]) metrics.set(item.metric,item);
  const gauges=Object.fromEntries(metrics);
  const tickets=runtime?.tickets_backlog?.length?runtime.tickets_backlog:overview.tickets;
  const mail=runtime?.mail??overview.mail;
  const day=new Date(runtime?.generated_at||Date.now()).toLocaleDateString("sv-SE",{timeZone:"Asia/Shanghai"});
  const today=runtime?.matches?.find(m=>m.day_key?.slice(0,10)===day);
  const rate=overview.degradation?.[0]?.percent_today??today?.fallback_percent;
  const cards=[];
  function add(label,value,target,status="") {
    const content=`${label}<strong>${esc(value)}</strong>`;
    cards.push(pages[session.Role].includes(target)?
      `<button class="panel" data-page="${target}" data-status="${status}">${content}</button>`:
      `<section class="panel">${content}</section>`);
  }
  if(tickets) add("待处理反馈",tickets.find(row=>row.status==="open")?.total||0,"tickets","open");
  if(mail) add("失败邮件",mail.find(row=>row.status==="failed")?.total||0,"mail-jobs","failed");
  if(overview.suppressed?.length) add("邮箱黑名单",overview.suppressed[0].total,"suppressions");
  if(overview.degradation||runtime) add("今日检索降级率",rate==null?"—":rate+"%");
  let html=`<div class="dashboard">${cards.length?`<div class="grid dashboard-cards">${cards.join("")}</div>`:""}
    ${healthStrip(runtime||overview,gauges)}
    ${runtime?dashboardWarnings(runtime,today):""}
    ${subjectOverview(overview.snapshots,gauges,runtime?.latest)}`;

  const fold=(id,title,body)=>`<details id="${id}"><summary>${title}</summary><div>${body}</div></details>`;
  if(runtime) {
    const services=rows=>(rows||[]).map(item=>({...item,service:serviceNames[item.service]||item.service}));
    const pool=key=>gauges[key]?.age_seconds>=0&&gauges[key].age_seconds<125?esc(gauges[key].amount):"—";
    html+=fold("service-metrics","系统性能 · 近 24 小时",
      `<p>数据库连接 · 使用中 ${pool("mysql_in_use")} / 已连接 ${pool("mysql_open")}，进程累计等待 ${pool("mysql_waits")} 次</p>
      ${table(services(runtime.services))}
      <small>可用性按未发生 5xx 错误的请求占比计算。P95 为延迟分桶上界，统计不含健康检查。</small>
      ${fold("hourly","逐小时流量",table(services(runtime.trend)))}`);
    html+=fold("match-trend","AI 搜索运行统计 · 近 7 天",
      table(runtime.matches||[])+"<small>降级率为关键词降级次数占语义匹配和关键词降级总次数的比例。</small>");
    const events=(runtime.collection||[]).map(item=>({...item,discipline_id:subjects[item.discipline_id]||item.discipline_id,
      phase:item.phase==="collecting"?"开始采集":phases[item.phase]||item.phase,scheduled:Number(item.scheduled)?"定时":"手动"}));
    html+=fold("collection-history","数据采集记录 · 最近 40 条",table(events));
  }
  if(tickets||mail) {
    const queues=[["反馈进度",tickets],["邮件投递",mail]]
      .filter(([,rows])=>rows?.length).map(([title,rows])=>`<section><h2>${title}</h2>${table(rows)}</section>`).join("");
    html+=mail?fold("queues","平台运营统计",`<div class="queue-grid">${queues||"暂无记录"}</div>`):
      `<h2>反馈进度</h2>${table(tickets)}`;
  }
  if(metrics.size) {
    const signals=[...metrics.values()].sort((a,b)=>a.metric.localeCompare(b.metric));
    html+=fold("observations","系统监控明细",table(signals,["metric","amount","updated_at","age_seconds"]));
  }
  return html+"</div>";
}
