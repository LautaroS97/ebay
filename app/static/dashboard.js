'use strict';
const $ = id => document.getElementById(id);
let report = null, poll = null;
function text(tag, value) { const el=document.createElement(tag); el.textContent=String(value??''); return el; }
async function api(path, options={}) {
  const token=$('token').value;
  if(!token) throw Error('Enter LAB_TOKEN first.');
  const response=await fetch(path,{...options,headers:{Authorization:'Bearer '+token,...options.headers},cache:'no-store'});
  const data=await response.json();
  if(!response.ok && response.status!==409) throw Error(data.detail||('HTTP '+response.status));
  return data;
}
function render(data) {
  report=data; $('export').disabled=false;
  $('runinfo').textContent=`${data.trigger} · ${data.status} · ${data.started_at} · ${data.run_id}`;
  $('summary').replaceChildren();
  for(const [key,val] of Object.entries(data.summary||{})) {const item=text('div','');item.append(text('strong',val),text('small',key));$('summary').append(item);}
  $('results').replaceChildren();
  for(const row of data.tests||[]) {
    const tr=document.createElement('tr');
    for(const val of [row.test,row.mode,row.outcome,row.observed||row.state||row.reason||row.note||'',row.duration_ms]) tr.append(text('td',val));
    tr.children[2].className=row.outcome.toLowerCase();$('results').append(tr);
  }
  $('raw').textContent=JSON.stringify(data,null,2);
  if(data.status==='running'&&!poll) poll=setInterval(async()=>{try{render(await api('/api/runs/'+data.run_id));}catch(e){clearInterval(poll);poll=null;$('notice').textContent=e.message;}},2000);
  if(data.status!=='running'&&poll){clearInterval(poll);poll=null;}
}
async function action(fn){$('notice').textContent='';try{await fn();}catch(e){$('notice').textContent=e.message;}}
$('latest').onclick=()=>action(async()=>render(await api('/api/runs/latest')));
$('run').onclick=()=>action(async()=>{const r=await api('/api/runs',{method:'POST'});$('notice').textContent=r.status==='busy'?'A run is already active.':'Run accepted.';render(await api(r.report_url));});
$('history').onclick=()=>action(async()=>{const r=await api('/api/runs');const select=$('runs');select.replaceChildren(text('option','Select a run'));select.firstChild.value='';for(const run of r.runs){const opt=text('option',run.started_at+' · '+run.status);opt.value=run.run_id;select.append(opt);}select.hidden=false;});
$('runs').onchange=()=>action(async()=>{if($('runs').value){if(poll){clearInterval(poll);poll=null;}render(await api('/api/runs/'+$('runs').value));}});
$('export').onclick=()=>{if(!report)return;const url=URL.createObjectURL(new Blob([JSON.stringify(report,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download='oldscoins-'+report.run_id+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
$('inspect').onclick=()=>action(async()=>{const result=await api('/api/inspect',{method:'POST',headers:{'Content-Type':'text/html; charset=utf-8'},body:$('html').value});$('inspection').hidden=false;$('inspection').textContent=JSON.stringify(result,null,2);});
