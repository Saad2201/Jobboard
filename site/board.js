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
const trackerFields = ['note', 'applied', 'saved', 'notApplicable'];
const actor=crypto.randomUUID();
let session, cloud, busy=false, queue=Promise.resolve(), pendingLink=location.hash.startsWith('#tracker=')?location.hash.slice(9):'';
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
  const cloudKey = await subtle.importKey('raw', await derive(r.salt+'/tracker-sync-v1'), {name:'HMAC',hash:'SHA-256'}, false, ['sign']);
  return {...JSON.parse(dec.decode(plain)),vault,cloudKey,records:{},clock:0};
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
    for(const f of trackerFields){
      const a=r[f];if(a&&(!Number.isSafeInteger(a.time)||typeof a.actor!=='string'||typeof a.value!==(f==='note'?'string':'boolean')))throw Error('Invalid backup data');
    }
  }
  return records;
}
function merge(s,other){
  let changed=false;
  for(const [url,r] of Object.entries(other)){
    const local=s.records[url]??={job:r.job};
    for(const f of trackerFields){
      const a=r[f],b=local[f];if(!a)continue;
      s.clock=Math.max(s.clock,a.time);
      if(!b||a.time>b.time||(a.time===b.time&&a.actor>b.actor)){local[f]=a;changed=true;}
    }
  }
  return changed;
}
function persist(s) {
  const save = async () => {
    const current = localStorage.getItem(dataKey);
    if (current) merge(s, await readBox(s, JSON.parse(current)));
    localStorage.setItem(dataKey, JSON.stringify(await pack(s)));
  };
  queue = queue.catch(() => {}).then(() => navigator.locks
    ? navigator.locks.request(dataKey, save) : save());
  return queue;
}

const openStatus = status => ['Employer listing','Portal listing'].includes(status);
const cards = new Map();
const appliedOrderBeforeEdit = new Map();
const indiaDate = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit', day: '2-digit'
});
function newlyAdded(firstSeen, today) {
  const ageDays = (Date.parse(today) - Date.parse(firstSeen)) / 86400000;
  return ageDays === 0 || ageDays === 1;
}

// Applied marks, bookmarks and notes keep their original URL keys.
function dismissalKey(raw) {
  const url = new URL(raw);
  const host = url.hostname.toLowerCase();
  const path = url.pathname.replace(/\/+$/, '');
  if (host.endsWith('.linkedin.com') || host === 'linkedin.com') {
    const id = path.match(/\/jobs\/view\/(?:[^/]+-)?(\d+)$/);
    if (id) return 'linkedin:' + id[1];
  }
  if (host.endsWith('.indeed.com') && url.searchParams.has('jk')) return 'indeed:' + url.searchParams.get('jk');
  if (['www.hirist.com','www.hirist.tech','hirist.com','hirist.tech'].includes(host)) {
    const id = path.match(/\/j\/[^/]+-(\d+)$/);
    if (id) return 'hirist:' + id[1];
  }
  if (/\.zohorecruit\.(com|eu)$/.test(host)) {
    const id = url.searchParams.get('jobid') || path.match(/\/jobs\/[^/]+\/(\d+)\//)?.[1];
    if (id && /^\d+$/.test(id)) return host + ':' + id;
  }
  if (host.endsWith('.myworkdayjobs.com')) {
    const id = path.match(/_(R[\w]*\d+)(?:-\d+)?(?:\/apply)?$/i);
    if (id) return host + ':' + id[1];
  }
  if (host === 'jobs.lever.co') url.pathname = path.replace(/\/apply$/, '');
  else url.pathname = path;
  url.hash = '';
  for (const key of [...url.searchParams.keys()]) {
    if (/^(utm_.+|trk|trackingId|jobPos|gh_src|lever-source|refId)$/i.test(key)) url.searchParams.delete(key);
  }
  url.searchParams.sort();
  return url.href;
}

function dismissalStates(records) {
  const states = new Map();
  for (const [url, record] of Object.entries(records)) {
    const flag = record.notApplicable;
    if (!flag) continue;
    const key = dismissalKey(url), previous = states.get(key);
    if (!previous || flag.time > previous.time || (flag.time === previous.time && flag.actor > previous.actor)) {
      states.set(key, flag);
    }
  }
  return states;
}

function createCard(job) {
  const element = $('job-template').content.firstElementChild.cloneNode(true);
  const parts = Object.fromEntries([...element.querySelectorAll('[data-part]')].map(el => [el.dataset.part, el]));
  for (const key of ['title','company','location','status','note']) parts[key].textContent = job[key] || '';
  parts.dates.textContent = 'Posted ' + (job.posted || 'date unavailable') +
    ' · First seen ' + (job.firstSeen || 'unknown') + ' · Checked ' + (job.checked || 'pending');
  if (job.url.startsWith('https://')) parts.apply.href = job.url;
  element.dataset.status = job.status;
  parts.apply.textContent = openStatus(job.status) ? 'Open application' : 'Check source';
  parts.applied.onchange = () => change(job, 'applied', parts.applied.checked);
  const updateSaveButton = () => {
    const restoring = $('view').value === 'na';
    const saved = !!session.records[job.url]?.saved?.value;
    parts.na.hidden = restoring;
    parts.saved.textContent = restoring ? 'Restore job' : parts.dismiss.checked ? 'Save N/A' : saved ? 'Saved' : 'Save';
    if (restoring || parts.dismiss.checked) parts.saved.removeAttribute('aria-pressed');
    else parts.saved.setAttribute('aria-pressed', String(saved));
  };
  parts.dismiss.onchange = updateSaveButton;
  parts.saved.onclick = () => {
    if ($('view').value === 'na') change(job, 'notApplicable', false);
    else if (parts.dismiss.checked) change(job, 'notApplicable', true);
    else change(job, 'saved', !session.records[job.url]?.saved?.value);
  };
  parts.notes.oninput = () => change(job, 'note', parts.notes.value);
  parts.notes.onblur = () => setTimeout(() => { if (session) draw(); }, 0);
  return {element, parts, updateSaveButton};
}

function draw() {
  const s = session, mode = $('view').value, q = $('search').value.trim().toLowerCase();
  const today = indiaDate.format(new Date());
  const appliedGroup = job => Number(appliedOrderBeforeEdit.get(job.url) ?? !!s.records[job.url]?.applied?.value);
  const all = new Map(s.jobs.map(job => [job.url, job]));
  const dismissals = dismissalStates(s.records);
  const currentKeys = new Set(s.jobs.map(job => dismissalKey(job.url)));
  if (['applied','notes','saved','na'].includes(mode)) {
    for (const {job} of Object.values(s.records)) {
      if (!all.has(job.url) && (mode !== 'na' || !currentKeys.has(dismissalKey(job.url)))) all.set(job.url, {...job, status:'Archived'});
    }
  }
  const matches = [...all.values()].filter(job => {
    const record = s.records[job.url], open = openStatus(job.status);
    const dismissed = !!dismissals.get(dismissalKey(job.url))?.value;
    if (dismissed !== (mode === 'na')) return false;
    const visible = {na:true, open, todo:open && !record?.applied?.value, applied:!!record?.applied?.value,
      notes:!!record?.note?.value, saved:!!record?.saved?.value, other:!open};
    return visible[mode] && [job.title,job.company,job.location,job.note].join(' ').toLowerCase().includes(q);
  });
  matches.sort((a, b) => appliedGroup(a) - appliedGroup(b));
  const urls = new Set(matches.map(job => job.url));
  for (const [url, card] of cards) {
    if (!urls.has(url)) { card.element.remove(); cards.delete(url); }
  }
  const container = $('cards');
  matches.forEach((job, index) => {
    let card = cards.get(job.url);
    if (!card) { card = createCard(job); cards.set(job.url, card); }
    if (container.children[index] !== card.element) container.insertBefore(card.element, container.children[index] || null);
    const record = s.records[job.url], parts = card.parts;
    parts.recent.hidden = !openStatus(job.status) || !newlyAdded(job.firstSeen, today);
    parts.applied.checked = !!record?.applied?.value;
    card.updateSaveButton();
    if (document.activeElement !== parts.notes) parts.notes.value = record?.note?.value || '';
  });
  $('position').textContent = matches.length + (matches.length === 1 ? ' job' : ' jobs');
  $('empty').hidden = matches.length > 0;
}

function change(job, field, value) {
  const s = session, record = s.records[job.url] ??= {job};
  // Keep the card in place while the user finishes saving it or writing notes.
  if (field === 'applied' && !appliedOrderBeforeEdit.has(job.url)) {
    appliedOrderBeforeEdit.set(job.url, !!record.applied?.value);
  }
  s.clock = Math.max(Date.now(), s.clock + 1);
  record[field] = {time:s.clock, actor, value};
  $('feedback').textContent = 'Saving on this device…';
  persist(s).then(() => { $('feedback').textContent = 'Saved on this device'; })
    .catch(() => { $('feedback').textContent = 'Device storage unavailable. Export a backup before closing.'; });
  cloud.edited();
  if (field !== 'note') draw();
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
    session=s;$('pass').value='';$('gate').hidden=true;$('app').hidden=false;$('lock').hidden=false;$('feedback').textContent=notice||'Listings checked '+s.checked;draw();cloud=new TrackerCloud(s);void cloud.start();
  }catch{$('message').textContent=stage==='load'?'Could not load the board. Try again.':stage==='password'?'Incorrect password. Try again.':'Could not open the saved tracker. Your local copy is preserved.';}
  finally{busy=false;$('unlock').disabled=false;}
};
$('lock').onclick=async()=>{try{await queue;location.reload();}catch{$('feedback').textContent='Export a backup before locking. Device storage failed.';}};
for (const [name,event] of [['view','change'],['search','input']]) $(name).addEventListener(event, draw);
$('export').onclick=async()=>{const box=await pack(session);const url=URL.createObjectURL(new Blob([JSON.stringify(box)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download='sfcc-jobs-backup.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);};
$('import').onclick=()=>$('file').click();
$('file').onchange=async e=>{const file=e.target.files[0];if(!file)return;try{if(file.size>8000000)throw Error();merge(session,await readBox(session,JSON.parse(await file.text())));await persist(session);cloud.edited();draw();$('transfer').textContent='Backup merged on this device.';}catch{$('transfer').textContent='Could not import this backup.';}e.target.value='';};
$('share').onclick=async()=>{try{const box=await pack(session);const url=location.href.split('#')[0]+'#tracker='+base64(enc.encode(JSON.stringify(box)));if(url.length>14000){$('transfer').textContent='This tracker is too large for a link. Use Export backup.';return;}
  if(navigator.share)await navigator.share({title:'SFCC jobs',url});else await navigator.clipboard.writeText(url);
  $('transfer').textContent=navigator.share?'Transfer link ready.':'Encrypted transfer link copied.';
}catch(e){if(e.name!=='AbortError')$('transfer').textContent='Sharing is unavailable here. Use Export backup.';}};
window.addEventListener('storage',async e=>{if(session&&e.key===dataKey&&e.newValue){try{if(merge(session,await readBox(session,JSON.parse(e.newValue)))){draw();cloud?.edited();}}catch{}}});
