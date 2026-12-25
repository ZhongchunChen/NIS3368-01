// Browser contract tests with a local synthetic API, never a production origin.
const assert = require("node:assert/strict");
const {test} = require("node:test");
const {join} = require("node:path");
const {chromium} = require("playwright-core");

async function site(t,role) {
  const browser = await chromium.launch({executablePath:process.env.CHROME_BIN,headless:true});
  t.after(()=>browser.close());
  const page=await browser.newPage({viewport:{width:390,height:844}});
  const errors=[],writes=[];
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
    let json;
    if(path==="/ops/v1/session")json={Name:"alice",Role:role,CSRF:"token",Until:Date.now()/1000+60};
    else if(path==="/ops/v1/overview")json={tickets:[]};
    else if(path==="/ops/v1/runtime")json={services:[{service:"backend",requests:20,server_errors:1}],
      signals:[{metric:"app",amount:1,age_seconds:6}],matches:[],trend:[],mail:[],collection:[],generated_at:new Date().toISOString(),
      latest:[{discipline_id:"bio",phase:"invalid"}]};
    else if(path==="/ops/v1/quality")json={
      overall:{active_disciplines:1,total_appointments:12,score:86.5,grade:"B",critical_alerts:0,warning_alerts:1,info_alerts:0},
      scores:[{discipline_id:"cs",day:"2026-12-24",total:12,score:86.5,grade:"B",raw_completeness:75,governed_completeness:82,timeliness:100,uniqueness:91.7,consistency:90,continuity:85}],
      totals:[{discipline_id:"cs",day:"2026-12-24",total:12,previous:12,titles:12,governed_titles:12,profiles:10,governed_profiles:11,research:9,governed_research:11,portraits:8,governed_portraits:9,papers:11}],
      schools:[],
      revisions:{conflict:1},
      alerts:[{discipline_id:"cs",school:"mit",issue:"low_profiles",severity:"warning",dimension:"completeness",affected:2,samples:["cs__a","cs__b"]}]
    };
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
  await page.getByText("反馈进度").waitFor();
  t.after(()=>assert.deepEqual(errors,[]));
  return {page,writes};
}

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
  await page.click('[data-page="runtime"]');
  await page.getByText("bio · 校验失败").waitFor();
  await page.getByText(/服务端错误率达到/).waitFor();
  await page.click('[data-page="maintenance"]');
  await page.locator('[data-action="trigger-ranking"]').waitFor();
  assert.equal(await page.locator('[data-page="advisors"], [data-page="quality"]').count(),0);
  assert.equal(await page.locator('[data-page="campus"]').count(),1);
});
