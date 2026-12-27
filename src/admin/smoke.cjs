// Run only against disposable local sites. No external mail or AI calls.
const assert = require("node:assert/strict");
const { chromium } = require("playwright-core");
const { test } = require("node:test");
const { randomBytes } = require("node:crypto");
const env = process.env;
const app = env.APP_PUBLIC_ORIGIN, admin = env.ADMIN_PUBLIC_ORIGIN;
const key = () => randomBytes(12).toString("hex");

test("TLS admin, mailbox confirmation, feedback isolation and reset", {skip:env.OPS_DISPOSABLE!=="1"}, async () => {
  for (const origin of [app,admin,env.TEST_MAILPIT_HTTP])
    assert.match(new URL(origin).hostname,/^(?:127\.0\.0\.1|(?:ops\.)?localhost)$/);
  const browser=await chromium.launch({executablePath:env.CHROME_BIN,headless:true});
  try {
    const ctx=await browser.newContext({ignoreHTTPSErrors:true});
    const user=await ctx.newPage(), ops=await ctx.newPage(), errors=[];
    for(const page of [user,ops]) {
      page.setDefaultTimeout(5000);
      page.on("pageerror",e=>errors.push(e.message));
    }
    // The disposable schema contains no real faculty.
    await user.route("**/api/v2/disciplines",r=>r.fulfill({json:{data:{releaseId:"test",items:[
      {id:"cs",name:"计算机",schools:{},fields:[],common:["school","semantic"],presets:{balanced:[55,15,10,10,10]}}
    ]}}}));
    await user.goto(app+"/#profile");
    const email=key()+"@campus.test",password=key()+"1!";
    const register=await user.evaluate(input=>window.jiaoliuApi.register(input),{email,password,captcha:env.TEST_REGISTER_CAPTCHA});
    assert(register.pending);
    async function mailLink(kind) {
      for(let i=0;i<50;i++) {
        const res=await fetch(env.TEST_MAILPIT_HTTP+"/api/v1/message/latest");
        if(res.ok) {
          const mail=await res.json();
          if(mail.To[0].Address===email&&mail.Text.includes("#"+kind+"/")) return mail.Text.trim().split("\n").at(-1);
        }
        await new Promise(r=>setTimeout(r,200));
      }
      throw Error("missing "+kind);
    }
    await user.goto(await mailLink("register-email"));
    await user.getByText("确认创建账户",{exact:true}).waitFor();
    assert.equal(user.url(),app+"/#mail-action");
    assert.equal(await user.evaluate(()=>window.jiaoliuApi.hasToken()),false);
    await user.getByText("确认创建账户",{exact:true}).click();
    await user.getByText("注册成功，请使用邮箱和密码登录。").waitFor();
    await user.evaluate(input=>window.jiaoliuApi.login(input),{email,password,captcha:env.TEST_LOGIN_CAPTCHA});
    assert.equal(await user.evaluate(async()=> (await window.jiaoliuApi.me()).aiQuotaTier),2);
    const ticket=await user.evaluate(()=>window.jiaoliuApi.submitFeedback({category:"suggestion",subject:"<img src=x>",body:"test"}));
    const response=await ops.goto(admin);
    assert.match(response.headers()["content-security-policy"],/img-src 'self';/);
    await ops.fill('[name="Name"]',env.TEST_OPERATOR);
    await ops.fill('[name="Password"]',env.TEST_OPERATOR_PASSWORD);
    await ops.fill('[name="Code"]',env.TEST_OPERATOR_CODE);
    await ops.getByText("登录",{exact:true}).click();
    await ops.getByText("学科数据概况").waitFor();
    assert((await ctx.cookies(admin)).some(c=>c.name==="__Host-admin"&&c.httpOnly&&c.secure));
    assert(!(await ctx.cookies(app)).some(c=>c.name==="__Host-admin"));
    await ops.click('[data-page="maintenance"]');
    await ops.click('[data-page="tickets"]');
    const act = action=>ops.click(`[data-target="${ticket.id}"][data-action="${action}"]`);
    await act("claim");
    await ops.click("dialog .primary");
    await ops.locator("dialog").waitFor({state:"hidden"});
    for(const action of ["note","reply"]) {
      await act("detail");
      await act(action);
      await ops.fill("textarea",action+"<script>alert(1)</script>");
      await ops.click("dialog .primary");
      await ops.locator("dialog").waitFor({state:"hidden"});
    }
    assert.equal(await ops.locator("header img").evaluate(img=>img.naturalWidth),32);
    assert.equal(await ops.locator("main img,dialog img").count(),0);
    const thread=await user.evaluate(id=>window.jiaoliuApi.feedback(id),ticket.id);
    assert.deepEqual(thread.items.map(x=>x.source),["user","support"]);
    await ops.click("[data-logout]");
    await ops.waitForSelector("#login");
    assert(!(await ctx.cookies(admin)).some(c=>c.name==="__Host-admin"));
    await user.evaluate(()=>window.jiaoliuApi.requestSessionReset());
    await user.goto(await mailLink("account-reset"));
    await user.fill('[name="newPassword"]',key()+"1!");
    await user.getByText("确认重置",{exact:true}).click();
    await user.getByText("密码已重置，请使用新密码登录。").waitFor();
    assert.equal(await user.evaluate(()=>window.jiaoliuApi.hasToken()),false);
    assert.deepEqual(errors,[]);
  } finally {await browser.close();}
});
