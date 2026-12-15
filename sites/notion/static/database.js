const views={table:'表格',board:'看板',calendar:'日历',gallery:'画廊'};
const statuses=['未开始','进行中','已完成'],filters={},months={};
const workspaceToday=()=>new Date(S.baseline.replace(' ','T'));
const dateString=d=>[d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-');
function database(b,i){
 const filter=filters[i]||'全部状态',view=b.view,items=b.items;
 const ids=items.map((x,j)=>j).filter(j=>filter==='全部状态'||items[j].status===filter);
 if(b.detail==='inline'&&view==='table')return inlineCollection(b,i,ids);
 const chip=s=>`<span class="chip color${statuses.indexOf(s)}">${s}</span>`;
 function card(j){
  const x=items[j];
  return `<button class="card" draggable="true" data-card="${i},${j}" data-do="peek:${i},${j}">${view==='gallery'?'<div class="preview">'+esc(x.notes||x.title)+'</div>':''}<strong>${esc(x.title)||'无标题'}</strong>
  <div>${chip(x.status)} <span class="tag">${esc(x.tag)}</span></div><small>${esc(x.assignee)}　${esc(x.due)}</small></button>`
 }
 const add=(value='',text='＋ 新建')=>S.public?'':btn('newItem:'+i+','+value,text,'','addItem');
 const toolbar=S.public?'':`<div class="dbTools flex">${Object.entries(views).map(([v,label])=>btn('view:'+i+','+v,label,'',view===v?'selected':'')).join('')}<i></i><select data-filter="${i}" aria-label="筛选状态">${opts(['全部状态',...statuses],filter)}</select>${btn('newItem:'+i,'新建','','blue')}</div>`;
 let body='';
 if(view==='table'){
  const columns={title:'任务名称',status:'状态',tag:'标签',assignee:'负责人',due:'截止日期'};
  body=`<table><thead><tr>${Object.values(columns).map(c=>'<th>'+c+'</th>').join('')}</tr></thead><tbody>${ids.map(j=>'<tr>'+Object.entries(columns).map(([k,label])=>{
   const value=items[j][k],attrs=`aria-label="${label}" data-cell="${i},${j},${k}"`;
   return '<td>'+(k==='status'?`<select class="chip color${statuses.indexOf(value)}" ${attrs}>${opts(statuses,value)}</select>`:
    `<input ${attrs} type="${k==='due'?'date':'text'}" value="${esc(value)}">`)+(k==='title'?btn('peek:'+i+','+j,'打开任务','↗','peek'):'')+'</td>'
  }).join('')+'</tr>').join('')}</tbody></table>`+add('','＋ 新页面')
 }else if(view==='board'){
  body='<div class="board">'+statuses.map((s,k)=>`<div data-lane="${i},${k}">${chip(s)} <small>${ids.filter(j=>items[j].status===s).length}</small>${ids.filter(j=>items[j].status===s).map(card).join('')}${add(k)}</div>`).join('')+'</div>'
 }else if(view==='gallery'){
  body='<div class="cards">'+ids.map(card).join('')+add()+'</div>'
 }else{
  const month=months[i]||=new Date((items.find(x=>x.due)?.due||dateString(workspaceToday())).slice(0,7)+'-01T12:00');
  const y=month.getFullYear(),m=month.getMonth(),start=(month.getDay()+6)%7;
  body=`<div class="flex month"><b>${y}年${m+1}月</b><i></i>${btn('month:'+i+',-1','上个月','‹')}${btn('month:'+i+',0','今天')}${btn('month:'+i+',1','下个月','›')}</div><div class="calendar">${[...'一二三四五六日'].map(x=>'<small>周'+x+'</small>').join('')}`;
  for(let day=1-start;day<=Math.ceil((start+new Date(y,m+1,0).getDate())/7)*7-start;day++){
   const d=new Date(y,m,day),key=dateString(d);
   body+=`<div class="${d.getMonth()!==m?'other':''}">${d.getDate()}${add(key,'＋')}${ids.filter(j=>items[j].due===key).map(j=>btn('peek:'+i+','+j,items[j].title||'无标题','','entry color'+statuses.indexOf(items[j].status))).join('')}</div>`
  }
  body+='</div>'+ids.filter(j=>!items[j].due).map(card).join('')
 }
 return `<div class="db">${editable(b.body,i)}${toolbar}<div class="dbScroll">${body}</div></div>`
}
function redraw(i){
 $('#b'+i+' .db').outerHTML=database(D.blocks[i],i)
}
function dbAction(a,i,v,el){
 if(a.startsWith('db'))return collectionAction(a,i,v,el);
 const b=D.blocks[i],j=Number(v);
 if(a==='view'){close();optionsFor(b).expanded=false;b.view=v;redraw(i);changed(true)}
 if(a==='month'){
  const d=months[i];months[i]=j?new Date(d.getFullYear(),d.getMonth()+j,1):new Date(workspaceToday().setDate(1));redraw(i)
 }
 if(a==='removeItem'){b.items.splice(j,1);close();redraw(i);changed(true)}
 if(a!=='peek'&&a!=='newItem')return;
 const fresh=a==='newItem';
 const x=fresh?{title:'',tag:'',status:statuses[j]||statuses.find(s=>s===filters[i])||statuses[0],assignee:'',due:v?.includes('-')?v:dateString(months[i]||workspaceToday()),notes:''}:b.items[j];
 if(S.public){dialog(x.title,'<p>'+[x.status,x.assignee,x.due,x.tag].map(esc).join(' · ')+'</p><p>'+esc(x.notes)+'</p>');return}
 dialog(fresh?'新建页面':'页面属性',`<form id="itemForm"><input class="field" name="title" required autofocus placeholder="任务名称" value="${esc(x.title)}">
 <label>状态<select name="status" class="field">${opts(statuses,x.status)}</select></label>
 ${[['tag','标签'],['assignee','负责人'],['due','截止日期']].map(([k,t])=>`<label>${t}<input class="field" name="${k}" type="${k==='due'?'date':'text'}" value="${esc(x[k])}"></label>`).join('')}
 <label>说明<textarea class="field" name="notes">${esc(x.notes)}</textarea></label>
 <div class="flex">${fresh?'':row('removeItem:'+i+','+j,'删除','trash')}<i></i><button class="blue">${fresh?'创建':'保存'}</button></div></form>`);
 $('#itemForm').onsubmit=e=>{
  e.preventDefault();const item=Object.fromEntries(new FormData(e.target));
  if(fresh)b.items.push(item);else b.items[j]=item;
  if(item.due)months[i]=new Date(item.due.slice(0,7)+'-01T12:00');
  filters[i]='';close();redraw(i);changed(true)
 }
}
document.addEventListener('input',e=>{
 const t=e.target;
 if(t.dataset.cell){
  const [i,j,k]=t.dataset.cell.split(',');D.blocks[i].items[j][k]=t.value;
  if(k==='status'){t.className='chip color'+statuses.indexOf(t.value);if(filters[i])redraw(i)}
  changed(k==='status')
 }
 if(t.dataset.filter){filters[t.dataset.filter]=t.value;redraw(+t.dataset.filter)}
});
document.addEventListener('dragstart',e=>{if(e.target.dataset.card)e.dataTransfer.setData('card',e.target.dataset.card)});
document.addEventListener('drop',e=>{
 const lane=e.target.closest('[data-lane]'),data=e.dataTransfer.getData('card');
 if(!data||!lane||S.public)return;
 const [i,j]=data.split(','),[target,k]=lane.dataset.lane.split(',');
 if(i===target){D.blocks[i].items[j].status=statuses[k];redraw(+i);changed(true)}
})

const collectionState=new WeakMap();
function optionsFor(b){
 if(!collectionState.has(b))collectionState.set(b,{query:'',order:0,columns:new Set(),expanded:false});
 return collectionState.get(b)
}
function inlineCollection(b,i,ids){
 const state=optionsFor(b);
 const order=state.order;
 const query=state.query.trim().toLowerCase();
 const rows=ids.filter(j=>Object.values(b.items[j]).join(' ').toLowerCase().includes(query));
 if(order)rows.sort((a,z)=>order*b.items[a].title.localeCompare(b.items[z].title,'zh-CN'));
 const action=(k,label,ico,selected=false)=>tool(k+':'+i,label,ico,selected?'chosen':'');
 const toolbar=S.public?'':action('dbViews','切换视图','plusSmall')+'<i></i>'+
  action('dbFilter','筛选','filterSmall',!!filters[i]&&filters[i]!=='全部状态')+
  action('dbSort','排序','arrowUpDownSmall',!!order)+action('dbSearch','搜索','magnifyingGlassSmall',!!query)+
  action('dbSize',state.expanded?'退出全屏':'全屏打开','arrowExpandDiagonalBottomLeftToTopRightSmall',state.expanded);
 const columns={title:'名称',status:'状态',tag:'标签',assignee:'负责人',due:'截止日期'};
 const keys=['title','status',...state.columns];
 const headers=keys.map(k=>'<th>'+icon('dragHandleFillSmall')+esc(columns[k])+'</th>').join('');
 const end=S.public?'':'<th>'+action('dbProps','属性','plusSmall')+action('dbViews','更多视图','ellipsisSmall')+'</th>';
 const body=rows.map(j=>{
  const item=b.items[j];
  const cells=keys.map(k=>{
   const text=esc(item[k]||'');
   if(k==='title')return '<td>'+btn('peek:'+i+','+j,item.title||'无标题',icon('pageEmpty')+'<span>'+(text||'无标题')+'</span>','itemTitle')+'</td>';
   if(k==='status')return '<td><span class="chip color'+statuses.indexOf(item.status)+'">'+text+'</span></td>';
   return '<td>'+text+'</td>'
  }).join('');
  return '<tr>'+cells+'</tr>'
 }).join('');
 const create=S.public?'':row('newItem:'+i,'新建页面','plusSmall');
 return '<div class="db inlineDb'+(state.expanded?' largeDb':'')+'"><div class="flex collectionHeading">'+editable(b.body,i)+toolbar+
  '</div><div class="dbScroll"><table><thead><tr>'+headers+end+'</tr></thead><tbody>'+body+'</tbody></table></div>'+create+'</div>'
}
function collectionAction(a,i,v,el){
 const b=D.blocks[i],state=optionsFor(b);
 function options(title,entries,action,selected){
  dialog(title,entries.map(([key,label])=>btn(action+':'+i+','+key,label,esc(label)+(selected(key)?' ✓':''),'line')).join(''),'pop',el)
 }
 switch(a){
  case 'dbViews':return options('视图',Object.entries(views),'view',k=>k===b.view)
  case 'dbProps':return options('属性',[['tag','标签'],['assignee','负责人'],['due','截止日期']],'dbColumn',k=>state.columns.has(k))
  case 'dbFilter':return options('筛选状态',['全部状态',...statuses].map(s=>[s,s]),'dbStatus',k=>k===(filters[i]||'全部状态'))
  case 'dbSort':return options('按名称排序',[['1','升序'],['-1','降序'],['0','清除排序']],'dbOrder',k=>Number(k)===state.order)
  case 'dbSearch':
   dialog('搜索','<input class="field" autofocus value="'+esc(state.query)+'" placeholder="搜索页面">','pop',el);
   $('input',overlay).oninput=e=>{state.query=e.target.value;redraw(i)};return
  case 'dbColumn':if(state.columns.has(v))state.columns.delete(v);else state.columns.add(v);break
  case 'dbStatus':filters[i]=v;break
  case 'dbOrder':state.order=Number(v);break
  case 'dbSize':state.expanded=!state.expanded;break
 }
 close();redraw(i)
}
document.addEventListener('keydown',e=>{
 if(e.key!=='Escape'||!D||!$('.largeDb'))return;
 D.blocks.forEach((b,i)=>{
  if(collectionState.get(b)?.expanded){optionsFor(b).expanded=false;redraw(i)}
 })
});
