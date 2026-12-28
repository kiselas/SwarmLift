// npm install --no-save jsdom@26.1.0, then node tests/sessions.cjs from relay.
// DOM-only fixtures: no browser, desktop, network or real transcripts.
const {JSDOM}=require('jsdom');
const fs=require('node:fs');
const assert=require('node:assert/strict');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
async function exercise(owner){
 const dom=new JSDOM(fs.readFileSync('static/index.html','utf8'),{url:'https://localhost/agents/',runScripts:'outside-only'});
 const w=dom.window,d=w.document,$=sel=>d.querySelector(sel);
 w.TextEncoder=TextEncoder;
 const requests=[];
 const state={me:1,seats:[{id:1,name:'Owner'},{id:3,name:'Worker'}],device:'Test',owner,
  devices:[{connection:2,machine:'a'.repeat(32),approved:true,device:'Main',seat:1,policy:{submit:true,role:'primary'}},
   {connection:3,seat:3,device:'Laptop',machine:'c'.repeat(32),approved:true,policy:{role:'secondary'},
    specs:{telemetry:{coordinator:2,claude_ready:true}},availability:{collaborate:'ready'},
    experts:{review:{title:'Рецензент',enabled:true}}}],fleet:{jobs:[],can_submit:true}};
 const device={connection:3,device:'Laptop',machine:'c'.repeat(32),fresh:true,stamp:125,
  sessions:['active','sleeping','sleeping'].map((state,i)=>({state,ref:String(i).repeat(32),revision:'a'.repeat(32),
    project:'demo',title:'Dialog '+i+' <img src=x>',harness:'Claude Code',history:true,resume:true,updated:123}))};
 w.HTMLDialogElement.prototype.showModal=function(){this.open=true};
 w.HTMLDialogElement.prototype.close=function(){this.open=false;this.onclose?.()};
 w.setTimeout=f=>{setImmediate(f)};
 w.setInterval=()=>{};
 w.fetch=async (url,options)=>{
  if(url==='api/sessions/request'||url==='api/messages/run')requests.push(JSON.parse(options.body));
  const limits=[{device:'Laptop',connection:3,harness:'codex',online:true,report:{source:'rpc',stamp:100,
   windows:[{label:'codex',remaining:91,reset:5900,minutes:10080},{label:'old',remaining:11,reset:50}]}}];
  const result={'api/state':state,'api/sessions':{devices:[device],limits,now:120},'api/sessions/request':{tickets:['example']},
   'api/mail-log?before=999999999999999':{messages:[{id:91,sender:2,recipient:3,author:'Agent2',peer:'Agent3',sent:120}]},
   'api/messages/run':{id:92,job:15,queued:true},
   'api/sessions/history/example':{status:'done',page:{messages:[{role:'assistant',text:'Hi <script>bad</script>'}],before:0}}};
  return {ok:true,json:async()=>result[url]||{messages:[]}};
 };
 try{
  const code=[...d.scripts].map(x=>fs.readFileSync('static/'+x.getAttribute('src'),'utf8')).join('\n;\n');
  await w.eval(code+'\n;auth="test";state='+JSON.stringify(state)+';switchPage("inbox")');
  if(!owner){assert.equal($('[data-act="page:sessions"]'),null);return}
  $('[data-act="page:sessions"]').click();await tick();
  assert.equal(d.querySelectorAll('.sessionRow').length,3);
  assert.equal($('.sessionRow img'),null);
  assert.match($('#quotaPanel').textContent,/91%/);
  assert.equal(d.querySelectorAll('meter').length,1);
  $('#sessionMail').open=true;$('#sessionMail').ontoggle();await tick();
  assert.match($('#receiptList').textContent,/№91.*Чтение не подтверждено.*задание не привязано/);
  assert.equal($('#receiptList [data-act^="work"]'),null);
  $('[data-act="sessionFilter:sleeping"]').click();
  assert.equal(d.querySelectorAll('.sessionRow').length,2);
  for(const el of d.querySelectorAll('[data-pick]'))el.click();
  $('[data-act=sessionBatch]').click();
  $('[name=common]').value='Shared message';
  $('[name=msg1]').value='Override';
  $('#sessionForm button').click();await tick();
  assert.deepEqual(requests[0].items.map(x=>x.prompt),['Shared message','Override']);
  assert.equal(requests[0].kind,'resume');
  $('[data-act^="sessionHistory:"]').click();
  await tick();await tick();await tick();
  assert.equal(requests[1].kind,'history');
  assert.equal($('.sessionLog p').textContent,'Hi <script>bad</script>');
  assert.equal($('.sessionLog script'),null);
  $('dialog').close();
  $('[data-act="compose"]').click();await tick();
  const form=$('#compose');
  assert.ok($('#mailLaunch').hidden);
  form.elements.to.value='3';
  form.elements.to.dispatchEvent(new w.Event('change'));
  assert.equal($('#mailLaunch').hidden,false);
  form.elements.subject.value='Question';
  form.elements.body.value='Review text';
  $('#sendRun').click();await tick();await tick();
  assert.equal(requests.length,3);
  assert.equal(requests[2].mode,'review');
  assert.equal(requests[2].target,3);
  assert.equal(requests[2].machine,'c'.repeat(32));
  assert.equal(requests[2].body,'Review text');
  assert.equal($('dialog').open,false);
 }finally{w.close()}
}
(async()=>{await exercise(false);await exercise(true);console.log('Sessions UI ok')})().catch(err=>{console.error(err);process.exitCode=1});
