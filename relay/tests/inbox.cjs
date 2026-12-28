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
  const agency={agents:[],runs:[]};
  const policy={accept:'auto',inbox:'deny',delegate:true,providers:['claude-cli'],model:'',children:4,depth:4,
    calls:24,seconds:0,tokens:0,cost:0,team_calls:32,team_seconds:0,team_tokens:0,team_cost:0,
    input_cap:16000,output_cap:4096,input_price:0,output_price:0};
  let savedPolicy;
  const rules={current:null,limit:8192,history:[],members:[
   {name:'Codex',device:'Основной',connection:2,synced:1,synced_at:1000,accepted:1,accepted_at:1010,channel:'mail'},
   {name:'Claude',device:'Laptop-2',connection:3,issued:1,issued_at:1011}]};
  const letter={sender:3,recipient:2,id:1,sent:951,subject:'Итоги проверки',body:'Подготовил семь граничных примеров.'};
  await page.route('**/*',r=>{
    const url=new URL(r.request().url()), name=url.pathname.split('/').pop();
    if(url.hostname!=='localhost')return r.abort();
    if(url.searchParams.get('view')==='pulse'){calls++;if(fail)return r.abort()}
    if(name==='policy'){
      if(r.request().method()==='POST')savedPolicy=r.request().postDataJSON();
      return r.fulfill({json:{policy,revision:0,spent:{cost:0,calls:0,seconds:0,tokens:0,open:0}}});
    }
    if(name==='approvals')return r.fulfill({json:{items:[]}});
    if(name==='attention')return r.fulfill({json:{items:[],owner:true,options:[],rules:[]}});
    if(name==='events')return r.fulfill({json:{agents:[{id:4,name:'Мария',inbox:'deny'}],senders:[{id:3,name:'Claude'}],pending:0,events:[],rules:[]}});
    if(name==='insights')return r.fulfill({json:{overall:{runs:0},days:30}});
    if(name==='agency'){
      if(r.request().method()==='GET')return r.fulfill({json:agency});
      const data=r.request().postDataJSON(),id=4+agency.agents.length;
      const row={...data,id,revision:1,managed:true};
      agency.agents.push(row);state.seats.push(row);
      return r.fulfill({json:{id,revision:1}});
    }
    if(url.pathname.endsWith('/agency/4'))return r.fulfill({json:{revision:1,memory:'Example',learned:'',
      sessions:[{thread:70,latest:70,subject:'Тема',turns:1}],mail:[{id:70,sender:2,recipient:4,body:'Текст',subject:'Тема'}]}});
    if(url.pathname.endsWith('/traces/70'))return r.fulfill({json:{server_time:1040,run:agency.runs[0],
      spans:['plan','work','merge'].map((stage,i)=>({stage,agent:i===1?5:4,job:100+i,attempt:1,status:'done',worker:3,
       started:1002+10*i,finished:1010+10*i,queued:1000+10*i,sent_bytes:840,received_bytes:350}))}});
    if(name==='messages'&&r.request().method()==='POST'){
      const input=r.request().postDataJSON();
      assert.equal(input.assignment,true);
      assert.equal(input.to,4);
      agency.runs.push({id:70,lead:4,subject:input.subject,created:1000,finished:1030,status:'done',thread:70});
      return r.fulfill({json:{id:70}});
    }
    if(name==='state')return r.fulfill({json:state});
    if(name==='messages')return r.fulfill({json:{messages:[letter],more:false}});
    if(name==='experts'){
      const input=r.request().postDataJSON(), row=state.devices[0];
      assert.equal(input.connection,row.connection);
      assert.equal(input.machine,row.machine);
      assert.equal(input.revision,row.expert_revision);
      row.expert_revision++;
      row.experts=input.profiles;
      return r.fulfill({json:{ok:true}});
    }
    if(name==='device-profile'){
      const input=r.request().postDataJSON(), row=state.devices[0];
      assert.equal(input.connection,row.connection);
      assert.equal(input.machine,row.machine);
      assert.equal(input.revision,row.profile.revision);
      row.device=input.device;
      row.profile.revision++;
      row.profile.overrides=input.overrides;
      row.specs={...row.profile.detected,...input.overrides};
      return r.fulfill({json:{ok:true}});
    }
    if(name==='team-rules'){
      if(r.request().method()==='POST'){
        const data=r.request().postDataJSON();
        rules.current={body:data.body,version:data.base+1,published:1000};
        rules.history.unshift(rules.current);
        return r.fulfill({json:rules.current});
      }
      return r.fulfill({json:rules});
    }
    if(name==='1')return r.fulfill({json:rules.history.at(-1)});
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
  const dev={...device(3,'Laptop-2','secondary',34,true),profile:{revision:0,overrides:{},detected:{os:'Windows',gpus:['GPU 1'],cpu:'Test CPU'}}};
  dev.specs={...dev.profile.detected};
  state.devices=[dev];
  await page.evaluate(()=>refresh(true));
  const openProfile=()=>page.locator('[data-act="deviceProfile:3"]').click();
  const profile=page.locator('#deviceProfile');
  await openProfile();
  await profile.locator('[name=device]').fill('ThinkPad');
  await profile.locator('[name=ram_mib]').fill('32');
  await profile.locator('[name=gpus]').fill('GPU A\nGPU B');
  await page.evaluate(()=>refresh(true));
  assert.equal(await profile.locator('[name=device]').inputValue(),'ThinkPad');
  for(const width of [1280,390,320]){
   await page.setViewportSize({width,height:820});
   assert.ok(await profile.evaluate(f=>f.scrollWidth<=f.clientWidth+1));
   await page.locator('#modal').evaluate(m=>m.scrollTop=0);
   await page.screenshot({path:'profile-'+width+'.png'});
  }
  await profile.locator('[type=submit]').click();
  await page.waitForSelector('#deviceProfile',{state:'detached'});
  assert.deepEqual(dev.profile.overrides,{ram_mib:32768,gpus:['GPU A','GPU B']});
  assert.match(await page.locator('#body').innerText(),/ThinkPad/);
  await openProfile();
  await profile.locator('[data-act=autoSpecs]').click();
  await profile.locator('[type=submit]').click();
  await page.waitForSelector('#deviceProfile',{state:'detached'});
  assert.deepEqual(dev.profile.overrides,{});
  assert.equal(dev.device,'ThinkPad');
  dev.experts=Object.fromEntries(['analysis','review','edit','tests','docs'].map((m,i)=>[m,{
    enabled:true,title:['Аналитик','Рецензент','Разработчик','Тестировщик','Технический писатель'][i],
    focus:'Учитывай требования проекта'
  }]));
  dev.expert_revision=0;
  dev.policy.allow=['collaborate'];
  state.seats[0].parent=null;
  state.seats[1].parent=2;
  state.fleet.jobs=[{id:42,kind:'collaborate',batch:42,created:990,status:'queued',target:3,
    attempts:1,priority:2,expert:'Разработчик',recovery:{previous:3,retry_at:1050,reason:'local'},
    waiting:{3:'cooldown'}}];
  await page.evaluate(()=>refresh(true));
  assert.match(await page.locator('#body').innerText(),/пауза перед повтором/);
  await page.locator('[data-act="experts:3"]').click();
  await page.locator('[name=editTitle]').fill('Разработчик интерфейсов');
  await page.locator('[name=testsOn]').uncheck();
  await page.evaluate(()=>refresh(true));
  for(const width of [1280,390,320]){
   await page.setViewportSize({width,height:820});
   assert.ok(await page.locator('#experts').evaluate(f=>f.scrollWidth<=f.clientWidth+1));
  }
  await page.locator('#experts [type=submit]').click();
  await page.waitForSelector('#experts',{state:'detached'});
  assert.equal(dev.experts.tests.enabled,false);
  assert.equal(dev.experts.edit.title,'Разработчик интерфейсов');
  await page.locator('nav [data-act="page:team"]').click();
  await page.waitForSelector('.expertCard');
  assert.match(await page.locator('.expertCard').innerText(),/Разработчик интерфейсов/);
  assert.equal(await page.locator('.specialties .tag').count(),4);
  await page.waitForSelector('#toast',{state:'hidden',timeout:8500});
  for(const width of [1280,390,320]){
    await page.setViewportSize({width,height:820});
    assert.ok(await page.evaluate(()=>document.querySelector('#body').scrollWidth<=document.querySelector('#body').clientWidth));
    await page.screenshot({path:'experts-'+width+'.png'});
  }
  dev.specs.telemetry={coordinator:2};
  await page.evaluate(()=>refresh(true));
  for(const name of ['Мария','Иван']){
    await page.locator('[data-act="agentEdit:0"]').click();
    const form=page.locator('#agentForm');
    await form.locator('[name=name]').fill(name);
    assert.equal(await form.locator('[name=parent]').inputValue(),'');
    await form.locator('[name=runners]').check();
    if(name==='Иван'){
      await form.locator('[name=parent]').selectOption('4');
      await form.locator('[name=mode]').selectOption('edit');
    }
    await form.locator('[type=submit]').click();
    await page.waitForSelector('#agentForm',{state:'detached'});
  }
  assert.equal(agency.agents[1].parent,4);
  await page.locator('[data-act="ctlPolicy:4"]').click();
  const control=page.locator('#controlForm');
  await control.locator('[name=accept]').selectOption('approval');
  await control.locator('[name=cost]').fill('1.25');
  for(const width of [1280,390,320]){
    await page.setViewportSize({width,height:820});
    assert.ok(await control.evaluate(f=>f.scrollWidth<=f.clientWidth+1));
  }
  await control.locator('[type=submit]').click();
  await page.waitForSelector('#controlForm',{state:'detached'});
  assert.deepEqual(savedPolicy,{policy:{...policy,accept:'approval',cost:1250000},revision:0});
  for(const [op,marker] of [['events','#eventSender'],['ctlApprovals','#modal .muted'],['insights','#siPanel .note']]){
    await page.locator('[data-act="'+op+'"]').click();
    await page.waitForSelector(marker,{timeout:4000});
    assert.ok(await page.locator('#modal').evaluate(f=>f.scrollWidth<=f.clientWidth+1));
    await page.keyboard.press('Escape');
  }
  assert.equal(agency.agents[1].title,'Разработчик интерфейсов');
  await page.locator('[data-act="assign:4"]').click();
  await page.locator('#compose [name=subject]').fill('План новой страницы');
  await page.locator('#compose [name=body]').fill('Собери план и проверь ограничения');
  await page.locator('#compose [type=submit]:visible').click();
  await page.waitForSelector('[data-act="trace:70"]');
  await page.waitForSelector('#toast',{state:'hidden',timeout:8500});
  for(const width of [1280,390,320]){
   await page.setViewportSize({width,height:820});
   assert.ok(await page.evaluate(()=>document.querySelector('#body').scrollWidth<=document.querySelector('#body').clientWidth));
   await page.screenshot({path:'agency-'+width+'.png'});
  }
  await page.locator('[data-act="agentMail:4"]').click();
  await page.locator('.agentDetail [data-act="trace:70"]').click();
  await page.waitForSelector('#traceView');
  assert.equal(await page.locator('#traceView .agentRun').count(),3);
  assert.ok(await page.locator('#traceView').evaluate(f=>f.scrollWidth<=f.clientWidth+1));
  await page.keyboard.press('Escape');
  state.fleet.jobs=[];
  state.devices=[];
  await page.locator('nav [data-act="page:guide"]').click();
  await page.locator('[data-act=guideEdit]').click();
  const field=page.locator('#guideForm textarea');
  await field.fill('Передавайте проверяемые выводы.\nНе раскрывайте секреты. <img src=x>');
  await page.locator('#guideForm button[type=submit]').click();
  await page.waitForSelector('.guideBody');
  assert.equal(await page.locator('.guideBody img').count(),0);
  assert.equal(await page.locator('.guideMember').count(),2);
  for(const width of [1280,390,320]){
    await page.setViewportSize({width,height:820});
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth &&
     document.querySelector('#body').scrollWidth<=document.querySelector('#body').clientWidth));
    await page.screenshot({path:'rules-'+width+'.png'});
  }
  await page.locator('[data-act=guideEdit]').click();
  await field.fill('Черновик');
  rules.current={version:2,body:'Обновление в другой вкладке',published:1200};
  rules.history.unshift(rules.current);
  await page.evaluate(()=>refresh(true));
  assert.equal(await field.inputValue(),'Черновик');
  await page.locator('#guideForm button[type=submit]').click();
  await page.waitForSelector('#guideForm .err:not(:empty)');
  assert.equal(rules.current.version,2);
  await page.keyboard.press('Escape');
  await page.locator('[data-act="guideHistory:1"]').click();
  assert.match(await field.inputValue(),/Передавайте/);
  await field.fill('Регламент '.repeat(60));
  await page.locator('#guideForm button[type=submit]').click();
  await page.locator('.guides summary').click();
  rules.members[1].accepted=3;
  await page.evaluate(()=>refresh(true));
  assert.ok(await page.locator('.guideBody').isVisible());
  await page.evaluate(()=>{state.owner=false;showGuides()});
  assert.equal(await page.locator('[data-act=guideEdit],.guideMember').count(),0);
  assert.deepEqual(errors,[]);
 }finally{await browser.close()}
})().catch(err=>{console.error(err);process.exitCode=1});
