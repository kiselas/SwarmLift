// No real account, mail, browser profile or network requests.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const path=require('node:path');
(async()=>{
 const executablePath=process.env.CHROMIUM_PATH;
 const browser=await chromium.launch(executablePath?{executablePath,headless:true}:{channel:'chrome',headless:true});
 try {
  const page=await browser.newPage({viewport:{width:1280,height:820}});
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  let fail=false, calls=0;
  const device=(seat,device,role,cpu,agent)=>({seat,device,connection:seat,machine:String(seat),approved:true,
   availability:{[agent?'collaborate':'inventory']:'ready'},updated:990,policy:{role},
   specs:{telemetry:{fresh:true,coordinator:agent?2:0,claude_ready:agent,
    load:{cpu_pct:cpu,gpu_pct:0,ram_pct:41,power:'ac',battery_pct:93}}}});
  const state={me:2,owner:true,device:'Основной',unread:1,server_time:1000,
    seats:[{id:2,name:'Codex'},{id:3,name:'Claude'}],
    devices:[device(2,'Рабочий ноутбук','primary',21,false),device(3,'Laptop-2','secondary',34,true)],
    fleet:{paused:false,jobs:[{id:34,machine:'3',status:'running',kind:'collaborate'},{id:35,status:'queued'}]}};
  const letter={sender:3,recipient:2,id:1,sent:951,subject:'Итоги проверки',body:'Подготовил семь граничных примеров.'};
  await page.route('**/*',r=>{
    const url=new URL(r.request().url()), name=url.pathname.split('/').pop();
    if(url.hostname!=='localhost')return r.abort();
    if(url.searchParams.get('view')==='pulse'){calls++;if(fail)return r.abort()}
    if(name==='state')return r.fulfill({json:state});
    if(name==='messages')return r.fulfill({json:{messages:[letter],more:false}});
    if(name==='logout')return r.fulfill({json:{ok:true}});
    return r.fulfill({path:path.resolve('static',name||'index.html')});
  });
  await page.goto('http://localhost/agents/');
  assert.equal(await page.locator('#pulse').count(),0);
  await page.locator('[name=token]').fill('sl_'+'a'.repeat(43));
  await page.locator('#login button').click();
  await page.waitForSelector('.pulseCard');
  assert.match(await page.locator('#pulse').innerText(),/№34/);
  assert.equal(await page.locator('.pulseCard').count(),2);
  for(const width of [1280,390,320]){
    await page.setViewportSize({width,height:820});
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth &&
     document.querySelector('#pulse').getBoundingClientRect().right<=innerWidth+1 &&
     document.querySelector('.list').getBoundingClientRect().height>160));
    if(width<500)assert.ok(await page.locator('.pulseCards').evaluate(el=>el.scrollWidth===el.clientWidth));
    await page.screenshot({path:'inbox-'+width+'.png'});
  }
  await page.locator('[data-act=compose]').click();
  await page.locator('[name=body]').fill('Черновик');
  state.devices[1].specs.telemetry.fresh=false;
  state.devices[1].device='<img src=x onerror=alert()>';
  state.fleet.jobs=[];
  const refresh=()=>page.evaluate(()=>syncPulse());
  await page.waitForFunction(()=>document.querySelector('#pulse').innerText.includes('устарели'),null,{timeout:10000});
  assert.equal(await page.locator('#pulse img').count(),0);
  assert.doesNotMatch(await page.locator('#pulse').innerText(),/34%/);
  assert.equal(await page.locator('[name=body]').inputValue(),'Черновик');
  await page.keyboard.press('Escape');
  fail=true;await refresh();
  assert.match(await page.locator('#counts').innerText(),/Нет связи/);
  fail=false;state.devices.push({...state.devices[0],seat:3});await refresh();
  assert.equal(await page.locator('.pulseCard').count(),2);
  state.devices=[];await refresh();
  assert.match(await page.locator('#counts').innerText(),/Подключить/);
  await page.locator('.pulseTop').click();
  await page.waitForSelector('.fleetTop');
  const before=calls;await refresh();
  assert.equal(calls,before);
  assert.deepEqual(errors,[]);
 }finally{await browser.close()}
})().catch(err=>{console.error(err);process.exitCode=1});
