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
  const item={appointment_id:"cs__x",name:"<img src=x>",school:"A",discipline_id:"cs",status:"conflict",missing:[]};
  await page.route("**/*",async r=>{
    const req=r.request(), url=new URL(req.url()), path=url.pathname;
    if(url.hostname!=="ops.test")return r.abort();
    if(path==="/"||/^\/(?:admin\.(?:js|css)|(?:maintenance|runtime)\.js)$/.test(path))
      return r.fulfill({path:join(__dirname,"public",path==="/"?"/index.html":path)});
    let json;
    if(path==="/ops/v1/session")json={Name:"alice",Role:role,CSRF:"token",Until:Date.now()/1000+60};
    else if(path==="/ops/v1/overview")json={tickets:[]};
    else if(path==="/ops/v1/runtime")json={services:[{service:"backend",requests:20,server_errors:1}],
      signals:[{metric:"app",amount:1,age_seconds:6}],matches:[],trend:[],mail:[],collection:[],generated_at:new Date().toISOString(),
      latest:[{discipline_id:"bio",phase:"invalid"}]};
    else if(path==="/ops/v1/quality")json={totals:[],schools:[],revisions:{conflict:1},alerts:[]};
    else if(path==="/ops/v1/rankings")json={releases:[],jobs:[]};
    else if(path==="/ops/v1/corrections")json=[{id:"tick",advisor_appointment_id:"cs__x",subject:"correction"}];
    else if(path==="/ops/v1/advisors"&&req.method()==="POST"){
      writes.push({input:req.postDataJSON(),csrf:req.headers()["x-csrf-token"]});
      json={ok:true};
    }else if(path==="/ops/v1/advisors"&&url.searchParams.get("id")==="cs__x"){
      json={item,fields:[{field:"name",state:"conflict",source:item.name,base:"Original",manual:"Manual",revision:1}],version:"snapshot",history:[]};
    }else if(path==="/ops/v1/advisors")json={items:[item],total:1};
    else return r.fulfill({status:404});
    return r.fulfill({json});
  });
  await page.goto("https://ops.test/");
  await page.getByText("反馈进度").waitFor();
  t.after(()=>assert.deepEqual(errors,[]));
  return {page,writes};
}

test("data role can review source drift from the dashboard or a feedback ticket",async t=>{
  const {page,writes}=await site(t,"data");
  await page.click('[data-page="maintenance"]');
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
  await page.click('[data-page="corrections"]');
  await page.click('[data-ticket="tick"]');
  await page.selectOption('select[name="Action"]',"release");
  await page.fill('[name="Reason"]',"restore");
  await page.fill('[name="Code"]',"654321");
  await page.click("#revision button");
  await page.locator("dialog").waitFor({state:"hidden"});
  assert.equal(writes[1].input.Ticket,"tick");
  assert.equal(writes[1].input.Action,"release");
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
});

test("operations role sees only ranking maintenance",async t=>{
  const {page}=await site(t,"ops");
  await page.click('[data-page="runtime"]');
  await page.getByText("bio · 校验失败").waitFor();
  await page.getByText(/服务端错误率达到/).waitFor();
  await page.click('[data-page="maintenance"]');
  await page.locator('[data-action="trigger-ranking"]').waitFor();
  assert.equal(await page.locator('[data-page="advisors"], [data-page="quality"]').count(),0);
});
