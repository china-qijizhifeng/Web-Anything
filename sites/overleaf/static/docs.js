const all=(s,el=document)=>Array.from(el.querySelectorAll(s));
const search=document.getElementById('guide-search'),box=search.querySelector('input'),results=search.querySelector('section');
const searchInput=document.querySelector('header input');
const entries=Object.entries(guides);
for(const h of all('main h2[id],main h3[id]'))entries.push(['#'+h.id,h.innerText]);
function showResults(){
 results.replaceChildren();
 const q=box.value.toLowerCase().trim();
 const matches=entries.filter(([url,title])=>title.toLowerCase().includes(q));
 if(!matches.length)results.textContent='No results found.';
 for(const [url,title] of matches){
  const link=document.createElement('a');link.href=url;link.textContent=title;
  link.onclick=()=>search.close();results.append(link)
 }
}
function findGuide(q=''){
 box.value=q;showResults();if(!search.open)search.showModal();box.focus()
}
box.oninput=showResults;
box.onkeydown=e=>{if(e.key==='Enter')results.querySelector('a')?.click()};
searchInput.oninput=()=>findGuide(searchInput.value);
searchInput.onclick=()=>findGuide(searchInput.value);
document.addEventListener('keydown',e=>{if((e.metaKey||e.ctrlKey)&&e.key==='k'){e.preventDefault();findGuide()}});
const ratings={'Yes, it was!':'yes','Not sure':'neutral','No':'no'};
function paint(v){
 for(const b of all('button[aria-label]'))if(ratings[b.ariaLabel]){b.toggleAttribute('data-chosen',v===ratings[b.ariaLabel]);b.setAttribute('aria-pressed',v===ratings[b.ariaLabel])}
}
paint(document.body.dataset.rating);
function theme(mode){
 const dark=mode==='dark'||(mode==='system'&&matchMedia('(prefers-color-scheme:dark)').matches);
 const root=document.documentElement;
 root.classList.toggle('dark',dark);root.classList.toggle('light',!dark);root.style.colorScheme=dark?'dark':'light'
}
theme(document.body.dataset.theme||'system');
document.addEventListener('click',async e=>{
 const b=e.target.closest('button,a');if(!b)return;
 const label=b.ariaLabel||b.title||b.textContent.trim();
 if(b.dataset.guide){e.preventDefault();findGuide(b.dataset.guide);return}
 if(b.closest('li.page-group-item')&&b.tagName==='BUTTON'){
  e.preventDefault();const panel=b.parentElement.nextElementSibling;
  if(!panel){findGuide(b.parentElement.innerText.trim());return}
  const open=b.getAttribute('aria-expanded')!=='true';panel.hidden=!open;b.setAttribute('aria-expanded',open);return
 }
 if(ratings[label]){
  const r=await fetch('/api/docs/feedback',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({path:location.pathname,rating:ratings[label]})});
  if(r.ok)paint(ratings[label]);return
 }
 if(label.startsWith('Switch to ')){const mode=label.split(' ')[2];theme(mode);await fetch('/api/docs/theme',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode})});return}
 if(b.role==='tab'){
  for(const t of all('[role=tab]',b.closest('[role=tablist]')||b.parentElement)){
   t.setAttribute('aria-selected',t===b);
   const area=document.getElementById(t.getAttribute('aria-controls'));
   if(area){area.hidden=t!==b;area.style.display=t===b?'block':'none'}
  }return
 }
 if(label.includes('Copy')){await navigator.clipboard.writeText(b.closest('pre,figure')?.innerText||location.href);return}
 if(label==='Clear'){searchInput.value='';return}
 if(label.startsWith('Scroll ')){b.parentElement.scrollBy({left:label.endsWith('back')?-260:260});return}
 if(b.tagName==='BUTTON'&&!b.closest('dialog'))findGuide();
});
