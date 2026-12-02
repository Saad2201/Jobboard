'use strict';
const $ = id => document.getElementById(id);
const enc = new TextEncoder(), dec = new TextDecoder(), subtle = crypto.subtle;
const from64 = s => Uint8Array.from(atob(s.replaceAll('-','+').replaceAll('_','/')), c => c.charCodeAt(0));
const bytes = s => Uint8Array.from(s.match(/../g), x => parseInt(x,16));
function base64(a) {
  const data=new Uint8Array(a);let s='';
  for(let i=0;i<data.length;i+=8192) s+=String.fromCharCode(...data.subarray(i,i+8192));
  return btoa(s).replaceAll('+','-').replaceAll('/','_').replace(/=+$/,'');
}
const dataKey='sfcc-private-tracker/v1/'+location.pathname.replace(/index\.html$/,'');
const format='sfcc-private-tracker-v1';
const actor=crypto.randomUUID();
let session, busy=false, list=[], index=0, id, queue=Promise.resolve(), pendingLink=location.hash.startsWith('#tracker=')?location.hash.slice(9):'';
if(pendingLink) history.replaceState(null,'',location.pathname+location.search);
async function unlock(pwd, bundle) {
  const r=bundle.reader, input=await subtle.importKey('raw',enc.encode(pwd),'PBKDF2',false,['deriveBits']);
  const derive=salt=>subtle.deriveBits({name:'PBKDF2',salt:enc.encode(salt),iterations:r.rounds,hash:'SHA-256'},input,256);
  const d=await derive(r.salt);
  const privateKey=await subtle.importKey('jwk',{kty:'EC',crv:'P-256',x:base64(bytes(r.x)),y:base64(bytes(r.y)),d:base64(d),ext:true},{name:'ECDH',namedCurve:'P-256'},false,['deriveBits']);
  const sender=await subtle.importKey('raw',from64(bundle.sender),{name:'ECDH',namedCurve:'P-256'},false,[]);
  const raw=await subtle.deriveBits({name:'ECDH',public:sender},privateKey,256);
  const ikm=await subtle.importKey('raw',raw,'HKDF',false,['deriveKey']);
  const info=enc.encode('sfcc-listings-v1');
  const key=await subtle.deriveKey({name:'HKDF',hash:'SHA-256',salt:from64(bundle.salt),info},ikm,{name:'AES-GCM',length:256},false,['decrypt']);
  const plain=await subtle.decrypt({name:'AES-GCM',iv:from64(bundle.iv),additionalData:info},key,from64(bundle.box));
  const vault=await subtle.importKey('raw',await derive(r.salt+'/tracker'),'AES-GCM',false,['encrypt','decrypt']);
  return {...JSON.parse(dec.decode(plain)),vault,records:{},clock:0};
}
async function pack(s) {
  const iv=crypto.getRandomValues(new Uint8Array(12));
  const content=enc.encode(JSON.stringify(s.records));
  const data=await subtle.encrypt({name:'AES-GCM',iv,additionalData:enc.encode(format)},s.vault,content);
  return {format,iv:base64(iv),data:base64(data)};
}
async function readBox(s,box) {
  if(box?.format!==format)throw Error('Backup format');
  const raw=await subtle.decrypt({name:'AES-GCM',iv:from64(box.iv),additionalData:enc.encode(format)},s.vault,from64(box.data));
  const records=JSON.parse(dec.decode(raw));
  for(const [url,r] of Object.entries(records)){
    if(!url.startsWith('https://')||r.job?.url!==url)throw Error('Invalid backup');
    for(const f of ['note','applied','saved']){
      const a=r[f];if(a&&(!Number.isSafeInteger(a.time)||typeof a.actor!=='string'||typeof a.value!==(f==='note'?'string':'boolean')))throw Error('Invalid backup data');
    }
  }
  return records;
}
function merge(s,other){
  let changed=false;
  for(const [url,r] of Object.entries(other)){
    const local=s.records[url]??={job:r.job};
    for(const f of ['note','applied','saved']){
      const a=r[f],b=local[f];if(!a)continue;
      s.clock=Math.max(s.clock,a.time);
      if(!b||a.time>b.time||(a.time===b.time&&a.actor>b.actor)){local[f]=a;changed=true;}
    }
  }
  return changed;
}
function persist(s){
  queue=queue.catch(()=>{}).then(async()=>{
    const current=localStorage.getItem(dataKey);
    if(current)merge(s,await readBox(s, JSON.parse(current)));
    localStorage.setItem(dataKey,JSON.stringify(await pack(s)));
  });
  return queue;
}
function draw(keep=true) {
  const s=session, mode=$('view').value, q=$('search').value.trim().toLowerCase();
  const all=new Map(s.jobs.map(j=>[j.url,j]));
  if(['applied','notes','saved'].includes(mode)) for(const r of Object.values(s.records))if(!all.has(r.job.url))all.set(r.job.url,{...r.job,status:'Archived'});
  list=[...all.values()].filter(j=>{
    const r=s.records[j.url],open=['Employer listing','Portal listing'].includes(j.status);
    return ({open,todo:open&&!r?.applied?.value,applied:!!r?.applied?.value,notes:!!r?.note?.value,saved:!!r?.saved?.value,other:!open}[mode])&&[j.title,j.company,j.location,j.note].join(' ').toLowerCase().includes(q);
  });
  const found=keep?list.findIndex(j=>j.url===id):-1;
  index=found>=0?found:Math.max(0,Math.min(index,list.length-1));
  const j=list[index],same=j&&id===j.url;id=j?.url;
  $('position').textContent=j?'Job '+(index+1)+' of '+list.length:'0 jobs';
  $('prev').disabled=index<=0;$('next').disabled=index+1>=list.length;
  $('empty').hidden=!!j;$('card').hidden=!j;if(!j){$('notes').value='';return;}
  for(const [el,k] of [['title','title'],['company','company'],['place','location'],['status','status'],['summary','note']])$(el).textContent=j[k]||'';
  $('dates').textContent='Posted '+(j.posted||'date unavailable')+' · First seen '+(j.firstSeen||'unknown')+' · Checked '+(j.checked||'pending');
  $('apply').href=j.url;$('apply').textContent=['Employer listing','Portal listing'].includes(j.status)?'Open application ↗':'Check source ↗';
  const r=s.records[id];$('applied').checked=!!r?.applied?.value;$('save').textContent=r?.saved?.value?'Saved':'Save';$('save').setAttribute('aria-pressed',String(!!r?.saved?.value));
  if(!same||document.activeElement!==$('notes'))$('notes').value=r?.note?.value||'';
}
function change(field,value){
  if(!session||!list[index])return;
  const s=session,r=s.records[id]??={job:list[index]};
  s.clock=Math.max(Date.now(),s.clock+1);r[field]={time:s.clock,actor,value};
  $('feedback').textContent='Saving…';
  persist(s).then(()=>{$('feedback').textContent='Saved on this device';}).catch(()=>{$('feedback').textContent='Device storage unavailable. Export your backup before closing.';});
  if(field!=='note')draw();
}
$('login').onsubmit=async e=>{
  e.preventDefault();if(busy)return;busy=true;$('unlock').disabled=true;$('message').textContent='Unlocking…';
  let stage='load';
  try{
    const res=await fetch('./board.json',{cache:'no-store'});if(!res.ok)throw Error('load');
    const bundle=await res.json();stage='password';
    const s=await unlock($('pass').value,bundle);stage='local';
    const old=localStorage.getItem(dataKey);if(old)merge(s,await readBox(s,JSON.parse(old)));
    const legacy='sfcc-jobboard:saved:'+location.pathname.replace(/index\.html$/,'');
    if(localStorage.getItem(legacy)){const urls=JSON.parse(localStorage.getItem(legacy));if(Array.isArray(urls))for(const j of s.jobs)if(urls.includes(j.url)&&!s.records[j.url]?.saved){(s.records[j.url]??={job:j}).saved={value:true,time:1,actor:'migration'};}await persist(s);}
    let notice='';if(pendingLink){try{merge(s,await readBox(s,JSON.parse(dec.decode(from64(pendingLink)))));await persist(s);notice='Tracker imported on this device';}catch{notice='Could not import that transfer. Your saved tracker is preserved.';}pendingLink='';}
    session=s;$('pass').value='';$('gate').hidden=true;$('app').hidden=false;$('lock').hidden=false;$('feedback').textContent=notice||'Listings checked '+s.checked;draw();
  }catch{$('message').textContent=stage==='load'?'Could not load the board. Try again.':stage==='password'?'Incorrect password. Try again.':'Could not open the saved tracker. Your local copy is preserved.';}
  finally{busy=false;$('unlock').disabled=false;}
};
$('lock').onclick=async()=>{try{await queue;location.reload();}catch{$('feedback').textContent='Export a backup before locking. Device storage failed.';}};
$('prev').onclick=()=>{index--;draw(false);};$('next').onclick=()=>{index++;draw(false);};
for(const [name,event] of [['view','change'],['search','input']])$(name).addEventListener(event,()=>{index=0;draw(false);});
$('notes').oninput=()=>change('note',$('notes').value);
$('applied').onchange=()=>change('applied',$('applied').checked);
$('save').onclick=()=>change('saved',!session.records[id]?.saved?.value);
$('export').onclick=async()=>{const box=await pack(session);const url=URL.createObjectURL(new Blob([JSON.stringify(box)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download='sfcc-jobs-backup.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);};
$('import').onclick=()=>$('file').click();
$('file').onchange=async e=>{const file=e.target.files[0];if(!file)return;try{if(file.size>8000000)throw Error();merge(session,await readBox(session,JSON.parse(await file.text())));await persist(session);draw();$('transfer').textContent='Backup merged on this device.';}catch{$('transfer').textContent='Could not import this backup.';}e.target.value='';};
$('share').onclick=async()=>{try{const box=await pack(session);const url=location.href.split('#')[0]+'#tracker='+base64(enc.encode(JSON.stringify(box)));if(url.length>14000){$('transfer').textContent='This tracker is too large for a link. Use Export backup.';return;}
  if(navigator.share)await navigator.share({title:'SFCC jobs',url});else await navigator.clipboard.writeText(url);
  $('transfer').textContent=navigator.share?'Transfer link ready.':'Encrypted transfer link copied.';
}catch(e){if(e.name!=='AbortError')$('transfer').textContent='Sharing is unavailable here. Use Export backup.';}};
window.addEventListener('storage',async e=>{if(session&&e.key===dataKey&&e.newValue){try{if(merge(session,await readBox(session,JSON.parse(e.newValue))))draw();}catch{}}});
