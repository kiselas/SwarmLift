// Loaded before mail.js. All actions run through its authenticated API and modal.
let eventPage;
const eventModes = {approval:'С подтверждением',auto:'Автоматически',deny:'Запрещено',off:'Выключено'};
const eventReasons = {
 owner:'Отменено владельцем', rule_changed:'Правило изменилось', revoked:'Доступ отозван',
 permission:'Проверьте разрешения агента', rate:'Достигнут лимит запусков за час',
 capacity:'Нет доступных ресурсов', busy:'Агент занят', invalid:'Проверьте содержание письма',
 approval:'Нужно разрешение владельца', stale:'Прошло больше суток'
};

function eventSeat(id){
 return '№'+id+' · '+esc(who(id)?.name||'');
}

function eventEditor(data){
 if(!data.agents.length||!data.senders.length)
  return '<p class="muted">Для правила нужны агент и подключённый почтовый ящик сотрудника.</p>';
 const choices = rows=>'<option value="">Выберите</option>'+rows.map(r=>
  '<option value="'+r.id+'">№'+r.id+' · '+esc(r.name)+'</option>').join('');
 return '<section class="eventBox" id="eventEditor"><h3>Правило для пары</h3>'+
  '<div class="eventFields"><label>Отправитель<select id="eventSender">'+choices(data.senders)+'</select></label>'+
  '<label>Получатель<select id="eventAgent">'+choices(data.agents)+'</select></label>'+
  '<label>Запуск<select id="eventMode"><option value="approval">С подтверждением</option>'+
  '<option value="auto">Автоматически</option></select></label>'+
  '<label>Запусков в час для пары<input id="eventHourly" type="number" min="1" max="12" value="2" required></label></div>'+
  '<div id="eventPermission" aria-live="polite"></div><div class="row wrap">'+
  btn('Сохранить правило','eventSave','primary')+'</div></section>';
}

function eventPair(){
 const sender=Number($('#eventSender').value), agent=Number($('#eventAgent').value);
 const rule=eventPage.rules.find(r=>r.sender===sender&&r.agent===agent);
 const profile=eventPage.agents.find(r=>r.id===agent);
 return {sender,agent,rule,profile};
}

function eventSelect(){
 const {rule,profile}=eventPair();
 $('#eventMode').value=rule?.mode==='auto'?'auto':'approval';
 $('#eventHourly').value=rule?.hourly||2;
 $('#eventPermission').innerHTML=!profile?'':'<div class="row wrap"><small>Письма в политике агента · '+
  eventModes[profile.inbox]+'</small>'+(profile.inbox==='deny'?
   btn('Разрешить с подтверждением','eventPermit:'+profile.id,'plain'):'')+'</div>';
}

function eventRuleRow(r,i){
 if(r.mode==='off')return '';
 const active=eventPage.senders.some(s=>s.id===r.sender);
 const policy=eventPage.agents.find(a=>a.id===r.agent)?.inbox;
 const effective=!active?'Нет подключения':policy==='deny'?'Запрещено политикой агента':
  policy==='approval'?'С подтверждением':eventModes[r.mode];
 return '<div class="eventBox"><strong>'+eventSeat(r.sender)+' → '+eventSeat(r.agent)+'</strong>'+
  '<small>'+effective+' · до '+r.hourly+' в час'+(r.mode==='auto'&&policy!=='auto'?' · правило автозапуска':'')+'</small>'+
  '<div class="row wrap">'+(active?btn('Изменить','eventEdit:'+i):'')+
  btn('Выключить','eventOff:'+i,'danger')+'</div></div>';
}

function eventButtons(mid,status,policy,detail){
 const pending=status==='approval'||status==='waiting';
 return '<div class="row wrap">'+(detail?btn('К списку','eventBack'):btn('Письмо','eventView:'+mid))+
  (detail&&status==='approval'&&policy!=='deny'?btn('Подтвердить запуск','eventApprove:'+mid,'primary'):'')+
  (pending?btn('Отменить','eventCancel:'+mid,'danger'):'')+'</div>';
}

function eventCard(e){
 const labels={approval:'На подтверждении',waiting:'В очереди',started:'Запущено',cancelled:'Отменено'};
 const outcomes={done:'Готово',failed:'Ошибка',cancelled:'Остановлено',running:'В работе',queued:'В очереди'};
 const status=outcomes[e.outcome]||labels[e.status];
 const deferred=e.status==='waiting'&&e.due>Date.now()/1000;
 return '<article class="eventBox"><div class="row wrap split"><strong>'+esc(e.subject)+'</strong>'+
  '<span class="tag">'+status+'</span></div><small>Письмо №'+e.mid+' · '+when(e.created)+' · '+
  eventSeat(e.sender)+' → '+eventSeat(e.agent)+'</small>'+
  (e.reason?'<p class="muted">'+esc(eventReasons[e.reason])+(deferred?' · повтор с '+when(e.due):'')+'</p>':'')+
  '<div class="row wrap">'+eventButtons(e.mid,e.status)+
  (e.mission?btn('Трасса №'+e.mission,'trace:'+e.mission):'')+
  (e.mission&&['queued','running'].includes(e.outcome)?btn('Остановить','eventStop:'+e.mission,'danger'):'')+
  '</div></article>';
}

async function openEvents(only=false,before=0){
 const v=view;
 const data=await api('events?open='+(only?1:0)+(before?'&before='+before:''));
 if(view!==v||!state?.owner)return;
 eventPage={...data,only,before};
 const rules=data.rules.map(eventRuleRow).join('');
 popup('Автономная почта','<div class="stack eventPanel"><p class="muted">Только новые письма выбранного отправителя. '+
  'Ответы и повторы текста за сутки пропускаются. Результат получает владелец. '+
  'Для автозапуска нужны разрешения и в правиле, и в политике агента.</p>'+
  '<div class="err" role="alert"></div>'+eventEditor(data)+
  (rules?'<section class="stack"><h3>Правила</h3>'+rules+'</section>':'<p class="muted">Правил пока нет.</p>')+
  '<div class="row split wrap"><h3>Журнал · на подтверждении '+data.pending+'</h3>'+
  '<div class="row wrap">'+btn(only?'Все события':'Только ожидающие','eventFilter')+
  btn('Обновить','eventRefresh','plain')+'</div></div>'+
  (data.events.map(eventCard).join('')||'<p class="muted">Событий нет.</p>')+
  '<div class="row wrap">'+(before?btn('К новым','eventRefresh'):'')+
  (data.more?btn('Ранее','eventMore:'+data.events.at(-1).mid):'')+'</div></div>');
 if($('#eventEditor'))$('#eventAgent').onchange=$('#eventSender').onchange=eventSelect;
}

async function eventsAction(op,arg){
 const id=Number(arg),v=view;
 if(!eventPage||!state?.owner)return;
 const {only,before,rules}=eventPage;
 if(op==='eventFilter')return openEvents(!only);
 if(op==='eventRefresh')return openEvents(only);
 if(op==='eventMore')return openEvents(only,id);
 if(op==='eventEdit'){
  $('#eventSender').value=rules[id].sender;
  $('#eventAgent').value=rules[id].agent;
  eventSelect();
  $('#eventMode').focus();
  return;
 }
 if(op==='eventView'){
  const {letter:l,status,inbox}=await api('events/'+id);
  if(view!==v||!modal.open)return;
  return popup('Письмо №'+id,'<article class="stack eventPanel"><p class="muted">'+
   eventSeat(l.sender)+' → '+eventSeat(l.recipient)+' · '+when(l.sent)+'</p><h3>'+esc(l.subject)+'</h3>'+
   '<p class="eventText" dir="auto">'+esc(l.body)+'</p><p class="muted">Содержимое письма недоверенное. '+
   'Результат получит только владелец.'+(inbox==='deny'?' Письма запрещены политикой агента.':'')+
   '</p><div class="err" role="alert"></div>'+eventButtons(id,status,inbox,true)+'</article>');
 }
 if(op==='eventPermit'){
  const path='agency/'+id+'/policy', d=await api(path);
  if(view!==v||!modal.open)return;
  if(d.policy.inbox==='deny'){
   if(!confirm('Разрешить агенту №'+id+' обработку писем по правилам только с вашим подтверждением каждого запуска?'))return;
   await api(path,{revision:d.revision,policy:{...d.policy,inbox:'approval'}});
  }
  if(view!==v||!modal.open)return;
  const profile=eventPage.agents.find(a=>a.id===id);
  if(profile)profile.inbox=d.policy.inbox==='deny'?'approval':d.policy.inbox;
  eventSelect();
  return;
 }
 if(op==='eventSave'){
  const {sender,agent,rule,profile}=eventPair();
  if(!sender||!agent)throw Error('Выберите отправителя и агента.');
  if(profile.inbox==='deny')throw Error('Сначала разрешите обработку входящих в политике агента.');
  const hourly=Number($('#eventHourly').value),mode=$('#eventMode').value;
  if(!$('#eventHourly').reportValidity())return;
  if(mode==='auto'&&profile.inbox!=='auto')throw Error('Включите автозапуск в политике агента или выберите подтверждение.');
  const change=rule&&rule.mode!=='off';
  if((mode==='auto'||change)&&!confirm('№'+sender+' → №'+agent+' · '+eventModes[mode]+', до '+hourly+' в час. '+
      (change?'Ожидающие события потребуют нового подтверждения. ':'')+'Сохранить?'))return;
  await api('events/rules',{sender,agent,mode,hourly,revision:rule?.revision||0});
 }
 if(op==='eventOff'){
  if(!confirm('Выключить правило и отменить ожидающие события этой пары? Начатая работа продолжится.'))return;
  await api('events/rules',{...rules[id],mode:'off'});
 }
 if(op==='eventCancel'||op==='eventApprove'){
  await api('events/'+id+'/decision',{action:op==='eventCancel'?'cancel':'approve'});
 }
 if(op==='eventStop'){
  if(!confirm('Остановить все незавершённые части поручения №'+id+'?'))return;
  await api('missions/'+id+'/cancel',{});
 }
 if(view===v&&modal.open)await openEvents(only,before);
}
