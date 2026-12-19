'use strict';
const $=k=>document.getElementById(k),txt=(k,v)=>$(k).textContent=v,click=(k,fn)=>$(k).onclick=fn;
const names={A:'东门',B:'西门',C:'广场',D:'路口'},locations={A:[75,15],B:[17,48],C:[42,23],D:[57,47]};
const esc=v=>String(v??'').replace(/[<>&"']/g,k=>({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'}[k]));
const tones={'全部状态':'#b0cbe6','待复核':'#f6b667','已确认':'#79bcff','误报':'#b7a6ee','已处置':'#61ddbc'};
let info,rows=[],report,selected,filterCam='',demo=localStorage.mode!=='local',isDaily=false,active='',ticket=0,files=[],toastTimer;
const photo=r=>'/api/photo/'+r.id,modURL=k=>'http://127.0.0.1:190'+k;
const statusTag=s=>`<span class="status" style="--tone:${tones[s]}">${s}</span>`;
function toast(msg){txt('toast',msg);$('toast').hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').hidden=true,4800)}
async function api(key,body){
 let req=await fetch('/api/'+key,body?{method:'POST',headers:{'X-Sentinel':'1'},body:JSON.stringify(body)}:{});
 let r=await req.json();if(!req.ok)throw Error(r.error||'服务未响应');return r
}
window.onunhandledrejection=e=>toast(e.reason.message);
function modal(title,html,large=false){
 txt('dialogTitle',title);$('body').innerHTML=html;$('modal').classList.toggle('large',large);$('modal').showModal()
}
function download(name,data,type){
 let a=document.createElement('a');a.href=URL.createObjectURL(new Blob([data],{type}));a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000)
}
function reset(){filterCam='';$('kind').value='';$('filter').selectedIndex=0;selected=null}
let loads=0;
async function refresh(id){
 let n=++loads;
 let d=await api('data',{demo:+demo,day:$('day').value||info.day});if(n!==loads)return;
 rows=d.rows;report=d.report;selected=pending??id??selected;pending=null;render()
}
function render(){
 $('sim').classList.toggle('marked',demo);$('real').classList.toggle('marked',!demo);
 $('workspace').hidden=isDaily;$('report').hidden=!isDaily;
 document.querySelector('h1').textContent=isDaily?'值班日报':'值班复核中心';
 $('cards').innerHTML=Object.entries({'全部状态':report.total,...report.states}).map(([s,n])=>`<button data-filter="${s}" style="--tone:${tones[s]}" class="${!isDaily&&$('filter').value===s?'sel':''}"><span>${s==='全部状态'?'当日接收':s}</span><b>${String(n).padStart(2,'0')}</b></button>`).join('');
 for(let el of $('cards').children)el.onclick=()=>{reset();$('filter').value=el.dataset.filter;showDesk(false)};
 if(isDaily)return drawReport();
 let list=rows.filter(r=>(!filterCam||r.camera===filterCam)&&(!$('filter').selectedIndex||r.status===$('filter').value)&&(!$('kind').value||r.kind===$('kind').value));
 let chosen=list.find(r=>r.id===selected)||list[0];selected=chosen?.id;
 txt('count',`${filterCam?names[filterCam]+' · ':''}${list.length} 条`);
 $('markers').innerHTML=Object.entries(names).map(([k,v])=>`<button data-cam="${k}" style="left:${locations[k][0]}%;top:${locations[k][1]}%" class="${(chosen?.camera||filterCam)===k?'on':''}">${k} ${v} <b>${report.by_camera[k]||0}</b></button>`).join('');
 for(let el of $('markers').children)el.onclick=()=>{let key=el.dataset.cam,again=filterCam===key;reset();filterCam=again?'':key;render()};
 $('list').innerHTML=list.map(r=>`<button data-event="${r.id}" class="${r.id===selected?'active':''}"><img src="${photo(r)}" loading="lazy" alt="截图"><div><strong>${esc(r.title)}</strong><small>${r.ts.slice(11)}　${names[r.camera]} · #${r.kind} ${info.modules[r.kind]}</small></div>${statusTag(r.status)}</button>`).join('')||'<div class="empty">当前条件下没有记录<br>可切换筛选条件、日期或数据来源。</div>';
 for(let el of $('list').querySelectorAll('button'))el.onclick=()=>{selected=Number(el.dataset.event);render();if(innerWidth<800)$('detail').scrollIntoView({behavior:'smooth'})};
 detail(chosen)
}
function detail(r){
 if(!r){$('detail').innerHTML='<div class="empty">暂无可复核的提示<br>从分析模块送入截图，或手动新增提示。</div>';return}
 $('detail').innerHTML=`<div class="bar"><b>证据与复核</b><span>${demo?'模拟演练':'本机接收'} / #${String(r.id).padStart(4,'0')}</span><div class="space"></div>${statusTag(r.status)}</div>
 <button id="photo"><img src="${photo(r)}" alt="选中提示截图"><span>放大查看 ↗</span></button>
 <div id="record"><h2>${esc(r.title)}</h2><small>${r.ts} 接收　·　${r.camera} ${names[r.camera]}　·　#${r.kind} ${info.modules[r.kind]}</small>
 <p>${esc(r.note)}</p>
 <div class="actions"><button id="confirm" class="primary" ${r.status==='待复核'?'':'disabled'}>确认</button><button id="false" ${['待复核','已确认'].includes(r.status)?'':'disabled'}>误报</button><button id="done" ${r.status==='已确认'?'':'disabled'}>已处置</button>${r.status!=='待复核'?'<button id="reopen">重新复核</button>':''}</div></div>
 <div id="trail"><b>操作记录 · ${r.history.length}</b>${[...r.history].reverse().map(h=>`<div class="trail"><strong>${esc(h.operator)}　${h.status}</strong><time>${h.ts}</time><div>${esc(h.memo)}</div></div>`).join('')}</div>`;
 click('photo',()=>modal('原始证据预览 · '+names[r.camera],`<img src="${photo(r)}">`,true));
 for(let [el,s] of Object.entries({confirm:'已确认',false:'误报',done:'已处置',reopen:'待复核'}))if($(el))click(el,()=>act(r,s))
}
function act(r,s){
 modal('记录操作 · '+(s==='待复核'?'重新复核':s),`<p>${esc(r.title)} · #${r.id}</p><label>值班代号<input id="who" maxlength="30" value="${esc(localStorage.who||'值班席 01')}"></label><label>复核依据 / 处置记录<textarea maxlength="320" rows="4" id="memo" placeholder="填写看过的细节与实际操作，不记录个人身份信息"></textarea></label><p id="error"></p><button class="primary" id="submit">保存记录</button>`);
 click('submit',async()=>{
  try{
   $('submit').disabled=true;
   await api('review',{id:r.id,expected:r.status,status:s,operator:$('who').value,memo:$('memo').value});
   localStorage.who=$('who').value;$('modal').close();reset();await refresh(r.id);toast('操作已记录，日报已更新')
  }catch(e){txt('error',e.message);$('submit').disabled=false}
 })
}
function drawReport(){
 let r=report;
 function bars(counts,titles){return Object.entries(titles).map(([k,n])=>`<div class="stat"><b>${k} · ${n}</b><i style="width:${(counts[k]||0)*45/Math.max(1,r.total)}%"></i>${counts[k]||0}</div>`).join('')}
 $('report').innerHTML=`<div class="row"><h2>${r.day}　${demo?'模拟演练':'本机接收'} · 交班摘要</h2><div class="space"></div><div class="buttons"><button id="download">明细 CSV</button> <button id="json">审计 JSON</button> <button id="print" class="primary">打印 / PDF</button></div></div>
 <p>按接收日期归档 · 自动更新于 ${r.updated}。共 ${r.total} 条，待复核 ${r.states['待复核']} 条，已确认待处置 ${r.states['已确认']} 条，误报 ${r.states['误报']} 条，已处置 ${r.states['已处置']} 条。${demo?'仅限流程演练，未计入本机接收。':''}</p>
 <div class="pair"><div><b>来源统计</b>${bars(r.by_kind,info.modules)}</div><div><b>点位统计</b>${bars(r.by_camera,names)}</div></div>
 <table><thead><tr><th>接收时间</th><th>点位</th><th>提示</th><th>状态</th><th>最近操作</th></tr></thead><tbody>${rows.map(x=>`<tr><td>${x.ts.slice(11)}</td><td>${names[x.camera]}</td><td>${esc(x.title)}</td><td>${x.status}</td><td>${esc(x.history.at(-1).operator)}：${esc(x.history.at(-1).memo)}</td></tr>`).join('')}</tbody></table>`;
 click('print',()=>print());
 click('json',()=>download('复核审计-'+r.day+'.json',JSON.stringify({report:r,rows},null,2),'application/json'));
 click('download',()=>{
 let cells=[['演练','编号','来源','接收时间','点位','提示','操作时间','代号','状态','说明'],...rows.flatMap(x=>x.history.map(h=>[demo?'是':'否',x.id,x.kind,x.ts,names[x.camera],x.title,h.ts,h.operator,h.status,h.memo]))];
 download('复核明细-'+r.day+'.csv','\ufeff'+cells.map(line=>line.map(s=>'"'+String(s).replace(/^\s*[=+@\-\t]/,"'$&").replaceAll('"','""')+'"').join(',')).join('\r\n'),'text/csv')
 })
}
let pending=null;
async function receive(event){
 let r=await api('new',event);demo=false;localStorage.mode='local';reset();pending=r.id;$('day').value=local(new Date());await refresh(r.id);
 toast((r.duplicate?'重复截图已合并 · ':'已送达复核中心 · ')+'#'+r.id+'　点“返回看板”查看')
}
function local(d){return new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,10)}
function create(prefill){
 modal('新增提示 · 本机接收',`<label>来源<select id="source">${$('kind').innerHTML}</select></label><label>点位<select id="site">${Object.entries(names).map(([k,v])=>'<option value="'+k+'">'+k+' · '+v+'</option>').join('')}</select></label><label>提示标题<input id="title" maxlength="70"></label><label>说明<textarea id="note" rows="3" maxlength="500"></textarea></label>${prefill?'<p>已选中子项目截图，请手动对应点位。</p>':'<label>合规静态截图（JPG / PNG / WebP）<input type="file" id="file" accept=".png,.jpg,.jpeg,.webp"></label>'}<p id="error"></p><button id="submit" class="primary">进入待复核队列</button>`);
 $('source').value=prefill?.module||'01';$('title').value=prefill?.title||'';$('note').value=prefill?.note||'';
 click('submit',async()=>{
  try{
   let image=prefill?.image;
   if(!image){let f=$('file').files[0];if(!f||f.size>14*1024*1024)throw Error('请选择不超过14MB的静态截图');image=await new Promise((ok,no)=>{let reader=new FileReader();reader.onload=()=>ok(reader.result);reader.onerror=no;reader.readAsDataURL(f)})}
   await receive({module:$('source').value,camera:$('site').value,title:$('title').value,note:$('note').value,image});$('modal').close();showDesk(false)
  }catch(e){txt('error',e.message)}
 })
}
function showDesk(daily){
 ++ticket;active='';isDaily=daily;$('app').hidden=true;$('desk').hidden=false;
 $('home').classList.toggle('active',!daily);$('daily').classList.toggle('active',daily);for(let el of $('modules').children)el.classList.toggle('chosen',!daily&&el.dataset.k==='10');render();refresh()
}
function updateTray(){
 txt('filesInfo',files.length?files.length+' 张 · 仅在当前页面保留。':'限 02–06 静态图分析，当前页面关闭后释放。');
 $('release').hidden=!files.length;$('send').hidden=!files.length||!['02','03','04','05','06'].includes(active);
}
async function openApp(k){
 if(k==='10')return showDesk(false);
 active=k;let n=++ticket;$('desk').hidden=true;$('app').hidden=false;
 for(let el of $('modules').children)el.classList.toggle('chosen',el.dataset.k===k);
 for(let el of document.querySelectorAll('button.nav'))el.classList.remove('active');
 for(let f of $('host').children)f.hidden=true;
 txt('appName',k+' · '+info.modules[k]);txt('appState','准备服务');$('loading').hidden=false;txt('loading','正在启动本机服务，首次载入模型可能需要一些时间…');
 updateTray();$('pop').disabled=$('send').disabled=true;
 try{
  let r=await api('open',{module:k});if(n!==ticket)return;
  let f=$('frame'+k);
  if(!f){f=document.createElement('iframe');f.title=info.modules[k];f.id='frame'+k;f.src=modURL(k)+'/';$('host').append(f)}
  f.hidden=false;$('loading').hidden=true;txt('appState',r.owned?'本机服务已启动':'复用已启动的本机服务');$('pop').disabled=$('send').disabled=false
 }catch(e){if(n===ticket){txt('loading',e.message);txt('appState','未就绪')}}
}
window.addEventListener('message',async e=>{
 let a=e.data;
 if(!info?.full||!a||a.type!=='sentinel-event'||!Object.hasOwn(info.modules,a.module)||e.origin!==modURL(a.module)||e.source!==$('frame'+a.module)?.contentWindow)return;
 if(!Object.hasOwn(names,a.camera))return create(a);
 try{await receive(a)}catch(err){toast('接收失败：'+err.message)}
});
click('sim',()=>{demo=true;localStorage.mode='demo';reset();refresh()});click('real',()=>{demo=false;localStorage.mode='local';reset();refresh()});
click('home',()=>showDesk(false));click('daily',()=>showDesk(true));click('refresh',()=>refresh());click('all',()=>{reset();render()});
$('filter').onchange=$('kind').onchange=()=>{selected=null;render()};
$('day').onchange=()=>{reset();refresh()};click('create',()=>create());click('close',()=>$('modal').close());
click('return',()=>showDesk(false));click('pop',()=>window.open(modURL(active),'_blank','noopener'));
click('choose',()=>$('batch').click());click('release',()=>{files=[];updateTray()});
$('batch').onchange=e=>{
 let selected=[...e.target.files];e.target.value='';
 if(selected.length>120||selected.some(f=>f.size>20*1024**2||!/(\.jpg|\.jpeg|\.png|\.webp)$/i.test(f.name))||selected.reduce((s,f)=>s+f.size,0)>300*1024**2)return toast('请选最多120张合规静态图片，单张≤20MB，总量≤300MB');
 files=selected;updateTray();toast('共用图组就绪 · 在 02–06 中点击“载入共用图组”')
};
click('send',()=>$('frame'+active).contentWindow.postMessage({type:'sentinel-files',files},modURL(active)));
function clock(){txt('clock',new Date().toLocaleTimeString('zh-CN',{hour12:false}))}
(async()=>{
 info=await api('info');$('day').value=info.day;document.title=info.title;
 for(let [k,v] of Object.entries(info.modules))$('kind').add(new Option('#'+k+' '+v,k));
 if(info.full){
  $('nav').hidden=false;txt('eyebrow','平安街区　 /　 综合工作台');
  $('modules').innerHTML=Object.entries({...info.modules,'10':'复核中心'}).sort(([a],[b])=>a.localeCompare(b)).map(([k,v])=>`<button id="mod${k}" data-k="${k}"><span>${k}</span>${v}</button>`).join('');
  for(let el of $('modules').children)el.onclick=()=>openApp(el.dataset.k);$('mod10').classList.add('chosen')
 }
 clock();setInterval(clock,1000);await refresh()
})()
