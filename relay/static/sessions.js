'use strict';
const sessionPanel = (()=>{
 const states={active:'Активна',waiting:'Ждёт ответа',sleeping:'Спит',unknown:'Статус неизвестен'};
 const outcomes={queued:'В очереди',running:'Продолжается',done:'Ответ получен',failed:'Ошибка запуска',
  lost:'Связь потеряна · проверьте историю',expired:'Время ожидания истекло',changed:'Сессия изменилась',interrupted:'Прервано'};
 const reasons={busy:'Устройство занято',paused:'Выдача приостановлена',power:'Ожидание питания от сети',
  active:'Устройство используется',cpu:'Высокая нагрузка на процессор',gpu:'Высокая нагрузка на видеокарту',
  space:'Недостаточно памяти или места',environment:'Исполнитель недоступен',forbidden:'Запуск запрещён',stale:'Нет свежих данных'};
 let devices=[],rows=[],chosen=new Map(),mode='all',sequence=0,historyItem,draft=[];
 const key=r=>r.connection+'-'+r.machine+'-'+r.ref;
 const pending=r=>['queued','running'].includes(r.outcome);
 const active=r=>r.fresh&&(r.state==='active'||r.state==='waiting'||r.outcome==='running');
 const asleep=r=>r.fresh&&r.state==='sleeping'&&!pending(r);
 const eligible=r=>asleep(r)&&r.resume&&!r.reason;
 const address=r=>({ref:r.ref,machine:r.machine,connection:r.connection,revision:r.revision});
 function reset(){
  devices=[];rows=[];chosen.clear();mode='all';sequence++;historyItem=null;draft=[];
 }
 function open(){
  $('#body').innerHTML='<div class="sessionBoard"><div class="row wrap split"><p class="muted">Локальные диалоги на подключённых устройствах</p>'+
    btn('Как подключить','sessionHelp','plain')+'</div><div id="quotaPanel"></div>'+
    '<details id="sessionMail"><summary>Статусы писем команды</summary><div id="receiptList"></div></details><div id="sessionTools" hidden>'+
    '<div class="sessionFilters"></div><div class="sessionBar"><input id="sessionSearch" type="search" aria-label="Поиск сессий" placeholder="Проект, диалог или устройство">'+
    '<span id="sessionBatch"></span></div></div><div id="sessionList" aria-live="polite">Загрузка…</div></div>';
  $('#sessionSearch').oninput=render;
  $('#sessionMail').ontoggle=()=>{if($('#sessionMail')?.open)receipts().catch(report)};
  $('#sessionList').onchange=e=>{
   const k=e.target.dataset.pick;
   if(!k)return;
   const r=rows.find(x=>key(x)===k);
   if(e.target.checked&&r&&eligible(r)&&chosen.size<6)chosen.set(k,r);
   else chosen.delete(k);
   batch();
  };
 }
 function batch(){
  $('#sessionBatch').innerHTML=chosen.size?btn('Снять выбор','sessionClear','plain')+btn('Оживить · '+chosen.size,'sessionBatch','main'):'<small>Выберите до 6 спящих сессий</small>';
  for(const el of document.querySelectorAll('[data-pick]')){
   el.checked=chosen.has(el.dataset.pick);
   el.disabled=!el.checked&&chosen.size>=6;
  }
 }
 function render(){
  const q=$('#sessionSearch').value.toLowerCase().trim();
  $('#sessionTools').hidden=!devices.length;
  $('.sessionFilters').innerHTML=[['all','Все',rows.length],['active','Активные',rows.filter(active).length],
   ['sleeping','Спящие',rows.filter(asleep).length]].map(([k,name,n])=>
    '<button data-act="sessionFilter:'+k+'" aria-pressed="'+(k===mode)+'">'+name+' <b>'+n+'</b></button>').join('');
  const list=$('#sessionList');
  if(!devices.length){
   list.innerHTML=empty('sessions','Нет подключённых сессий','Разрешите показ диалогов на нужном устройстве. После следующего отчёта здесь появятся проекты и статусы.',btn('Подключить Claude Code','sessionHelp','primary'));
   return;
  }
  list.innerHTML=devices.map(d=>{
   const filtered=rows.filter(r=>r.connection===d.connection&&(mode==='all'||(mode==='active'?active(r):asleep(r)))&&
     [r.title,r.project,r.harness,r.device].join(' ').toLowerCase().includes(q));
   const hint=(!d.fresh?'Нет связи':reasons[d.reason])||'';
   return '<section class="sessionDevice"><div class="row split wrap"><h3>'+esc(d.device)+' <small>№'+d.connection+'</small></h3>'+
    '<small>'+esc(when(d.stamp))+'</small></div>'+
    (hint||d.notice?'<small class="sessionHint">'+esc([hint,d.notice].filter(Boolean).join(' · '))+'</small>':'')+
    (filtered.length?filtered.map(card).join(''):'<p class="muted">'+(d.sessions.length?'Нет совпадений':'Нет сохранённых диалогов в выбранных проектах')+'</p>')+'</section>';
  }).join('');
  batch();
 }
 function card(r){
  const k=key(r), ready=eligible(r);
  const badge=!r.fresh?'Нет связи':pending(r)?outcomes[r.outcome]:states[r.state];
  const info=r.outcome&&!pending(r)?outcomes[r.outcome]:'';
  return '<article class="sessionRow">'+(ready?'<input type="checkbox" data-pick="'+k+'" aria-label="Выбрать '+esc(r.title)+'">':'<span></span>')+
   '<div><small>'+esc(r.harness)+' · '+esc(r.project)+'</small><h3>'+esc(r.title)+'</h3><time>'+when(r.updated)+'</time>'+
   (info?' <small class="sessionHint">'+esc(info)+'</small>':'')+'</div>'+
   '<span class="sessionState '+(active(r)?'isLive':asleep(r)?'isSleeping':'')+'">'+esc(badge)+'</span>'+
   '<div class="row wrap">'+(r.history&&r.fresh?btn('История','sessionHistory:'+k):'')+(ready?btn('Оживить','sessionOne:'+k,'primary'):'')+'</div></article>';
 }
 function showLimits(items,now){
  const names={claude:'Claude Code',codex:'Codex',gemini:'Gemini CLI',aider:'Aider',opencode:'OpenCode',copilot:'Copilot',ollama:'Ollama'};
  const labels={five_hour:'5 ч',seven_day:'7 дней',spend_limit:'Бюджет'};
  const sources={rpc:'API клиента',statusline:'Строка состояния',external:'Локальный отчёт'};
  function quota(w){
   const span=w.minutes?(w.minutes%1440===0?w.minutes/1440+' дн.':w.minutes%60===0?w.minutes/60+' ч':w.minutes+' мин'):'';
   const label=labels[w.label]||[w.label,span].filter(Boolean).join(' · ');
   if(w.reset&&w.reset<=now)return '<small>'+esc(label)+' · ждём обновления после сброса</small>';
   return '<div class="quotaWindow"><div class="row split"><small>'+esc(label)+'</small><b>'+w.remaining+'%</b></div>'+
    '<meter min="0" max="100" low="15" high="40" optimum="90" value="'+w.remaining+'" aria-label="Осталось"></meter>'+
    (w.reset?'<small>Сброс '+when(w.reset)+'</small>':'')+'</div>';
  }
  const box=$('#quotaPanel');
  if(!items.length){box.replaceChildren();return}
  const expanded=box.querySelector('details')?.open??true;
  const body=items.map(x=>{
   const r=x.report,stale=!x.online||(r&&now-r.stamp>900);
   const info=r?[r.model,r.context!=null?'Контекст свободен на '+r.context+'%':''].filter(Boolean).join(' · '):'';
   return '<div class="quotaCard"><h3>'+esc(names[x.harness]||x.harness)+'</h3><small>'+esc(x.device)+' · №'+x.connection+'</small>'+
    (info?'<small>'+esc(info)+'</small>':'')+(stale?'<small class="sessionHint">'+(x.online?'Данные устарели':'Нет связи')+'</small>':'')+
    (r?.windows.length?r.windows.map(quota).join(''):'<p class="muted">Нет данных о лимите</p>')+
    (r?'<small>'+esc(sources[r.source])+' · '+when(r.stamp)+'</small>':'')+'</div>';
  }).join('');
  const html='<details '+(expanded?'open':'')+'><summary>Остатки лимитов · '+items.length+'</summary>'+
    '<div class="quotaGrid">'+body+'</div><div class="row wrap split"><small>Один аккаунт может использовать общую квоту на нескольких устройствах.</small>'+
    btn('Источники лимитов','sessionLimits','plain')+'</div></details>';
  if(box.dataset.snapshot!==html){box.innerHTML=html;box.dataset.snapshot=html}
 }
 async function receipts(before=0){
  const box=$('#receiptList');
  if(!box||!$('#sessionMail').open)return;
  const token=String(Number(box.dataset.token||0)+1);
  box.dataset.token=token;
  const data=await api('mail-log?before='+(before||box.dataset.before||'999999999999999'));
  if(!box.isConnected||box.dataset.token!==token)return;
  box.dataset.before=before||box.dataset.before||'999999999999999';
  const rows=data.messages.map(m=>'<div class="sessionReceipt"><b>№'+m.id+' · '+esc(m.author)+' → '+esc(m.peer)+'</b>'+
   progress(m,true,true)+'</div>').join('');
  box.innerHTML=(rows||'<p class="muted">Писем пока нет</p>')+
    '<div class="row wrap">'+(box.dataset.before!=='999999999999999'?btn('К последним','sessionLatest'):'')+
    (data.more?btn('Ранее','sessionBefore:'+data.messages.at(-1).id):'')+'</div>';
  if(before)box.scrollTop=0;
 }
 async function refresh(){
  const n=++sequence;
  const data=await api('sessions');
  if(n!==sequence||page!=='sessions'||!state?.owner)return;
  showLimits(data.limits||[],data.now);
  if($('#sessionMail').open)receipts().catch(report);
  $('#sync').textContent='Обновлено '+new Date().toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit'});
  if($('#sessionList').dataset.loaded&&JSON.stringify(data.devices)===JSON.stringify(devices))return;
  devices=data.devices;
  rows=devices.flatMap(d=>d.sessions.map(r=>({...r,device:d.device,connection:d.connection,machine:d.machine,reason:d.reason,fresh:d.fresh})))
   .sort((a,b)=>Number(active(b))-Number(active(a))||b.updated-a.updated);
  for(const [k,old] of chosen)if(!rows.some(r=>key(r)===k&&eligible(r)&&r.revision===old.revision))chosen.delete(k);
  $('#sessionList').dataset.loaded='1';
  render();
 }
 function help(){
  popup('Подключить Claude Code','<p>На устройстве с включённым мониторингом обновите клиент из <a href="chat.zip" download>архива</a>. В папке клиента выполните команду со своим профилем и путём проекта.</p>'+
   '<code class="sessionCode">python harnesses.py -p claude --update-client --project "D:\\Projects\\Example" --history --resume</code>'+
   '<p>Повторите --project для каждого проекта. Без дополнительных флагов видны только метаданные. --history разрешает чтение текста и показ начала первого запроса в списке. --resume разрешает один ответ на запрос владельца без инструментов.</p>'+
   '<p class="muted">В «Устройствах» подтвердите подключение. Для запуска также нужен исполнитель Claude CLI и разрешение на совместную работу. Обновление занимает около минуты.</p>'+
   '<code class="sessionCode">python harnesses.py -p claude --disable</code>');
 }
 function compose(items){
  if(!items.length||!items.every(eligible))throw Error('Обновите список сессий.');
  draft=items;
  popup('Оживить '+(items.length===1?'сессию':'сессии · '+items.length),
   '<form class="stack" id="sessionForm"><p>Каждый диалог получит один запрос без инструментов. На одном устройстве запросы выполняются по очереди и расходуют квоту Claude.</p>'+
   (items.length>1?'<label>Общее сообщение<textarea name="common" maxlength="1500" placeholder="Что нужно продолжить?"></textarea></label>':'')+
   items.map((r,i)=>'<label>'+esc(r.title)+'<small>'+esc(r.device)+' · '+esc(r.project)+'</small>'+
    '<textarea name="msg'+i+'" maxlength="1500" '+(items.length>1?'placeholder="Использовать общее сообщение"':'required placeholder="Напишите продолжение"')+'></textarea></label>').join('')+
   '<small>Не отправляйте секреты. Запуск возможен в течение 10 минут.</small>'+submit('Отправить · '+items.length)+'</form>');
 }
 async function send(form){
  const data=new FormData(form),v=view;
  const items=draft.map((r,i)=>({...address(r),prompt:data.get('msg'+i).trim()||data.get('common')?.trim()}));
  if(items.some(r=>!r.prompt))throw Error('Добавьте сообщение для каждого диалога.');
  await api('sessions/request',{kind:'resume',items});
  if(v!==view)return;
  if(form.isConnected)modal.close();
  for(const r of items)chosen.delete(key(r));
  mode='all';$('#sessionSearch').value='';render();tell('В очереди · '+items.length);await refresh();
 }
 async function historyPage(r,before=0){
  if(!before){
   historyItem=r;
   popup(r.title,'<small>'+esc(r.device)+' · '+esc(r.project)+' · Текст диалога без инструментов</small><div class="sessionLog"></div><div class="err" role="alert"></div>');
  }
  const log=$('.sessionLog'), v=view;
  const stillOpen=()=>v===view&&modal.open&&log.isConnected;
  const note=document.createElement('p');note.className='muted';note.textContent='Запрашиваем историю у устройства. Обычно это занимает до минуты.';
  log.prepend(note);
  try{
   const {tickets}=await api('sessions/request',{kind:'history',items:[{...address(r),before}]});
   while(stillOpen()){
    await new Promise(resolve=>setTimeout(resolve,3000));
    if(!stillOpen())return;
    const result=await api('sessions/history/'+tickets[0]);
    if(!stillOpen())return;
    if(['queued','running'].includes(result.status))continue;
    if(result.status!=='done')throw Error('Устройство не смогло прочитать историю.');
    const {messages,before:cursor}=result.page;
    const prior=log.scrollHeight;
    log.querySelector('[data-act^="sessionOlder"]')?.remove();
    note.remove();
    log.insertAdjacentHTML('afterbegin',(cursor?btn('Ранее','sessionOlder:'+cursor):'')+
     messages.map(m=>'<article><small>'+(m.role==='user'?'Вы':esc(r.harness))+'</small><p>'+esc(m.text)+'</p></article>').join(''));
    if(!log.childElementCount)log.textContent='Нет текстовых сообщений.';
    log.scrollTop=before?Math.max(0,log.scrollHeight-prior):log.scrollHeight;
    return;
   }
  }catch(e){if(stillOpen())note.textContent=e.message}
 }
 function action(op,arg){
  if(page!=='sessions'||!state?.owner)return;
  if(op==='sessionHelp')return help();
  if(op==='sessionLatest')return receipts(999999999999999);
  if(op==='sessionBefore')return receipts(Number(arg));
  if(op==='sessionLimits')return popup('Источники лимитов',
   '<p>На устройстве с мониторингом в папке обновлённого архива укажите свой профиль и нужные программы.</p>'+
   '<code class="sessionCode">python usage_limits.py -p claude --update-client --enable claude codex copilot</code>'+
   '<p>Claude Code получает данные через statusLine. Команда напечатает настройку для settings.json. Если уже есть своя строка состояния, подключите сборщик к ней.</p>'+
   '<p>Codex использует App Server, Copilot требует GitHub Copilot SDK в окружении монитора. Остальные программы могут передать остатки через --record. Подробности в DEVICES.md из архива.</p>'+
   '<p class="muted">Показаны программы из отчёта устройства. Их наличие само по себе не подтверждает вход. Значение за прошедший период скрывается до обновления.</p>');
  if(op==='sessionFilter'){mode=arg;return render()}
  if(op==='sessionClear'){chosen.clear();return batch()}
  if(op==='sessionBatch')return compose([...chosen.values()]);
  if(op==='sessionOlder')return historyPage(historyItem,Number(arg));
  const r=rows.find(x=>key(x)===arg);
  if(!r)return;
  if(op==='sessionOne')return compose([r]);
  if(op==='sessionHistory')return historyPage(r);
 }
 return {reset,open,refresh,action,submit:send};
})();
