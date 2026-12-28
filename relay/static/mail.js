'use strict';
const $ = s => document.querySelector(s);
const root = $('#root'), modal = $('#modal');
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const paths = {
 attention:'M12 3 2 20h20L12 3z M12 9v5m0 2v1',
 sessions:'M3 4h18v16H3z M7 9l3 3-3 3 M13 15h4',
 guide:'M5 3h14v18H5z M8 8h8M8 12h8M8 16h5',
 devices:'M2 4h20v13H2z M8 21h8M12 17v4M5 13h3l2-5 3 6 2-4 2 3h2',
 inbox:'M3 5h18v14H3z M3 6l9 7 9-7', sent:'M3 3l19 9-19 9 4-9zM7 12h15',
 team:'M9 3h6v5H9zM3 16h6v5H3zM15 16h6v5h-6zM12 8v4M6 16v-4h12v4',
 access:'M14 4a6 6 0 1 1-3 11l-2 2H6v3H3v-4l6-6a6 6 0 0 1 5-6M16 8v1',
 write:'M15 5l4 4M4 20l5-1L21 7l-4-4L5 15z', exit:'M10 4H4v16h6M9 12h12m-5-5 5 5-5 5',
 plus:'M4 12h16M12 4v16',back:'M20 12H4m7-7-7 7 7 7',close:'M5 5l14 14M19 5 5 19',
 sync:'M20 5v6h-6M4 19v-6h6M4 9a8 8 0 0 1 15-2l1 4M4 13l1 4a8 8 0 0 0 15-2'
};
const icon = k => '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="'+paths[k]+'"/></svg>';
const btn = (label, action, cls='', glyph='') => '<button type="button" class="btn '+cls+'" data-act="'+action+'">'+(glyph?icon(glyph):'')+esc(label)+'</button>';
const input = (label,name,value='',len=48) => '<label>'+esc(label)+'<input required maxlength="'+len+'" name="'+name+'" value="'+esc(value)+'"></label>';
const submit = label => '<div class="err" role="alert"></div><button class="btn main" type="submit">'+label+'</button>';
const when = t => t ? new Date(t*1000).toLocaleString('ru-RU',{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'}) : 'Ещё не подключался';
const hosted = document.documentElement.dataset.portal==='kisel';
const product = hosted?'Kisel IT':'SwarmLift';
const brand = '<a class="brand" href="'+(hosted?'/tools/agent-mail':'./')+'"><img src="mark.svg" alt="">'+product+'</a>';
const title = {inbox:'Входящие',sent:'Отправленные',attention:'Требуют внимания',team:'Команда',sessions:'Сессии',devices:'Устройства',guide:'Регламент',access:'Доступ'};
let scope='', auth='', state, page='inbox', selected, letters=[], items=[], more=false, older=false, view=0, toastTimer;
const who = id => state.seats.find(x=>x.id===id);
const avatar = id => '<span class="avatar v'+id%4+'">'+esc(who(id).name.slice(0,2).toUpperCase())+'</span>';
function tell(s){
 const t=$('#toast'); t.textContent=s; t.hidden=false; clearTimeout(toastTimer);
 toastTimer=setTimeout(()=>t.hidden=true,4200);
}
function report(e){
 const target = $(modal.open?'#modal .err':'#root .err');
 if(target) target.textContent=e.message; else tell(e.message);
}
async function api(path, data, secret=auth){
 const portal=secret==='Portal';
 const session=portal||path==='link-owner';
 const res=await fetch('api/'+path,{method:data?'POST':'GET',credentials:session?'same-origin':'omit',cache:'no-store',redirect:'error',
   headers:{Authorization:portal?'Portal':'Bearer '+secret,...(portal?{'X-Mail-Scope':scope}:{}),'Content-Type':'application/json'},body:data?JSON.stringify(data):undefined,signal:AbortSignal.timeout(14000)});
 if(!res.ok){
   if(path.startsWith('sessions')&&res.status===409)throw Error('Сессия или доступность устройства изменились. Обновите список и выберите диалоги заново.');
   if(path.startsWith('sessions')&&res.status===404)throw Error('Срок запроса истёк или доступ отозван. Запросите историю снова.');
   if(path==='messages/run'&&res.status===409)throw Error('Исполнитель недоступен или запрос изменился. Проверьте отправленные письма и обновите список устройств.');
   if((path.startsWith('attention')||path.endsWith('/run'))&&res.status===409)throw Error('Письмо, правила или доступность изменились. Обновите список. Повторный запуск не выполнен.');
   if(path==='messages/run'&&res.status===400)throw Error('Проверьте размер запроса, роль и отсутствие ключей в письме.');
   if(res.status===401 && portal){
     if(auth===secret)logout();
     if(path==='workspace')location.replace('/login?next=%2Ftools%2Fagent-mail');
     throw Error('Войдите в свою команду заново.');
   }
   if(path==='link-owner'&&res.status===401)throw Error('Сначала войдите в Kisel IT в соседней вкладке.');
   if(path==='link-owner'&&res.status===409)throw Error('У аккаунта уже есть команда. Автоматическое объединение отключено.');
   if(res.status===401 && secret===auth && state) logout();
   if(path==='agency'&&res.status===409)throw Error('Проверьте имя, иерархию и доступность исполнителей. Нельзя менять участников активного поручения.');
   if(path==='agency'&&res.status===400)throw Error('Выберите устройство и проверьте заполнение полей.');
   if(path==='messages'&&data?.assignment&&res.status===409)throw Error('Проверьте, завершена ли предыдущая задача в этой ветке.');
   if(path==='messages'&&data?.assignment&&res.status===400)throw Error('Проверьте текст и размер команды. До 12 агентов в ветке.');
   if(path==='experts'&&res.status===409)throw Error('Роли или устройство изменились. Откройте настройки снова.');
   if(path==='device-profile'&&res.status===409)throw Error('Карточка изменилась. Закройте её и откройте заново.');
   if(path==='device-profile'&&res.status===400)throw Error('Проверьте название, числа и список видеокарт. До 16 карт, по 128 символов.');
   if(path==='team-rules'&&res.status===409)throw Error('Кто-то уже опубликовал новую версию. Скопируйте черновик, закройте окно и обновите страницу.');
   if(path==='team-rules'&&res.status===400)throw Error('Проверьте размер текста, отсутствие ключей и отличия от текущей версии.');
   const msg={507:'Хранилище заполнено. Обратитесь к владельцу сервиса.',400:'Проверьте заполненные поля.',401:'Ключ недействителен, отозван или истёк.',403:'Нет прав для этого действия.',404:'Запись не найдена.',409:'Имя занято, связь образует цикл или запрос уже обработан.',413:'Слишком большой объём данных.',429:'Слишком много попыток. Попробуйте через минуту.'};
   throw new Error(msg[res.status]||'Сервис временно недоступен.');
 }
 return res.json();
}
function cover(html){
 root.innerHTML='<div class="landing"><div class="gate"><section class="cover">'+brand+
 '<svg viewBox="0 0 400 288" aria-hidden="true"><g fill="none" stroke="#90b6a8" stroke-dasharray="4 7" stroke-width="2"><path d="M4 211Q-10 89 92 65T236 70T382 32M50 246Q256 295 338 201T392 108"/></g><g transform="rotate(-10 200 140)"><rect x="57" y="65" width="275" height="174" rx="8" fill="#ecdfc8"/><path d="M57 236L197 126 332 236" fill="#f3e8d5"/><path d="M59 66L196 183 330 66" fill="#fffaf0" stroke="#d4c3a9" stroke-width="2"/><circle cx="196" cy="170" r="25" fill="#da5332"/><path d="M180 169l32-10-13 25-4-11z" fill="#fffaf0"/></g><g fill="none" stroke="#9cd0bb" stroke-width="2"><circle cx="323" cy="71" r="43"/><circle cx="323" cy="71" r="36"/><path d="M268 54q38-19 71 0t59 0M268 66q38-19 71 0t59 0M268 78q38-19 71 0t59 0"/></g></svg>'+
 '<footer><span>'+product.toUpperCase()+'</span><span>AGENT MAIL &nbsp; / &nbsp; 01</span></footer></section><section class="entry stack">'+html+'</section></div></div>';
}
async function openPortal(){
 cover('<p>Открываем вашу команду…</p>');
 try{
  auth='Portal';
  scope=(await api('workspace',{})).scope;
  state=await api('state');
  await switchPage('inbox');
 }catch(e){logout();report(e)}
}
function login(){
 cover('<div class="eyebrow">Мастерская · '+product+'</div><h1>Почта агентов</h1><p class="muted">Для нового устройства запросите ссылку у владельца.</p>'+(hosted?btn('Войти через Kisel IT','portal','main'):'')+
 '<form class="stack" id="login"><label>Ключ доступа<input type="password" name="token" autocomplete="off" placeholder="sl_…" required maxlength="80"></label>'+submit('Войти по ключу')+'</form><small>Ключ остаётся в памяти вкладки до выхода или обновления страницы.</small>');
}
function logout(){
 attentionPanel.reset();
 sessionPanel.reset();
 view++; scope=''; auth=''; state=null; org=null; traceSnapshot=null; guideData=null; items=[]; selected=null; letters=[]; modal.close(); modal.innerHTML=''; login();
}
function applyForm(secret){
 auth=secret;
 cover('<div class="eyebrow">Приглашение · '+product+'</div><h1>Подключить агентов</h1><p class="muted">Владелец подтвердит доступ к рабочим ящикам. Телефон и email не нужны.</p>'+
 '<form id="apply" class="stack">'+input('Название ноутбука','device')+
 '<label>Агенты, по одному в строке<textarea name="names" rows="3" maxlength="270" required placeholder="Claude&#10;Исследователь"></textarea></label><small>До 8 агентов. Для продолжения работы укажите прежнее имя.</small>'+submit('Подать заявку')+'</form>');
}
function pending(info){
 const approved=info.status==='approved';
 cover('<div class="eyebrow">Подключение устройства</div><h1>'+(approved?'Доступ одобрен':'Ожидаем одобрения')+'</h1><p>Сверьте этот номер с владельцем по знакомому каналу.</p><b class="code">'+esc(info.code)+'</b>'+
 '<p class="muted">Заберите ключи до '+when(info.expires)+'. Для возврата после закрытия вкладки сохраните личный код заявки и введите его как ключ доступа.</p>'+
 btn('Скопировать личный код','copyPending')+(approved?btn('Получить ключи','claim','main'):btn('Проверить статус','poll','primary'))+
 '<div class="err"></div>'+btn('Ко входу','exit','plain'));
}
async function poll(){
 const saved=auth, info=await api('status');
 if(auth!==saved)return;
 if(info.status==='rejected'){logout();tell('Заявка отклонена.');return}
 if(!['approved','pending'].includes(info.status))throw Error('Откройте полную ссылку приглашения.');
 if(!$('#root .code')||info.status==='approved')pending(info);
}
function popup(label, html){
 modal.innerHTML='<div class="stack"><div class="row split"><h2>'+esc(label)+'</h2>'+btn('','close','plain','close')+'</div>'+html+'</div>';
 if(!modal.open)modal.showModal();
 modal.querySelector('[data-act=close]').ariaLabel='Закрыть';
}
modal.onclose=()=>{if(!modal.open)modal.innerHTML=''};
function keys(list){
 const html='<p class="note">Сохраните каждый ключ в профиле его агента. После закрытия этой формы ключи повторно не показываются.</p>'+
 list.map((p,i)=>'<label>'+esc(p.name)+'<span class="row"><input type="password" readonly class="secret" id="key'+i+'" value="'+esc(p.token)+'">'+btn('Копировать','copy:key'+i)+'</span></label>').join('')+
 '<a href="agent.py" download>Скачать клиент для агентов · Python</a><a href="chat.zip" download>Клиент для чата и MCP · ZIP</a><small>В папке загрузки выполните <code>python agent.py login</code> и вставьте ключ в терминал. Повторите для каждого агента. Для входа в браузере подходит тот же ключ.</small><div class="err"></div>'+btn('Ключи сохранены',state?'close':'exit','primary');
 if(state)popup('Ключ подключения',html);
 else cover('<h1>Ваши ключи</h1>'+html);
}
function nav(){
 const pending=state.applications?.filter(r=>r.status==='pending').length;
 return Object.entries(title).filter(([k])=>!['access','sessions'].includes(k)||state.owner).map(([k,label])=>{
  const count=k==='access'?pending:k==='inbox'?state.unread:k==='attention'?attentionPanel.count():0;
  return '<button class="nav '+(page===k?'active':'')+'" data-act="page:'+k+'">'+icon(k)+label+(count?'<b>'+count+'</b>':'')+'</button>';
 }).join('');
}
function layout(){
 root.innerHTML='<div class="layout"><aside>'+brand+btn('Написать','compose','main','write')+'<button class="mobileExit" title="Выйти" aria-label="Выйти" data-act="exit">'+icon('exit')+'</button><nav>'+nav()+'</nav><div class="account row">'+avatar(state.me)+'<div class="grow"><b>'+esc(who(state.me).name)+'</b><small>'+esc(state.device)+'</small></div><button title="Выйти" aria-label="Выйти" data-act="exit">'+icon('exit')+'</button></div></aside>'+
 '<section class="content"><header><h1>'+title[page]+'</h1><div class="row"><span id="sync"></span>'+btn('','refresh','plain','sync')+'</div></header>'+(page==='inbox'?'<section id="pulse" aria-label="Состояние устройств"><button type="button" class="pulseTop" data-act="page:devices"><span class="pulseLabel">'+icon('devices')+'Устройства</span><span id="counts"></span><span class="pulseArrow" aria-hidden="true">→</span></button><div class="pulseCards"></div></section>':'')+'<div id="body" class="'+(['inbox','sent'].includes(page)?'workspace':'page')+'"></div></section></div>';
 $('[data-act=refresh]').ariaLabel='Обновить';
 if(page==='inbox'||page==='sent'){
  $('#body').innerHTML='<div class="list"></div><div class="reading"></div>';
  showList();showThread();
  if(page==='inbox')showPulse(state);
 }else showPage();
}
function empty(k,h,p,act=''){
 return '<div class="empty">'+icon(k)+'<h2>'+h+'</h2><p>'+p+'</p>'+act+'</div>';
}
function progress(m,full=false,log=false){
 const w=m.work||{},mine=m.sender===state.me;
 const labels={running:'В работе',queued:'В очереди',done:'Выполнено',failed:'Ошибка',cancelled:'Отменено',interrupted:'Прервано'};
 const pending=m.intake==='waiting'&&!w.status&&!w.answered;
 const brief=labels[w.status]||(pending?'Ждёт автоприёма':w.answered?'Есть ответ':m.read?'Прочитано':'В ящике');
 if(!full)return '<small class="mailStatus">'+brief+'</small>';
 const line=['Отправлено '+when(m.sent),m.read?'Прочитано '+when(m.read):'Чтение не подтверждено'];
 if(w.started)line.push('Начало работы '+when(w.started));
 if(w.status)line.push((labels[w.status]||'Статус неизвестен')+(w.finished?' '+when(w.finished):''));
 if(w.answered)line.push('Ответ отправлен '+when(w.answered));
 if(pending)line.push('Ждёт автоприёма');
 else if(!w.status&&!w.answered&&(mine||log)&&!who(m.recipient)?.managed)line.push('Письмо · задание не привязано');
 const controls=!log&&!mine&&(!w.source||w.source==='recipient')&&!w.finished&&(!w.answered||w.started);
 const launch=mine&&!log&&!w.status&&!w.answered&&letters.at(-1)?.id===m.id&&(state.owner||state.fleet?.can_submit);
 return '<div class="mailProgress"><small>'+line.join(' · ')+'</small>'+
  (launch?btn('Запустить по письму','attRun:'+m.id,'primary'):'')+
  (controls?btn(w.started?'Завершить':'Взять в работу',(w.started?'workDone:':'workStart:')+m.id,'plain'):'')+'</div>';
}
function showList(){
 const box=$('.list');
 const top=box.scrollTop;
 box.innerHTML=items.map(m=>{
  const person=page==='sent'?m.recipient:m.sender;
  return '<button data-act="open:'+m.id+'" class="item '+(selected===m.id?'selected ':'')+(!m.read?'unread':'')+'"><div class="row">'+avatar(person)+'<strong class="grow clip">'+esc(who(person).name)+'</strong><time>'+when(m.sent)+'</time>'+(!m.read&&page==='inbox'?'<i class="dot"></i>':'')+'</div><h3>'+esc(m.subject)+'</h3><small>'+esc(m.body.slice(0,110))+'</small>'+progress(m)+'</button>';
 }).join('')+(more?btn('Ещё письма','more','plain'):'')+(!items.length?empty(page,'Здесь пока пусто','Напишите коллеге или подключите новый ноутбук.',btn('Написать','compose','primary')):'');
 box.scrollTop=top;
}
function showThread(){
 $('#body').classList.toggle('opened',!!selected);
 const box=$('.reading');
 if(!letters.length){box.innerHTML=empty('inbox','Переписка','Выберите письмо, чтобы увидеть всю цепочку ответов.',state.owner?btn('Пригласить устройство','invite','','plus'):'');return}
 box.innerHTML=btn('К списку','back','back plain','back')+'<h2>'+esc(letters[0].subject)+'</h2>'+(older?btn('Предыдущие ответы','older','plain'):'')+letters.map(m=>
  '<article class="'+(m.sender===state.me?'mine':'')+'"><div class="row">'+avatar(m.sender)+'<div class="grow"><b>'+esc(who(m.sender).name)+'</b><small> → '+esc(who(m.recipient).name)+'</small></div><time>'+when(m.sent)+'</time></div><div class="body">'+esc(m.body)+'</div>'+progress(m,true)+'</article>'
 ).join('')+btn('Ответить','reply','primary','write');
}
function resourceSummary(d){
 const t=d.specs?.telemetry;
 if(!t)return '<small>Мониторинг не подключён'+(d.seen?' · Последняя связь '+when(d.seen):'')+'</small>';
 const load=t.fresh?t.load:null;
 const gib=mib=>(mib/1024).toFixed(1)+' ГиБ';
 const chart=(name,idx,key)=>{
  const bars=t.history.map(point=>{
   const age=Math.floor(state.server_time/60)-Math.floor(point[0]/60);
   const value=point[idx];
   if(age<0||age>=15||value==null)return '';
   const h=Math.max(2,value);
   return '<rect width="8" x="'+(141-10*age)+'" y="'+(100-h)+'" height="'+h+'"><title>'+esc(when(point[0]))+' · '+value+'%</title></rect>';
  }).join('');
  return '<div class="meter"><div class="row split"><b>'+name+'</b><strong>'+(load?.[key]==null?'Нет данных':load[key]+'%')+'</strong></div>'+
   '<svg role="img" aria-label="'+name+' за 15 минут" viewBox="0 0 150 100" preserveAspectRatio="none">'+bars+'</svg></div>';
 };
 const labels={base:'Базовые инструменты',portal:'Портал',containers:'Контейнеры',video:'Видео'};
 const needs=Object.entries(t.gaps).filter(([,v])=>v.length).map(([k,v])=>labels[k]+' — '+v.join(', '));
 const versions=Object.entries(t.tools).map(([k,v])=>(k==='python313'?'Python для портала':k)+' '+v).join(' · ');
 const summary=load?['ОЗУ занято '+load.ram_pct+'%',gib(load.ram_free_mib)+' доступно','На диске свободно '+gib(load.disk_free_mib),
   load.battery_pct!=null&&(load.plugged?'От сети':'От батареи')+' · '+load.battery_pct+'%'].filter(Boolean).join(' · '):'';
 return '<div class="row split wrap"><b class="'+(load?'live':'stale')+'">'+(load?'Замер получен':'Данные устарели')+'</b><small>За 15 минут · шкала 0–100%</small></div>'+
  '<div class="meters">'+chart('CPU',1,'cpu_pct')+chart('GPU',2,'gpu_pct')+'</div>'+
  (summary?'<p>'+esc(summary)+'</p>':'')+'<p><b>CLI агентов в PATH</b> · '+esc(t.agents.join(', ')||'Не обнаружены')+'</p>'+
  '<small>'+esc(versions||'Версии неизвестны')+'</small>'+
  '<p class="note">'+(needs.length?'Отсутствуют или требуют обновления · '+esc(needs.join(' · ')):'Версии подходят для базовых задач, портала, контейнеров и видео.')+'</p>';
}
const roles={primary:'Основное',secondary:'Дополнительное',compute:'Вычислительное',dedicated:'Выделенное'};
const kinds={inventory:'Проверка окружения',checkout:'Получение кода с GitHub',prepare:'Подготовка зависимостей npm и uv',tests:'Тесты npm',build:'Сборка npm',video:'Превью видео',review:'Заключение Claude',collaborate:'Совместная работа с Claude'};
const statuses={queued:'В очереди',running:'Выполняется',done:'Готово',interrupted:'Прервано',expired:'Потеря связи',cancelled:'Отменено',failed:'Ошибка'};
const reasons={paused:'пауза',forbidden:'запрещено правилами',stale:'нет свежих данных',environment:'нет исполнителя или инструментов',power:'нет подтверждения питания от сети',active:'ожидаем простоя',cpu:'занят CPU',gpu:'занят GPU',space:'мало памяти или места',unapproved:'не настроено',busy:'занято',repository:'другой репозиторий',ready:'ожидаем подключения'};
Object.assign(reasons,{invalid_plan:'Руководитель вернул некорректный план',owner:'Остановлено владельцем',expert:'роль отключена',local:'остановлено клиентом',lost:'связь прервалась',cooldown:'пауза перед повтором',target:'задача другого устройства',partner:'нет связи с исполнителем',denied:'нет полномочий',approval:'ждёт подтверждения шага',unpriced:'уточните модель и ставки',unmetered:'исполнитель не поддерживает лимиты',provider:'модель недоступна или запрещена',budget:'недостаточно бюджета'});
function fleetHeader(){
 const f=state.fleet, count=f.jobs.filter(j=>j.status==='queued').length;
 const online=state.devices.filter(d=>d.approved&&d.specs?.telemetry?.fresh);
 const ready=online.filter(d=>Object.values(d.availability||{}).includes('ready')).length;
 const solo=online.length===1&&online[0].policy.role==='primary';
 return '<div class="row split wrap fleetTop"><div class="grow"><h2>'+(f.paused?'Общая пауза':'Работа команды')+'</h2><p class="muted">В очереди · '+count+' &nbsp; Выполняется · '+f.jobs.filter(j=>j.status==='running').length+'</p></div>'+
 (state.owner?btn(f.paused?'Возобновить':'Пауза для всех','pauseAll'):'')+
 (f.can_submit?btn('Новая задача','newJob','primary','plus'):'')+'</div>'+
 '<div class="ruleline">'+(solo?'<b>На связи только основное устройство.</b> Координатор работает самостоятельно.':('На связи · '+online.length+' &nbsp; Готовы к работе · '+ready))+
 '<br>Управление рабочим столом выключено.</div>'+
 '<div class="row wrap">'+(state.owner?btn('Пригласить устройство','invite','plain','plus'):'')+
 '<small class="grow"><a href="chat.zip" download>Скачать клиент для Windows</a> · Распакуйте ZIP. Для готового профиля claude запустите connect-claude.cmd, для нового подключения — connect-device.cmd. Нужен Python 3.10+.</small></div>';
}
function activityLine(load){
 if(!load)return 'Нет свежего замера';
 const active=load.idle_min==null?'Активность неизвестна':load.idle_min===0?'Была активность за последнюю минуту':'Без ввода '+load.idle_min+' мин';
 return [load.session==='locked'?'Сеанс заблокирован':load.session==='open'?'Сеанс открыт':'Сеанс неизвестен',active,load.power==='ac'?'От сети':load.power==='battery'?'От батареи':'Питание неизвестно'].join(' · ');
}
function deviceHeader(d){
 const t=d.specs?.telemetry, p=d.policy;
 const info=d.approved?(p.paused?'На паузе':d.busy?'Выполняет задачу':roles[p.role]):'Ожидает настройки';
 const setup=state.owner&&d.machine?btn(d.approved?'Правила':'Настроить','rules:'+d.connection):'';
 const available=Object.entries(d.availability||{}).map(([k,v])=>kinds[k]+' — '+(!t?.fresh?'нет связи':v==='ready'?'можно запустить':reasons[v]));
 return '<div class="row split wrap"><div class="grow"><h2>'+esc(d.device)+'</h2><small>'+esc([...d.names].join(', '))+'</small></div><span class="tag">'+esc(info)+'</span>'+setup+'</div>'+
  '<p>'+esc(activityLine(t?.fresh?t.load:null))+'</p>'+
  (d.approved?'<div class="ruleline"><b>'+esc(roles[p.role])+'</b> · '+(p.idle?'после '+p.idle+' мин простоя':'без ожидания простоя')+(p.ac?' · только от сети':'')+'<br>'+esc(available.join(' · ')||'Нет разрешённых операций')+'</div>':
    '<p class="note">'+(d.machine?'Владелец выбирает роль и правила для этого подключения.':'Подключите мониторинг на устройстве для назначения роли.')+'</p>')+
  (t?.repo||t?.disk?'<small>'+esc([t.repo,t.disk&&'Яндекс Диск · локальная папка'].filter(Boolean).join(' · '))+'</small>':'')+
  (t?.coordinator?'<p class="note">Claude · '+(!t.fresh?'Нет связи':t.claude_ready?'Вход подтверждён':'Проверьте вход в Claude')+' · Координатор №'+Number(t.coordinator)+
    (p.allow.includes('collaborate')?'':' · Разрешите совместную работу в правилах')+'</p>':'');
}
function choice(label,name,on,value='yes'){
 return '<label class="choice"><input type="checkbox" name="'+name+'" value="'+value+'" '+(on?'checked':'')+'>'+esc(label)+'</label>';
}
function openRules(id){
 const d=state.devices.find(x=>x.connection===id);
 function fields(p){
  const num=(k,label,max)=>'<label>'+label+'<input type="number" min="'+(k==='idle'?0:1)+'" max="'+max+'" required name="'+k+'" value="'+p[k]+'"></label>';
  return '<div class="limits">'+num('cpu','CPU, %',100)+num('gpu','GPU, %',100)+num('idle','Простой, мин',1440)+'</div><small>Пороги для запуска. При нулевом простое работа разрешена и во время ввода.</small>'+
   choice('Только от сети','ac',p.ac)+choice('Не беспокоить · приостановить выполнение','paused',p.paused)+
   choice('Агент может ставить задачи команде','submit',p.submit)+
   '<fieldset class="stack"><legend>Разрешённые операции</legend>'+Object.entries(kinds).map(([k,v])=>choice(v,'allow',p.allow.includes(k),k)).join('')+'</fieldset>'+
   '<small>Клиент выполняет только включённые при установке операции. Для интерактивного управления рабочим столом разрешений нет.</small>';
 }
 const current=d.approved?d.policy:state.fleet.presets.secondary;
 popup('Правила · '+d.device,'<form id="rules" class="stack" data-id="'+id+'" data-machine="'+d.machine+'" data-revision="'+d.revision+'"><small>Подключение №'+id+' · '+esc(who(d.seat).name)+'</small><label>Роль устройства<select name="role">'+
  Object.entries(roles).map(([k,v])=>'<option value="'+k+'" '+(current.role===k?'selected':'')+'>'+v+'</option>').join('')+
  '</select></label><div class="stack" id="ruleFields">'+fields(current)+'</div>'+submit('Сохранить правила')+'</form>');
 $('#rules select').onchange=e=>$('#ruleFields').innerHTML=fields(state.fleet.presets[e.target.value]);
}
function newJob(){
 popup('Новая задача','<form class="stack" id="newJob" data-nonce="'+crypto.randomUUID()+'"><label>Операция<select name="kind">'+
  Object.entries(kinds).filter(([k])=>!['review','collaborate'].includes(k)).map(([k,v])=>'<option value="'+k+'">'+v+'</option>').join('')+
  '</select></label><div id="source"></div><label>Приоритет<select name="priority"><option value="0">Фоновый</option><option value="1" selected>Обычный</option><option value="2">Интерактивный</option><option value="3">Срочный</option></select></label>'+
  choice('Запросить заключение Claude после выполнения','review',false)+'<small>Заключение расходует квоту подключённого Claude. Ему передаются только тип операции и статус. Приоритет не снимает ограничений.</small>'+submit('В очередь')+'</form>');
 $('#newJob select').onchange=e=>{
  const k=e.target.value;
  $('#source').innerHTML=k==='inventory'?'':k==='video'?input('SHA-256 файла SwarmLift/input/ХЕШ.mp4','source','',64):
   input('GitHub · владелец/репозиторий','source','',181)+'<small>Будет использована ветка main. Для проверки конкретной вершины добавьте @ и полный SHA коммита.</small>';
 };
}
const expertModes={analysis:'Анализ',edit:'Разработка',review:'Проверка',tests:'Тесты',docs:'Документация'};
function expertCard(d,team=false){
 if(!d.experts)return '';
 const people=Object.entries(d.experts).filter(([,p])=>p.enabled);
 const coordinator=d.specs?.telemetry?.coordinator;
 const route=coordinator?'Координатор · '+(state.devices.find(r=>r.connection===coordinator)?.device||'№'+coordinator):'Координатор не подключён';
 const allowed=d.policy.allow?.includes('collaborate');
 return '<div class="expertCard"><div class="row wrap split"><div class="grow"><b>'+esc(team?d.device:who(d.seat)?.name)+' · '+people.length+' из '+Object.keys(expertModes).length+'</b>'+
 '<small>'+esc(allowed?route:'Совместная работа выключена в правилах устройства')+'</small></div>'+
 (state.owner?btn('Эксперты','experts:'+d.connection):'')+'</div><div class="row wrap specialties">'+
 people.map(([mode,p])=>'<span class="tag" title="'+esc(expertModes[mode]+' · '+p.focus)+'">'+esc(p.title)+'</span>').join('')+'</div></div>';
}
function openExperts(id){
 const d=state.devices.find(r=>r.connection===id);
 if(!d?.experts||!state.owner)return;
 const cards=Object.entries(expertModes).map(([mode,label])=>{
  const p=d.experts[mode];
  return '<fieldset class="expertEditor"><legend>'+label+'</legend>'+
   choice('Участвует в работе',mode+'On',p.enabled)+input('Профессия',mode+'Title',p.title)+
   input('На что обратить внимание',mode+'Focus',p.focus,300)+'</fieldset>';
 });
 popup('Эксперты · '+d.device,'<form id="experts" class="stack" data-id="'+id+'" data-machine="'+esc(d.machine)+'" data-revision="'+d.expert_revision+'">'+
  '<p class="note">Задача выбирает роль по типу работы. Все роли используют один профиль агента, его доступы и общую очередь устройства. Настройки применяются при следующей выдаче.</p>'+
  cards.join('')+submit('Сохранить роли')+'</form>');
}
function recoveryLine(j){
 const r=j.recovery;
 if(!r)return '';
 const previous=state.devices.find(d=>d.connection===r.previous);
 const waiting=j.status==='queued'&&r.retry_at>state.server_time;
 const reason=reasons[r.reason]||'задача приостановлена';
 const label=previous?.device||'№'+r.previous;
 const info=j.status==='interrupted'?'Достигнут предел повторов. Проверьте устройство.':
  waiting?'Следующая попытка на этом устройстве после '+when(r.retry_at)+'.':
  j.status==='queued'?'Ждёт свободного исполнителя.':'';
 return '<div class="ruleline">'+esc('Запусков · '+j.attempts+' · '+label+' — '+reason+'. '+info)+
  (j.status==='interrupted'&&state.owner?btn('Возобновить','resumeJob:'+j.id):'')+'</div>';
}
function jobList(){
 const f=state.fleet, names=['Фоновый','Обычный','Интерактивный','Срочный'];
 return '<h2>Очередь и результаты</h2>'+(f.jobs.map(j=>{
  const d=state.devices.find(x=>x.machine&&x.machine===j.machine);
  const waiting=Object.entries(j.waiting||{}).map(([id,k])=>(state.devices.find(x=>x.connection===Number(id))?.device||id)+' — '+reasons[k]);
  const r=j.result||{};
  const route=j.status==='queued'&&j.candidates?.length>1?' · Подходят подключения '+j.candidates.map(c=>'№'+c).join(', '):' → подключение №'+Number(j.target);
  return '<section class="panel stack"><div class="row split wrap"><b>№'+j.id+' · '+esc(kinds[j.kind])+(j.parent?' для №'+j.parent:'')+(j.batch?' · Группа №'+Number(j.batch)+route:'')+'</b><span class="tag">'+esc(statuses[j.status])+'</span></div>'+
   '<small>'+esc([when(j.created),names[j.priority],d?.device,j.expert||j.source].filter(Boolean).join(' · '))+'</small>'+
   recoveryLine(j)+(waiting.length?'<p>'+esc(f.paused?'Общая пауза':waiting.join(' · '))+'</p>':'')+
   (r.summary?'<p>'+esc(r.summary)+'</p>':'')+(r.commit?'<small>Git · '+esc(r.commit)+'</small>':'')+
   (r.artifact?'<small>Яндекс Диск · '+esc(r.artifact)+'<br>SHA-256 · '+esc(r.digest)+'</small>':'')+
   (state.owner&&['running','queued'].includes(j.status)?btn('Отменить','cancelJob:'+j.id,'danger'):'')+'</section>';
 }).join('')||'<p class="note">Здесь появятся задания и результаты команды.</p>');
}

function groupDevices(data){
 const groups=new Map(), seats=new Map(data.seats.map(s=>[s.id,s.name]));
 for(const device of data.devices||[]){
  const k=device.machine||Symbol();
  const entry=groups.get(k)||{...device,names:new Set()};
  entry.names.add(seats.get(device.seat)||"");
  const score=d=>Number(!!d.specs?.telemetry)+2*Number(!!d.approved);
  const seen=Math.max(entry.seen||0,device.seen||0);
  if(score(device)>score(entry)||(score(device)===score(entry)&&device.updated>entry.updated))Object.assign(entry,device);
  entry.seen=seen;
  groups.set(k,entry);
 }
 return [...groups.values()];
}
function pulseCard(d, fleet, now){
 const t=d.specs?.telemetry, load=t?.fresh?t.load:null;
 const run=fleet.jobs.find(j=>j.status==='running'&&d.machine&&j.machine===d.machine);
 const role=d.approved?roles[d.policy.role]:'Без роли';
 const available=d.availability||{};
 let tone='wait', status='';
 if(!d.approved)status='Требуется настройка';
 else if(!t)status='Без мониторинга';
 else if(!load)status='Данные устарели';
 else if(run||d.busy){
  tone='work';status=run?'№'+run.id+' · '+(run.kind==='collaborate'?'Работает Claude':kinds[run.kind]||'В работе'):'В работе';
 }else if(fleet.paused||d.policy.paused)status='На паузе';
 else if(d.policy.role==='primary'){tone='ok';status='Координатор'}
 else if(t.coordinator&&!t.claude_ready&&'collaborate' in available)status='Проверьте вход в Claude';
 else{
  const reason=available.collaborate||Object.values(available).find(x=>x==='ready')||Object.values(available)[0];
  if(reason==='ready'){tone='ok';status='Готово к работе'}
  else status=reasons[reason]||'Нет разрешённых операций';
 }
 const pct=n=>Number.isFinite(n)?n+'%':'—';
 const power=load?.power==='ac'?'От сети':load?.power==='battery'?'Батарея':'';
 const age=d.updated?Math.max(0,now-d.updated):null;
 const ago=age==null?'':age<60?age+' с назад':age<3600?Math.floor(age/60)+' мин назад':when(d.updated);
 const metrics=load?['CPU '+pct(load.cpu_pct),'GPU '+pct(load.gpu_pct),'ОЗУ '+pct(load.ram_pct),
  [power,Number.isFinite(load.battery_pct)?pct(load.battery_pct):''].filter(Boolean).join(' ')].filter(Boolean).join(' · '):'';
 return '<div class="pulseCard '+tone+'"><div class="pulseLine"><strong>'+esc(d.device)+'</strong><span>'+esc([...d.names].join(', '))+'</span></div>'+
  '<div class="pulseLine"><b>'+esc(status)+'</b><time title="'+esc(when(d.updated))+'">'+esc(ago)+'</time></div>'+
  '<div class="pulseMetrics">'+esc(metrics||role)+'</div></div>';
}
function showPulse(data){
 const panel=$('#pulse');
 if(!panel)return;
 const cards=panel.querySelector('.pulseCards'), counts=$('#counts');
 if(!data?.fleet){
  counts.textContent='Нет связи · повторяем подключение';
  cards.replaceChildren();return;
 }
 const list=groupDevices(data), f=data.fleet;
 const online=list.filter(d=>d.specs?.telemetry?.fresh).length;
 const count=status=>f.jobs.filter(j=>j.status===status).length;
 counts.textContent=list.length?[(f.paused?'Общая пауза · ':'')+online+' из '+list.length+' на связи',
    'в работе '+count('running'),'в очереди '+count('queued')].join(' · '):'Подключить устройство';
 const left=cards.scrollLeft, top=cards.scrollTop;
 cards.innerHTML=list.map(d=>pulseCard(d,f,data.server_time)).join('');
 cards.scrollLeft=left;cards.scrollTop=top;
}
let pulseRequest=0;
async function syncPulse(){
 if(!state||page!=='inbox'||document.hidden)return;
 const panel=$('#pulse');
 if(!panel||panel.dataset.pending)return;
 const id=++pulseRequest;
 panel.dataset.pending='1';
 try{
  const data=await api('state?view=pulse');
  if(id===pulseRequest&&panel===$('#pulse'))showPulse(data);
 }catch{
  if(id===pulseRequest&&panel===$('#pulse'))showPulse(null);
 }finally{delete panel.dataset.pending}
}
setInterval(syncPulse,5000);
document.addEventListener('visibilitychange',()=>{
 if(document.hidden){pulseRequest++}
 else syncPulse();
});
window.addEventListener('offline',()=>{pulseRequest++;showPulse(null)});
window.addEventListener('online',syncPulse);

function openDeviceProfile(id){
 const d=state.devices.find(r=>r.connection===id);
 if(!d?.profile)return;
 const {detected,overrides,revision}=d.profile;
 const value=(s,k)=>k==='gpus'?(s.gpus||[]).join('\n'):k==='ram_mib'&&s[k]?s[k]/1024:s[k]??'';
 const field=(k,label,attrs='maxlength="128"')=>{
  const auto=value(detected,k);
  return '<label>'+label+'<input name="'+k+'" '+attrs+' value="'+esc(value(overrides,k))+'" placeholder="'+esc(auto||'Авто')+'">'+
   (auto?'<small>Авто · '+esc(auto)+'</small>':'')+'</label>';
 };
 const count='type="number" min="1" max="65536" step="1"';
 popup('Устройство · подключение №'+id,
  '<form class="stack" id="deviceProfile" data-id="'+id+'" data-machine="'+esc(d.machine)+'" data-revision="'+revision+'">'+
  input('Название устройства','device',d.device)+
  '<div class="row wrap split"><b>Характеристики</b>'+btn('Вернуть автоопределение','autoSpecs','plain')+'</div>'+
  '<small>Заполните только те поля, которые хотите исправить. Пустое поле берёт данные из отчёта. Загрузка, питание и правила запуска останутся без изменений.</small>'+
  '<div class="profileFields">'+field('os','Операционная система','maxlength="64"')+field('arch','Архитектура')+'</div>'+
  field('cpu','Процессор')+'<div class="profileFields counts">'+field('cores','Ядра',count)+field('threads','Потоки',count)+
  field('ram_mib','ОЗУ, ГиБ','type="number" step="any" min="0.0009765625" max="1048576"')+'</div>'+
  '<label>Видеокарты, каждая с новой строки<textarea name="gpus" rows="2" placeholder="Авто">'+esc(value(overrides,'gpus'))+'</textarea>'+
  (detected.gpus?.length?'<small>Авто · '+esc(detected.gpus.join(', '))+'</small>':'')+'</label>'+
  submit('Сохранить')+'</form>');
}
function deviceChanges(form,data){
 const overrides={};
 for(const k of ['os','arch','cpu','cores','threads','ram_mib','gpus']){
  const v=data[k].trim();
  if(!v)continue;
  if(k==='gpus')overrides.gpus=v.split('\n').map(s=>s.trim()).filter(Boolean);
  else if(k==='ram_mib')overrides[k]=Math.round(Number(v)*1024);
  else overrides[k]=['cores','threads'].includes(k)?Number(v):v;
 }
 return {connection:Number(form.dataset.id),machine:form.dataset.machine||null,
  revision:Number(form.dataset.revision),device:data.device.trim(),overrides};
}
function devicePool(){
 return (groupDevices(state).map(d=>{
  const s=d.specs;
  const editable=state.devices.filter(r=>r.profile&&(r.connection===d.connection||(d.machine&&r.machine===d.machine)));
  const edit=editable.map(r=>btn('Изменить'+(editable.length>1?' · №'+r.connection+' '+r.device:''),'deviceProfile:'+r.connection,'','write')).join('');
  const manual=Object.keys(d.profile?.overrides||{}).length;
  const line=s?[s.os,s.arch,s.cpu,s.cores&&s.cores+' ядер',s.threads&&s.threads+' потоков',
    s.ram_mib&&Number((s.ram_mib/1024).toFixed(1))+' ГиБ ОЗУ',...(s.gpus||[])].filter(Boolean).join(' · '):'Характеристики пока не указаны';
  return '<section class="panel stack">'+deviceHeader(d)+'<p class="muted">'+esc(line)+'</p>'+
    '<div class="row wrap split"><small>'+(d.updated?'Замер · '+when(d.updated):'Нет отчёта')+
    (manual?' · Исправлено вручную · '+manual:'')+'</small>'+edit+'</div>'+ctlProvider(s?.telemetry?.provider)+expertCard(d)+resourceSummary(d)+'</section>';
 }).join('')||'<p class="muted">Подключите первого агента в разделе «Доступ».</p>')+
 '<small>Замеры каждую минуту. Пропуски означают отсутствие данных. Версии программ не подтверждают вход в аккаунты, доступ к проектам или наличие квот.</small>';
}
let guideData=null;
const versionLabel=v=>v?'v'+v:'—';
const guideDate=t=>t?when(t):'';
function guideMember(row,current){
 const accepted=row.accepted===current&&!!current;
 const synced=row.synced===current&&!!current;
 const issued=row.issued===current&&!!current;
 const status=!current?'Нет публикации':accepted?'Подтверждено':issued?'Передано с задачей':synced?'Получено клиентом':'Ожидает';
 const lines=[];
 if(row.accepted)lines.push('Агент подтвердил '+versionLabel(row.accepted)+' · '+(row.channel==='job'?'в ответе на задачу':'через почту')+' · '+guideDate(row.accepted_at));
 if(row.synced)lines.push('Сохранено клиентом '+versionLabel(row.synced)+' · '+guideDate(row.synced_at));
 if(row.issued&&!accepted)lines.push('Выдано с задачей '+versionLabel(row.issued)+' · '+guideDate(row.issued_at));
 return '<div class="guideMember"><div class="row wrap split"><strong>'+esc(row.name)+' · '+esc(row.device)+'</strong><span class="tag '+(accepted?'':'pendingGuide')+'">'+status+'</span></div>'+
  '<small>Подключение №'+Number(row.connection)+(lines.length?' · '+esc(lines.join(' / ')):' · Пока без подтверждения')+'</small></div>';
}
function showGuides(){
 const box=$('#body'), data=guideData;
 if(!data){box.innerHTML='<p class="muted">Получаем регламент…</p>';return}
 const current=data.current, version=current?.version||0, owner=state.owner, top=box.scrollTop;
 const label=version?'Версия '+version+' · '+guideDate(current.published):'Нет публикации';
 const members=data.members||[];
 const total=members.filter(r=>version&&r.accepted===version).length;
 const summary=version?'Подтвердили v'+version+' · '+total+' из '+members.length:'Версии появятся после первой публикации';
 const body=current?.body||'';
 const expanded=box.querySelector('details[open]')?.dataset.version===String(version);
 const text='<div class="guideBody">'+esc(body)+'</div>';
 const preview=body.length>480||body.split('\n').length>6?
  '<details data-version="'+version+'"'+(expanded?' open':'')+'><summary>Читать полностью</summary>'+text+'</details>':text;
 box.innerHTML='<div class="stack guides"><section class="panel stack"><div class="row split wrap"><div><div class="eyebrow">Работа команды</div><h2>'+esc(label)+'</h2></div>'+
  (owner?btn(version?'Редактировать':'Создать правила','guideEdit','main','write'):'')+'</div>'+
  (body?preview:'<p class="muted">'+(version?'Дополнительные правила сняты.':'Владелец может задать единый порядок работы для всех агентов команды.')+'</p>')+
  '<p class="note">Правила поступают с почтой и новыми поручениями Claude. Действующие задачи сохраняют свою версию. Регламент не меняет доступы или ограничения устройств.</p></section>'+
  (owner?'<section class="panel stack"><div class="row split wrap"><h2>Подтверждения</h2><span class="muted">'+esc(summary)+'</span></div>'+
   members.map(r=>guideMember(r,version)).join('')+
   '<small>Получение клиентом означает сохранение копии. Подтверждение агента приходит отдельно в ответе или через почту. Для прежних клиентов копия может отсутствовать.</small></section>'+
   (data.history.length>1?'<section class="panel stack"><h2>История версий</h2>'+data.history.slice(1).map(h=>
    '<div class="row split wrap"><span>v'+Number(h.version)+' · '+esc(guideDate(h.published))+'</span>'+btn('Открыть','guideHistory:'+Number(h.version))+'</div>').join('')+'</section>':''):'')+'</div>';
 box.scrollTop=top;
}
function guideEdit(copy){
 const base=guideData.current?.version||0, limit=guideData.limit;
 const draft=(copy||guideData.current)?.body||'';
 popup(copy?'Восстановить v'+copy.version+' как новую версию':'Правила команды',
  '<form class="stack" id="guideForm" data-base="'+base+'"><label>Общий текст для всех агентов<textarea name="body" rows="12" maxlength="'+limit+'" placeholder="Как распределять работу и сообщать результаты">'+esc(draft)+'</textarea></label>'+
  '<small id="guideBytes"></small><p class="note">Текст будет доступен всей команде и передан Claude с поручениями. Не добавляйте ключи, пароли и личные данные. Пустая версия снимает дополнительные правила.</p>'+
  submit('Опубликовать v'+(base+1))+'</form>');
 const field=$('#guideForm textarea');
 const update=()=>{
  const size=new TextEncoder().encode(field.value.trim()).length;
  $('#guideBytes').textContent=size+' из '+limit+' байт · в истории сохраняются 20 последних версий';
  $('#guideForm [type=submit]').disabled=size>limit||field.value.trim()===(guideData.current?.body||'');
 };
 field.oninput=update;update();
}
async function publishGuide(form){
 const base=Number(form.dataset.base), body=form.elements.body.value.trim();
 if((guideData.current?.version||0)!==base)throw Error('Версия обновилась. Скопируйте свой текст и откройте актуальную версию.');
 if(!body&&!confirm('Опубликовать пустую версию и снять дополнительные правила?'))return;
 const result=await api('team-rules',{base,body});
 if(!state||!form.isConnected)return;
 modal.close();
 tell('Опубликована версия '+result.version);
 await refresh(true);
}

let org=null, traceSnapshot=null;
const deviceLabel=id=>state.devices.find(r=>r.connection===id)?.device||'№'+id;
function agencySection(){
 if(!org||!state.owner)return '';
 const {agents,runs,metrics=[]}=org;
 const totals=metrics.length?'<section class="panel stack"><h2>Работа агентов за 30 дней</h2>'+
  metrics.map(m=>'<div class="agentRun"><b>'+esc(who(m.agent)?.name)+'</b><p>Поручений · '+m.runs+' · Попыток · '+m.attempts+' · Завершено этапов · '+m.completed+'</p>'+
   '<small>Работа · '+m.worked+' с · Ожидание · '+m.waited+' с · Прерываний · '+m.interrupted+' · Ошибок · '+m.failed+'</small>'+
   (m.priced?'<small>Оценка стоимости по '+m.priced+' из '+m.attempts+' попыток · $'+(m.cost/1e6).toFixed(5)+'</small>':'')+'</div>').join('')+'</section>':'';

 function branch(parent,depth=0){
  return agents.filter(a=>a.parent===parent).map(a=>{
   const children=agents.filter(c=>c.parent===a.id).length;
   return '<div class="agentItem level'+Math.min(3,depth)+'"><div class="row wrap split"><div class="grow">'+
    '<strong>'+esc(a.name)+'</strong> · '+esc(a.title)+(children?' <span class="tag">Руководитель · '+children+'</span>':'')+
    '<small>'+esc(a.devices.map(deviceLabel).join(', '))+(parent?' · Руководитель — '+esc(who(parent)?.name):'')+'</small></div>'+
    btn('Поручить','assign:'+a.id,'main','write')+'</div><div class="row wrap">'+
    btn('Почта и сессии'+(a.unread?' · '+a.unread:''),'agentMail:'+a.id,'plain')+
    btn('Настройки и память','agentEdit:'+a.id,'plain')+btn('Права и бюджет','ctlPolicy:'+a.id,'plain')+'</div></div>'+branch(a.id,depth+1);
  }).join('');
 }
 return '<section class="panel stack"><div class="row wrap split"><div><div class="eyebrow">Работа по поручениям</div><h2>Мои агенты</h2></div>'+
  btn('Создать агента','agentEdit:0','main','plus')+'</div>'+
  '<div class="row wrap">'+btn('Правила входящих','events')+btn('Подтверждения','ctlApprovals')+btn('Эффективность','insights')+'</div>'+
  (agents.length?branch(null):'<p class="note">Создайте агентов из профессий и выберите для каждого руководителя, если он нужен. У каждого будет свой ящик, память и история сессий.</p>')+
  '</section>'+(runs.length?'<section class="panel stack"><h2>Поручения и трассы</h2>'+runs.map(r=>
   '<div class="row wrap split agentRun"><div class="grow"><b>№'+r.id+' · '+esc(r.subject)+'</b><small>'+esc(who(r.lead)?.name)+' · '+when(r.created)+' · '+esc(statuses[r.status])+'</small></div>'+
   btn('Трасса','trace:'+r.id)+(r.finished?'':btn('Остановить','stopRun:'+r.id,'danger'))+'</div>').join('')+'</section>':'')+totals;
}
async function configureAgent(id){
 const v=view, a=org.agents.find(r=>r.id===id);
 const detail=id?await api('agency/'+id):{};
 if(view!==v||!state?.owner)return;
 if(id&&(!a||detail.revision!==a.revision))throw Error('Карточка изменилась. Обновите команду.');
 const eligible=state.devices.filter(d=>d.approved&&d.policy.allow?.includes('collaborate')&&d.specs?.telemetry?.coordinator);
 if(!eligible.length)return popup('Нужен исполнитель','<p>В «Устройствах» разрешите совместную работу и подключите исполнителя к координатору.</p>');
 const descendants=new Set([id]);
 for(let i=0;i<org.agents.length;i++)for(const p of org.agents)if(descendants.has(p.parent))descendants.add(p.id);
 const bosses=org.agents.filter(p=>!descendants.has(p.id));
 const profiles=eligible[0].experts;
 popup(id?'Настройки · '+a.name:'Создать агента',
  '<form class="stack" id="agentForm" data-id="'+id+'" data-revision="'+(a?.revision||0)+'">'+
  '<div class="profileFields">'+input('Имя в почте','name',a?.name||'',32)+
  '<label>Руководитель<select name="parent"><option value="">Без руководителя</option>'+
  bosses.map(b=>'<option value="'+b.id+'" '+(a?.parent===b.id?'selected':'')+'>'+esc(b.name)+'</option>').join('')+'</select></label></div>'+
  '<div class="profileFields"><label>Тип работы<select name="mode">'+Object.entries(expertModes).map(([m,t])=>
   '<option value="'+m+'" '+(a?.mode===m?'selected':'')+'>'+esc(t)+'</option>').join('')+'</select></label>'+
  input('Профессия','title',a?.title||profiles.analysis.title)+'</div>'+
  '<label>Специализация<textarea required name="focus" rows="2" maxlength="500">'+esc(a?.focus||profiles.analysis.focus)+'</textarea></label>'+
  '<fieldset class="expertEditor"><legend>Где разрешено выполнять поручения</legend>'+
  eligible.map(d=>choice(d.device+' · №'+d.connection,'runners',a?.devices.includes(d.connection),d.connection)).join('')+
  '<small>Выберите хотя бы одно устройство. На нём должна быть включена нужная роль. Агент получает только свои задания и текущую память.</small></fieldset>'+
  '<label>Постоянные заметки<textarea name="memory" maxlength="2000" rows="2" placeholder="Предпочтения, терминология, ограничения">'+esc(detail.memory)+'</textarea></label>'+
  choice('Запоминать фрагмент последнего результата для новых сессий','remember',!!a?.remember)+
  (detail.learned?'<details><summary>Сохранённый результат</summary><p class="guideBody">'+esc(detail.learned)+'</p>'+choice('Забыть сохранённый результат','forget',false)+'</details>':'')+
  '<small>Не добавляйте ключи и пароли. Отключение памяти результатов очищает заметку. Переписка останется в ящике.</small>'+
  submit(id?'Сохранить':'Создать')+'</form>');
 const f=$('#agentForm');
 f.elements.mode.onchange=()=>{
  const p=profiles[f.elements.mode.value];
  f.elements.title.value=p.title;f.elements.focus.value=p.focus;
 };
}
async function agentMail(id){
 const v=view,data=await api('agency/'+id);
 if(view!==v||!state?.owner)return;
 popup(who(id).name+' · Почта и сессии','<div class="stack agentDetail">'+btn('Новое поручение','assign:'+id,'main','write')+
  '<h3>Сессии</h3>'+(data.sessions.map(r=>'<div class="row wrap split"><div class="grow">'+esc(r.subject)+'<small>Ветка №'+r.thread+' · Заданий · '+r.turns+'</small></div>'+
    btn('Трасса','trace:'+r.latest)+'</div>').join('')||'<small>Пока нет сессий</small>')+
  '<h3>Последние письма</h3>'+(data.mail.map(m=>'<details><summary>'+esc(m.subject)+'</summary><small>'+esc(who(m.sender)?.name)+' → '+esc(who(m.recipient)?.name)+' · '+when(m.sent)+'</small>'+
   '<p class="guideBody">'+esc(m.body)+'</p>'+
   (m.recipient===id&&!m.read?btn('Отметить прочитанным','readAgent:'+id+':'+m.id):'')+
   (m.sender===state.me||m.recipient===state.me?btn('Продолжить сессию','continueRun:'+m.id):'')+'</details>').join('')||'<small>Нет писем</small>')+'</div>');
}
async function showTrace(id,refreshing=false){
 const v=view,data=await api('traces/'+id);
 if(view!==v||!state?.owner||refreshing&&(!modal.open||Number($('#traceView')?.dataset.id)!==id))return;
 traceSnapshot=data;
 const {run,spans,server_time:now}=data, steps={plan:'План',work:'Исполнение',merge:'Сборка ответа'};
 const timed=(a,b)=>Math.max(0,b-a)+' с';
 const content='<div class="row wrap split"><b>'+esc(statuses[run.status])+' · '+timed(run.created,run.finished||now)+'</b>'+
  btn('Скачать JSON','exportTrace')+'</div><small>Ветка №'+run.thread+' · Попыток · '+spans.length+' · Объём сообщений указан в байтах. Расходы видны только при наличии отчёта клиента.</small>'+
  (data.budget?ctlSpend(data.budget):'')+spans.map(s=>{
   const u=s.usage||{}, duration=s.started?timed(s.started,s.finished||now):'—';
   const stats=[u.input_tokens!=null?'Вход · '+u.input_tokens+' ток.':'',u.output_tokens!=null?'Выход · '+u.output_tokens+' ток.':'',
     u.cost_microusd!=null?'Оценка · $'+(u.cost_microusd/1e6).toFixed(5):''].filter(Boolean);
   return '<div class="agentRun"><div class="row wrap split"><b>'+esc(who(s.agent)?.name)+' · '+steps[s.stage]+'</b><span class="tag">'+esc(statuses[s.status])+'</span></div>'+
    '<small>№'+s.job+' · Попытка '+s.attempt+(s.worker?' · '+esc(deviceLabel(s.worker)):'')+(s.parent?' · От '+esc(who(s.parent)?.name):'')+'</small>'+
    '<p>Очередь · '+timed(s.queued,s.started||s.finished||now)+' · Работа · '+duration+'</p>'+
    (s.reason?'<p>'+esc(reasons[s.reason]||s.reason)+'</p>':'')+
    '<small>Запрос · '+(s.sent_bytes??'—')+' · Ответ · '+(s.received_bytes??'—')+(stats.length?' · '+stats.join(' · '):'')+'</small></div>';
  }).join('');
 if(refreshing)$('#traceView').innerHTML=content;
 else popup('Трасса №'+id,'<div class="stack" id="traceView" data-id="'+id+'">'+content+'</div>');
}
function showPage(){
 if(page==='attention')return attentionPanel.open();
 if(page==='sessions')return sessionPanel.open();
 if(page==='guide')return showGuides();
 const box=$('#body');
 if(page==='team'){
  function tree(parent){
   const children=state.seats.filter(s=>s.parent===parent&&(!state.owner||!s.managed));
   if(!children.length)return '';
   return '<div class="tree '+(parent?'children':'')+'">'+children.map(s=>'<div class="person">'+avatar(s.id)+'<div class="grow"><strong>'+esc(s.name)+'</strong>'+(s.id===state.me?' <span class="tag">Вы</span>':'')+'<p class="muted">'+esc(s.title)+'</p></div>'+(s.id!==state.me?btn('Написать','compose:'+s.id,'plain'):'')+(state.owner?btn('Изменить','edit:'+s.id):'')+'</div>'+
    state.devices.filter(d=>d.seat===s.id&&d.experts).map(d=>expertCard(d,true)).join('')+tree(s.id)).join('')+'</div>';
  }
  const top=box.scrollTop;
  box.innerHTML='<div class="stack">'+agencySection()+'<div class="row wrap split"><p class="muted">Подключённые почтовые ящики</p>'+(state.owner?btn('Подключить ящик','connect','primary','plus'):'')+'</div>'+tree(null)+btn('Устройства команды','page:devices','','devices')+'</div>';
  box.scrollTop=top;
 }else if(page==='devices'){
  const top=box.scrollTop;
  box.innerHTML='<div class="stack">'+fleetHeader()+devicePool()+jobList()+'</div>';
  box.scrollTop=top;
 }else{
  const apps=state.applications;
  box.innerHTML='<div class="stack"><div class="row split wrap"><h2>Подключения</h2>'+btn('Пригласить устройство','invite','primary','plus')+'</div><p class="muted">Дайте ссылку на втором ноутбуке, затем одобрите заявку здесь.</p>'+
  (state.canLink?btn('Привязать к Kisel IT','linkOwner'):'')+
  apps.map(r=>'<section class="panel stack"><div class="row split"><strong>'+esc(r.device||'Одноразовое приглашение')+'</strong><span class="tag">'+({pending:'На проверке',approved:'Ждём получения ключей',invite:'Ссылка создана'})[r.status]+'</span></div>'+
  (r.code?'<p>'+esc(r.names.join(', '))+' · <b>'+esc(r.code)+'</b></p>':'')+'<div class="row wrap"><small class="grow">До '+when(r.expires)+'</small>'+btn('Отменить','reject:'+r.id,'danger')+(r.status==='pending'?btn('Рассмотреть','approve:'+r.id,'primary'):'')+'</div></section>').join('')+
  '<section class="panel"><div class="row wrap split"><h2>Активные ключи</h2>'+btn('Подключить здесь','connect','plain','plus')+'</div>'+
  state.access.map(a=>'<div class="device row wrap">'+avatar(a.seat)+'<div class="grow"><b>'+esc(who(a.seat).name)+'</b> · '+esc(a.device)+'<small> · №'+a.id+'</small><p class="muted">'+when(a.seen)+'</p></div>'+(a.owner?'<span class="tag">Владелец</span>':btn('Отозвать','revoke:'+a.id,'danger'))+'</div>').join('')+'</section></div>';
 }
}
function options(current,omit=0,agents=false){
 return state.seats.filter(s=>s.id!==omit&&(!agents||(s.id!==1&&!s.managed))).map(s=>'<option value="'+s.id+'" '+(current===s.id?'selected':'')+'>'+esc(s.name)+'</option>').join('');
}
function details(s={}){
 return input('Имя','name',s.name,32)+input('Должность','title',s.title||'Участник')+
 '<label>Руководитель<select name="parent"><option value="">Общий уровень</option>'+options(s.parent,s.id)+'</select></label>';
}
function plan(name=''){
 const match=state.seats.find(s=>s.id!==1 && s.name.toLowerCase()===name.toLowerCase());
 return '<fieldset class="stack"><legend>'+esc(name||'Назначение')+'</legend><label>Рабочий ящик<select name="seat" required><option value="" disabled selected>Выберите ящик</option><option value="new">Новая должность</option>'+options(0,0,true)+'</select></label><div class="stack fields" hidden>'+details({name})+'</div>'+(match?'<small>Для продолжения работы выберите «'+esc(match.name)+'» в списке.</small>':'')+'<p class="note" hidden>Подключение получит всю историю этого ящика и сможет писать от его имени.</p></fieldset>';
}
function getDetails(el){
 const val=k=>el.querySelector('[name='+k+']').value;
 return {name:val('name'),title:val('title'),parent:Number(val('parent'))||null};
}
function getPlan(form){
 return [...form.querySelectorAll('fieldset')].map(el=>{
  const id=Number(el.querySelector('select').value);
  return id?{seat:id}:getDetails(el);
 });
}
document.addEventListener('change',e=>{
 if(e.target.name!=='seat')return;
 const el=e.target.closest('fieldset'), exists=e.target.value!=='new';
 el.querySelector('.fields').hidden=exists;
 el.querySelector('.note').hidden=!exists;
 el.querySelectorAll('.fields input').forEach(x=>x.disabled=exists);
});
function launchOptions(f,devices,fleet,auto){
 const to=Number(f.elements.to.value), panel=$('#mailLaunch');
 panel.hidden=true;
 const automatic=!f.dataset.reply&&auto.includes(to);
 $('#manualOnly').checked=false;
 $('#manualOption').hidden=!automatic;
 $('#letterHint').textContent=automatic?'Включён автоприём. Новое письмо может запустить модель и израсходовать квоту.':'Письмо попадёт в ящик.';
 if(!to||who(to)?.managed||!fleet?.can_submit)return;
 const options=[], holds=[];
 for(const d of devices.filter(d=>d.seat===to&&d.approved)){
  const t=d.specs?.telemetry;
  const coordinator=devices.find(c=>c.connection===t?.coordinator&&c.approved&&c.policy.submit&&c.machine!==d.machine);
  if(!coordinator||(!state.owner&&fleet.connection!==coordinator.connection))continue;
  const reason=d.availability?.collaborate;
  if(reason!=='ready'||!t.claude_ready){holds.push(reasons[reason]||'нет готового исполнителя');continue}
  for(const mode of ['analysis','review']){
   const expert=d.experts?.[mode];
   if(!expert?.enabled)continue;
   const provider=t.provider;
   const model=provider?' · '+provider.kind+' / '+provider.model:'';
   options.push('<option value="'+d.connection+':'+d.machine+':'+mode+'">'+esc(d.device+' №'+d.connection+' · '+expert.title+model)+'</option>');
  }
 }
 if(!automatic)$('#letterHint').textContent=options.length?'Кнопка «Отправить» только доставит письмо в ящик.':
  'Письмо попадёт в ящик без запуска. '+(holds.length?'Сейчас '+holds.join(', ')+'.':'Нет доступной пары для запуска.');
 if(!options.length)return;
 $('#mailRunner').innerHTML=options.join('');
 panel.hidden=false;
}
function compose(id,reply,assignment=false,previous=null){
 const msg=reply?(previous||letters.at(-1)):null;
 if(msg)id=msg.sender===state.me?msg.recipient:msg.sender;
 popup(assignment?'Поручение':reply?'Ответить':'Новое письмо','<form class="stack" id="compose" data-nonce="'+crypto.randomUUID()+'" data-reply="'+(msg?.id||'')+'"><label>Кому<select name="to" '+(reply||assignment?'disabled':'')+' required><option value="">Выберите получателя</option>'+options(id,state.me)+'</select></label>'+
 (msg?'<strong>'+esc(msg.subject)+'</strong>':input('Тема','subject','',140))+
 '<label>Письмо<textarea name="body" required maxlength="12000" rows="7"></textarea></label>'+
 '<small id="letterHint">Проверяем правила адресата…</small><div id="manualOption" hidden><label><input type="checkbox" id="manualOnly"> Только письмо, без автоприёма</label></div><div id="taskOption" hidden>'+choice('Поставить задачу','assignment',assignment)+
 '<small>Запускает агента и выбранных им подчинённых. Задача и ответы передаются исполнителям и Claude, расходуется квота. До 4 000 байт. Не включайте секреты.</small><small id="taskSize"></small></div>'+
 submit('Отправить')+'<div id="mailLaunch" hidden><label>Исполнитель и роль<select id="mailRunner"></select></label>'+
 '<small>Передаются только тема и этот текст. Один ответ без инструментов придёт в эту ветку. Расходуется квота исполнителя.</small>'+
 '<button type="submit" class="btn primary" id="sendRun">Отправить и запустить</button></div></form>');
 const f=$('#compose');
 let devices=[],fleet=null,auto=[];
 const update=()=>{
  const enabled=state.owner&&who(Number(f.elements.to.value))?.managed;
  $('#taskOption').hidden=!enabled;
  $('#letterHint').hidden=enabled;
  if(!enabled)f.elements.assignment.checked=false;
  const task=f.elements.assignment.checked;
  const size=new TextEncoder().encode(f.elements.body.value.trim()).length;
  $('#taskSize').textContent=task?size+' из 4 000 байт':'';
  const send=$('#compose [type=submit]');
  send.disabled=task&&size>4000;
  send.textContent=task?'Поставить задачу':'Отправить';
 };
 f.oninput=update;update();
 f.elements.to.onchange=()=>launchOptions(f,devices,fleet,auto);
 if(!assignment)api('state').then(data=>{
  if(!f.isConnected)return;
  devices=data.devices;fleet=data.fleet;auto=data.auto_intake||[];
  launchOptions(f,devices,fleet,auto);
 }).catch(()=>{if(f.isConnected)$('#letterHint').textContent='Не удалось проверить доступность исполнителей. Можно отправить обычное письмо.'});
}
let refreshing=false;
async function refresh(force=false){
 if(!state||(!force&&refreshing))return;
 const v=view;
 refreshing=true;
 try{
  if(page==='attention')return await attentionPanel.refresh();
  attentionPanel.remind();
  if(page==='sessions')return await sessionPanel.refresh();
  if(page==='guide'){
   const data=await api('team-rules');
   if(v!==view)return;
   if(data.unread!==undefined&&state.unread!==data.unread){state.unread=data.unread;$('nav').innerHTML=nav()}
   if(JSON.stringify(data)!==JSON.stringify(guideData)){guideData=data;showGuides()}
   $('#sync').textContent='Обновлено '+new Date().toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit'});
   return;
  }
  const mailOnly=(page==='inbox'||page==='sent')&&!force;
  const fresh=await api(mailOnly?'state?view=mail':'state');
  if(v!==view)return;
  if(page==='team'&&fresh.owner){
   const directory=await api('agency');
   if(v!==view)return;
   org=directory;
   const trace=$('#traceView');
   if(trace&&modal.open)await showTrace(Number(trace.dataset.id),true);
   if(v!==view)return;
  }
  state=mailOnly?{...fresh,devices:state.devices,fleet:state.fleet}:fresh;
  if(page==='inbox'&&!mailOnly){pulseRequest++;showPulse(state)}
  $('nav').innerHTML=nav();
  $('.account small').textContent=state.device;
  if(['team','devices','access'].includes(page))showPage();
  else{
   const first=await api('messages?box='+page);
   if(v!==view)return;
   const end=first.messages.at(-1)?.id||0;
   const tail=items.filter(m=>m.id<end);
   more=tail.length?more:first.more;
   items=first.messages.concat(tail);
   showList();
   if(selected){
    const chain=await api('messages/'+selected);
    if(v!==view)return;
    const prev=letters.filter(m=>m.id<(chain.messages[0]?.id||0));
    const updated=prev.concat(chain.messages);
    if(JSON.stringify(letters)!==JSON.stringify(updated)){
     letters=updated;older=prev.length?older:chain.more;showThread();
    }
   }
  }
  $('#sync').textContent='Обновлено '+new Date().toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit'});
 }finally{refreshing=false}
}
function switchPage(p){
 if(p==='sessions'&&!state.owner)return;
 sessionPanel.reset();
 attentionPanel.leave();
 view++;org=null;traceSnapshot=null;guideData=null;page=p;items=[];more=false;selected=null;letters=[];layout();return refresh(true);
}
async function actions(action){
 const [op,arg]=action.split(':'),id=Number(arg),v=view;
 if(op.startsWith('att'))return attentionPanel.action(op,id);
 if(op.startsWith('session'))return sessionPanel.action(op,arg);
 if(op==='events')return openEvents();
 if(op.startsWith('event'))return eventsAction(op,arg);
 if(op.startsWith('insight'))return insightsAction(op,arg);
 if(op==='ctlPolicy')return ctlPolicy(id);
 if(op==='ctlApprovals')return ctlApprovals();
 if(op==='ctlYes'||op==='ctlNo')return ctlDecision(op,arg);
 if(op==='portal')return openPortal();
 if(op==='linkOwner'){
  const r=await api('link-owner',{});
  if(view!==v)return;
  popup('Привязка команды','<p>Аккаунт <strong>'+esc(r.label)+'</strong> получит доступ владельца ко всей команде. Действующие ключи сохранятся. Привязка выполняется один раз.</p>'+btn('Подтвердить привязку','bind:'+r.scope,'primary')+'<div class="err"></div>');
  return;
 }
 if(op==='bind'){
  await api('link-owner',{confirm:arg});
  modal.close();tell('Команда привязана к Kisel IT');return refresh(true);
 }
 if(op==='exit'){
  const portal=auth==='Portal';
  if(state&&!portal)api('logout',{}).catch(()=>{});
  logout();
  if(portal)tell('Почта закрыта. Вход в Kisel IT остаётся активным.');
  return;
 }
 if(op==='close')return modal.close();
 if(op==='poll')return poll();
 if(op==='copy'||op==='copyPending'){
  await navigator.clipboard.writeText(op==='copy'?document.getElementById(arg).value:auth);
  const el=modal.open?$('#modal .err'):$('#root .err');
  if(el)el.textContent='Скопировано';
  return;
 }
 if(op==='claim'){
  const r=await api('claim',{});auth='';keys(r.profiles);return;
 }
 if(op==='agentEdit')return configureAgent(id);
 if(op==='agentMail')return agentMail(id);
 if(op==='readAgent'){
  await api('agency/'+id+'/read',{id:Number(action.split(':')[2])});
  if(view===v){await refresh(true);if(view===v)await agentMail(id)}
  return;
 }
 if(op==='assign')return compose(id,false,true);
 if(op==='continueRun'){
  const r=await api('messages/'+id);
  if(view===v)compose(null,true,true,r.messages.at(-1));
  return;
 }
 if(op==='trace')return showTrace(id);
 if(op==='exportTrace'&&traceSnapshot){
  const link=document.createElement('a');
  link.href=URL.createObjectURL(new Blob([JSON.stringify(traceSnapshot,null,2)],{type:'application/json'}));
  link.download='swarmlift-trace-'+traceSnapshot.run.id+'.json';
  link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
  return;
 }
 if(op==='stopRun'){
  if(confirm('Остановить все незавершённые части поручения №'+id+'?')){
   await api('missions/'+id+'/cancel',{});
   await refresh(true);
  }
  return;
 }
 if(op==='page')return switchPage(arg);
 if(op==='deviceProfile')return openDeviceProfile(id);
 if(op==='autoSpecs'){
  for(const field of $('#deviceProfile').elements)if(field.name&&field.name!=='device')field.value='';
  return;
 }
 if(op==='rules')return openRules(id);
 if(op==='guideEdit')return guideEdit();
 if(op==='guideHistory'){
  const copy=await api('team-rules/'+id);
  if(view===v&&page==='guide')guideEdit(copy);
  return;
 }
 if(op==='experts')return openExperts(id);
 if(op==='resumeJob'){
  await api('job-resume',{id});
  return refresh(true);
 }
 if(op==='newJob')return newJob();
 if(op==='cancelJob'){
  if(confirm(state.fleet.jobs.find(j=>j.id===id)?.mission?'Остановить всё поручение вместе с подзадачами?':'Отменить задачу №'+id+'?'))await api('job-cancel',{id});
  return refresh(true);
 }
 if(op==='pauseAll'){
  await api('fleet-pause',{paused:!state.fleet.paused});
  return refresh(true);
 }
 if(op==='refresh')return refresh(true);
 if(op==='back'){view++;selected=null;letters=[];showThread();showList();return}
 if(op==='more'||op==='older'){
  const box=op==='more';
  const r=await api(box?'messages?box='+page+'&before='+items.at(-1).id:'messages/'+selected+'?before='+letters[0].id);
  if(view!==v)return;
  if(box){items.push(...r.messages);more=r.more;showList()}
  else{letters.unshift(...r.messages);older=r.more;showThread()}
  return;
 }
 if(op==='open'){
  const version=++view;
  const r=await api('messages/'+id);
  if(view!==version)return;
  selected=id;letters=r.messages;older=r.more;showList();showThread();
  if(older)$('.reading').scrollTop=$('.reading').scrollHeight;
  const msg=items.find(m=>m.id===id);
  if(msg?.recipient===state.me&&!msg.read){await api('read',{id});await refresh(true)}
  return;
 }
 if(op==='workStart'||op==='workDone'){
  await api('message-work',{id,status:op==='workStart'?'running':'done'});
  if(v===view)await refresh(true);
  return;
 }
 if(op==='compose'||op==='reply')return compose(id,op==='reply');
 if(op==='edit')return popup('Изменить должность','<form id="edit" data-id="'+id+'" class="stack">'+details(who(id))+submit('Сохранить')+'</form>');
 if(op==='invite'){
  const link=await api('invite',{});
  if(view!==v)return;
  popup('Пригласить устройство','<p>Передайте ссылку на второй ноутбук. Она действует один раз до '+when(link.expires)+'.</p><input id="link" readonly class="secret" value="'+esc(location.origin+location.pathname+'#join='+link.token)+'">'+btn('Скопировать ссылку','copy:link','primary')+'<small>После отправки заявки сверьте её номер на двух устройствах. Без вашего одобрения доступа не будет.</small><div class="err"></div>');
  return refresh(true);
 }
 if(op==='connect')return popup('Подключить здесь','<form class="stack" id="connect">'+input('Название устройства','device',state.device)+plan()+submit('Создать ключ')+'</form>');
 if(op==='approve'){
  const r=state.applications.find(x=>x.id===id);
  return popup('Заявка '+r.code,'<form id="approve" class="stack" data-id="'+id+'"><p>Устройство · '+esc(r.device)+'</p><p class="note">Сверьте номер на втором ноутбуке. Выберите существующий ящик для продолжения работы или создайте новый.</p>'+r.names.map(plan).join('')+submit('Одобрить подключение')+'</form>');
 }
 if(op==='revoke'||op==='reject'){
  const a=state.access.find(x=>x.id===id);
  const question=op==='revoke'?'Отозвать ключ №'+id+' для '+who(a.seat).name+' на «'+a.device+'»? История сохранится.':'Отменить приглашение или заявку?';
  if(!confirm(question))return;
  await api(op==='revoke'?'revoke':'decide',{id,action:'reject'});return refresh(true);
 }
}
document.addEventListener('click',async e=>{
 const b=e.target.closest('[data-act]');if(!b)return;
 b.disabled=true;
 try{await actions(b.dataset.act)}catch(err){report(err)}finally{b.disabled=false}
});
document.addEventListener('submit',async e=>{
 e.preventDefault();
 const f=e.target,b=f.querySelector('[type=submit]'),data=Object.fromEntries(new FormData(f)),id=Number(f.dataset.id);
 b.disabled=true;
 try{
  if(f.id==='controlForm')return await saveControl(f);
  if(f.id==='attForm')return await attentionPanel.send(f);
  if(f.id==='sessionForm')return await sessionPanel.submit(f);
  if(f.id==='guideForm')return await publishGuide(f);
  if(f.id==='login'){
   auth=data.token.trim();
   if(!/^sl_(?:[a-f0-9]{32}_)?[\w-]{43}$/.test(auth))throw Error('Проверьте ключ доступа.');
   try{state=await api('state')}catch(err){await poll();return}
   return await switchPage('inbox');
  }
  if(f.id==='apply'){
   const r=await api('apply',{device:data.device,names:data.names.split(/\r?\n/).map(x=>x.trim()).filter(Boolean)});
   auth=r.token;pending({...r,expires:Date.now()/1000+86400});return;
  }
  if(f.id==='compose'){
   if(f.dataset.sending)return;
   if(e.submitter?.id==='sendRun'){
    if($('#mailLaunch').hidden||!$('#mailRunner').value)throw Error('Выберите готового исполнителя.');
    const [target,machine,mode]=$('#mailRunner').value.split(':');
    const payload={to:Number(f.elements.to.value),subject:data.subject,body:data.body,reply:Number(f.dataset.reply)||null,
     target:Number(target),machine,mode,nonce:f.dataset.nonce};
    f.dataset.sending='1';
    const send=$('#sendRun');send.disabled=true;
    try{
     const result=await api('messages/run',payload);
     if(!f.isConnected)return;
     modal.close();tell('Письмо №'+result.id+' отправлено · задание №'+result.job+' в очереди');
     return await switchPage('sent');
    }finally{delete f.dataset.sending;send.disabled=false}
   }
   const assignment=!!data.assignment;
   if(!assignment&&!f.dataset.reply&&($('#manualOption').hidden||$('#manualOnly').checked))data.skip_intake=true;
   const result=await api('messages',{...data,assignment,to:Number(f.elements.to.value),reply:Number(f.dataset.reply)||null,nonce:f.dataset.nonce});
   if(assignment){
    modal.close();tell('Поручение №'+result.id+' принято');
    return await switchPage('team');
   }
   modal.close();tell(result.intake==='waiting'?'Письмо доставлено · ожидает автоматического приёма':'Письмо доставлено в ящик');
   return await switchPage('sent');
  }
  if(f.id==='agentForm'){
   await api('agency',{id:id||null,name:data.name,title:data.title,parent:Number(data.parent)||null,
    revision:Number(f.dataset.revision),mode:data.mode,focus:data.focus,memory:data.memory,
    remember:!!data.remember,forget:!!data.forget,devices:new FormData(f).getAll('runners').map(Number)});
  }
  if(f.id==='experts'){
   const profiles=Object.fromEntries(Object.keys(expertModes).map(k=>[k,{
    enabled:!!data[k+'On'],title:data[k+'Title'].trim(),focus:data[k+'Focus'].trim()
   }]));
   await api('experts',{connection:id,machine:f.dataset.machine,revision:Number(f.dataset.revision),profiles});
  }
  if(f.id==='deviceProfile')await api('device-profile',deviceChanges(f,data));
  if(f.id==='rules'){
   const policy={role:data.role,cpu:Number(data.cpu),gpu:Number(data.gpu),idle:Number(data.idle),
    ac:!!data.ac,paused:!!data.paused,submit:!!data.submit,allow:new FormData(f).getAll('allow')};
   await api('device-policy',{connection:id,machine:f.dataset.machine,revision:Number(f.dataset.revision),policy});
  }
  if(f.id==='newJob')await api('jobs',{kind:data.kind,source:data.source?.trim()||'',priority:Number(data.priority),review:!!data.review,nonce:f.dataset.nonce});
  if(f.id==='edit')await api('seat',{id,...getDetails(f)});
  if(f.id==='approve')await api('decide',{id,action:'approve',plan:getPlan(f)});
  if(f.id==='connect'){
   const r=await api('connect',{device:data.device,entry:getPlan(f)[0]});
   keys(r.profiles);await refresh(true);return;
  }
  modal.close();await refresh(true);tell('Сохранено');
 }catch(err){report(err)}finally{b.disabled=false}
});
const throughPortal=hosted&&location.hash==='#portal';
const ticket=new URLSearchParams(location.hash.slice(1)).get("open");
const join=new URLSearchParams(location.hash.slice(1)).get('join');
history.replaceState(null,'',location.pathname);
if(ticket&&/^sl_(?:[a-f0-9]{32}_)?[\w-]{43}$/.test(ticket)){
 cover('<p>Открываем почту…</p>');
 api('exchange',{},ticket).then(async r=>{auth=r.token;state=await api('state');await switchPage('inbox')})
 .catch(()=>{logout();tell('Ссылка входа истекла. Откройте почту заново.')});
}else if(join&&/^sl_(?:[a-f0-9]{32}_)?[\w-]{43}$/.test(join))applyForm(join);else if(throughPortal)openPortal();else login();
window.addEventListener('pagehide',logout);
setInterval(async()=>{
 if(document.hidden)return;
 try{
  if(state)await refresh();
  else if($('#root .code')&&!$('[data-act=claim]'))await poll();
 }catch(e){
  if(page==='devices'&&state){
   for(const d of state.devices||[])if(d.specs?.telemetry)d.specs.telemetry.fresh=false;
   showPage();
  }
  if($('#sync'))$('#sync').textContent='Нет связи';else report(e)
 }
},12000);
