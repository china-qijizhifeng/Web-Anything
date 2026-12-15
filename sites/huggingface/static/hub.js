const $ = (q,root=document)=>root.querySelector(q);
const $$ = (q,root=document)=>[...root.querySelectorAll(q)];
const suggestions=$('#suggest'), globalSearch=$('.global input');
let requestId=0;
globalSearch?.addEventListener('input',async()=>{
  const id=++requestId;
  const r=await fetch('/api/suggest?q='+encodeURIComponent(globalSearch.value));
  const list=await r.json();
  if(id!==requestId)return;
  suggestions.replaceChildren();
  for(const x of list){
    const a=document.createElement('a');
    a.textContent=x.kind+' · '+x.title;
    a.href=x.path;
    suggestions.append(a);
  }
  suggestions.hidden=!list.length || !globalSearch.value;
});
document.addEventListener('keydown',e=>{
  if(e.key==='k' && (e.ctrlKey||e.metaKey)){e.preventDefault();globalSearch?.focus()}
  if(e.key==='Escape'){
    if(suggestions)suggestions.hidden=true;
    $$('.pop').forEach(p=>p.open=false);
    $('#preview')?.classList.remove('maximized');
  }
});
for(const d of $$('dialog')){
  const close=document.createElement('button');
  close.textContent='×';
  close.className='dismiss';
  close.setAttribute('aria-label','Close');
  close.onclick=()=>d.close();
  d.prepend(close);
}
document.addEventListener('click',async e=>{
  for(const p of $$('.pop[open]'))if(!p.contains(e.target))p.open=false;
  if(!e.target.closest('.global'))if(suggestions)suggestions.hidden=true;
  const b=e.target.closest('button');
  if(!b)return;
  const data=b.dataset;
  if(data.open)document.getElementById(data.open).showModal();
  if(data.maximize!==undefined) {
    const expanded=$('#preview').classList.toggle('maximized');
    b.textContent=expanded?'Restore':'⛶ Maximize';
  }
  if(data.copy || data.code){
    await navigator.clipboard.writeText(data.copy||document.getElementById(data.code).innerText);
    const label=b.innerHTML;b.textContent='Copied!';
    setTimeout(()=>b.innerHTML=label,1200);
  }
  if(data.pref||data.action||b.matches('.paper-vote')){
    e.preventDefault();
    b.disabled=true;
    const dest=data.pref?'/preferences/'+data.pref:'/action/'+(data.action||'like');
    const res=await fetch(dest,{method:'POST',body:new URLSearchParams({path:b.value})});
    if(res.ok)location.reload();
    else {b.disabled=false;b.textContent='Try again'}
  }
});
for(const input of $$('[data-range]'))input.onchange=()=>{
  const url=new URL(location.href);
  url.searchParams.delete('billions');
  url.searchParams.set(input.dataset.range,input.value);
  location.assign(url);
};
for(const root of $$('[data-table]')){
  if(!$('script',root))continue;
  const records=JSON.parse($('script',root).textContent);
  const search=$('input',root),body=$('tbody',root),all=$('[data-all]',root);
  const cols=$$('[data-col]',root).map(b=>b.dataset.col);
  let limit=10,offset=0,key,dir=1,size=0;
  function render(){
    const rows=records.filter(x=>(!size || (x.Parameters && x.Parameters<size*1e9)) && JSON.stringify(x).toLowerCase().includes(search.value.toLowerCase()));
    if(key)rows.sort((a,b)=>dir*String(a[key]).localeCompare(String(b[key]),'en',{numeric:true}));
    body.replaceChildren();
    rows.slice(offset,offset+limit).forEach((r,i)=>{
      const tr=body.insertRow();
      tr.insertCell().textContent=offset+i+1;
      for(const k of cols){
        const td=tr.insertCell();
        const value=typeof r[k]=='object'?JSON.stringify(r[k]):r[k];
        if(root.classList.contains('inline-view')){
          const preview=document.createElement('span');
          preview.textContent=value;td.append(preview);
        }else td.textContent=value;
      }
      tr.tabIndex=0;
      tr.onclick=()=>{
        $('dialog pre',root).textContent=JSON.stringify(r,null,2);
        $('dialog',root).showModal();
      };
      tr.onkeydown=e=>{if(e.key==='Enter')tr.click()};
    });
    $('[data-prev]',root).disabled=offset===0;
    $('[data-next]',root).disabled=offset+limit>=rows.length;
    all.textContent=limit===10?'Show all '+rows.length+($('[data-size]',root)?' models':' rows'):'Show less';
  }
  search.oninput=()=>{offset=0;render()};
  for(const b of $$('[data-col]',root))b.onclick=()=>{
    dir=key===b.dataset.col?-dir:1;key=b.dataset.col;offset=0;render()
  };
  for(const b of $$('[data-size]',root))b.onclick=()=>{
    size=Number(b.dataset.size);offset=0;
    $$('[data-size]',root).forEach(x=>x.classList.toggle('active',x===b));render();
  };
  $('[data-prev]',root).onclick=()=>{offset-=limit;render()};
  $('[data-next]',root).onclick=()=>{offset+=limit;render()};
  all.onclick=()=>{offset=0;limit=limit===10?records.length+1:10;render()};
  render();
}
for (const code of $$('[data-command="copy"]')) {
  code.onclick=async()=>{
    await navigator.clipboard.writeText(code.innerText);
    code.classList.add('selected');
    code.title='Copied!';
    setTimeout(()=>{code.classList.remove('selected');code.title='Copy code'},1500);
  };
  code.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();code.click()}};
}
for(const input of $$('.searchline input[type=search]')){
  let timer;
  input.addEventListener('input',()=>{
    clearTimeout(timer);
    timer=setTimeout(()=>input.form.requestSubmit(),650);
  });
}
for(const button of $$('[data-export]')){
  button.onclick=()=>{
    const download=document.createElement('a');
    download.href=URL.createObjectURL(new Blob([button.previousElementSibling.outerHTML.replace('<svg ','<svg xmlns="http://www.w3.org/2000/svg" ')],{type:'image/svg+xml'}));
    download.download='design.svg';
    download.click();
    setTimeout(()=>URL.revokeObjectURL(download.href),1000);
  };
}
document.querySelector('.task-filter input')?.addEventListener('input',e=>{
  const query=e.target.value.trim().toLowerCase();
  document.querySelectorAll('.task-menu section').forEach(section=>{
    const matches=Array.from(section.querySelectorAll('a'));
    for(const tag of matches)tag.hidden=!tag.textContent.toLowerCase().includes(query);
    section.hidden=matches.every(tag=>tag.hidden);
  });
});
const fulltext=$('.ft-search');
if(fulltext){
 fulltext.addEventListener('change',e=>{
  if(e.target.name==='kind' && fulltext.elements.q.value)fulltext.requestSubmit();
 });
 document.addEventListener('keydown',e=>{
  if((e.ctrlKey||e.metaKey)&&e.key==='k'){e.preventDefault();fulltext.elements.q.focus()}
 });
}
const selectAll=$('#check-all');
if(selectAll){
 const form=selectAll.form, boxes=$$('.notice input',form);
 selectAll.disabled=!boxes.length;
 form.addEventListener('change',e=>{
  if(e.target===selectAll)for(const box of boxes)box.checked=selectAll.checked;
  const count=boxes.filter(b=>b.checked).length;
  selectAll.checked=count===boxes.length;
  selectAll.indeterminate=count>0&&count<boxes.length;
  $('.bulk-notices',form).hidden=!count;
 });
}
for(const form of $$('.paper-editor')){
 const input=$('textarea',form),preview=$('.preview-text',form);
 function showPreview(active){
   preview.textContent=input.value;preview.hidden=!active;input.hidden=active;
   $('[data-edit]',form).classList.toggle('selected',!active);
   $('[data-preview]',form).classList.toggle('selected',active);
   if(!active)input.focus()
 }
 $('[data-edit]',form).onclick=()=>showPreview(false);
 $('[data-preview]',form).onclick=()=>showPreview(true);
 input.addEventListener('invalid',()=>showPreview(false));
}
for(const viewer of $$('.inline-view')){
 const data=JSON.parse($('script',viewer).textContent);
 for(const chart of $$('.distribution',viewer)){
   const values=data.map(x=>String(x[chart.dataset.series]??''));
   const classes=[...new Set(values)];
   const categorical=classes.length<10;
   const sizes=values.map(x=>x.length);
   const bins=Array(categorical?classes.length:12).fill(0);
   const lo=Math.min(...sizes),hi=Math.max(...sizes);
   values.forEach((x,j)=>bins[categorical?classes.indexOf(x):Math.floor((sizes[j]-lo)*11/(hi-lo||1))]++);
   const legend=document.createElement('small');
   legend.textContent=categorical?classes.length+' values':'string lengths';
   chart.before(legend);
   bins.forEach((n,i)=>{
     const bar=document.createElement('span');bar.style.height=(100*n/Math.max(...bins))+'%';
     bar.title=(categorical?classes[i]:Math.round(lo+i*(hi-lo)/11))+' · '+n;chart.append(bar);
   });
 }
}
for(const [selector,attribute,empty] of [['.file-filter','file','[data-no-files]'],['.topic-filter','topic','[data-no-topics]']]){
  const field=$(selector);
  if(!field)continue;
  const rows=$$('[data-'+attribute+']');
  field.oninput=()=>{
    const q=field.value.trim().toLowerCase();
    for(const row of rows)row.hidden=!row.dataset[attribute].toLowerCase().includes(q);
    $(empty).hidden=!rows.length||rows.some(row=>!row.hidden);
  };
  field.onkeydown=e=>{
    if(e.key==='Enter'){const row=rows.find(row=>!row.hidden);if(row)(row.matches('a')?row:$('a',row))?.click()}
  };
  if(attribute==='file'){
    for(const row of rows)row.onclick=e=>{if(!e.target.closest('a'))$('.file-link',row).click()};
    document.addEventListener('keydown',e=>{if(e.key==='k'&&(e.ctrlKey||e.metaKey)){e.preventDefault();field.focus()}});
  }
}
