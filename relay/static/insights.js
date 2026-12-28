'use strict';
// This script can load before mail.js. Resolve all mailbox bindings at action time.
const swarmInsights=(()=>{
 const verdicts={accepted:'Принято',rework:'Доработать',rejected:'Отклонено'};
 const tabs={reviews:'Оценки',team:'Составы',providers:'Модели',stages:'Этапы'};
 const stages={plan:'План',work:'Исполнение',merge:'Сборка ответа'};
 const vendors={'claude-cli':'Claude Code',openai:'OpenAI',anthropic:'Anthropic',ollama:'Ollama',llamacpp:'llama.cpp',kimi:'Kimi',opencode:'OpenCode',unknown:'Не определён'};
 const name=id=>who(id)?.name||'№'+id;
 const duration=value=>{
  if(value==null)return '—';
  if(value<60)return value.toLocaleString('ru-RU')+' с';
  const unit=value>=3600?3600:60;
  return (value/unit).toLocaleString('ru-RU',{maximumFractionDigits:1})+(unit===3600?' ч':' мин');
 };
 const money=v=>v==null?'—':(v/1e6).toLocaleString('ru-RU',{style:'currency',currency:'USD',maximumFractionDigits:6});
 const stat=(label,value)=>'<div><small>'+esc(label)+'</small><b>'+esc(value)+'</b></div>';
 const ratio=(n,total)=>total?n+' из '+total:'—';
 const number=(n,t)=>t?Math.round(100*n/t)+'%':'—';
 let tab='reviews',data=null,serial=0;

 function suggestions(){
  const o=data.overall, list=[];
  const slow=[...data.stages].sort((a,b)=>b.wait-a.wait)[0];
  const repeated=[...data.stages].sort((a,b)=>b.repeats-a.repeats)[0];
  if(o.done>o.rated)list.push('Без оценки · '+(o.done-o.rated)+'. Проверьте результаты перед сравнением команд.');
  if(slow&&slow.wait>slow.work&&slow.wait>=60)
   list.push(name(slow.agent)+' · '+(stages[slow.stage]||slow.stage)+'. Ожидание заняло '+duration(slow.wait)+
    ', работа — '+duration(slow.work)+'. Проверьте расписание и доступность разрешённых устройств.');
  if(repeated?.repeats)
   list.push(name(repeated.agent)+' · повторных запусков на этапе «'+(stages[repeated.stage]||repeated.stage)+'» — '+
    repeated.repeats+'. Проверьте причины прерываний в трассах.');
  if(o.priced<o.starts)list.push('Нет стоимости у '+(o.starts-o.priced)+' запусков. Проверьте поддержку отчётов на устройствах.');
  if(data.team.length>1&&data.team.some(r=>r.rated<3))
   list.push('У части составов меньше трёх оценок. Сравните их ещё раз на похожих поручениях.');
  return list.length?'<div class="siTips"><b>Что проверить</b><ul>'+list.map(t=>'<li>'+esc(t)+'</li>').join('')+'</ul></div>':'';
 }
 function review(r){
  const subject=org?.runs?.find(m=>m.id===r.id)?.subject;
  const title='№'+r.id+' · '+(subject||name(r.lead));
  return '<article class="siItem" data-insight-run="'+r.id+'"><div class="row wrap split"><strong>'+esc(title)+'</strong>'+
   btn('Открыть итог','insightAnswer:'+r.id,'plain')+'</div><small>'+esc(name(r.lead))+' · '+when(r.finished)+'</small>'+
   '<div class="siAnswer guideBody" hidden></div><div class="row wrap siActions">'+
   Object.entries(verdicts).map(([v,label])=>btn(label,'insightVote:'+r.id+'-'+v,r.rating===v?'primary':'')).join('')+
   (r.rating?btn('Снять оценку','insightVote:'+r.id+'-clear','plain'):'<small>Без оценки</small>')+'</div><small class="siWarning" role="alert" hidden></small></article>';
 }
 function comparison(row){
  const title=tab==='team'?row.members.map(([id,parent])=>parent?name(parent)+' → '+name(id):name(id)).join(' · '):
   row.members.map(([p,m])=>(vendors[p]||p)+(m?' / '+m:'')).join(' + ');
  return '<article class="siItem"><strong>'+esc(title||'Нет запусков')+'</strong><div class="siStats">'+
   stat('Завершено',ratio(row.done,row.runs))+stat('Принято из оценённых',ratio(row.accepted,row.rated))+
   stat('За принятый итог',money(row.cost_per_accepted_microusd))+stat('Время до итога',duration(row.elapsed_median))+
   stat('В очереди',duration(row.wait_median))+stat('Повторные запуски',row.repeats)+'</div>'+
   '<small>С оценкой · '+row.rated+' из '+row.done+' · Со стоимостью · '+row.priced+' из '+row.starts+'</small></article>';
 }
 function stage(row){
  return '<article class="siItem"><strong>'+esc(name(row.agent))+' · '+esc(stages[row.stage]||row.stage)+'</strong>'+
   '<div class="siStats">'+stat('Запусков',row.starts)+stat('В очереди',duration(row.wait))+stat('Работа',duration(row.work))+
   '</div><small>Повторных запусков · '+row.repeats+'</small></article>';
 }
 function paint(root){
  const o=data.overall, rows=data[tab];
  const bar='<div class="row wrap split"><div class="row wrap siActions">'+
   [7,30,90].map(d=>btn(d+' дней','insightDays:'+d,d===data.days?'primary':'')).join('')+'</div>'+
   btn('Обновить','insightReload','plain','sync')+'</div>';
  if(!o.runs){
   root.innerHTML=bar+'<p class="note">За выбранный период нет закрытых поручений. После завершения задачи здесь можно будет оценить результат.</p>';
   return;
  }
  const note=tab==='stages'?'По сумме работы и ожидания. Параллельные запуски учитываются отдельно.':
   tab==='reviews'?'Оценка относится к итоговому ответу руководителя. Она не меняет состав команды.':
   (tab==='team'?'Состав определяется фактическими связями участников. ':'При нескольких моделях показана их комбинация. ')+
   'Время до итога — медиана по закрытым поручениям. Ожидание — медиана по запускам.';
  const scroll=$('#modal').scrollTop;
  root.innerHTML=bar+(data.truncated?'<small>Показаны 200 последних закрытых поручений за период.</small>':'')+
   '<div class="siStats siTotals">'+stat('Закрыто',o.runs)+stat('Завершено успешно',number(o.done,o.runs))+
   stat('Принято из оценённых',ratio(o.accepted,o.rated))+stat('Медиана времени',duration(o.elapsed_median))+
   stat('Оценено',ratio(o.rated,o.done))+stat('За принятый итог',money(o.cost_per_accepted_microusd))+'</div>'+
   '<small>На доработку · '+o.rework+' · Отклонено · '+o.rejected+' · Ошибок · '+o.failed+' · Отменено · '+o.cancelled+'</small>'+
   '<details><summary>Как считается стоимость</summary><p>Все учтённые расходы группы, в том числе на повторы и ошибки, делятся на количество принятых итогов. Показатель доступен, если есть принятые итоги, все завершённые ответы оценены и у каждого поручения учтена стоимость всех запусков. Это оценка по отчётам клиентов.</p></details>'+
   suggestions()+'<div class="row wrap siActions">'+Object.entries(tabs).map(([k,v])=>btn(v,'insightTab:'+k,tab===k?'primary':'')).join('')+
   '</div><small>'+esc(note)+'</small><div class="err" role="alert"></div>'+
   (rows.map(tab==='reviews'?review:tab==='stages'?stage:comparison).join('')||'<small>Нет данных</small>');
  $('#modal').scrollTop=scroll;
 }
 async function load(days=30){
  const root=$('#siPanel'), v=view, key=++serial;
  if(!root||!state?.owner)return;
  const next=await api('insights?days='+days);
  if(key!==serial||v!==view||!state?.owner||!root.isConnected||!modal.open)return;
  data=next;paint(root);
 }
 async function open(){
  if(!state?.owner)return;
  data=null;tab='reviews';
  popup('Эффективность команды','<div id="siPanel" class="stack"><p>Загружаем трассы…</p><div class="err" role="alert"></div></div>');
  const initial=$('#siPanel');
  modal.addEventListener('close',()=>{if(!modal.open){data=null;serial++}},{once:true});
  try{await load()}catch(e){
   if(initial.isConnected&&modal.open)initial.innerHTML='<div class="err" role="alert">'+esc(e.message)+'</div>'+btn('Повторить','insightReload');
  }
 }
 async function action(op,arg){
  if(op==='insights')return open();
  const root=$('#siPanel');
  if(!root||!state?.owner)return;
  if(op==='insightReload')return load(data?.days);
  if(!data)return;
  if(op==='insightDays'&&['7','30','90'].includes(arg))return load(Number(arg));
  if(op==='insightTab'&&Object.hasOwn(tabs,arg)){tab=arg;paint(root);return}
  const [id,vote]=(arg||'').split('-'), row=data.reviews.find(r=>r.id===Number(id));
  if(!row)return;
  const item=root.querySelector('[data-insight-run="'+row.id+'"]');
  if(!item)return;
  if(op==='insightAnswer'){
   const area=item.querySelector('.siAnswer'), button=item.querySelector('[data-act^="insightAnswer"]');
   if(area.hidden){
    const detail=await api('insights/'+row.id+'/result');
    if(!item.isConnected||!modal.open||!state?.owner)return;
    area.textContent=detail.answer;area.hidden=false;button.textContent='Скрыть итог';
   }else{area.textContent='';area.hidden=true;button.textContent='Открыть итог'}
  }
  if(op==='insightVote'&&(vote==='clear'||Object.hasOwn(verdicts,vote))){
   const buttons=item.querySelectorAll('.siActions button');
   buttons.forEach(b=>b.disabled=true);
   try{
    await api('insights/'+row.id,{rating:vote==='clear'?null:vote,revision:row.revision});
    if(root.isConnected&&modal.open)await load(data.days);
   }catch(e){
    if(item.isConnected){
     const warning=item.querySelector('.siWarning');
     warning.textContent='Обновите данные и проверьте, сохранилась ли оценка.';
     warning.hidden=false;
    }
   }finally{buttons.forEach(b=>b.disabled=false)}
  }
 }
 return {open,action};
})();
async function openInsights(){return swarmInsights.open()}
async function insightsAction(op,arg){return swarmInsights.action(op,arg)}
