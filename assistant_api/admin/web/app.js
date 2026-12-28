'use strict';
const $=id=>document.getElementById(id);let docData={},jobData=[];const rendered=new Map();let snapshotManual=false,snapshotMode=null;let batchToken=null,batchRejected=false,batchKind=null,batchPreviewMode=null;let catalogPlan=null;
function changed(key,value){const next=JSON.stringify(value);if(rendered.get(key)===next)return false;rendered.set(key,next);return true;}
function options(id,rows,preferred){const node=$(id);if(changed(id,rows)){node.replaceChildren(...rows.map(([v,t])=>new Option(t,v)));}if(preferred!==undefined&&[...node.options].some(o=>o.value===preferred)&&node.value!==preferred)node.value=preferred;}let embeddingProvider='',embeddingModel='';let csrf='',revision=null,dirty=false,collections=[],busy=false,editorMode=null,profileMode=null,profileRevision=null;
const msg=(t,error=false)=>{ $('message').textContent=t; $('message').className=error?'error':'notice'; };
const passwordMsg=(t,error=false)=>{ $('passwordMessage').textContent=t; $('passwordMessage').className=error?'error':'notice'; };
function session(on){if(!on){resetBatch();resetCatalogPlan();$('catalogRows').replaceChildren();$('configFile').value='';resetModels();for(const d of document.querySelectorAll('#panel details'))d.open=false;}$('login').hidden=on;$('panel').hidden=!on;$('logout').hidden=!on;if(!on){$('passwordChange').reset();$('security').open=false;passwordMsg('');rendered.clear();snapshotManual=false;snapshotMode=null;profileMode=null;profileRevision=null;csrf='';sessionStorage.removeItem('rag-admin-csrf');clearEditor();for(const id of ['documents','profiles','jobs','audit','snapshots'])$(id).textContent='';}}
async function api(path,method='GET',body){const r=await fetch('api/'+path,{method,credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},...(body===undefined?{}:{body:JSON.stringify(body)})});if(r.status===401&&path!=='auth/login'&&path!=='auth/password'){session(false);throw Error('Требуется вход');}const data=await r.json();if(!r.ok)throw Error(typeof data.detail==='string'?data.detail:'HTTP '+r.status);return data;}
const mode=()=>$('mode').value;const managed=()=>collections.find(x=>x.mode===mode())?.managed;
function clearEditor(){revision=null;dirty=false;editorMode=null;$('name').value='';$('content').value='';$('name').readOnly=false;}
function ask(title,body,action='Подтвердить',danger=false){
 const d=$('confirmDialog');$('confirmTitle').textContent=title;$('confirmBody').textContent=body;
 const yes=$('confirmYes');yes.textContent=action;yes.classList.toggle('danger',danger);d.returnValue='cancel';
 return new Promise((resolve,reject)=>{const done=()=>resolve(d.returnValue==='yes');d.addEventListener('close',done,{once:true});try{d.showModal();$('confirmNo').focus();}catch(e){d.removeEventListener('close',done);reject(e);}});
}
async function allowDiscard(){return !dirty||await ask('Несохранённые изменения','Отменить несохранённые изменения?','Отменить изменения',true);}
function controls(){batchControls();catalogControls();$('content').readOnly=busy;$('name').disabled=busy;for(const b of $('documents').querySelectorAll('button[data-doc-status]'))b.disabled=busy||b.dataset.docStatus==='deleted';for(const id of ['logout','refresh','preview','mode','profileLoad','snapshotChoice'])$(id).disabled=busy;const c=collections.find(x=>x.mode===mode());$('profileSave').disabled=busy||!c?.managed||profileMode!==mode()||!profileRevision;$('profileHint').hidden=profileMode===mode()&&!!profileRevision;$('getModels').disabled=$('profileSave').disabled;$('checkProvider').disabled=$('profileSave').disabled;$('probeGeneration').disabled=$('profileSave').disabled;$('probeEmbedding').disabled=$('profileSave').disabled;$('preview').disabled=busy||!c||(c.source_blocked??c.blocked);$('restore').disabled=busy||!c?.managed||c.blocked||!$('snapshotChoice').value;const stateText=c?`${c.collection} · ${c.managed?'Управляемая':'Только чтение'} · ${c.blocked?((c.source_blocked??true)?'Заблокирована':'Индексация недоступна'):'Доступна'}`:'';if($('state').textContent!==stateText)$('state').textContent=stateText;$('sync').disabled=busy||!c?.managed||c.blocked;$('clearCollection').disabled=busy||!c?.managed||c.blocked;for(const id of ['new','save','delete'])$(id).disabled=busy||!c?.managed||(c.source_blocked??c.blocked);}
async function docs(){const m=mode();const data=await api('documents?mode='+encodeURIComponent(m));if(m!==mode())return;docData=data;if(changed("docs",[m,data]))renderDocs(m);}
function renderDocs(m=mode()){const data=docData;$('documents').replaceChildren();const filtered=Object.entries(data).filter(([name])=>name.toLowerCase().includes($('docSearch').value.toLowerCase()));paged($('documents'),filtered,50,([name,status],host)=>{const b=document.createElement('button');b.textContent=name+' — '+(status==='unverified'?'Индекс не проверен':status);b.dataset.docStatus=status;b.disabled=busy||status==='deleted';b.onclick=()=>run(async()=>{if(!(await allowDiscard()))return;const d=await api('source?'+new URLSearchParams({mode:m,name}));if(m!==mode())return;$('name').value=d.name;$('name').readOnly=true;$('content').value=d.content;revision=d.revision;editorMode=m;dirty=false;});host.append(b);});}
async function refresh(full=false){
 const health=await api('status');$('runtimeStatus').textContent='HTTP: '+health.http+' · KB: '+health.knowledge_base+(health.error?' · '+health.error:'')+' · Provider: '+health.provider;const old=mode();collections=await api('collections');options('mode',collections.map(c=>[c.mode,c.mode]),old);controls();
 const m=mode();if(snapshotMode!==m){snapshotMode=m;snapshotManual=false;}
 jobData=await api('jobs');renderJobs();renderAudit(await api('audit'));renderProfiles(await api('ui/profiles'));
 const selected=$('snapshotChoice').value;const snaps=await api('ui/snapshots');renderSnapshots(snaps);if(m!==mode())return;
 const rows=snaps.filter(x=>x.mode===m&&x.status==='succeeded').map(x=>[x.id,date(jobData.find(j=>j.id===x.id)?.updated)+' · '+x.id]);
 if(!rows.some(([id])=>id===selected))snapshotManual=false;
 options('snapshotChoice',rows,snapshotManual?selected:rows[0]?.[0]);
 const c=collections.find(x=>x.mode===m);if(c&&!(c.source_blocked??c.blocked)&&!jobData.some(j=>j.mode===m&&['queued','running'].includes(j.status)))await docs();
}
$('snapshotChoice').onchange=()=>{snapshotManual=true;controls();};
let polling=null;
async function run(fn,onError=msg){if(busy)return;busy=true;controls();try{if(polling)await polling;await fn();}catch(e){onError(e.message,true);}finally{busy=false;controls();}}
$('login').onsubmit=e=>{e.preventDefault();run(async()=>{try{const d=await api('auth/login','POST',{password:$('password').value});csrf=d.csrf;sessionStorage.setItem('rag-admin-csrf',csrf);session(true);msg('');await refresh(true);}finally{$('password').value='';}});};
$('logout').onclick=()=>run(async()=>{if(!(await allowDiscard()))return;await api('auth/logout','POST');session(false);msg('Вы вышли из системы');});
$('refresh').onclick=()=>run(()=>refresh(true));$('mode').onchange=()=>run(async()=>{if(!(await allowDiscard())){if(editorMode)$('mode').value=editorMode;return;}await cancelBatch();clearEditor();docData={};rendered.delete('docs');$('documents').replaceChildren();$('previewResult').hidden=true;$('docSearch').value='';profileMode=null;profileRevision=null;resetModels();$('embeddingInfo').textContent='Информация появится после загрузки настроек выбранной коллекции';await refresh(true);});
$('new').onclick=()=>run(async()=>{if(await allowDiscard()){clearEditor();editorMode=mode();}});for(const id of ['name','content'])$(id).oninput=()=>{dirty=true;editorMode=editorMode||mode();};
$('save').onclick=()=>run(async()=>{if(editorMode!==mode())throw Error('Выберите коллекцию редактора');const d=await api('source','PUT',{mode:mode(),name:$('name').value,content:$('content').value,revision});revision=d.revision;dirty=false;await cancelBatch();$('previewResult').hidden=true;$('name').readOnly=true;msg('Сохранено. Для обновления индекса запустите синхронизацию.');await docs();});
$('delete').onclick=()=>run(async()=>{if(!revision||editorMode!==mode()||!(await ask('Удаление документа',`Удалить документ ${$('name').value}?`,'Удалить',true)))return;await api('source/delete','POST',{mode:mode(),name:$('name').value,revision});clearEditor();await cancelBatch();$('previewResult').hidden=true;await docs();});
$('preview').onclick=()=>run(async()=>{await previewBatch({kind:'sync',collection:activeCollection(),mirror:false});});
$('sync').onclick=()=>run(async()=>{await previewBatch({kind:'sync',collection:activeCollection(),mirror:true});});

window.addEventListener('beforeunload',e=>{if(dirty){e.preventDefault();e.returnValue='';}});setInterval(()=>{if(!$('panel').hidden&&!busy&&!polling){polling=refresh().catch(e=>msg(e.message,true)).finally(()=>{polling=null;controls();});}},5000);


$('profileLoad').onclick=()=>run(async()=>{const m=mode(),d=await api('ui/profile?mode='+encodeURIComponent(m));if(m!==mode())return;resetModels();profileMode=m;profileRevision=d.revision;if($('genProvider').value!==d.saved.generation_provider||profileMode!==m)resetModels();$('genProvider').value=d.saved.generation_provider;$('genModel').value=d.saved.model;embeddingProvider=d.embedding_provider;embeddingModel=d.embedding_model;$('embeddingInfo').textContent=`Эмбеддинги: ${embeddingProvider} / ${embeddingModel} (изменение требует отдельной миграции)`;$('topK').value=d.saved.top_k;$('maxTokens').value=d.saved.max_tokens;$('temperature').value=d.saved.temperature;msg(d.runtime_ready?`Активные настройки: ${d.active.generation_provider} / ${d.active.model}, Top K ${d.active.top_k}`:"KB не готова. Показаны сохранённые настройки, активный профиль не подтверждён.");});
$('profileSave').onclick=()=>run(async()=>{if(profileMode!==mode()||!profileRevision)return;const d=await api('ui/profile','PUT',{mode:mode(),revision:profileRevision,generation_provider:$('genProvider').value,model:$('genModel').value,top_k:$('topK').valueAsNumber,max_tokens:$('maxTokens').valueAsNumber,temperature:$('temperature').valueAsNumber});profileRevision=d.revision;msg('Настройки сохранены. Применятся после перезапуска приложения.');});
$('restore').onclick=()=>run(async()=>{if(!(await allowDiscard())||!(await ask('Восстановление коллекции',`Коллекция: ${mode()}\nСнимок: ${$('snapshotChoice').selectedOptions[0]?.textContent}\n\nТекущие документы будут заменены, индекс перестроен.`,'Восстановить',true)))return;const d=await api('ui/restore','POST',{mode:mode(),snapshot:$('snapshotChoice').value});clearEditor();msg('Задание восстановления '+d.id);await refresh();});

const labels={current:'Без изменений',new:'Новый',changed:'Изменён',deleted:'Удалён',succeeded:'Успешно',failed:'Ошибка',queued:'В очереди',running:'Выполняется',interrupted:'Прервано',verified:'Проверено',snapshot:'Снимок',index:'Индексация',restore_sources:'Восстановление документов',recovery_required:'Требуется восстановление',restore_required:'Требуется восстановление',snapshot_failed:'Ошибка снимка',startup_reconciled:'Согласовано при запуске',document_save:'Сохранение документа',document_delete:'Удаление документа',profile_save:'Сохранение профиля',restore_requested:'Запрос восстановления'};
function tr(x){return labels[x]||String(x??'—');}
function date(x){return typeof x==='number'?new Date(x*1000).toLocaleString('ru-RU'):'—';}
function el(tag,text){const n=document.createElement(tag);if(text!==undefined)n.textContent=String(text);return n;}
const pages=new Map();
function paged(host,rows,size,render){let page=Math.min(pages.get(host.id)||0,Math.max(0,Math.ceil(rows.length/size)-1));function draw(){pages.set(host.id,page);host.replaceChildren();const body=el('div');host.append(body);for(const row of rows.slice(page*size,(page+1)*size))render(row,body);if(!rows.length)body.append(el('p','Нет записей'));if(rows.length>size){const nav=el('div');nav.className='pager';const prev=el('button','Назад'),next=el('button','Далее');prev.disabled=page===0;next.disabled=(page+1)*size>=rows.length;prev.onclick=()=>{page--;draw();};next.onclick=()=>{page++;draw();};nav.append(prev,el('span',`${page+1} / ${Math.ceil(rows.length/size)} · Всего ${rows.length}`),next);host.append(nav);}}draw();}
function table(host,headers,rows){if(!changed('table:'+host.id,[headers,rows]))return;paged(host,rows,25,(row,body)=>{let t=body.querySelector('table');if(!t){t=el('table');const head=el('thead'),r=el('tr');headers.forEach(x=>r.append(el('th',x)));head.append(r);t.append(head,el('tbody'));body.append(t);}const r=el('tr');row.forEach(x=>{const c=el('td');if(x instanceof Node)c.append(x);else c.textContent=String(x??'—');r.append(c);});t.tBodies[0].append(r);});}
function renderPreview(data){const host=$('previewResult');host.hidden=false;host.replaceChildren(el('h2','Предварительный анализ — '+mode()));const rows=Object.entries(data);if(rows.some(([,v])=>v==='unverified')||collections.find(c=>c.mode===mode())?.blocked){host.append(el('p','Индекс недоступен. Показаны исходные документы без сравнения с индексом.'));table(host,['Документ','Статус'],rows.map(([n])=>[n,'Индекс не проверен']));return;}const counts={current:0,new:0,changed:0,deleted:0};for(const [,status] of rows)counts[status]=(counts[status]||0)+1;const summary=el('div');summary.className='summary';for(const [k,v] of [['Всего',rows.length],['Без изменений',counts.current],['Новые',counts.new],['Изменённые',counts.changed],['Удалённые',counts.deleted]]){const box=el('div');box.append(el('span',k),el('strong',v));summary.append(box);}host.append(summary);const changes=rows.filter(([,v])=>v!=='current');if(!changes.length){host.append(el('p','Синхронизация не требуется'));return;}const list=el('div');list.id='previewChanges';host.append(list);pages.set(list.id,0);table(list,['Документ','Статус'],changes.map(([n,v])=>[n,tr(v)]));}
function renderJobs(){const select=$('jobMode'),old=select.value;options('jobMode',[['','Все'],...collections.map(c=>[c.mode,c.mode])],old);const rows=jobData.filter(j=>(!select.value||j.mode===select.value)&&(!$('jobStatus').value||j.status===$('jobStatus').value));table($('jobs'),['Обновлено','Коллекция','Статус','Этап','Документы','Ошибка','ID'],rows.map(j=>[date(j.updated),j.mode,tr(j.status),tr(j.phase),j.result??'—',j.error,j.id]));}
function renderAudit(rows){table($('audit'),['Дата','Действие','Объект'],rows.map(r=>[date(r.at),tr(r.action),r.target]));}
function renderProfiles(data){table($('profiles'),['Профиль','Коллекция','Модель','Top K','Max tokens','Temperature'],Object.entries(data).map(([m,r])=>[m,r.collection,r.model,r.top_k,r.max_tokens,r.temperature]));}
function renderSnapshots(rows){table($('snapshots'),['Обновлено','Коллекция','Доступность','ID'],rows.map(r=>[date(jobData.find(j=>j.id===r.id)?.updated),r.mode,r.status==='succeeded'?'Доступен':tr(r.status),r.id]));}
$('docSearch').oninput=()=>{pages.set('documents',0);renderDocs();};$('jobMode').onchange=$('jobStatus').onchange=()=>{pages.set('jobs',0);renderJobs();};

csrf=sessionStorage.getItem('rag-admin-csrf')||'';if(csrf)run(async()=>{await api('auth/session');session(true);await refresh(true);});

for(const [id,cap] of [['probeGeneration','generation'],['probeEmbedding','embedding']]) $(id).onclick=()=>run(async()=>{if(profileMode!==mode()||!profileRevision)return;if(!await ask('Проверка API','Будет отправлен короткий тестовый запрос провайдеру. Возможна тарификация.','Проверить'))return;await api('ui/provider-test','POST',{mode:mode(),capability:cap,provider:cap==='generation'?$('genProvider').value:embeddingProvider,model:cap==='generation'?$('genModel').value:embeddingModel});msg('Проверка провайдера успешна.');});

$('passwordChange').onsubmit=e=>{e.preventDefault();run(async()=>{passwordMsg('');try{const p=await api('auth/password-policy');if(!p.enabled)throw Error('Хранилище паролей не настроено');const n=$('newPassword').value;if(n!==$('confirmPassword').value||n.length<p.minimum)throw Error('Проверьте длину и подтверждение пароля');if(!(await allowDiscard()))return;await api('auth/password','POST',{current:$('currentPassword').value,new:n});session(false);msg('Пароль изменён. Войдите заново.');}finally{$('passwordChange').reset();}},(t,error)=>{if($('panel').hidden)msg(t,error);else passwordMsg(t,error);});};

function resetModels(){ $('generationModels').replaceChildren();$('modelStatus').textContent=''; }
$('genProvider').onchange=()=>{resetModels();$('genModel').value='';};
for(const id of ['getModels','checkProvider']) $(id).onclick=()=>run(async()=>{
 const provider=$('genProvider').value,m=mode(); if(profileMode!==m||!profileRevision)return;
 if(id==='getModels')resetModels(); $('modelStatus').textContent='Проверка…';
 try {const d=await api('ui/provider-models','POST',{mode:m,provider});
 if(mode()!==m||$('genProvider').value!==provider)return;
 if(id==='getModels') $('generationModels').replaceChildren(...d.models.map(v=>new Option(v,v)));
 $('modelStatus').textContent=id==='getModels'?`Получено моделей: ${d.models.length}. Можно указать модель вручную.`:'Провайдер доступен (авторизация и список моделей).';
 }catch(e){if(mode()===m&&$('genProvider').value===provider){resetModels();$('modelStatus').textContent='Не удалось получить список: '+e.message;}}
});


function activeCollection(){const c=collections.find(x=>x.mode===mode());if(!c?.managed)throw Error('Выберите управляемую коллекцию');return c.collection;}
function resetBatch(){
 batchToken=null;batchRejected=false;batchKind=null;batchPreviewMode=null;
 $('batchResult').hidden=true;$('batchResult').replaceChildren();rendered.delete('table:batchResult');pages.set('batchResult',0);
}
function batchControls(){
 const c=collections.find(x=>x.mode===mode());
 $('batchPreview').disabled=busy||!c?.managed||(c.source_blocked??c.blocked);
 $('batchCommit').disabled=busy||!batchToken||batchRejected||batchPreviewMode!==mode()||(c?.source_blocked??true);
 $('batchCancel').disabled=busy||!batchToken;
}
async function cancelBatch(){
 const token=batchToken;resetBatch();
 if(token){try{await api('batch/cancel','POST',{token});}catch(e){if(!$('panel').hidden)msg('Предыдущий анализ истёк или отменён');}}
}
async function previewBatch(body){
 await cancelBatch();const m=mode();
 const result=await api('batch/preview','POST',body);
 batchToken=result.token;batchRejected=result.rejected;batchKind=body.kind==='clear'?'clear':body.kind==='sync'?(body.mirror?'mirror':'sync'):'import';batchPreviewMode=m;
 const host=$('batchResult');host.hidden=false;host.replaceChildren();
 const changes=result.rows.filter(x=>x.action!=='skip');
 host.append(el('h3',batchKind==='clear'?'Очистка коллекции':batchKind==='mirror'?'Зеркальная синхронизация':batchKind==='sync'?'Добавление и обновление':'Предварительный анализ импорта'));
 const counts={new:0,changed:0,current:0,deleted:0,conflict:0};
 for(const row of result.rows)counts[row.status]=(counts[row.status]||0)+1;
 host.append(el('p',Object.entries(counts).map(([k,v])=>tr(k)+': '+v).join(' · ')+' · Операций: '+changes.length));
 if(batchRejected)host.append(el('p','Есть отклонённые документы. Пакет не может быть применён.'));
 const tableHost=el('div');tableHost.id='batchRows';host.append(tableHost);rendered.delete('table:batchRows');pages.set('batchRows',0);
 table(tableHost,['Коллекция','Документ','Статус','Действие','Причина','Чанки'],result.rows.map(x=>[x.collection,x.name,tr(x.status),tr(x.action),x.reason,x.chunks??'—']));
 msg('Анализ действителен 15 минут. Индекс не изменён.');
}
async function encoded(file){
 const bytes=new Uint8Array(await file.arrayBuffer());let binary='';
 for(let i=0;i<bytes.length;i+=32768)binary+=String.fromCharCode(...bytes.subarray(i,i+32768));
 return btoa(binary);
}
$('batchPreview').onclick=()=>run(async()=>{
 const files=[...$('batchFiles').files];if(!files.length||files.length>100)throw Error('Выберите от 1 до 100 файлов');
 const total=files.reduce((n,f)=>n+f.size,0);if(total>16000000)throw Error('Общий размер не более 16 МБ');
 const zip=files.some(f=>f.name.toLowerCase().endsWith('.zip'));
 if(zip&&files.length!==1)throw Error('ZIP загружается отдельно');
 if(!zip&&files.some(f=>f.size>1000000||!f.size))throw Error('Документ не более 1 МБ и не пустой');
 const body={kind:zip?'zip':'files',policy:$('batchPolicy').value};
 if($('batchTarget').value==='selected')body.collection=activeCollection();
 if(zip)body.zip=await encoded(files[0]);
 else body.files=await Promise.all(files.map(async f=>({name:f.name,content:await encoded(f)})));
 await previewBatch(body);
});
$('batchCancel').onclick=()=>run(cancelBatch);
$('batchCommit').onclick=()=>run(async()=>{
 if(!batchToken||batchRejected||batchPreviewMode!==mode())throw Error('Повторите анализ');
 if(!await ask(batchKind==='clear'?'Очистка коллекции':batchKind==='mirror'?'Подтверждение зеркала':'Подтверждение операции',batchKind==='clear'?'Будут удалены документы и их векторы. Коллекция и профиль сохранятся.':batchKind==='mirror'?'Документы, отсутствующие в каталоге, будут удалены из индекса. Возможны платные embeddings.':'Будут добавлены или обновлены только документы из анализа. Возможны платные embeddings.','Выполнить',batchKind==='mirror'||batchKind==='clear'))return;
 const result=await api('batch/commit','POST',{token:batchToken,confirmed:true});
 resetBatch();$('batchFiles').value='';msg(result.group?'Групповое задание '+result.group:'Изменений нет');await refresh();
});
for(const id of ['batchFiles','batchTarget','batchPolicy'])$(id).onchange=()=>run(cancelBatch);
Object.assign(labels,{conflict:'Конфликт',reject:'Отклонить',skip:'Пропустить',index:'Индексировать',batch_queued:'Групповой импорт: очередь',batch_writing:'Групповой импорт: запись',batch_verified:'Групповой импорт: проверено',batch_rolled_back:'Групповой импорт: откат',batch_rejected:'Групповой импорт: отклонён',batch_cancelled:'Групповой импорт: отменён'});

$('clearCollection').onclick=()=>run(async()=>{if(!await allowDiscard())return;await previewBatch({kind:'clear',collection:activeCollection()});});
function resetCatalogPlan(){
 catalogPlan=null;$('catalogChanges').replaceChildren();rendered.delete('table:catalogChanges');pages.set('catalogChanges',0);$('catalogDownload').disabled=true;
}
function catalogControls(){
 for(const id of ['catalogList','configExport','catalogOperation','catalogMode','catalogCollection','catalogProvider','catalogEmbedding','detachMode','deleteCollection','configFile','configReplace','configDefault','catalogPreview'])$(id).disabled=busy;
 $('catalogDownload').disabled=busy||!catalogPlan;
}
function downloadJSON(name,data){
 const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
 const a=document.createElement('a');a.href=url;a.download=name;document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),2000);
}
function catalogOperation(){
 const op=$('catalogOperation').value;
 for(const [kind,id] of [['create','catalogCreate'],['detach','catalogDetach'],['delete','catalogDelete'],['import','catalogImport']])$(id).hidden=op!==kind;
 resetCatalogPlan();
}
$('catalogOperation').onchange=catalogOperation;
$('catalogProvider').onchange=()=>{$('catalogEmbedding').value=$('catalogProvider').value==='openai'?'text-embedding-3-small':'';resetCatalogPlan();};
for(const id of ['catalogMode','catalogCollection','catalogEmbedding','detachMode','deleteCollection','configFile','configReplace','configDefault'])$(id).onchange=resetCatalogPlan;
$('catalogList').onclick=()=>run(async()=>{
 const rows=await api('catalog/collections');
 table($('catalogRows'),['Коллекция','Чанки','Профили','Удаление'],rows.map(r=>[r.collection,r.chunks,r.profiles.join(', ')||'—',r.system?'Системная':r.protected?'Защищена':'Свободная']));
});
$('configExport').onclick=()=>run(async()=>{
 if(!await ask('Экспорт конфигурации','Экспортируются параметры и промпты, без файлов документов, ключей API, ACL и сессий. Проверьте содержимое промптов перед передачей.','Скачать'))return;
 downloadJSON('rag-configuration-v1.json',await api('catalog/export'));
});
$('catalogPreview').onclick=()=>run(async()=>{
 resetCatalogPlan();const operation=$('catalogOperation').value;let request={operation};
 if(operation==='create')Object.assign(request,{mode:$('catalogMode').value.trim(),collection:$('catalogCollection').value.trim(),embedding_provider:$('catalogProvider').value,embedding_model:$('catalogEmbedding').value.trim()});
 if(operation==='detach')request.mode=$('detachMode').value.trim();
 if(operation==='delete')request.collection=$('deleteCollection').value.trim();
 if(operation==='import'){
   const f=$('configFile').files[0];if(!f||f.size>2000000)throw Error('Выберите JSON до 2 МБ');
   request.configuration=JSON.parse(await f.text());request.replace_existing=$('configReplace').checked;request.adopt_default_mode=$('configDefault').checked;
 }
 const result=await api('catalog/preview','POST',request);
 catalogPlan=result.plan;
 table($('catalogChanges'),['Операция','Профиль','Коллекция','Чанки'],result.changes.map(r=>[r.action,r.mode??'—',r.collection??'—',r.chunks??'—']));
 msg(result.changes.length?'План проверен. Скачайте его и примените offline с резервной копией.':'Изменений нет.');
});
$('catalogDownload').onclick=()=>run(async()=>{
 if(!catalogPlan)return;
 if(!await ask('Сохранение offline-плана','План не меняет работающий сервер. Применение требует остановки соответствующего экземпляра, подтверждения и проверенного backup.','Скачать'))return;
 downloadJSON('rag-catalog-plan.json',catalogPlan);
});
