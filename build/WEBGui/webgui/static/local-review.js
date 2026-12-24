
const el = id => document.getElementById(id);
let offset = 0, search = '', selected = null, busy = false, size = 0;
async function api(route, payload) {
  const response = await fetch(route, payload ? {method:'POST', headers:{'Content-Type':'application/json',
     'X-Splined':'review','X-SPLINED-CSRF':(await api('/api/status')).csrf}, body: JSON.stringify(payload)} : {cache:'no-store'});
  if(!response.ok) throw Error((await response.json().catch(()=>({}))).detail || 'Request failed. Check the library connection.');
  return response.json();
}
async function run(action) {
  if(busy) return;
  busy = true;
  document.querySelectorAll('button').forEach(b=>b.disabled=true);
  try {await action()} catch(e) {el('status').textContent = e.message; selected=null}
  finally {
    busy = false;
    document.querySelectorAll('button').forEach(b=>b.disabled=false);
    el('embed').disabled = !selected;
    el('prev').disabled = !offset;
    el('next').disabled = size < 100;
  }
}
function reset() {
  selected=null;
  el('art').hidden=true;
  el('art').removeAttribute('src');
  el('selection').textContent='Select a track to preview its picture.';
}
async function load() {
  reset();
  el('status').textContent='';
  const rows = await api('/tracks?' + new URLSearchParams({offset,search}));
  const list=el('tracks');
  list.replaceChildren();
  size = rows.length;
  el('page').textContent = size ? (offset+1)+' – '+(offset+size) : 'No tracks';
  if(!size) list.textContent = search || offset ? 'No matching tracks.' : 'Refresh to index your library.';
  for(const row of rows) {
    const button=document.createElement('button');
    button.textContent=(row.compilation?'COMP · ':'') + [row.artist,row.title,row.album].filter(Boolean).join(' · ') || row.target;
    const detail=document.createElement('small');
    detail.textContent=row.picture_digest ? 'Verified COMP picture · '+row.source_album : row.cover ? (row.source_album || row.cover) : 'Review needed';
    button.append(detail);
    button.onclick=()=>run(async()=>{
      reset();
      for(const b of list.children) b.setAttribute('aria-pressed',String(b===button));
      el('selection').textContent=row.target;
      if(!row.cover) {el('status').textContent='No verified local cover. Check the recording and artist credits.';return}
      el('status').textContent='Preparing preview…';
      const {target,album_key,cover}=row;
      const result=await api('/preview',{target,album_key,cover});
      el('art').src='data:image/png;base64,'+result.image;
      await el('art').decode();
      el('art').hidden=false;
      selected={target,album_key,cover,token:result.token};
      el('status').textContent='From '+cover;
    });
    list.append(button);
  }
}
el('refresh').onclick=()=>run(async()=>{
  reset();
  el('status').textContent='Reading music and artwork…';
  const result=await api('/refresh',{});
  offset=0; await load();
  el('status').textContent=result.tracks+' tracks refreshed';
});
el('search').onsubmit=e=>{e.preventDefault();run(()=>{offset=0; search=el('query').value;return load()})};
el('next').onclick=()=>run(()=>{offset+=100;return load()});
el('prev').onclick=()=>run(()=>{offset=Math.max(0,offset-100);return load()});
el('embed').onclick=()=>run(async()=>{
  el('status').textContent='Verifying track…';
  await api('/embed',selected);
  selected=null;
  el('status').textContent='Front picture embedded and verified.';
});
run(async () => {
  await load();
  const source = await api('/api/navidrome/import');
  if (source.message) el('status').textContent = source.message;
});
