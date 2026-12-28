// The server rechecks ownership, policy revision and the pending attempt.
const ctlModels={'claude-cli':'Claude Code','openai':'OpenAI API','anthropic':'Anthropic API','ollama':'Ollama','llamacpp':'llama.cpp',kimi:'Kimi API',opencode:'OpenCode API'};
const ctlFields={children:'Подзадач за шаг',depth:'Уровней ниже',calls:'Вызовы',seconds:'Секунды',tokens:'Токены',cost:'Стоимость, $',
 input_cap:'Вход, токены',output_cap:'Выход, токены',input_price:'За 1 млн входных, $',output_price:'За 1 млн выходных, $'};
const ctlMoney=k=>k.endsWith('cost')||k.endsWith('_price');
function ctlSpend(s){
 return '<small>С учётом резервов · '+s.calls+' выз. · '+s.seconds+' с · '+s.tokens+' ток. · $'+(s.cost/1e6).toFixed(6)+
  ' · В работе · '+s.open+(s.uncertain?' · Неполные данные по '+s.uncertain+' попыткам':'')+'</small>';
}
function ctlProvider(p){
 if(!p)return '';
 const method={subscription:'подписка',api_key:'ключ API',local:'локально',unknown:'способ входа неизвестен',cloud:'облачная учётная запись'};
 return '<small>'+esc([ctlModels[p.kind],p.model,method[p.auth],p.ready?'настроен':'недоступен'].join(' · '))+'</small>';
}
async function ctlPolicy(id){
 const v=view,d=await api('agency/'+id+'/policy'),p=d.policy;
 if(view!==v||!state?.owner)return;
 const modes=(title,key)=>'<label>'+title+'<select name="'+key+'">'+
  Object.entries({deny:'Запретить',approval:'Спрашивать меня',auto:'Автоматически'}).map(([m,t])=>'<option value="'+m+'" '+(m===p[key]?'selected':'')+'>'+t+'</option>').join('')+'</select></label>';
 const fields=(keys,prefix='')=>'<div class="ctlGrid">'+keys.map(k=>{
  const n=prefix+k,money=ctlMoney(n),min=['calls','children','depth','input_cap','output_cap'].includes(k)?1:0;
  return '<label>'+ctlFields[k]+'<input type="number" required name="'+n+'" min="'+min+'" '+(k==='children'?'max="4"':k==='depth'?'max="12"':'')+' step="'+(money?'0.000001':'1')+'" value="'+(money?p[n]/1e6:p[n])+'"></label>';
 }).join('')+'</div>';
 const limits=['calls','seconds','tokens','cost'];
 popup('Права и бюджет · '+who(id).name,'<form id="controlForm" data-id="'+id+'" data-rev="'+d.revision+'" class="stack">'+
  modes('Каждый шаг поручения','accept')+modes('Разбор входящих по правилам','inbox')+
  '<small>Для запуска из почты нужны также разрешение отправителю и правило для пары ящиков. Итог увидите только вы.</small>'+
  choice('Передавать задачи подчинённым','delegate',p.delegate)+fields(['children','depth'])+
  '<b>Доступные модели</b><div class="ctlGrid">'+Object.entries(ctlModels).map(([m,t])=>choice(t,'providers',p.providers.includes(m),m)).join('')+'</div>'+
  '<label>Точное имя модели<input maxlength="96" name="model" placeholder="Любая из разрешённых" value="'+esc(p.model)+'"></label>'+
  '<b>Агент за сутки по UTC</b>'+ctlSpend(d.spent)+fields(limits)+
  '<b>Вся команда за одно моё поручение этому агенту</b>'+fields(limits,'team_')+
  '<small>0 отключает соответствующий лимит. Лимит вызовов обязателен. Для лимита в долларах выберите один способ запуска и точную модель. Для API укажите обе ставки. Для локальных моделей стоимость равна нулю.</small>'+
  '<b>Расчёт резерва на вызов</b>'+fields(['input_cap','output_cap','input_price','output_price'])+
  '<small>Резерв токенов действует при лимите токенов или денег. Claude Code не поддерживает эти ограничения. Стоимость расчётная.</small>'+
  '<div class="err" role="alert"></div>'+submit('Сохранить права и бюджет')+'</form>');
}
async function saveControl(f){
 const data=new FormData(f),policy=Object.fromEntries(data);
 policy.delegate=data.has('delegate');
 policy.providers=data.getAll('providers');
 if(!policy.providers.length)throw Error('Выберите хотя бы один способ запуска.');
 for(const k of Object.keys(policy))if(k.replace(/^team_/,'') in ctlFields)policy[k]=Math.round(Number(policy[k])*(ctlMoney(k)?1e6:1));
 await api('agency/'+f.dataset.id+'/policy',{policy,revision:Number(f.dataset.rev)});
 modal.close();
 tell('Права и бюджет сохранены');
}
async function ctlApprovals(){
 const v=view,{items}=await api('approvals');
 if(v!==view||!state?.owner)return;
 popup('Подтверждение шагов',items.map(i=>{
  const key=i.id+'-'+i.revision;
  return '<article class="panel stack"><b>№'+i.run+' · '+esc(i.subject)+'</b><small>'+esc(who(i.agent).name)+' · '+
   ({plan:'План',merge:'Сборка ответа',work:'Исполнение'})[i.stage]+' · Попытка '+i.attempt+'</small><p class="guideBody">'+esc(i.task)+'</p><div class="row wrap">'+
   btn('Разрешить один раз','ctlYes:'+key,'primary')+btn('Остановить поручение','ctlNo:'+key,'danger')+'</div></article>';
 }).join('')||'<p class="muted">Шагов для подтверждения нет.</p>');
}
async function ctlDecision(op,arg){
 const [id,revision]=arg.split('-').map(Number);
 await api('approvals/'+id,{allow:op==='ctlYes',revision});
 return ctlApprovals();
}
