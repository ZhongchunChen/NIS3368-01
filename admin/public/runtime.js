"use strict";

function runtimePanel(data) {
  const signals = data.signals || [];
  const gauges = Object.fromEntries(signals.map(row=>[row.metric,row]));
  const fresh = key => gauges[key] && Number(gauges[key].age_seconds)>=0 && Number(gauges[key].age_seconds)<125;
  const signal = key => !fresh(key) ? "无近期心跳" : Number(gauges[key].amount)>0 ? "正常" : "异常";
  const components=[
    ["主站",signal("app")],["AI 服务",signal("ai")],["主站 Redis",signal("redis")],["邮件服务",signal("worker")],
    ["会话缓存",data.sessions?"正常":"异常"],["吊销缓存",data.revocations?"正常":"异常"]
  ];
  const cards=components.map(([label,status])=>
    `<section class="panel ${status==="正常"?"":"alert"}">${label}<strong>${status}</strong></section>`);
  const warnings=[];
  const phases={collecting:"采集中",collected:"采集完成",collection_failed:"采集失败",invalid:"校验失败",
    pending:"待入库",import_failed:"入库失败",imported:"已入库"};
  for(const item of (data.latest||[])) {
    if(["collection_failed","invalid","import_failed"].includes(item.phase))
      warnings.push(`${item.discipline_id} · ${phases[item.phase]}`);
    if(["collecting","pending","collected"].includes(item.phase)&&item.age_seconds>=86400)
      warnings.push(`${item.discipline_id} · 超过一天没有新进度`);
  }
  for(const service of (data.services||[]))
    if(service.requests>=20 && service.server_errors/service.requests>=0.05)
      warnings.push(`${service.service} · 近 24 小时服务端错误率达到 5%`);
  const matches = data.matches || [];
  if(matches.length) {
    const today = matches[0];
    const semTotal = Number(today.semantic||0) + Number(today.keywords||0);
    if(semTotal >= 10 && Number(today.fallback_percent) >= 50)
      warnings.push(`今日语义匹配关键词降级率偏高 (${today.fallback_percent}%)`);
  }
  const mail = data.mail || [];
  if(mail.some(item=>item.status==="pending"&&item.delay_seconds>600)) warnings.push("有邮件等待投递超过 10 分钟");
  if(mail.some(item=>item.status==="unknown")) warnings.push("存在待对账邮件");
  if(mail.some(item=>item.status==="failed"&&Number(item.total)>0)) warnings.push("存在投递失败邮件，请排查退信或通道配置");
  const rankingJobs = data.ranking_jobs || [];
  if(rankingJobs.some(item=>item.status==="failed"&&Number(item.total)>0)) warnings.push("存在失败的手动排名更新任务");
  if(rankingJobs.some(item=>item.status==="staged"&&Number(item.total)>0)) warnings.push("存在待审核发布的排名版本");
  const ticketsBacklog = data.tickets_backlog || [];
  if(ticketsBacklog.some(item=>item.status==="open"&&Number(item.delay_seconds)>86400)) warnings.push("存在超过 24 小时未认领的用户反馈");

  const subjects = {cs:"计算机", math:"数学", microelectronics:"微电子", bio:"生物"};
  const vectorRows = Object.entries(subjects).map(([id, label]) => {
    const total = gauges[id+"_total"]?.amount, indexed = gauges[id+"_indexed"]?.amount;
    if (total === undefined && indexed === undefined) return null;
    const pct = Number(total) > 0 ? `${Math.round(Number(indexed)*100/Number(total))}%` : "—";
    return {"学科":label, "已索引向量":indexed ?? 0, "快照总文档":total ?? 0, "覆盖率":pct, "采样秒龄":gauges[id+"_total"]?.age_seconds ?? "—"};
  }).filter(Boolean);

  const queue=(data.collection||[]).map(item=>({...item,phase:phases[item.phase]||item.phase,scheduled:Number(item.scheduled)?"定时":"手动"}));
  const pool = key=>fresh(key)?esc(gauges[key].amount):"—";
  return `<div class="grid">${cards.join("")}</div>
    ${warnings.length?`<section class="panel alert"><h2>统一监控告警 · ${warnings.length}</h2>${warnings.map(v=>`<p>${esc(v)}</p>`).join("")}</section>`:""}
    <small>采样时间 ${esc(new Date(data.generated_at).toLocaleString("zh-CN"))} · 全链路 JSON 日志通过 X-Request-ID 串联，后台每 30 秒聚合脱敏窗口计数。</small>
    <h2>服务请求与可用性 SLO · 最近 24 小时</h2>${table(data.services||[])}
    <small>不含健康探针。AI 按主站发起的内部调用计数。P95 显示延迟分桶上界。</small>
    <details><summary>逐小时流量趋势</summary>${table(data.trend||[])}</details>
    <h2>主站数据库连接池</h2><p>使用中 ${pool("mysql_in_use")} / 已连接 ${pool("mysql_open")} · 进程累计等待 ${pool("mysql_waits")} 次</p>
    ${vectorRows.length?`<h2>向量索引覆盖率</h2>${table(vectorRows)}`:""}
    <h2>研究匹配流量与降级监控 · 最近七天</h2>${table(matches)}
    <h2>邮件投递队列</h2>${table(mail)}
    ${rankingJobs.length?`<h2>学科排名更新任务汇总</h2>${table(rankingJobs)}`:""}
    ${ticketsBacklog.length?`<h2>反馈与勘误工单积压</h2>${table(ticketsBacklog)}`:""}
    <h2>四学科采集与入库事件 · 最近 40 条</h2>${table(queue)}
    <details><summary>各项观测指标及心跳明细</summary>${table(signals)}</details>`;
}
