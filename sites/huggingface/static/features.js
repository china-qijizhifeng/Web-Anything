(() => {
const root=document.getElementById('surface');
const key=document.body.dataset.screen;
const prefs=JSON.parse(document.getElementById('ui-state')?.textContent||'{}');
const state=prefs.preferences||{};
const all=(q,el=document)=>Array.from(el.querySelectorAll(q));
const first=(q,el=document)=>el.querySelector(q);
const text=el=>(el?.textContent||'').trim().replace(/\s+/g,' ');
const name=b=>b.getAttribute('aria-label')||b.title||text(b);
const go=path=>{if(path?.startsWith('/')&&!path.startsWith('//'))location.assign(path)};
const post=async(path,data)=> {
 const res=await fetch(path,{method:'POST',body:new URLSearchParams(data)});
 if(res.redirected)go(new URL(res.url).pathname+new URL(res.url).hash);
 return res.ok;
};
const pref=async(key,value)=>{if(await post('/choose',{key,value}))state[key]=value};
const node=(tag,t,props={})=>Object.assign(document.createElement(tag),{textContent:t},props);
const copy=async(b,content)=>{
 await navigator.clipboard.writeText(content);
 const before=b.innerHTML;b.textContent='Copied!';
 setTimeout(()=>b.innerHTML=before,1100);
};
let popup;
function close(){popup?.remove();popup=null}
function menu(trigger,items){
 close();popup=node('div','',{className:'ui-pop'});
 for(const [label,action] of items){
  let el;
  if(typeof action==='string')el=node('a',label,{href:action});
  else el=node('button',label,{type:'button',onclick:()=>{close();action()}});
  popup.append(el);
 }
 document.body.append(popup);
 const rect=trigger.getBoundingClientRect();
 popup.style.left=Math.max(6,Math.min(innerWidth-popup.offsetWidth-8,rect.left))+'px';
 popup.style.top=Math.max(6,Math.min(innerHeight-popup.offsetHeight-8,rect.bottom+5))+'px';
 popup.firstElementChild?.focus();
}
document.addEventListener('pointerdown',e=>{if(!e.target.closest('.ui-pop'))close()});
document.addEventListener('keydown',e=>{if(e.key==='Escape')close()});
for(const d of all('details.pop')){
 const t=first('template',d);
 if(t)d.addEventListener('toggle',()=>{if(d.open){d.append(t.content);t.remove()}},{once:true});
}
function revealSearch(container,selector,placeholder='Search'){
 let field=first('input.quick-filter',container);
 if(!field){
  field=node('input','',{type:'search',className:'field quick-filter mb-4',placeholder});
  field.oninput=()=>filter(selector,field.value,container);
  container.prepend(field);
 }
 field.focus();
}
function filter(selector,query,container=document){
 const list=all(selector,container),q=query.trim().toLowerCase();
 for(const el of list)el.hidden=!!q&&!text(el).toLowerCase().includes(q);
 let empty=first('.filter-empty',container);
 if(list.length && list.every(x=>x.hidden)){
  if(!empty){empty=node('p','No results found.',{className:'filter-empty p-6'});container.append(empty)}
 }else empty?.remove()
}
function sortRows(b,container){
 const lists=all('[data-list]',container);
 const order=(type)=>{
  b.textContent='Sort: '+type;
  for(const list of lists){
   const rows=all(':scope > [data-record]',list);
   if(!rows.length)continue;
   const count=r=>parseInt(text(r).match(/\b\d+[,.]?\d*\b/g)?.pop()||'0');
   rows.sort((a,z)=>type==='Name'?text(a).localeCompare(text(z)):type==='Most likes'?count(z)-count(a):type==='Newest'?z.dataset.record-a.dataset.record:a.dataset.record-z.dataset.record);
   list.append(...rows);
  }
 };
 menu(b,['Trending','Newest','Most likes','Name'].map(t=>[t,()=>order(t)]))
}
function bindRepo(){
 const article=first('.article');
 const target=first('.hub-repo')?.dataset.path||first('.repotitle .mono')?.getAttribute('href');
 if(!target)return;
 for(const b of all('main button:not([data-action],[data-open],[data-code],[data-copy],[data-pref],[data-col],[data-size],[data-all],[data-next],[data-prev])')){
  if(b.closest('form,dialog,.viewer,.console'))continue;
  const title=name(b);
  if(/More actions/.test(title))b.dataset.open='collect';
  else if(/Expand .*benchmarks/.test(title))b.onclick=()=>{
   const group=b.parentElement.parentElement;all('.hidden',group).forEach(x=>x.classList.remove('hidden'));b.hidden=true
  };
  else if(/Copy to bucket/i.test(title))b.dataset.open='bucket';
  else if(/Use this dataset|Chat template/i.test(title))b.dataset.open='snippet';
  else if(/files info/i.test(title))b.onclick=()=>go(target+'/tree/main');
  else if(/Spaces/.test(title))b.onclick=()=>go('/spaces?search='+encodeURIComponent(target.split('/').at(-1)));
  else if(/Copy/i.test(title))b.onclick=()=>copy(b,text(b.parentElement.querySelector('code'))||target);
  else if(/Providers|provider support/.test(title))b.onclick=()=>go('/inference/models?q='+encodeURIComponent(target.split('/').at(-1)));
 }
 const tags=JSON.parse(first('#repo-facets')?.textContent||'{}');
 const index=target.startsWith('/datasets/')?'/datasets':'/models';
 for(const b of all('.repo-heading button')){
  const t=text(b);
  if(t==='Deploy')b.onclick=()=>menu(b,[['Inference Providers','/inference/models'],['Inference Endpoints','/endpoints'],['Spaces','/new-space']]);
  if(b.dataset.members)b.onclick=()=>menu(b,[[b.dataset.members,'/users'],['Community',target+'/discussions']]);
  if(t.includes('languages')||/^\+ *\d+$/.test(t)){
   const field=t.includes('languages')?'language':text(b.parentElement).includes('Libraries')?'library':'other';
   const names=new Intl.DisplayNames(['en'],{type:'language'});
   b.onclick=()=>menu(b,(tags[field]||[]).map(v=>[field==='language'&&v.length===2?names.of(v):v,index+'?'+field+'='+encodeURIComponent(v)]));
  }
  if(t.includes('arxiv:'))b.onclick=()=>menu(b,[['View paper page','/papers/'+t.split(':').pop().trim()]]);
  if(t.toLowerCase().includes('license')||tags.license?.some(v=>t.includes(v))||t==='mixed-per-task')
   b.onclick=()=>menu(b,[['License: '+t.replace('License: ',''),index+'?license='+encodeURIComponent(tags.license?.[0]||'other')],['README.md',target+'/blob/main/README.md']]);
 }
 if(article)for(const a of all('a[href^="#"]',article)){
  if(!document.getElementById(a.hash.slice(1)))a.href=target+'/blob/main/README.md';
 }
}
bindRepo();
for(const link of all('.owned-dataset details.pop .popup a')){
 link.addEventListener('click',()=>{link.closest('details').open=false});
}
if(!root)return;
for(const link of all('[data-href]',root)){
 link.onclick=()=>go(link.dataset.href);
 link.onkeydown=e=>{if(e.key==='Enter')link.click()}
}
for(const p of all('form#ask-hub',root))p.addEventListener('submit',e=>{
 if(!first('[name=body]',p).value.trim())e.preventDefault()
});
const rows='[data-record]';
for(const b of all('button[data-action]',root)){
 if(!document.body.dataset.user){b.hidden=true;continue}
 if(b.dataset.action==='follow' && prefs.active.some(([path,action])=>path===b.value&&action==='follow'))b.textContent='Following';
}
for(const x of all('[data-vote]',root))x.onclick=async e=>{
 e.preventDefault();e.stopPropagation();
 if(await post('/action/like',{path:x.dataset.vote}))location.reload()
};
for(const x of all('input[placeholder]',root)){
 if(!/search|filter by/i.test(x.placeholder)||x.closest('#ask-hub'))continue;
 x.addEventListener('input',()=>filter(rows,x.value,root));
 if(key==='inference_models'&&location.search){
  x.value=new URL(location.href).searchParams.get('q')||'';x.dispatchEvent(new Event('input'))
 }
}
for(const list of all('[data-list]',root)){
 list.addEventListener('click',e=>{
  if(e.target.closest('a,button,label,summary,input,textarea,select'))return;
  const record=e.target.closest('[data-entry]');
  if(record)go(record.dataset.entry);
 })
}
for(const button of all('button',root)){
 const label=name(button);
 if(button.closest('.billing-panel,.paper-editor'))continue;
 if(button.type==='submit'||button.hasAttribute('data-action')||button.dataset.pref)continue;
 if(key==='hardware'){
  if(label==='Table'||label==='Cards'){
   button.onclick=()=>{
    all('[data-list]',root).forEach(list=>list.classList.toggle('hardware-table',label==='Table'));
    all('button',root).filter(b=>['Cards','Table'].includes(name(b))).forEach(b=>b.setAttribute('aria-pressed',String(b===button)));
   };
  }else button.onclick=()=>{
   const group=button.closest('section');
   const open=text(button)==='Show more';
   all('[data-record]',group).forEach(el=>el.style.display=open?'contents':'');
   button.textContent=open?'Show less':'Show more';
  };
  continue
 }
 if(key==='papers_2611_22790' && /Set the URL|Edit organization|Add media/.test(label)){
  button.onclick=()=>{
   const value=prompt(label);
   if(value?.trim())post('/paper/metadata',{label,value}).then(()=>location.reload());
  };continue
 }
 if(key==='papers_2611_22790' && (label==='Reply'||label==='See translation'||label==='Comment actions'||!label)){
  const comment=button.closest('.relative')?.parentElement;
  button.onclick=()=>menu(button,[['Reply',()=>first('textarea',root).focus()],['Copy comment',()=>copy(button,comment?.innerText||'')],['Copy link',()=>copy(button,location.href+'#community')]]);
  continue
 }
 if(['indexteam','mariagrandury','meta_llama','stepfun_ai','yuliang'].includes(key) && (!label || /^\+/.test(label))){
  button.onclick=()=>{
   if(button.closest('nav')){all('nav .hidden',root).forEach(el=>el.classList.remove('hidden'));button.hidden=true;return}
   if(button.className.includes('group grid'))menu(button,[['Copy profile link',()=>copy(button,location.href)],['Activity Feed','/posts']]);
   else revealSearch(button.closest('section')||root,rows,'Filter by name');
  };continue
 }
 if(label==='New Post'){button.dataset.open='post';continue}
 if(label==='Refresh List'){button.dataset.pref='people';continue}
 if(label==='Light theme'||label==='Toggle theme'){button.dataset.pref='theme';continue}
 if(label==='Dismiss'&&button.closest('[data-news]')){button.dataset.pref='news';continue}
 if(!label&&button.closest('[data-creators]')){button.dataset.pref='suggestions';continue}
 if(/^Sort:/.test(label)){button.onclick=()=>sortRows(button,button.closest('section')||root);continue}
 if(/Copy|code excerpt|Copied/i.test(label)){
  button.onclick=()=>copy(button,text(button.closest('pre,tr')?.querySelector('code,td'))||text(first('code',button.parentElement))||text(first('h1',root))||location.href);continue
 }
 if(label==='New Post'||label==='Post')continue;
 if(/Search documentation/.test(label)){button.onclick=()=>{const search=first('.global input');search.focus();search.value='docs ';search.select()};continue}
 if(label==='Open copy menu'){button.onclick=()=>menu(button,[['Copy page',()=>copy(button,root.innerText)],['Copy link',()=>copy(button,location.href)]]);continue}
 if(label==='Add to collection'){button.onclick=()=>go('/collections/new');continue}
 if(label==='Load more'){button.onclick=()=>go(key==='posts'?'/discuss':'/posts');continue}
 if((button.closest('#posts') || (label==='Post actions' && button.closest('[data-entry]'))) && label!=='Load more'){
  const path=button.closest('[data-entry]')?.dataset.entry;
  if(path)button.onclick=()=>{
   if(label==='Reply')go(path+'#community');
   else if(label==='Post actions')menu(button,[['View post',path],['Copy link',()=>copy(button,location.origin+path)],['Bookmark',async()=>{await post('/action/save',{path});go('/demo-user?tab=saved')}]]);
   else if(label==='See translation')go(path);
   else post('/action/like',{path}).then(()=>go(path))
  };
  continue;
 }
 if(/Show testimonial/.test(label)){
  button.onclick=()=>{
   const parent=button.parentElement.parentElement;
   const buttons=all('button',parent),i=buttons.indexOf(button);
   const track=parent.parentElement.querySelector('.overflow-hidden,.overflow-x-auto');
   if(track?.firstElementChild)track.firstElementChild.style.transform='translateX(-'+100*i+'%)';
   for(const b of buttons)b.setAttribute('aria-pressed',String(b===button))
  };continue
 }
 if(/^Filter (spaces|models|datasets)/i.test(label)){
  button.onclick=()=>revealSearch(button.closest('section')||root,rows,'Filter by name');continue
 }
 if(/Team members|followers|following/.test(label)){
  button.onclick=()=>menu(button,all('a[href]',root).filter(x=>/^\/[\w.-]+$/.test(x.getAttribute('href'))).slice(0,32).map(x=>[x.getAttribute('href').slice(1),x.getAttribute('href')]));continue
 }
 if(/Subscribe to Team/.test(label)){button.onclick=()=>go('/contact/sales');continue}
 if(/Base template/.test(label)){button.onclick=()=>menu(button,all('option',root).filter(x=>x.value.includes('-')).slice(0,8).map(x=>[x.value,()=>first('[name=license]',root).value=x.value]));continue}
 if(key==='settings_profile'&&label==='Remove'){
  button.onclick=()=>{const file=first('input[type=file]',root);if(file)file.value='';button.closest('div')?.querySelector('img,.portrait')?.remove();button.hidden=true};continue
 }
 if(key==='inference_models'&&button.closest('th')){
  button.onclick=()=>{
   const body=first('tbody',root),idx=button.closest('th').cellIndex;
   const dir=button.dataset.asc==='1'?-1:1;button.dataset.asc=String(dir);
   const value=r=>text(r.cells[idx]).replace(/[$,<>]/g,'').trim();
   body.append(...Array.from(body.rows).sort((a,b)=>dir*value(a).localeCompare(value(b),'en',{numeric:true})));
  };continue
 }
 if(key==='blog'){
  if(button.dataset.topic){
   button.onclick=()=>{
    const on=button.getAttribute('aria-pressed')!=='true';
    all('[data-topic]',root).forEach(x=>x.setAttribute('aria-pressed','false'));
    button.setAttribute('aria-pressed',String(on));
    filter(rows,on?label.replaceAll(' ','-'):'',root)
   }
  }else if(button.className.includes('pointer-events-auto'))button.onclick=()=>first('nav',root).scrollBy({left:300,behavior:'smooth'});
  else if(button.className.includes('ml-auto'))button.onclick=()=>revealSearch(first('main',root),rows,'Search articles');
  else button.onclick=()=>first('[data-list]',root)?.scrollBy({left:(button.previousElementSibling?1:-1)*280,behavior:'smooth'});
  continue
 }
 if(key.startsWith('home')){
  const trend=button.closest('#trends');
  const activity={All:'/',Models:'/?activityType=update-model&feedType=for-you',Datasets:'/?activityType=update-dataset&feedType=for-you',Spaces:'/?activityType=space',Buckets:'/storage',Papers:'/?activityType=paper',Collections:'/?activityType=collection',Community:'/discuss/community',Posts:'/posts',Upvotes:'/?activityType=upvoted',Likes:'/?activityType=liked',Articles:'/blog'};
  if(label==='Home')button.onclick=()=>menu(button,[['For you','/'],['Following','/demo-user?tab=following'],['Likes','/demo-user?tab=liked']]);
  if(activity[label])button.onclick=()=>go(trend?'/?trend='+(label==='All'?'all':label.slice(0,-1).toLowerCase()):activity[label]);
  continue
 }
 if(key==='welcome'){
  const roles=all('button',root),selected=state.welcome_role||'Explorer';
  const setRole=role=>{
   roles.forEach(x=>x.setAttribute('aria-pressed',String(text(x)===role)));
   const cards=all('[data-list]',root);
   for(const group of cards)group.parentElement.append(group);
   if(role!=='Explorer')for(const group of cards){
    const index=roles.findIndex(x=>text(x)===role);
    const top=group.children[index];if(top)group.prepend(top)
   }
  };
  button.onclick=()=>{pref('welcome_role',label);setRole(label)};
  if(label===selected)setRole(selected);
  continue
 }
 if(key==='containers'&&/docker|hf containers/i.test(label)){
  button.onclick=()=>{
   all('code,pre',root).forEach(c=>{
    if(c.childElementCount)return;
    c.textContent=c.textContent.replace(/(?:docker|hf containers) pull /g,label+' pull ')
   });
   all('button',root).filter(b=>/^(docker|hf containers)$/.test(text(b))).forEach(b=>b.setAttribute('aria-pressed',String(text(b)===label)))
  };continue
 }
 if(key==='endpoints'){
  button.onclick=()=>go(label==='Help'?'/docs/inference-endpoints':label==='Log In'?'/settings/account':'/endpoints/catalog');continue
 }
 if(key==='discuss'){
  const side=first('.sidebar-wrapper',root);
  if(label==='More')button.onclick=()=>menu(button,[['Users','/users'],['Community','/discuss/community'],['Posts','/posts']]);
  else if(label==='Sidebar')button.onclick=()=>{
   document.body.classList.toggle('has-sidebar-page');
   side.hidden=!document.body.classList.contains('has-sidebar-page');
   first('#main-outlet-wrapper').classList.toggle('without-sidebar',side.hidden);
  };
  else if(label==='Dismiss this banner')button.onclick=()=>{button.closest('.alert,.banner,#banner')?.remove()};
  else if(label==='Toggle section'||label==='Categories')button.onclick=()=>{
   const list=button.closest('section,.sidebar-section')?.querySelector('ul,.sidebar-section-content');
   if(list)list.hidden=!list.hidden;else menu(button,all('.sidebar-section-link-wrapper a',side).map(a=>[text(a),a.getAttribute('href')]))
  };
  else if(label==='Keyboard Shortcuts')button.onclick=()=>menu(button,[['Search topics',()=>revealSearch(first('#main',root),rows,'Search topics')],['All topics','/discuss']]);
  else if(['Replies','Views','Activity'].includes(label))button.onclick=()=>{
   const body=first('tbody',root),idx=button.closest('th')?.cellIndex;
   if(body)body.append(...Array.from(body.rows).sort((a,b)=>text(b.cells[idx]).localeCompare(text(a.cells[idx]),'en',{numeric:true})))
  };
  else if(label==='Log In')button.onclick=()=>go('/settings/account');
  else button.onclick=()=>revealSearch(first('#main',root),rows,'Search topics');
  continue
 }
 if(key==='kernels'){
  if(label==='Dismiss')button.onclick=()=>{button.parentElement.hidden=true};
  else if(label==='Main')button.onclick=()=>go('/kernels');
  else if(label==='Apply filters')button.onclick=()=>first('[data-list] article',root)?.scrollIntoView();
  else button.onclick=()=>menu(button,[['Hardware','/hardware'],['Models','/models'],['Search kernels',()=>revealSearch(root,'article')]]);
  continue
 }
 if(key==='new_space')button.onclick=()=>{
  const ai=label.includes('AI');
  all('button[type=button]',root).forEach(b=>b.setAttribute('aria-pressed',String(b===button)));
  const description=first('[name=description]',root);
  description.placeholder=ai?'Describe your Space':'Short Description';description.rows=ai?4:1;description.focus()
 };
 if(button.closest('a[href]'))button.onclick=e=>{
  e.preventDefault();e.stopPropagation();
  const person=text(button);if(/^[\w.-]+$/.test(person))go('/'+person)
 };
}
if(key==='docs_hub_containers'){
 for(const s of all('select:not([name=license])',root))s.onchange=()=>go('/search?q='+encodeURIComponent(s.selectedOptions[0].textContent));
}
if(key==='pricing'){
 const input=first('#pricing-per-month');
 if(input){if(state.billing_cycle)input.checked=state.billing_cycle==='monthly';input.onchange=()=>pref('billing_cycle',input.checked?'monthly':'annual')}
}
if(key==='chat'){
 const intro=first('#start-chat'),overlay=intro?.closest('.fixed');
 if(state.chat_intro==='done')overlay?.remove();
 if(intro)intro.onclick=()=>{overlay?.remove();pref('chat_intro','done');first('textarea').focus()};
 const input=first('textarea',root),form=input.form;
 const submit=async()=>{if(input.value.trim())await post('/messages',{origin:'/chat',body:input.value})};
 form.onsubmit=e=>{e.preventDefault();submit()};
 input.onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();submit()}};
 for(const b of all('button',root)){
  if(b===intro)continue;
  const t=name(b);
  if(t==='Send message')b.onclick=e=>{e.preventDefault();submit()};
  else if(t==='Toggle theme')continue;
  else if(t==='Dismiss')b.onclick=()=>{b.parentElement.hidden=true};
  else if(t==='Add attachment')b.onclick=()=>first('input[type=file]',root)?.click();
  else if(t==='Share conversation')b.onclick=()=>copy(b,location.href);
  else if(t==='Toggle sidebar navigation')b.onclick=()=>{const side=all('nav',root).find(x=>x.getBoundingClientRect().width>0&&x.innerText.includes('New Chat'));if(side){side.hidden=true;b.setAttribute('aria-expanded','false')}else{all('nav',root).forEach(x=>x.hidden=false);b.setAttribute('aria-expanded','true')}};
  else if(t==='Open menu')b.onclick=()=>menu(b,[['Models','/chat/models'],['Settings','/chat/settings/application']]);
  else if(t.includes('MCP'))b.onclick=()=>menu(b,[['Enable MCP',()=>{pref('mcp','on');b.textContent='MCP (2)'}],['Disable MCP',()=>{pref('mcp','off');b.textContent='MCP (0)'}]]);
  else if(t.includes('ML Intern')||t==='Try it')b.onclick=()=>{pref('intern','on');input.placeholder='Have an ML idea?';input.focus()};
  else if(t==='Start voice recording')b.onclick=()=>{input.focus();input.placeholder='Ask anything'};
  else b.onclick=()=>{input.value=text(b);input.focus()};
 }
}
})();
