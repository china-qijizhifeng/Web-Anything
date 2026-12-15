'use strict';
const $=(q,node=document)=>node.querySelector(q), $$=(q,node=document)=>[...node.querySelectorAll(q)];
const S=JSON.parse($('#state').textContent), D=S.doc, P=S.pages?.find(p=>p.id===S.id);
const active=S.pages?.filter(p=>!p.trash), pref=S.settings, space=S.spaces?.find(w=>w.id===S.space);
const esc=s=>String(s??'').replaceAll('&','&amp;').replaceAll('"','&quot;').replaceAll('<','&lt;').replaceAll('>','&gt;');
const plain=s=>{const t=document.createElement('template');t.innerHTML=s;return t.content.textContent};
const paths={
 panel:'M2 3h16v14H2z M7 3v14',star:'M10 2l2.4 5.2 5.6.7-4.1 4 1.1 5.6-5-2.8-5 2.8 1.1-5.6-4.1-4 5.6-.7z',
 link:'M8 12l4-4M7 8l4-4a3.6 3.6 0 015 5l-3 3M13 12l-4 4a3.6 3.6 0 01-5-5l3-3',
 comment:'M3 3h14v11h-6l-5 4v-4H3z M6 7h8 M6 10h5',people:'M8 7a3 3 0 11-6 0 3 3 0 116 0M17 7a3 3 0 11-6 0 3 3 0 116 0M1 16q4-8 8 0zM11 16q4-8 8 0z',
 trash:'M3 5h14M6 5l1-3h6l1 3M5 5l1 12h8l1-12M9 8v6M12 8v6',edit:'M4 14L15 3l2 2L6 16l-3 1zM10 17h7',copy:'M6 6h11v11H6zM3 13V3h10',
 history:'M2 10a8 8 0 118 8M2 5v5h5M10 6v5l3 2',grid:'M2 2h6v6H2zM12 2h6v6h-6zM2 12h6v6H2zM12 12h6v6h-6z',
 gear:'M10 2a8 8 0 100 16 8 8 0 100-16M10 7a3 3 0 100 6 3 3 0 100-6',close:'M4 4l12 12M4 16L16 4'};
const icon=k=>S.icons[k]||'<svg viewBox="0 0 20 20"><path d="'+paths[k]+'" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.4"/></svg>';
const btn=(act,title,label='',cls='')=>`<button type="button" class="${cls}" title="${esc(title)}" aria-label="${esc(title)}" data-do="${act}">${label||esc(title)}</button>`;
const tool=(act,label,k,cls)=>btn(act,label,icon(k),cls);
const row=(act,label,k)=>btn(act,label,icon(k)+esc(label),'line');
const link=(url,label,k)=>`<a class="line" href="${url}">${icon(k)}${esc(label)}</a>`;
const opts=(list,value)=>list.map(x=>`<option ${value===x?'selected':''}>${esc(x)}</option>`).join('');
const name=p=>esc(p.title||'无标题');
const titleIcon=p=>esc(p.icon)||icon([3,7].includes(p.id)?'calendarAlt':p.id===4?'viewTable':'page');
const overlay=$('#overlay');
let saving=0,timer,saveTimer,dirty=false,queue=Promise.resolve(),failed=false;
function notify(msg){
 $('#toast').textContent=msg;clearTimeout(timer);
 timer=setTimeout(()=>$('#toast').textContent='',2700)
}
const writer=crypto.randomUUID(), draftKey='notion-draft-'+S.id;
let resume='';
async function post(action,data){
 const r=await fetch('/api/'+action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data),keepalive:JSON.stringify(data).length<20000});
 if(!r.ok)throw Error(r.status===409?'页面已更改，请保留你的编辑并刷新':'未能保存，请检查输入');
 return r.json()
}
function changed(immediate=false){
 dirty=true;clearTimeout(saveTimer);
 if(immediate||!saving)return flush();
 saveTimer=setTimeout(flush,60)
}
function flush(){
 clearTimeout(saveTimer);
 if(!dirty||failed)return queue;
 dirty=false;saving++;
 const doc=structuredClone(D);
 queue=queue.then(async()=>{
  if(failed)return;
  const r=await post('save',{id:S.id,doc,rev:S.rev,writer,resume,generation:S.generation});
  resume='';
  S.rev=P.rev=r.rev;S.versions.unshift(r.version);
  if($('#saved'))$('#saved').textContent='刚刚编辑'
 }).catch(e=>{failed=true;notify(e.message);$('#saved').textContent='未保存'}).finally(()=>saving--);
 return queue
}
async function send(action,data={},next){
 await flush();if(failed)return;
 const result=await post(action,{id:S.id,...data});
 if(next)next(result);else location.reload()
}
const goPage=r=>location.assign('/p/'+r.id);
const home=()=>location.assign('/');
function close(){overlay.replaceChildren();document.onselectionchange=null}
function show(html,type='modal',anchor){
 overlay.innerHTML=`<div class="shade ${type}"><section role="dialog">${html}</section></div>`;
 const box=$('[role=dialog]');
 if(anchor){
  const r=anchor.getBoundingClientRect();
  box.style.left=Math.max(8,Math.min(innerWidth-box.offsetWidth-10,r.left))+'px';
  box.style.top=Math.max(8,Math.min(innerHeight-box.offsetHeight-10,r.bottom+4))+'px'
 }
 const field=$('[autofocus]',box);field?.focus();field?.select?.()
}
function dialog(title,html,type='modal',anchor){
 show(`<div class="flex"><strong>${esc(title)}</strong><i></i>${tool('close','关闭','close')}</div>`+html,type,anchor)
}
function promptName(title,value,save){
 dialog(title,`<form><input class="field" required autofocus value="${esc(value)}"><button class="blue">保存</button></form>`);
 $('form',overlay).onsubmit=e=>{e.preventDefault();const s=$('input',overlay).value.trim();if(s)save(s)}
}
function tree(p,level=0,flat=false){
 const children=active.filter(x=>x.parent===p.id);
 return `<div style="padding-left:${level*15}px" class="tree ${p===P?'current':''}">
 ${children.length&&!flat?btn('expand:'+p.id,(p.expanded?'收起':'展开')+p.title,`<span>${titleIcon(p)}</span><b>${p.expanded?'⌄':'›'}</b>`,'expand'):titleIcon(p)}
 <a data-name="${p.id}" href="/p/${p.id}">${name(p)}</a>
 <div class="hover">${tool('menu:'+p.id,'更多操作 · '+(p.title||'无标题'),'ellipsisSmall')}${tool('child:'+p.id,'添加子页面','plusSmall')}</div></div>`+
 (p.expanded&&!flat?children.map(x=>tree(x,level+1)).join(''):'')
}
function sidebar(){
 const favorites=active.filter(p=>p.favorite);
 const group=area=>`<div class="group">${area}${tool('new:'+area,'在'+area+'添加页面','plusSmall')}</div>`+
 active.filter(p=>p.area===area&&!p.parent).map(p=>tree(p)).join('');
 return `<aside><div class="sidehead flex">${tool('collapse','关闭侧边栏','panel')}<i></i>
 ${tool('new:私人','新页面','compose')}</div>
 <div class="tabs flex">${pref.tabStyle==='隐藏'?'<a href="/" title="主页">'+icon('home')+'</a>':btn('tab','主页选项',icon('home')+(pref.tabStyle==='完整'?'<span>'+esc(pref.tab)+'</span>':''),'current')}
 ${tool('discussion','讨论','chatBubble')}${tool('assistant','Notion AI','paperMicrophone')}
 <a title="收件箱" href="/inbox" class="inbox">${icon('inbox')}${S.inbox.some(n=>!n.seen)?'<em></em>':''}</a><i></i>
 ${tool('search','搜索或询问','magnifyingGlass')}</div>
 <div class="pages">${favorites.length?'<div class="group">收藏夹</div>'+favorites.map(p=>tree(p,0,true)).join(''):''}
 ${group('私人')}${group('共享')}
 <div class="group">Notion 应用</div>
 ${row('calendar','Notion 日历','calendarDate15')}${link('/zh-cn/download','Notion 桌面版','notionTintable')}
 <div class="secondary">${group('团队空间')}
 <div class="shortcuts">${link('/templates','模板','grid')}${link('/settings','设置','sliders')}${link('/trash','垃圾箱','trash')}</div></div></div>
 <div class="foot flex">${btn('switch','切换工作空间',esc(space.icon)+'<span>'+esc(space.name)+'</span>⌄','switch')}<i></i><a title="帮助中心" href="/zh-cn/help">${icon('questionMarkCircle')}</a>${tool('apps','Notion 应用','circleGrid2X2')}</div></aside>`
}
function topbar(){
 let p=P,crumbs='';
 while(p?.parent){p=active.find(x=>x.id===p.parent);if(p)crumbs=`<a href="/p/${p.id}">${name(p)}</a> / `+crumbs}
 return `<header class="flex">${tool('collapse','打开侧边栏','panel','openSide')}
 ${P&&!P.trash?`<div class="crumbs">${crumbs}<span data-name="${P.id}">${name(P)}</span></div><i></i><small id="saved">上次编辑 ${P.updated.slice(5,10).replace('-','月')}日</small>
 <div class="avatars"><b>${esc(pref.name[0])}</b><b>陈</b></div>
 ${btn('share','共享',icon('people')+'共享')}${tool('copy','复制链接','link')}${tool('comments','评论','comment')}${tool('favorite:'+P.id,P.favorite?'取消收藏':'添加到收藏夹','star',P.favorite?'gold':'')}${tool('menu:'+P.id,'更多','ellipsisSmall')}`:'<i></i>'+btn('search','搜索',icon('magnifyingGlass'))}</header>`
}
function results(q){
 q=q.trim().toLowerCase();
 const matches=active.filter(p=>(p.title+' '+plain(p.text)).toLowerCase().includes(q)).map(p=>`<a class="line" href="/p/${p.id}">${titleIcon(p)}<span>${name(p)}</span><i></i><small>${p.area}</small></a>`).join('');
 const tasks=q?S.tasks.filter(t=>[t.title,t.notes,t.tag,t.assignee,t.status].join(' ').toLowerCase().includes(q))
 .map(t=>`<a class="line" href="/p/${t.page}?item=${t.block},${t.slot}">${icon('viewTable')}<span>${esc(t.title)}</span><i></i><small>${esc(t.parent)}</small></a>`).join(''):'';
 return matches+tasks||'<p>没有找到相关页面</p>'
}
function searchBox(){
 return `<input class="field" id="query" value="${esc(S.query)}" autofocus placeholder="搜索页面和内容"><div id="results">${results(S.query)}</div>`
}
function section(){
 if($('#section'))return $('#section').outerHTML;
 let title='',body='';
 if(S.route==='/trash'||P?.trash){
 title='垃圾箱';body=S.pages.filter(p=>p.trash===p.id).map(p=>`<div class="notice flex">${titleIcon(p)}${name(p)}<i></i>${btn('restore:'+p.id,'恢复')}</div>`).join('')||'垃圾箱为空'
 }else{title='开始使用';body=row('new:私人','新页面','plusSmall')+link('/templates','从模板开始','grid')}
 document.title=title+' | Notion';
 return `<main class="section"><h1>${title}</h1>${body}</main>`
}
function render(){
 document.body.classList.toggle('dark',pref.theme==='深色'||pref.theme==='跟随系统'&&matchMedia('(prefers-color-scheme:dark)').matches);
 const editing=D&&!P?.trash;
 const centered=editing&&[2,4].includes(S.id);
 document.body.classList.toggle('collapsed',S.public||pref.collapsed==='1'||(centered&&pref.collapsed==='auto')||innerWidth<800);
 document.body.classList.toggle('reading',Boolean(editing&&!S.public&&[1,2,4].includes(S.id)));
 document.body.classList.toggle('starter',Boolean(editing&&S.id===2));
 $('#app').innerHTML='<div class="work">'+(S.public?'':topbar())+(editing?editor():section())+'</div>'+(S.public?'':sidebar());
 if(S.public)$$('[contenteditable],input,select,textarea,button').forEach(e=>{e.contentEditable=false;if(e.matches('input,select,textarea,button')&&!e.dataset.do?.startsWith('peek:'))e.disabled=true});
 if($('#results'))$('#results').innerHTML=results(S.query);
 if($('#personal'))$('#personal').onsubmit=async e=>{
 e.preventDefault();
  const fields=Object.fromEntries(new FormData(e.target));
  if(pref.collapsed==='auto'&&fields.collapsed==='0')delete fields.collapsed;
  await post('settings',fields);location.reload()
 };
 if(location.hash.match(/^#b[0-9]+$/))$(location.hash)?.scrollIntoView();
 if(P&&!P.title&&!P.trash)$('#title')?.focus()
}
function menu(p,anchor){
 const id=p.id;
 show(row('rename:'+id,'重命名','edit')+row('duplicate:'+id,'创建副本','copy')+row('child:'+id,'添加子页面','plusSmall')+row('favorite:'+id,p.favorite?'取消收藏':'添加到收藏夹','star')+
 (p===P?row('history','版本历史','history'):'')+'<hr>'+row('trash:'+id,'移至垃圾箱','trash'),'pop',anchor)
}
function comments(){
 dialog('评论',S.comments.map(c=>`<article><b>${esc(c.author)}</b> <small>${esc(c.created)}</small><p>${esc(c.body)}</p>${btn('resolve:'+c.id,c.resolved?'重新打开':'解决')}</article>`).join('')+
 '<form><textarea class="field" required autofocus placeholder="添加评论…"></textarea><button class="blue">发送</button></form>','drawer');
 $('form',overlay).onsubmit=e=>{e.preventDefault();send('comment',{body:$('textarea',overlay).value},()=>location.replace(location.pathname+'?panel=comments'))}
}
function share(anchor){
 const roles=['可查看','可评论','可编辑'];
 dialog('共享',`<form class="flex"><input class="field" required autofocus placeholder="添加成员"><select>${opts(roles)}</select><button class="blue">邀请</button></form>
 ${S.permissions.map((x,i)=>`<div class="flex notice">${esc(x.member)}<i></i><select data-member="${i}">${opts([...roles,'移除'],x.role)}</select></div>`).join('')}
 <hr><div class="flex">${tool('copy','复制页面链接','link')}复制链接<i></i>${btn('published',P.published?'取消发布':'发布','','blue')}</div>
 ${P.published?'<a class="line" href="/published/'+P.id+'">查看已发布页面 ↗</a>':''}`,'pop wide',anchor);
 const reload=()=>location.replace(location.pathname+'?panel=share');
 $('form',overlay).onsubmit=e=>{e.preventDefault();send('share',{member:$('input',overlay).value,role:$('select',overlay).value},reload)};
 $$('[data-member]').forEach(el=>el.onchange=()=>send('share',{member:S.permissions[el.dataset.member].member,role:el.value},reload))
}
async function act(a,id,el){
 const n=Number(id),p=active.find(x=>x.id===n);
 switch(a){
 case 'close':close();break;
 case 'collapse':document.body.classList.toggle('collapsed');await post('settings',{collapsed:document.body.classList.contains('collapsed')?'1':'0'});break;
 case 'tab':show(row('tabName','重命名','edit')+row('removeTab','删除选项卡','trash')+'<hr><small>　主页 预设</small>'+row('preset','管理预设','gear')+'<hr>'+row('label',pref.tabStyle==='完整'?'隐藏选项卡名称':'显示选项卡名称','panel')+link('/settings','自定义侧边栏','sliders'),'pop',el);break;
 case 'preset':dialog('管理预设',link('/','主页','home')+link('/inbox','收件箱','inbox')+link('/search','搜索','magnifyingGlass')+row('defaultTab','恢复默认主页名称','history'));break;
 case 'removeTab':case 'label':case 'defaultTab':
 await flush();
 await post('settings',a==='defaultTab'?{tab:'主页',tabStyle:'完整'}:{tabStyle:a==='removeTab'?'隐藏':pref.tabStyle==='完整'?'仅图标':'完整'});
 location.reload();break;
 case 'tabName':promptName('重命名',pref.tab,s=>post('settings',{tab:s}).then(()=>location.reload()));break;
 case 'switch':show(S.spaces.map(w=>btn('switchTo:'+w.id,w.icon+' '+w.name+(w===space?' ✓':''),'','line')).join('')+'<hr>'+row('createSpace','创建工作空间','plusSmall'),'pop',el);break;
 case 'switchTo':await flush();await post('settings',{space:id});home();break;
 case 'spaceName':case 'createSpace':promptName('工作空间名称',a==='spaceName'?space.name:'',name=>send('workspace',{name,new:a==='createSpace'},home));break;
 case 'apps':show(link('/academy','Notion Academy','bookshelf')+link('/zh-cn','Notion','home')+link('/zh-cn/download','桌面应用','panel')+link('/zh-cn/help/guides','使用手册','page'),'pop',el);break;
 case 'assistant':{
 const history=await (await fetch('/api/assistant')).json();
 dialog('Notion AI','<div id="answers"></div><form><input class="field" name="q" required maxlength="400" autofocus placeholder="搜索或询问"><button class="blue">发送</button></form>','drawer');
 const replies=$('#answers');
 function display(msg){
  replies.insertAdjacentHTML('beforeend','<article><b>'+esc(msg.q)+'</b>'+msg.matches.map(x=>link('/p/'+x.id,x.title,'page')+'<p>'+esc(x.excerpt)+'</p>').join('')+(msg.matches.length?'':'<p>没有找到相关页面</p>')+'</article>');
 }
 history.forEach(display);
 $('form',overlay).onsubmit=async e=>{e.preventDefault();const f=e.currentTarget;if(!f.q.value.trim())return;display(await post('assistant',{q:f.q.value}));f.reset();f.q.focus()};break}
 case 'search':dialog('快速查找',searchBox()+'<hr>'+link('/search','在搜索页面打开','magnifyingGlass'));break;
 case 'calendar':{
 const daily=active.find(x=>x.title==='发布日历');
 if(daily)location.assign('/p/'+daily.id);else dialog('日历',active.map(x=>link('/p/'+x.id,x.updated.slice(0,10)+' · '+x.title,'calendarAlt')).join(''));break}
 case 'discussion':dialog('讨论',S.inbox.map(x=>link('/p/'+x.page+'?panel=comments',x.body,'chatBubble')).join('')||'暂无讨论');break;
 case 'expand':await send('expanded',{id:n},()=>{p.expanded=!p.expanded;$('aside').outerHTML=sidebar()});break;
 case 'new':case 'child':case 'template':await send('new',a==='child'?{parent:n}:a==='new'?{area:id}:{template:S.templates[n]},goPage);break;
 case 'menu':menu(p,el);break;
 case 'rename':promptName('重命名',p.title,async title=>{await flush();send('rename',{id:n,title,rev:p.rev})});break;
 case 'duplicate':case 'restore':await send(a,{id:n},goPage);break;
 case 'trash':await send(a,{id:n},()=>location.assign('/trash'));break;
 case 'read':case 'favorite':await send(a,{id:n});break;
 case 'comments':comments();break;
 case 'resolve':await send(a,{comment:n},()=>location.replace(location.pathname+'?panel=comments'));break;
 case 'share':share(el);break;
 case 'published':await send(a,{},()=>location.replace(location.pathname+'?panel=share'));break;
 case 'copy':{
  const url=location.origin+(P.published&&overlay.contains(el)?'/published/':'/p/')+P.id;
  try{await navigator.clipboard.writeText(url);notify('链接已复制')}
  catch{dialog('复制链接','<input class="field" aria-label="链接" readonly value="'+esc(url)+'">');$('input',overlay).select()}
  break
 }
 case 'history':await flush();dialog('版本历史',S.versions.map((v,i)=>btn('version:'+v.id,v.created+(i?'':' · 当前版本'),'','line')).join(''),'drawer');break;
 case 'version':{
 const v=await (await fetch('/api/version/'+n)).json();
 dialog(v.title,btn('revert:'+n,'恢复此版本','','blue')+v.blocks.map(b=>'<p>'+b.body+' '+b.detail+' '+esc(b.items?.map(t=>t.title+' · '+t.status).join('，'))+'</p>').join(''),'drawer');break}
 case 'revert':await send(a,{version:n,rev:S.rev});break;
 default:editAction(a,id,el)
 }
}
document.addEventListener('click',async e=>{
 const el=e.target.closest('[data-do]');
 if(e.target.matches('.shade'))close();
 if(el){const [a,id]=el.dataset.do.split(':');try{await act(a,id,el)}catch(err){notify(err.message)}}
 const anchor=e.target.closest('a[href]');
 if(anchor&&(dirty||saving)){e.preventDefault();await flush();if(!failed)location.assign(anchor.href)}
});
document.addEventListener('input',e=>{if(e.target.id==='query'){
 const parent=e.target.closest('section,main');
 $('#results',parent).innerHTML=results(e.target.value);
 const link=$('a[href^="/search"]',parent);if(link)link.href='/search?q='+encodeURIComponent(e.target.value)
}});
document.addEventListener('keydown',e=>{
 if(!S.public&&(e.ctrlKey||e.metaKey)&&e.key==='\\'){e.preventDefault();act('collapse');return}
 if(e.key==='Escape'){close();$('#format')?.remove()}
 if(!S.public&&(e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'){e.preventDefault();act('search')}
});
// Navigation starts before pagehide. Retain edits that were still queued at
// that instant so a fast reload cannot read the previous revision and lose them.
addEventListener('beforeunload',()=>{
 if(!P||failed||(!dirty&&!saving))return;
 try {
  sessionStorage.setItem(draftKey,JSON.stringify({doc:D,rev:S.rev,writer,generation:S.generation}));
 }finally{flush()}
});
function recoverDraft(){
 if(!P||P.trash)return;
 const raw=sessionStorage.getItem(draftKey);
 if(!raw)return;
 sessionStorage.removeItem(draftKey);
 const draft=JSON.parse(raw);
 if(draft.generation!==S.generation||draft.rev!==S.rev&&P.writer!==draft.writer)return;
 if(JSON.stringify(draft.doc)===JSON.stringify(D))return;
 Object.assign(D,draft.doc);P.title=D.title;P.icon=D.icon;
 resume=draft.writer;
 changed(true)
}
addEventListener('DOMContentLoaded',()=>{
 recoverDraft();render();const panel=new URLSearchParams(location.search).get('panel');
 const item=new URLSearchParams(location.search).get('item');
 if(P&&!P.trash&&item&&/^\d+,\d+$/.test(item)){
   const [block,slot]=item.split(',');
   if(D.blocks[block]?.items?.[slot])dbAction('peek',+block,slot)
 }
 if(P&&!P.trash&&['share','comments'].includes(panel)){act(panel,null,$('[data-do="'+panel+'"]'));history.replaceState(null,'',location.pathname)}
})
