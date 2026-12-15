'use strict'
const $=(q,n=document)=>n.querySelector(q), all=(q,n=document)=>Array.from(n.querySelectorAll(q))
const ctx=JSON.parse($('#context').textContent), path=location.pathname, dev=ctx.family==='developers'
const panel=$('#panel'), body=$('#panelBody'), title=n=>(n.getAttribute('aria-label')||n.title||n.textContent||'').trim()
function add(tag,text,parent=body){
 const node=document.createElement(tag)
 node.textContent=text
 parent.append(node)
 return node
}
function link(text,href,parent=body){const a=add('a',text,parent);a.href=href;return a}
function button(text,fn,parent=body){const b=add('button',text,parent);b.type='button';b.onclick=fn;return b}
function openBox(label,cls=''){
 body.replaceChildren();panel.className=cls;panel.removeAttribute('style')
 if(label)add('h2',label)
 if(!panel.open)panel.showModal()
 panel.scrollTop=0
}
$('#dismiss').onclick=()=>panel.close()
panel.addEventListener('click',e=>{if(e.target===panel)panel.close()})
function field(parent,placeholder,tag='input'){
 const x=add(tag,'',parent);x.placeholder=placeholder;x.setAttribute('aria-label',placeholder);return x
}
async function save(action,value,subject=''){
 const r=await fetch('/api/public-actions',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,path,body:value,subject})})
 if(!r.ok)throw new Error('保存失败')
 ctx.history.push({action,body:value});return r.json()
}
function search(query='',group=''){
 openBox(dev?'Search':'搜索')
 const input=field(body,dev?'Search...':'搜索任意内容...')
 const list=add('div','');input.value=query;input.focus();input.select()
 let seq=0
 async function show(){
  const n=++seq,q=input.value.trim()
  list.replaceChildren()
  if(dev){
   all('main h2[id],main h3[id]').filter(x=>x.textContent.toLowerCase().includes(q.toLowerCase())).forEach(x=>{
    link(x.textContent,'#'+x.id,list).onclick=()=>panel.close()
   })
  }
  const data=await (await fetch('/api/directory?'+new URLSearchParams({q,group}))).json()
  if(n!==seq)return
  data.forEach(x=>link(x.label,x.href,list))
  if(!list.children.length)add('p',dev?'No results':'未找到“'+q+'”的结果',list)
 }
 input.oninput=show;input.onkeydown=e=>{if(e.key==='Enter')$('a',list)?.click()};show()
}
function feedback(value){
 save('feedback',value).then(()=>all('._6TOryq_ratingButton').forEach(b=>b.setAttribute('aria-pressed',String(title(b)===value))))
}
function support(label){
 openBox(label)
 for(const m of ctx.history.filter(x=>x.action==='support'))add('p',m.body)
 const form=add('form',''),msg=field(form,'消息','textarea')
 msg.required=true;add('button','发送',form).type='submit'
 form.onsubmit=async e=>{e.preventDefault();await save('support',msg.value);support(label)}
}
function lightbox(node){
 const img=$('img',node)||$('img',node.closest('figure,.v33T6G_lightboxTrigger,.surface:has(.we2fga_calloutMedia)')||node.parentNode)
 if(!img)return
 openBox('','photo')
 const photo=add('img','');photo.src=img.src;photo.alt=img.alt
 if(img.dataset.frames)player(photo,img.dataset.frames.split(' '))
}
function toggleList(b){
 const open=b.getAttribute('aria-expanded')!=='true'
 b.setAttribute('aria-expanded',open)
 for(const item of [b.parentNode,...all('[data-toggled]',b.parentNode)])item.dataset.toggled=String(open)
}
function toggleMenu(b){
 const menu=document.getElementById(b.getAttribute('aria-controls'))||b.nextElementSibling
 if(!menu)return
 menu.hidden=!menu.hidden
 b.setAttribute('aria-expanded',String(!menu.hidden))
 if(!menu.hidden){
  function hide(e){
   if(e.type==='keydown'&&e.key!=='Escape'||e.type==='click'&&b.contains(e.target))return
   menu.hidden=true;b.setAttribute('aria-expanded',false)
   document.removeEventListener('click',hide);document.removeEventListener('keydown',hide)
  }
  document.addEventListener('click',hide);document.addEventListener('keydown',hide)
 }
}
function changeTab(b){
 const group=b.closest('[role=tablist]')||b.parentNode
 const tabs=all('[role=tab]',group)
 const pane=document.getElementById(b.getAttribute('aria-controls'))
 if(!pane){
  const q=title(b)
  if(['GTM','EPD','CX'].includes(q))return search({GTM:'marketing',EPD:'engineering',CX:'support'}[q],'guide')
  return search(q)
 }
 for(const t of tabs){
  const active=t===b
  t.toggleAttribute('data-active',active);t.setAttribute('aria-selected',active);t.tabIndex=active?0:-1
  const content=document.getElementById(t.getAttribute('aria-controls'))
  if(content){content.hidden=!active;content.removeAttribute('inert');content.toggleAttribute('data-hidden',!active)}
 }
}
function sendConfirmation(form){
 form.replaceChildren();add('p','感谢你与我们联系。',form).setAttribute('role','status')
}
const contact=$('input[name=email]')?.form
if(contact){
 contact.noValidate=false
 if(ctx.history.some(x=>x.action==='contact'))sendConfirmation(contact)
 contact.onsubmit=async e=>{e.preventDefault();await save('contact',contact.email.value);sendConfirmation(contact)}
}
for(const b of all('._6TOryq_ratingButton'))if(ctx.history.some(x=>x.action==='feedback'&&x.body===title(b)))b.setAttribute('aria-pressed','true')
let currency='JPY'
const billing=all('[name=billingInterval]')
const amounts=all('span').filter(s=>/^JP¥[0-9,]+$/.test(s.textContent)&&!s.children.length)
function price(){
 const annual=billing[1].checked, rates=ctx.prices[currency+(annual?'年付':'月付')]
 amounts.forEach((x,i)=>x.textContent=rates[i%3])
 $('.NE4sCG_toggle').style.translate=annual?'60px':'0px'
 $('.NE4sCG_root').classList.toggle('NE4sCG_isYearly',annual)
 all('.z0S29a_picker>button span').filter(x=>/^(JPY|USD)$/.test(x.textContent)&&!x.children.length).forEach(x=>x.textContent=currency)
}
if(billing.length===2){billing[1].checked=true;billing.forEach(x=>x.onchange=price);price()}
function selectFilter(b){
 const text=title(b),popup=b.closest('[popover]'),trigger=popup.previousElementSibling
 if(popup.matches(':popover-open'))popup.hidePopover()
 if(['Engineering','Design'].includes(text))return location.assign('/zh-cn/help/guides?role='+text.toLowerCase())
 if(text==='清除选择')return location.assign('/zh-cn/help/guides')
 if(text==='项目管理')return location.assign('/zh-cn/help/guides/category/project-management')
 if(trigger.getAttribute('aria-label')==='选择桌面平台和架构'){
  const span=$('.RVGGvq_content',trigger)
  if(span)span.textContent=text
  trigger.parentNode.dataset.platform=text
  return
 }
 search(text,'guide')
}
for(const p of all('[popover]'))p.addEventListener('toggle',()=>{
 const b=all('[popovertarget]').find(i=>i.getAttribute('popovertarget')===p.id)
 if(b)b.setAttribute('aria-expanded',String(p.matches(':popover-open')))
})
for(const x of all('._83499q_formatSwitch'))x.onchange=()=>{
 const values=all('._83499q_formatSwitch:checked').map(v=>v.parentNode.textContent.trim())
 all('.o1Wduq_container').forEach(c=>c.classList.toggle('is-filtered',values.length>0&&!values.some(v=>c.textContent.includes(v))))
}
function selectOption(b,t){
 const picker=b.closest('.z0S29a_picker')
 if(picker.closest('.pxElYa_linksNarrow')){
  const a=all('.pxElYa_nav a').find(a=>title(a)===t)
  if(a)return a.click()
  return location.assign('/zh-cn/explore-templates')
 }
 if(billing.length===2){currency=t.slice(0,3);price();return}
 const trigger=$('button',picker),menu=$('ul',picker),check=$('.z0S29a_selectedCheck svg',picker)
 if(check)$('.z0S29a_selectedCheck',b).append(check)
 picker.dataset.option=t
 trigger.title=t;trigger.setAttribute('aria-label',t)
 trigger.setAttribute('aria-expanded','false');menu.hidden=true
 const section=picker.closest('._3t7snq_section')
 if(!section)return filterConsultants()
 const [cost,creator,language,feature,sort]=all('.z0S29a_picker',section).map(n=>n.dataset.option||'')
 const grid=$('._3t7snq_grid',section),rows=all('[data-entry]',grid)
 rows.forEach((r,i)=>{
  r.dataset.order??=i
  const text=r.textContent
  const ok=(!['免费','付费'].includes(cost)||text.includes('免费')===(cost==='免费'))&&
   (!['Notion','创作者'].includes(creator)||/Notion(?:免费|付费|[$])/.test(text)===(creator==='Notion'))&&
   (language!=='zh-CN'||/[一-龥]/.test(text.replace(/免费|付费/g,'')))&&
   (!feature||feature==='所有功能'||text.toLowerCase().includes(feature.toLowerCase()))
  r.classList.toggle('is-filtered',!ok)
 })
 if(sort)rows.sort((a,b)=>(sort==='最近'?-1:1)*(a.dataset.order-b.dataset.order)).forEach(r=>grid.append(r))
 let note=$('.emptyResults',section)
 if(!note){note=document.createElement('p');note.className='emptyResults';grid.after(note)}
 note.textContent=rows.every(x=>x.classList.contains('is-filtered'))?'未找到符合条件的模板':''
}
function filterConsultants(b){
 if(b){
 const chosen=b.getAttribute('aria-pressed')!=='true'
 b.setAttribute('aria-pressed',chosen)
 }
 const terms=all('.WsensG_pillButton[aria-pressed=true]').map(x=>title(x))
 const keywords=['discover|workflow','workflow|system','implement|solution','integrat|api','migration|migrate','change|transform','train|coach','support','resell','project','business|consult','service','template']
 const rows=all('.dx9IpG_consultantCardItem')
 rows.forEach(r=>r.classList.toggle('is-filtered',!terms.every(text=>{
  const i=all('.WsensG_pillButton').findIndex(z=>title(z)===text)
  return new RegExp(keywords[i]||text,'i').test(r.textContent)||r.textContent.includes(text)
 })))
 const [budget,lang,region,sort]=all('.dx9IpG_filterContainer .z0S29a_picker').map(x=>x.dataset.option||'')
 const patterns={'英语':'[a-zA-Z]{4}','日语':'[ぁ-ヿ]','韩语':'[가-힣]','中文（简体）':'[一-龥]','中文（繁體）':'[一-龥]','欧洲':'Europe','北美':'USA?|Canada|North America','亚太地区 (APAC)':'APAC|Asia','西班牙语':'Spanish|Español','法语':'French|Français','德语':'German|Deutsch','意大利语':'Italian','葡萄牙语':'Portugu[eê]s'}
 rows.forEach((r,i)=>{
  r.dataset.order??=i
  if([budget,lang,region].some(v=>v&&!v.startsWith('所有')&&!(patterns[v]?new RegExp(patterns[v],'i').test(r.textContent):r.textContent.includes(v))))r.classList.add('is-filtered')
 })
 const rating=x=>Number(x.textContent.match(/([0-5]\.\d)\(/)?.[1]||0)
 if(sort)rows.sort((a,b)=>(sort==='评分最高'?rating(b)-rating(a):0)||a.dataset.order-b.dataset.order).forEach(r=>r.parentNode.append(r))
 let note=$('#noMatches')
 if(!note){note=document.createElement('p');note.id='noMatches';rows[0]?.before(note)}
 note.textContent=rows.every(x=>x.classList.contains('is-filtered'))?'未找到符合条件的顾问':''
}
function topic(b){
 const t=b.dataset.topic
 if(t.includes('下载')||t.includes('安装')){
  openBox(t);add('p',b.closest('[data-platform]')?.dataset.platform||document.title)
  add('p','此操作需要连接到 '+(b.dataset.domain||'www.notion.com')+'。');return
 }
 if(b.dataset.domain&&!/notion\.(com|so)$/.test(b.dataset.domain)){
  openBox(t);add('p',b.dataset.domain);add('p','你已离线');return
 }
 search(t)
}
function preferences(label){
 openBox(label)
 if(label==='简体中文'){
  button('简体中文',()=>panel.close());link('English · Notion Academy','/academy')
 }else{
  const line=add('label',''),box=add('input','',line);box.type='checkbox';box.checked=ctx.history.some(x=>x.action==='cookies'&&x.body==='Cookie 设置')
  line.append(' Cookie');button('保存',async()=>{await save('cookies',box.checked?'Cookie 设置':'拒绝');panel.close()})
 }
}
function codeForButton(b){
 const block=b.closest('div:has(pre)')
 if(!block)return null
 const choices=all('pre',block)
 return choices.find(node=>node.getClientRects().length)||choices[0]
}
async function copy(b,value){
 const label=b.innerHTML
 try{await navigator.clipboard.writeText(value);b.textContent='Copied'}catch{
  // Let the reader use the usual keyboard shortcut when clipboard access is unavailable.
  const source=codeForButton(b);
  const target=title(b)==='Copy page'?$('main'):source;
  if(target)window.getSelection().selectAllChildren(target);
  b.textContent='Copy failed'
 }
 setTimeout(()=>b.innerHTML=label,1500)
}
function markdown(){
 return all('main h1,main h2,main h3,main p,main pre').map(n=>(n.matches('h1,h2,h3')?'#'.repeat(Number(n.tagName[1]))+' ':'')+n.textContent).join('\n\n')
}
function more(b){
 const r=b.getBoundingClientRect()
 openBox('','quick')
 panel.style.cssText='margin:0;top:'+Math.min(innerHeight-340,r.bottom+5)+'px;left:'+Math.max(5,r.right-310)+'px'
 button('Copy page',()=>{panel.close();copy(b.previousElementSibling,markdown())})
 button('View as Markdown',()=>{openBox('Markdown');add('pre',markdown())})
 for(const app of ['ChatGPT','Claude','Perplexity'])button('Open in '+app,()=>{openBox(app);add('p','You’re offline.');add('pre',markdown())})
 button('Copy MCP Server',e=>copy(e.currentTarget,'https://mcp.notion.com/mcp'))
 for(const app of ['Cursor','VS Code'])button('Connect to '+app,()=>{openBox(app);add('p','Install MCP Server on '+app);button('Copy MCP Server',e=>copy(e.currentTarget,'https://mcp.notion.com/mcp'))})
}
function assistant(){
 openBox('Ask Assistant')
 for(const msg of ctx.history.filter(x=>x.action==='message')){
  add('p',msg.body).className='question'
  const words=msg.body.toLowerCase().match(/[a-z]{4,}/g)||[]
  const parts=all('main p, main li').map(n=>n.textContent.trim()).filter(x=>x.length>40)
  const score=s=>words.filter(w=>s.toLowerCase().includes(w)).length
  const hit=parts.sort((a,b)=>score(b)-score(a))[0]
  if(hit&&score(hit)>0)add('p',hit).className='reply'
  link('Quickstart','#content-area').onclick=()=>panel.close()
 }
 const form=add('form',''),input=field(form,'Ask a question')
 input.required=true;input.maxLength=4000;add('button','Send message',form).type='submit'
 form.onsubmit=async e=>{e.preventDefault();await send(input)}
 input.focus()
}
async function send(input){
 if(!input.value.trim())return
 await save('message',input.value)
 input.value='';assistant()
}
if(dev){
 for(const input of all('[placeholder="Ask a question"]')){
  const btn=$('button[aria-label="Send message"]',input.parentNode.parentNode)
  if(!btn)continue
  btn.disabled=true
  input.oninput=()=>{btn.disabled=!input.value.trim();btn.style.opacity=btn.disabled?'.45':'1';btn.style.pointerEvents='auto'}
  input.onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();send(input)}}
  btn.onclick=e=>{e.preventDefault();send(input)}
 }
 if(ctx.history.some(x=>x.action==='message'))assistant()
}
function developerButton(b,t){
 if(t==='Copy page'||t.includes('Copy the contents'))return copy(b,t==='Copy page'?markdown():codeForButton(b)?.innerText||markdown())
 if(t==='More actions')return more(b)
 if(t.includes('Assistant')||t.includes('assistant'))return assistant()
 if(t.includes('theme'))return document.documentElement.classList.toggle('dark')
 if(t==='Report incorrect code')return support(t)
 if(t==='On this page'){
  openBox(t);all('main h2[id]').forEach(x=>link(x.textContent,'#'+x.id).onclick=()=>panel.close());return
 }
 if(t==='Send message')return
 if(t.startsWith('Search'))return search()
 search(t)
}
function preview(b,t){
 const gallery=b.closest('section')
 if(t.includes('客户工作空间')||b.matches('.p3F3hG_button')){
  const list=$('.TKVUZq_slides',gallery)||all('div',gallery).find(x=>x.scrollWidth>x.clientWidth+50)
  if(list){
   const step=/上一个|以前/.test(t)?-1:1
   const n=(Number(list.dataset.index||0)+step+list.children.length)%list.children.length
   list.dataset.index=n
   if(list.scrollWidth>list.clientWidth)list.scrollTo({left:list.children[n].offsetLeft-list.children[0].offsetLeft,behavior:'smooth'})
   else Array.from(list.children).forEach((v,i)=>{v.hidden=i!==n;v.style.opacity=i===n?'1':'0';v.style.transform='none'})
   return
  }
 }
 if(t.includes('动画')){
  const host=b.parentNode.parentNode,paused=t==='暂停动画'
  host.getAnimations({subtree:true}).forEach(a=>paused?a.pause():a.play())
  b.title=paused?'播放动画':'暂停动画';b.setAttribute('aria-label',b.title);b.setAttribute('aria-pressed',paused)
  return
 }
 if(t==='Inbox')return location.assign('/inbox')
 if(t==='Search workspace')return location.assign('/search')
 if(['New page','New tab'].includes(t))return location.assign('/templates')
 if(t==='Back')return history.back()
 if(t==='Forward')return history.forward()
 if(t==='Open sidebar'||t==='Close sidebar')return location.assign('/')
 if(b.matches('.dtrOlW_overlay')){
  const img=$('img',b.parentNode)
  if(img)return lightbox(b)
 }
 search(t)
}
document.addEventListener('click',e=>{
 const b=e.target.closest('button,[role=button],[data-entry],.DBQchW_modalTrigger,a')
 if(!b||panel.contains(b)||b.closest('.webinar-signup'))return
 const t=title(b)
 if(b.matches('a[href]')||b.hasAttribute('popovertarget')||b.form===contact&&contact)return
 if(t==='目录'||t==='关闭目录'){
  if(t==='关闭目录')return panel.close()
  openBox(t);all('a.KOdzQq_chapterLink').forEach(x=>link(title(x),x.hash).onclick=()=>panel.close());return
 }
 if(b.matches('[data-topic]'))return topic(b)
 if(b.matches('[data-entry]'))return $('a[href]',b)?.click()
 if(b.matches('[role=tab]'))return changeTab(b)
 if(b.closest('[popover]')&&b.matches('button'))return selectFilter(b)
 if(b.matches('.FradIG_toggleButtonWrapper'))return toggleList(b)
 if(b.matches('[data-navigation-menu-trigger],.z0S29a_picker>button'))return toggleMenu(b)
 if(b.matches('.z0S29a_menuItemButton'))return selectOption(b,t)
 if(t==='显示导航'||t==='隐藏导航'){
  const aside=b.closest('aside'),hide=aside.classList.toggle('_3epD9G_sidebarCollapsed')
  b.setAttribute('aria-expanded',!hide);b.title=hide?'显示导航':'隐藏导航';b.setAttribute('aria-label',b.title);return
 }
 if(t==='关闭横幅'){b.closest('#__next>div>div')?.remove();return}
 if(b.matches('.DBQchW_modalTrigger')||t==='搜索帮助中心')return search()
 if(t==='观看视频'){const dialog=$('dialog.rdykIW_videoDialog');if(dialog&&!dialog.open)dialog.showModal();return}
 if(t==='关闭对话框')return b.closest('dialog')?.close()
 if(t==='播放'){
  const v=b.closest('.ZFVVSq_videoContainer')
  if(v&&$('.ZFVVSq_error',v)){$('.ZFVVSq_error',v).hidden=false;b.hidden=true;return}
 }
 if(t.includes('灯箱')||t==='点击展开')return lightbox(b)
 if(t.includes('联系')||t.includes('交谈')||t.includes('對話'))return support(t)
 if(t==='简体中文'||t==='Cookie 设置')return preferences(t)
 if(b.matches('._6TOryq_ratingButton'))return feedback(t)
 if(b.matches('.Z_q1ma_tooltipTarget'))return b.focus()
 if(b.matches('.WsensG_pillButton'))return filterConsultants(b)
 if(t==='清除全部')return location.assign('/zh-cn/help/guides')
 if(t==='搜索模板库'){e.preventDefault();return search($('[name=query]')?.value||'',ctx.family==='market'?'template':'consultant')}
 if(dev)return developerButton(b,t)
 if(b.closest('a[href]'))return
 preview(b,t)
})
for(const input of all('input[placeholder*="搜索"],[name=query]')){
 if(input.closest('.DBQchW_modalTrigger'))continue
 input.addEventListener('input',()=>search(input.value,ctx.family==='explore_consultants'?'consultant':''))
 input.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();search(input.value)}})
}
document.addEventListener('keydown',e=>{
 if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'){e.preventDefault();search()}
 if(dev&&(e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='i'){e.preventDefault();assistant()}
 if(e.key==='Enter'&&e.target.matches('[data-topic]'))e.target.click()
})
function player(img,frames){
 let n=0,timer,revision=0
 const track=add('div',''),play=button('播放',toggle,track),rail=add('div','',track),progress=add('span','',rail)
 track.className='mediaTrack';rail.role='slider';rail.tabIndex=0
 rail.setAttribute('aria-label','播放进度');rail.setAttribute('aria-valuemin',0);rail.setAttribute('aria-valuemax',frames.length-1)
 async function seek(to){
  n=Math.max(0,Math.min(frames.length-1,to))
  const index=n,ticket=++revision
  if(img.getAttribute('src')!==frames[index]){
   const next=new Image()
   next.src=frames[index]
   try{await next.decode()}catch{if(ticket===revision)stop();return}
   if(ticket!==revision||!img.isConnected||!panel.open)return
   img.src=next.src
  }
  progress.style.width=100*index/(frames.length-1)+'%'
  rail.setAttribute('aria-valuenow',index)
 }
 function stop(){clearInterval(timer);timer=null;play.textContent='播放'}
 function toggle(){
  if(timer)return stop()
  if(n===frames.length-1)seek(0)
  play.textContent='暂停';timer=setInterval(()=>n===frames.length-1||!img.isConnected?stop():seek(n+1),500)
 }
 rail.onpointerdown=e=>{rail.setPointerCapture(e.pointerId);seek(Math.round((frames.length-1)*(e.clientX-rail.getBoundingClientRect().left)/rail.clientWidth))}
 rail.onpointermove=e=>{if(rail.hasPointerCapture(e.pointerId))rail.onpointerdown(e)}
 rail.onkeydown=e=>{if(e.key.startsWith('Arrow'))seek(n+(e.key==='ArrowRight'?1:-1))}
 img.onclick=toggle;panel.addEventListener('close',stop,{once:true});seek(0)
}
for(const img of all('img[data-frames]')){
 if(!img.closest('[role=button],button')){
  img.tabIndex=0;img.setAttribute('aria-label','打开灯箱模式预览');img.onclick=()=>lightbox(img.parentNode)
  img.onkeydown=e=>{if(e.key==='Enter')img.click()}
 }
}
