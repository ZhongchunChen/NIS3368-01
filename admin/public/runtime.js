"use strict";

function runtimePanel(data) {
  const gauges=Object.fromEntries(data.signals.map(row=>[row.metric,row]));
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
  for(const item of data.latest) {
    if(["collection_failed","invalid","import_failed"].includes(item.phase))
      warnings.push(`${item.discipline_id} · ${phases[item.phase]}`);
    if(["collecting","pending","collected"].includes(item.phase)&&item.age_seconds>=86400)
      warnings.push(`${item.discipline_id} · 超过一天没有新进度`);
  }
  for(const service of data.services)
    if(service.requests>=20 && service.server_errors/service.requests>=0.05)
      warnings.push(`${service.service} · 近 24 小时服务端错误率达到 5%`);
  if(data.mail.some(item=>item.status==="pending"&&item.delay_seconds>600)) warnings.push("有邮件等待投递超过 10 分钟");
  if(data.mail.some(item=>item.status==="unknown")) warnings.push("存在待对账邮件");
  const queue=data.collection.map(item=>({...item,phase:phases[item.phase]||item.phase,scheduled:Number(item.scheduled)?"定时":"手动"}));
  const pool = key=>fresh(key)?esc(gauges[key].amount):"—";
  return `<div class="grid">${cards.join("")}</div>
    ${warnings.length?`<section class="panel alert"><h2>需要关注</h2>${warnings.map(v=>`<p>${esc(v)}</p>`).join("")}</section>`:""}
    <small>采样时间 ${esc(new Date(data.generated_at).toLocaleString("zh-CN"))} · 后台每 30 秒汇总，刷新页面获取最新数据。</small>
    <h2>请求 · 最近 24 小时</h2>${table(data.services)}
    <small>不含健康探针。AI 按主站发起的调用计数。P95 显示延迟分桶上界。</small>
    <details><summary>逐小时流量</summary>${table(data.trend)}</details>
    <h2>主站数据库连接池</h2><p>使用中 ${pool("mysql_in_use")} / 已连接 ${pool("mysql_open")} · 进程累计等待 ${pool("mysql_waits")} 次</p>
    <h2>研究匹配 · 最近七天</h2>${table(data.matches)}
    <h2>邮件队列</h2>${table(data.mail)}
    <h2>采集与入库 · 最近 40 个事件</h2>${table(queue)}
    <details><summary>各项观测及心跳</summary>${table(data.signals)}</details>`;
}
