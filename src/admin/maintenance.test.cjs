// Browser contract tests with a local synthetic API, never a production origin.
const assert = require("node:assert/strict");
const {test} = require("node:test");
const {join} = require("node:path");
const {chromium} = require("playwright-core");

async function site(t,role,missing="") {
  const browser = await chromium.launch({executablePath:process.env.CHROME_BIN,headless:true});
  t.after(()=>browser.close());
  const page=await browser.newPage({viewport:{width:390,height:844}});
  const errors=[],writes=[],reads=[],requests=[];
  page.setDefaultTimeout(4500);
  page.on("pageerror",e=>errors.push(e.message));
  const item={appointment_id:"cs__x",name:"<img src=x>",school:"MIT",school_key:"mit",discipline_id:"cs",status:"conflict",missing:["portraitUrl"],corrected:["name"]};
  await page.route("**/*",async r=>{
    const req=r.request(), url=new URL(req.url()), path=url.pathname;
    if(url.hostname!=="ops.test")return r.abort();
    if(path==="/assets/logo.svg")
      return r.fulfill({path:join(__dirname,"../frontend/public/assets/logo.svg")});
    if(path==="/"||/^\/(?:admin\.(?:js|css)|(?:maintenance|runtime)\.js)$/.test(path))
      return r.fulfill({path:join(__dirname,"public",path==="/"?"/index.html":path)});
    requests.push(path+url.search);
    if(missing && path==="/ops/v1/"+missing) return r.fulfill({status:503});
    let json;
    if(path==="/ops/v1/session")json={Name:"alice",Role:role,CSRF:"token",Until:Date.now()/1000+3600};
    else if(path==="/ops/v1/overview"){
      json={tickets:[{status:"open",total:3}]};
      if(["ops","owner","data"].includes(role)) Object.assign(json,{
        mail:[{status:"failed",total:2}],suppressed:[{total:1}],degradation:[{percent_today:null}],
        sessions:true,revocations:true,campus:[],metrics:[{metric:"app",amount:1,updated_at:new Date().toISOString()}],
        snapshots:{bio:[{day:"2026-12-26",total:1041},{day:"2026-12-25",total:201}]}
      });
    }
    else if(path==="/ops/v1/user-directory"||path==="/ops/v1/users"){
      const input=req.postDataJSON();
      reads.push({path,input,search:url.search,csrf:req.headers()["x-csrf-token"]});
      const user={public_id:"b935a8b1-e0d3-4f7c-9622-429a8b704981",nickname:"<img src=x>",email:"a***@sjtu.edu.cn",
        school:"上海交通大学",is_edu_verified:1,status:input.status==="2"?2:1,ai_quota_tier:2,created_at:"2026-12-24T12:34:00+08:00"};
      if(path==="/ops/v1/users")json=[user];
      else if(input.detail)json={items:[user],quota:{used:2,limit:10,remaining:8}};
      else json={summary:{total:21,today:1,campus:2,blocked:1},page:input.page,size:input.size,
        total:input.query||input.status?1:21,items:[user]};
    }
    else if(path==="/ops/v1/accounts" && req.method()==="POST") {
      const input=req.postDataJSON();
      writes.push({path,input,csrf:req.headers()["x-csrf-token"]});
      if(input.Target==="operator")return r.fulfill({status:409});
      json={ok:true,setupKey:"A".repeat(32),recoveryCodes:Array.from({length:8},(_,i)=>String(i).repeat(32))};
    }
    else if(path==="/ops/v1/accounts")json=[{name:"operator",role:"ops",totp_enabled:1,enabled:1}];
    else if((path==="/ops/v1/status"||path==="/ops/v1/suppressions")&&req.method()==="POST"){
      writes.push({path,input:req.postDataJSON(),csrf:req.headers()["x-csrf-token"]});
      json={ok:true};
    }
    else if(path==="/ops/v1/suppressions")json=[{masked:"b***@example.test",email_hash:"hash-1",reason:"manual"}];
    else if(path==="/ops/v1/mail-jobs"||path==="/ops/v1/audit")json=[];
    else if(path==="/ops/v1/tickets")json=url.searchParams.get("review")?
      [{id:"review1",body:"待核正文"}]:[{id:"tick",subject:"信息需更正",category:"correction",status:"open"}];
    else if(path==="/ops/v1/runtime")json={services:[{service:"backend",requests:20,server_errors:1}],
      signals:[{metric:"app",amount:1,age_seconds:6},{metric:"bio_total",amount:1041,age_seconds:8},{metric:"bio_indexed",amount:1041,age_seconds:8}],
      matches:[{day_key:"2026-12-24",semantic:1,keywords:20,fallback_percent:95.2}],trend:[],mail:[{status:"failed",total:2}],
      collection:[],sessions:true,revocations:true,generated_at:"2026-12-26T02:00:00Z",
      latest:[{discipline_id:"bio",phase:"invalid"}]};
    else if(path==="/ops/v1/quality")json={
      overall:{active_disciplines:1,total_appointments:12,score:86.5,grade:"B",critical_alerts:0,warning_alerts:1,info_alerts:0},
      scores:[{discipline_id:"cs",day:"2026-12-24",total:12,score:86.5,grade:"B",raw_completeness:75,governed_completeness:82,timeliness:100,uniqueness:91.7,consistency:90,continuity:85}],
      totals:[{discipline_id:"cs",day:"2026-12-24",total:12,previous:12,titles:12,governed_titles:12,profiles:10,governed_profiles:11,research:9,governed_research:11,portraits:8,governed_portraits:9,papers:11}],
      schools:[],
      revisions:{conflict:1},
      alerts:[{discipline_id:"cs",school:"mit",issue:"low_profiles",severity:"warning",dimension:"completeness",affected:2,samples:["cs__a","cs__b"]}]
    };
    else if(path==="/ops/v1/rankings" && url.searchParams.get("summary"))json=[{status:"pending",total:18,delay_seconds:20},{status:"running",total:2,delay_seconds:0}];
    else if(path==="/ops/v1/campus" && url.searchParams.get("summary"))json=[{school:"上海交通大学",domains:2}];
    else if(path==="/ops/v1/rankings")json={releases:[],jobs:[]};
    else if(path==="/ops/v1/campus"&&req.method()==="POST"){
      writes.push({path,input:req.postDataJSON(),csrf:req.headers()["x-csrf-token"]});
      json={ok:true};
    }else if(path==="/ops/v1/campus")json=[{domain:"sjtu.edu.cn",school:"上海交通大学"}];
    else if(path==="/ops/v1/corrections")json=[{id:"tick",advisor_appointment_id:"cs__x",subject:"correction",status:"open",revisions:0}];
    else if(path==="/ops/v1/advisors"&&req.method()==="POST"){
      writes.push({path,input:req.postDataJSON(),csrf:req.headers()["x-csrf-token"]});
      json={ok:true};
    }else if(path==="/ops/v1/advisors"&&url.searchParams.get("id")==="cs__x"){
      json={item,fields:[
        {field:"name",state:"conflict",source:item.name,base:"Original",manual:"Manual",revision:1},
        {field:"portraitUrl",state:"source",source:"",base:"",manual:"",revision:0}
      ],version:"snapshot",history:[]};
    }else if(path==="/ops/v1/advisors")json={items:[item],total:1,schools:{mit:"MIT"}};
    else return r.fulfill({status:404});
    return r.fulfill({json});
  });
  await page.goto("https://ops.test/");
  assert.equal(await page.locator("header img").evaluate(img=>img.naturalWidth),32);
  assert.equal(await page.locator('link[rel="icon"]').getAttribute("href"),"/assets/logo.svg");
  await page.locator(role==="audit"?"main h1":".dashboard").waitFor();
  t.after(()=>assert.deepEqual(errors,[]));
  return {page,writes,reads,requests};
}

test("theme persists on reload and the compact navigation fits both wide and small screens",async t=>{
  const {page}=await site(t,"owner");
  await page.getByRole("button",{name:"切换到深色模式"}).click();
  await page.reload();
  await page.locator(".dashboard").waitFor();
  assert.equal(await page.locator("html").getAttribute("data-theme"),"dark");
  await page.getByRole("button",{name:"切换到浅色模式"}).click();
  for(const width of [320,390,768,980,1366]){
    await page.setViewportSize({width,height:850});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  }
  assert.equal(await page.locator("nav [aria-current=page]").textContent(),"概览");
});

test("data role can review quality scores, drill down anomalies, resolve tickets, and manage campus domains",async t=>{
  const {page,writes}=await site(t,"data");
  await page.click('[data-page="maintenance"]');
  await page.getByText(/全站数据质量综合评分/).waitFor();
  await page.getByText(/治理提升 \+7\.0/).waitFor();

  // Drill down from anomaly row directly into filtered advisors view
  await page.click('[data-drill]');
  assert.equal(await page.locator('[name="discipline"]').inputValue(),"cs");
  assert.equal(await page.locator('[name="school"]').inputValue(),"mit");
  assert.equal(await page.locator('[name="missing"]').inputValue(),"officialProfile");

  // Filter conflict from quality dashboard card
  await page.click('[data-page="quality"]');
  await page.click('[data-filter="conflict"]');
  assert.equal(await page.locator('[name="state"]').inputValue(),"conflict");
  await page.click('[data-inspect="cs__x"]');
  await page.locator("#revision").waitFor();
  assert.equal(await page.locator("main img, dialog img").count(),0);
  assert.equal(await page.locator('select[name="Action"]').inputValue(),"keep");
  await page.fill('[name="Reason"]',"verified");
  await page.fill('[name="Evidence"]',"https://example.test/x");
  await page.fill('[name="Code"]',"123456");
  await page.click("#revision button");
  await page.locator("dialog").waitFor({state:"hidden"});
  assert.equal(writes[0].csrf,"token");
  assert.equal(writes[0].input.Source,"<img src=x>");
  assert.equal(writes[0].input.Revision,1);
  assert.equal(writes[0].input.SourceVersion,"snapshot");

  // Resolve correction ticket atomically while releasing revision
  await page.click('[data-page="corrections"]');
  await page.click('[data-ticket="tick"]');
  await page.selectOption('select[name="Action"]',"release");
  await page.check('[name="ResolveTicket"]');
  await page.fill('[name="Reason"]',"restore");
  await page.fill('[name="Code"]',"654321");
  await page.click("#revision button");
  await page.locator("dialog").waitFor({state:"hidden"});
  assert.equal(writes[1].input.Ticket,"tick");
  assert.equal(writes[1].input.Action,"release");
  assert.equal(writes[1].input.ResolveTicket,true);

  // Manage campus domains from Data Maintenance sub-tab
  await page.click('[data-page="campus"]');
  await page.getByText("sjtu.edu.cn").waitFor();
  await page.click('button[data-campus-edit=""]');
  await page.fill('dialog [name="Target"]',"mit.edu");
  await page.fill('dialog [name="Value"]',"Massachusetts Institute of Technology");
  await page.fill('dialog [name="Reason"]',"verified edu domain");
  await page.fill('dialog [name="Code"]',"111222");
  await page.click("dialog .primary");
  await page.locator("dialog").waitFor({state:"hidden"});
  assert.equal(writes[2].path,"/ops/v1/campus");
  assert.equal(writes[2].input.Action,"upsert");
  assert.equal(writes[2].input.Target,"mit.edu");
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
});

test("operations role sees ranking and campus maintenance without raw advisor governance",async t=>{
  const {page}=await site(t,"ops");
  await page.getByText("生物 · 校验失败").waitFor();
  await page.getByText(/服务端错误率达到/).waitFor();
  await page.click('[data-page="maintenance"]');
  await page.locator('[data-action="trigger-ranking"]').waitFor();
  assert.equal(await page.locator('[data-page="advisors"], [data-page="quality"]').count(),0);
  assert.equal(await page.locator('[data-page="campus"]').count(),1);
});

test("owner browses, filters and pages users and can open a masked detail",async t=>{
  const {page,reads}=await site(t,"owner");
  assert.deepEqual(await page.locator("nav button").allTextContents(),["概览","用户管理","数据维护","邮件管理","操作审计"]);
  await page.click('[data-page="people"]');
  await page.getByText("a***@sjtu.edu.cn").waitFor();
  assert.equal(await page.locator("main img").count(),0);
  assert.equal(reads[0].input.page,0);
  assert.equal(reads[0].input.size,20);
  assert.equal(reads[0].csrf,"token");
  assert.equal(await page.inputValue('[name="edu"]'),"");
  assert.equal(await page.inputValue('[name="status"]'),"");
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await page.click('[data-step="1"]');
  await page.getByText("第 2 / 2 页").waitFor();
  assert.equal(reads.at(-1).input.page,1);
  await page.fill('[name="query"]',"someone@sjtu.edu.cn");
  await page.fill('[name="school"]',"交大");
  await page.selectOption('[name="size"]',"50");
  await page.selectOption('[name="edu"]',"1");
  await page.click("#search .primary");
  await page.getByText("第 1 / 1 页").waitFor();
  assert.deepEqual(reads.at(-1).input,{page:0,size:50,query:"someone@sjtu.edu.cn",school:"交大",edu:"1",status:""});
  assert.equal(reads.at(-1).search,"");
  await page.click('[data-action="user-detail"]');
  await page.getByText("已用 2 / 10 次，剩余 8 次").waitFor();
  assert.equal(await page.locator("dialog img").count(),0);
  assert.equal(reads.at(-1).input.detail,"b935a8b1-e0d3-4f7c-9622-429a8b704981");
  await page.click("[data-cancel]");
  await page.setViewportSize({width:1440,height:900});
  await page.click("[data-reset]");
  await page.getByText("第 1 / 2 页").waitFor();
  assert.equal(await page.inputValue('[name="query"]'),"");
  assert.equal(await page.inputValue('[name="size"]'),"20");
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
});

test("owner actions keep account status separate from email delivery and preserve feedback workflow",async t=>{
  const {page,writes,reads}=await site(t,"owner");
  await page.click('[data-page="people"]');
  await page.click('[data-page="accounts"]');
  await page.getByText("运维管理员").waitFor();
  await page.click('[data-page="blocked"]');
  await page.locator('[data-action="unblock"]').waitFor();
  assert.equal(reads.at(-1).input.status,"2");
  assert.equal(await page.locator('[name="status"]').count(),0);
  for(const [action,path] of [["unblock","status"],["release","suppressions"]]){
    if(action==="release"){
      await page.click('[data-page="suppressions"]');
      await page.getByText("手动加入",{exact:true}).waitFor();
      const hint=await page.locator(".blacklist-hint").innerText();
      for(const text of ["Hard Bounce","5.1.1","不加入黑名单","Complaint","QQ 邮箱 SMTP","尚未接入"])
        assert(hint.includes(text));
    }
    await page.click(`[data-action="${action}"]`);
    await page.fill('dialog [name="Reason"]',"checked");
    await page.fill('dialog [name="Code"]',"123456");
    await page.click("dialog .primary");
    await page.locator("dialog").waitFor({state:"hidden"});
    assert.equal(writes.at(-1).path,"/ops/v1/"+path);
    assert.equal(writes.at(-1).input.Action,action);
    assert.equal(writes.at(-1).csrf,"token");
  }
  await page.click('[data-page="maintenance"]');
  await page.getByRole("button",{name:"反馈与勘误"}).click();
  await page.getByText("信息需更正").waitFor();
  await page.selectOption('[name="category"]',"correction");
  await page.selectOption('[name="status"]',"open");
  const request=page.waitForRequest(r=>r.url().includes("category=correction&status=open"));
  await page.click("#search .primary");
  await request;
  await page.click('[data-page="corrections"]');
  await page.locator('[data-ticket="tick"]').waitFor();
  await page.getByRole("button",{name:"全部反馈"}).click();
  await page.getByText("信息需更正").waitFor();
  await page.click('[data-page="mail"]');
  await page.click('[data-page="review"]');
  await page.getByText("待核正文").waitFor();
});

for(const role of ["support","accounts","ops","audit","data"]) {
  test(role+" retains only its authorized groups and views",async t=>{
    const {page,reads,requests}=await site(t,role);
    assert.equal(requests.includes("/ops/v1/runtime"),role==="ops");
    if(role==="audit"||role==="data"){
      assert.equal(await page.locator('[data-page="people"]').count(),0);
      if(role==="audit")assert.deepEqual(await page.locator("nav button").allTextContents(),["操作审计"]);
      else{
        await page.click('[data-page="maintenance"]');
        await page.getByRole("button",{name:"反馈与勘误"}).click();
        await page.locator('[data-ticket="tick"]').waitFor();
        assert.equal(await page.locator('[data-page="tickets"]').count(),0);
      }
      return;
    }
    await page.click('[data-page="people"]');
    assert.equal(await page.locator('[data-page="accounts"], [data-page="blocked"]').count(),0);
    if(role==="ops"){
      await page.getByText("b***@example.test").waitFor();
      assert.equal(await page.locator('[data-page="users"]').count(),0);
    }else{
      await page.getByText(/精确查询/).waitFor();
      assert.equal(reads.length,0);
      await page.fill('[name="query"]',"abc@sjtu.edu.cn");
      await page.click("#search .primary");
      await page.getByText("a***@sjtu.edu.cn").waitFor();
      assert.equal(reads[0].path,"/ops/v1/users");
      assert.equal(await page.locator('[data-action="block"]').count(),role==="accounts"?1:0);
      if(role==="support"){
        await page.click('[data-page="maintenance"]');
        await page.getByText("信息需更正").waitFor();
        assert.equal(await page.locator('[data-page="corrections"], [data-page="advisors"]').count(),0);
        await page.click('[data-page="mail"]');
        await page.getByText("待核正文").waitFor();
      }
    }
    assert(!reads.some(r=>r.path==="/ops/v1/user-directory"));
  });
}

test("overview watches active batches, shows an interruption and recovers on a fresh pulse",async t=>{
  const {page}=await site(t,"owner");
  await page.clock.install();
  let phase="collecting",polls=0;
  await page.route("**/ops/v1/runtime*",r=>{
    if(r.request().url().includes("watch=1")) polls++;
    return r.fulfill({json:{
      latest:[{discipline_id:"cs",phase,watching:1}],
      collection:[{discipline_id:"cs",batch:"current",phase:"collecting",scheduled:0}]
    }});
  });
  await page.click(".dashboard-head button");
  const cs=page.locator(".subject-overview tr").filter({hasText:"计算机"});
  await cs.getByText("采集中",{exact:true}).waitFor();
  await page.click("#collection-history summary");
  await page.getByText("开始采集",{exact:true}).waitFor();
  phase="collection_interrupted";
  await page.clock.fastForward(60000);
  await cs.getByText("采集中断",{exact:true}).waitFor();
  assert.match(await page.locator(".dashboard-alerts").innerText(),/5 分钟未收到心跳/);
  assert(await page.locator("#collection-history").evaluate(el=>el.open));
  phase="collecting";
  await page.clock.fastForward(60000);
  await cs.getByText("采集中",{exact:true}).waitFor();
  assert.doesNotMatch(await page.locator("main").innerText(),/采集中断/);
  await page.click('[data-page="people"]');
  await page.locator(".directory").waitFor();
  await page.clock.fastForward(60000);
  assert.equal(polls,2);
});

test("combined overview merges signals, links directly to filtered queues and keeps expanded detail on refresh",async t=>{
  const {page,requests}=await site(t,"owner");
  assert.equal(await page.locator("nav button").count(),5);
  assert.equal(await page.locator(".subject-overview tbody tr").count(),4);
  assert.equal(await page.locator(".dashboard details[open]").count(),0);
  assert.match(await page.locator(".subject-overview").innerText(),/1041 \/ 1041（100%）/);
  assert.match(await page.locator(".subject-overview").innerText(),/\+840/);
  assert.doesNotMatch(await page.locator(".dashboard-alerts").innerText(),/今日语义匹配/);
  assert.equal(await page.locator("#observations tbody tr").count(),3);
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await page.click("#service-metrics > summary");
  const reload=page.waitForResponse(r=>r.url().endsWith("/runtime"));
  await page.click(".dashboard-head button");
  await reload;
  await page.locator(".dashboard-head button:enabled").waitFor();
  assert(await page.locator("#service-metrics").evaluate(el=>el.open));
  await page.click('.dashboard [data-page="mail-jobs"]');
  await page.locator(".pager").waitFor();
  assert.equal(await page.inputValue('[name="status"]'),"failed");
  assert(requests.some(r=>r.includes("/mail-jobs?status=failed")));
  await page.click('nav [data-page="overview"]');
  await page.click('.dashboard [data-page="tickets"]');
  await page.locator(".pager").waitFor();
  assert.equal(await page.inputValue('[name="status"]'),"open");
  assert(requests.some(r=>r.includes("/tickets?status=open")));
});

for(const missing of ["overview","runtime"]) {
  test("dashboard tolerates unavailable "+missing,async t=>{
    const {page}=await site(t,"owner",missing);
    await page.getByText(/暂时不可用，请稍后刷新/).waitFor();
    await page.getByText("学科数据概况",{exact:true}).waitFor();
    assert.equal(await page.locator("#service-metrics").count(),missing==="runtime"?0:1);
    assert.equal(await page.locator(".subject-overview").count(),1);
  });
}

test("renamed dashboard keeps vector coverage and moves summaries to maintenance",async t=>{
  const {page,requests}=await site(t,"owner");
  assert.deepEqual(await page.locator(".dashboard > details > summary").allTextContents(),
    ["系统性能 · 近 24 小时","AI 搜索运行统计 · 近 7 天","数据采集记录 · 最近 40 条","平台运营统计","系统监控明细"]);
  assert.deepEqual(await page.locator("#queues h2").allTextContents(),["反馈进度","邮件投递"]);
  await page.getByText("向量覆盖",{exact:true}).waitFor();
  await page.click('[data-page="maintenance"]');
  for(const [tab,total] of [["rankings","共 20 个手动更新任务"],["campus","共 1 所学校，2 个授权域名"]]){
    await page.click('[data-page="'+tab+'"]');
    await page.locator('#maintenance-summary').waitFor();
    assert(!requests.includes("/ops/v1/"+tab+"?summary=1"));
    await page.click("#maintenance-summary summary");
    await page.getByText(total).waitFor();
    assert.equal(await page.locator("#maintenance-summary button").count(),0);
  }
});

test("owner provisions through an explicit form and clears setup material after saving",async t=>{
  const {page,writes}=await site(t,"owner");
  await page.click('[data-page="people"]');
  await page.click('[data-page="accounts"]');
  await page.getByText("新增管理员",{exact:true}).click();
  const form=page.locator("#new-admin");
  await form.locator('[name="Target"]').fill("operator");
  await form.locator('[name="Value"]').selectOption("data");
  await form.locator('[name="Password"]').fill("example-pass-2026");
  await form.locator('[name="Confirm"]').fill("spelling mistake");
  await form.locator('[name="Reason"]').fill("new colleague");
  await form.locator('[name="Code"]').fill("123456");
  await form.locator("button").click();
  await form.getByText("两次输入的密码不一致。").waitFor();
  assert.equal(writes.length,0);
  await form.locator('[name="Confirm"]').fill("example-pass-2026");
  await form.locator("button").click();
  await form.getByText(/该管理账号已存在/).waitFor();
  await form.locator('[name="Target"]').fill("operator-2");
  await form.locator('[name="Code"]').fill("987654");
  await form.locator("button").click();
  await page.locator('#admin-setup').waitFor();
  assert.equal(writes.length,2);
  assert.equal(writes[1].csrf,"token");
  assert.deepEqual(writes[1].input,{Action:"create",Target:"operator-2",Value:"data",Password:"example-pass-2026",Code:"987654",Reason:"new colleague"});
  assert.equal(await page.locator('#admin-setup input').inputValue(),"A".repeat(32));
  assert.equal((await page.locator('#admin-setup pre').textContent()).split("\n").length,8);
  assert.equal(await page.locator('dialog input[type=password]').count(),0);
  await page.keyboard.press("Escape");
  await page.locator('#admin-setup').waitFor();
  await page.click("[data-setup-done]");
  await page.locator('dialog').waitFor({state:"hidden"});
  assert.equal(await page.locator("dialog").innerHTML(),"");
  await page.locator('[data-add-admin]').waitFor();
});
