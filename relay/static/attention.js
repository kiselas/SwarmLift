'use strict';
const attentionPanel=(()=>{
 const labels={unread:'Не прочитано',read:'Без ответа',blocked:'Нужна проверка',waiting:'Ждёт приёма',
  approval:'Нужно решение',queued:'В очереди',running:'В работе',done:'На приёмке',failed:'Ошибка',
  interrupted:'Прервано',cancelled:'Отменено',unknown:'Нет статуса'};
 const ages=seconds=>seconds<60?'меньше минуты':seconds<3600?Math.floor(seconds/60)+' мин':
  seconds<86400?Math.floor(seconds/3600)+' ч':Math.floor(seconds/86400)+' дн.';
 const waiting=m=>['unread','read','blocked','approval','waiting'].includes(m.kind);
 const failed=m=>['failed','interrupted','cancelled','unknown'].includes(m.kind);
 const route=o=>({target:o.target,machine:o.machine,mode:o.mode,provider:o.provider,model:o.model});
 const routeName=o=>o.device+' №'+o.target+' · '+o.role+' · '+o.provider+' / '+o.model;
 let data=null,mode=0,archive=false,cursors=[],badge=0,seq=0,last=0;
 function leave(){data=null;mode=0;archive=false;cursors=[];seq++}
 function reset(){leave();badge=0;last=0}
 function updateBadge(d){
  const n=d.items.filter(m=>m.alert).length;
  badge=d.more&&n?n+'+':n;
  if($('nav'))$('nav').innerHTML=nav();
 }
 function remind(){
  if(!state||Date.now()-last<60000||document.hidden)return;
  last=Date.now();
  const token=seq;
  api('attention?summary=1').then(d=>{if(token===seq&&state&&d.items)updateBadge(d)}).catch(()=>{});
 }
 function open(){
  $('#body').innerHTML='<div class="attBoard"><div class="row split wrap" id="attHead"></div>'+
   '<div id="attTabs"></div><div class="attTools"><input id="attSearch" type="search" placeholder="Номер письма, тема или участник" aria-label="Поиск на странице">'+
   '<span id="attTime"></span></div><div id="attRows">Загружаем письма…</div><div id="attPages" class="row wrap"></div></div>';
  $('#attSearch').oninput=render;
 }
 async function refreshBoard(){
  const token=++seq,cursor=cursors.at(-1);
  const next=await api('attention?archive='+Number(archive)+(cursor?'&before='+cursor:''));
  if(token!==seq||page!=='attention'||!state)return;
  data=next;
  if(!archive&&!cursor)updateBadge(data);
  $('#sync').textContent='Обновлено '+new Date().toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit'});
  render();
 }
 function render(){
  if(!data||!$('#attRows'))return;
  const {items,owner,rules}=data;
  $('#attHead').innerHTML='<div><b>'+(archive?'Отложенные и закрытые':owner?'Письма команды':'Мои исходящие')+'</b>'+
   '<p class="muted">Напоминания через 15 мин без ответа, 10 мин в очереди и 30 мин в работе.</p></div>'+
   '<div class="row wrap">'+btn(archive?'К открытым':'Архив','attArchive')+
   (owner?btn('Автоприём · '+rules.filter(r=>r.hourly).length,'attRules','primary'):'')+'</div>';
  const filters=[['Все',()=>true],['Ожидают',waiting],['В работе',m=>['running','queued'].includes(m.kind)],
   ['Сбои',failed],['На приёмке',m=>m.kind==='done']];
  $('#attTabs').innerHTML=archive?'':filters.map(([label,filter],i)=>
   '<button aria-pressed="'+(mode===i)+'" data-act="attFilter:'+i+'">'+label+' <b>'+items.filter(filter).length+'</b></button>').join('');
  const q=$('#attSearch').value.toLowerCase().trim().replace(/^№\s*/,'');
  const shown=items.filter(m=>filters[mode][1](m)&&[m.id,m.subject,m.peer,m.author].join(' ').toLowerCase().includes(q));
  shown.sort((a,b)=>Number(b.alert)-Number(a.alert)||Number(failed(b))-Number(failed(a))||a.sent-b.sent);
  $('#attTime').innerHTML='<small>'+shown.length+' из '+items.length+' на странице</small>';
  $('#attRows').innerHTML=shown.length?shown.map(card).join(''):empty('attention',items.length?'Нет совпадений':archive?'Архив пуст':'Открытых вопросов нет',
   items.length?'Измените фильтр или поисковый запрос.':'Здесь появятся письма, ожидающие ответа или решения.');
  $('#attPages').innerHTML=(cursors.length?btn('Назад','attBack'):'')+(data.more?btn('Ранее','attNext'):'');
 }
 function card(m){
  const id=m.id,canSee=m.sender===state.me||m.recipient===state.me;
  const ready=m.targets?.some(o=>!o.hold);
  const reason=m.targets?.find(o=>o.hold)?.hold;
  const label=archive?({snooze:'До '+when(m.until),dismiss:'Закрыто',accept:'Принято'})[m.action]:labels[m.kind];
  const actions=[];
  if(canSee)actions.push(btn('Ветка','attThread:'+id,'plain'));
  if(archive)actions.push(btn('Вернуть','attRestore:'+id));
  else{
   if(m.managed||ready)actions.push(btn('Запустить по письму','attRun:'+id,'primary'));
   if(m.alternatives?.length)actions.push(btn('Переназначить','attMove:'+id));
   if(m.kind==='interrupted'&&data.owner&&m.job)actions.push(btn('Возобновить','resumeJob:'+m.job,'primary'));
   if(m.kind==='approval'&&data.owner)actions.push(btn('Подтверждения','events'));
   if(m.kind==='done')actions.push(btn('Принять','attAccept:'+id,'primary'));
   if(!['queued','running','interrupted','done'].includes(m.kind))actions.push(btn('Закрыть','attDismiss:'+id,'plain'));
   actions.push(btn('На час','attSnooze:'+id));
  }
  let note='';
  if(!archive&&m.kind==='waiting')note='Автоприём при следующем доступном отчёте устройства';
  if(!archive&&m.intake==='invalid')note='Проверьте письмо на ключи, служебные символы и размер текста.';
  if(!archive&&m.kind==='blocked'&&m.intake!=='invalid')note='Проверьте срок ожидания, подчинение, устройство и модель.';
  if(!archive&&reason&&!ready)note+=(note?' · ':'')+(reasons[reason]||'Исполнитель недоступен');
  if(!archive&&m.targets&&!m.targets.length&&!m.managed&&!note&&m.kind!=='approval')note='Нет подходящего подключения. Проверьте пару и разрешения.';
  return '<section class="attCard'+(m.alert?' attAlert':'')+'"><div class="row split wrap"><span class="attState '+(failed(m)?'bad':m.kind==='done'?'good':'')+'">'+
   esc(label||'В архиве')+'</span><small>№'+id+' · '+when(m.sent)+' · '+ages(Math.max(0,data.now-m.since))+'</small></div>'+
   '<h3>'+esc(m.subject||'Письмо №'+id)+'</h3><div class="muted">'+esc(m.author)+' → '+esc(m.peer)+
   (m.read?' · прочитано '+when(m.read):'')+(m.work?.started?' · начало '+when(m.work.started):'')+
   (m.work?.finished?' · завершено '+when(m.work.finished):'')+'</div>'+
   (note?'<small class="attNote">'+esc(note)+'</small>':'')+'<div class="row wrap attButtons">'+actions.join('')+'</div></section>';
 }
 function ruleList(){
  const valid=data.options.filter(o=>o.supported);
  const ids=new Set([...valid.map(o=>o.recipient),...data.rules.filter(r=>r.hourly).map(r=>r.recipient)]);
  const name=s=>who(s)?.name||'№'+s;
  popup('Автоприём писем','<p>Для каждого ящика выберите устройство, роль и модель. Новые письма от непосредственного руководителя запускают один текстовый ответ. Для верхнего уровня отправитель — владелец.</p>'+
   '<small>Ответы, пересылки и старые письма не запускаются. Подчинение меняется в «Команде». Для управляемых агентов есть отдельные правила входящих.</small>'+
   ([...ids].map(id=>{
    const current=data.rules.find(r=>r.recipient===id);
    const opts=valid.filter(o=>o.recipient===id);
    return '<div class="attRule"><b>'+esc(name(id))+'</b><small>'+
     (current?.hourly?'От '+esc(name(current.manager))+' · №'+current.target+' · '+esc(current.provider+' / '+current.model)+' · до '+current.hourly+' в час':'Выключено')+
     '</small><div class="row wrap">'+(opts.length?btn(current?.hourly?'Изменить':'Настроить','attRule:'+id):'')+
     (current?.hourly?btn('Отключить','attOff:'+id,'plain'):'')+'</div></div>';
   }).join('')||'<p class="muted">Нет пар с разрешённым руководителем. Проверьте иерархию и устройства.</p>')+
   '<small>Изменение или отключение правила отменит его незавершённые задания.</small>'+
   btn('Правила управляемых агентов','events','plain')+'<div class="err"></div>');
 }
 function configure(id){
  const choices=data.options.filter(o=>o.recipient===id&&o.supported&&!['stale','environment'].includes(o.hold));
  if(!choices.length)throw Error('Дождитесь свежего отчёта устройства.');
  const current=data.rules.find(r=>r.recipient===id);
  form('Автоприём · '+(who(id)?.name||id),choices,'attention/rules','Сохранить правило',
   '<p>Каждое новое исходное письмо от <b>'+esc(who(choices[0].manager)?.name||choices[0].manager)+'</b> будет передано выбранной модели. Работа расходует квоту. Дубликаты за сутки пропускаются.</p>'+
   '<label>Запусков в час<input type="number" name="hourly" min="1" max="12" value="'+(current?.hourly||3)+'" required></label>',
   (o,f)=>({recipient:id,route:route(o),manager:o.manager,hourly:Number(f.elements.hourly.value),revision:current?.revision||0}),current);
 }
 function form(title,choices,path,caption,intro,payload,current){
  popup(title,'<form id="attForm" class="stack">'+intro+(choices.length?
   '<label>Исполнитель и роль<select name="option">'+choices.map((o,i)=>'<option value="'+i+'" '+
    (current?.target===o.target&&current.mode===o.mode?'selected':'')+'>'+esc(routeName(o))+'</option>').join('')+'</select></label>':'')+submit(caption)+'</form>');
  const f=$('#attForm');
  f.execute=()=>api(path,payload(choices[Number(f.elements.option?.value||0)],f));
 }
 async function run(id,move=false){
  const v=view;
  const item=data?.items.find(m=>m.id===id);
  let choices=move?item?.alternatives:item?.targets;
  let managed=item?.managed;
  if(!item){
   const msg=letters.find(m=>m.id===id);
   if(!msg||msg.sender!==state.me)return;
   managed=state.owner&&who(msg.recipient)?.managed;
   const info=await api('attention');
   if(v!==view)return;
   choices=info.options.filter(o=>o.recipient===msg.recipient);
  }
  choices=(choices||[]).filter(o=>!o.hold);
  if(!managed&&!choices.length)throw Error('Сейчас нет свободного исполнителя. Проверьте подключение и его права.');
  form((move?'Переназначить задание':'Запустить по письму')+' №'+id,choices,
   move?'attention/'+id+'/reroute':'messages/'+id+'/run',move?'Переназначить':'Запустить задачу',
   '<p>'+(managed?'Поручение получит управляемый агент. Действуют его правила и иерархия.':
    'Исполнитель получит только тему и текст этого письма. Один ответ без инструментов вернётся в исходную ветку. Расходуется квота модели.')+'</p>'+
    '<small>Повторного письма в ящике не появится.</small>',o=>managed?{managed:true}:route(o));
 }
 async function send(f){
  const result=await f.execute();
  if(!f.isConnected)return;
  modal.close();tell(result.revision?'Правило сохранено':'Задание №'+(result.job||result.mission)+' в очереди');await refresh(true);
 }
 async function action(op,id){
  if(op==='attRun'||op==='attMove')return run(id,op==='attMove');
  if(page!=='attention'||!data)return;
  if(op==='attFilter'){mode=id;return render()}
  if(op==='attArchive'){archive=!archive;mode=0;cursors=[];$('#attSearch').value='';return refreshBoard()}
  if(op==='attNext'||op==='attBack'){
   if(op==='attNext')cursors.push(data.before);else cursors.pop();
   $('#body').scrollTop=0;return refreshBoard();
  }
  if(op==='attRules')return ruleList();
  if(op==='attRule')return configure(id);
  const v=view;
  if(op==='attThread'){
   const thread=await api('messages/'+id);
   if(v!==view)return;
   popup('Переписка · №'+id,'<div class="sessionLog">'+thread.messages.map(m=>'<article><small>'+esc(who(m.sender)?.name||m.sender)+' · '+when(m.sent)+'</small><p>'+esc(m.body)+'</p></article>').join('')+'</div>');
   $('.sessionLog').scrollTop=$('.sessionLog').scrollHeight;return;
  }
  if(op==='attOff'){
   await api('attention/rules',{recipient:id,hourly:0,revision:data.rules.find(r=>r.recipient===id).revision});
   if(v===view)modal.close();
  }else{
   await api('attention/'+id+'/decision',{action:op.slice(3).toLowerCase()});
  }
  if(v===view)await refreshBoard();
 }
 return {open,refresh:refreshBoard,action,send,reset,leave,remind,count:()=>badge};
})();
