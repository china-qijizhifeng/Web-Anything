const kinds={paragraph:'文本',h1:'一级标题',h2:'二级标题',h3:'三级标题',bullet:'项目符号列表',number:'编号列表',todo:'待办事项',toggle:'折叠列表',callout:'标注',code:'代码',quote:'引用',divider:'分割线',grid:'简单表格',database:'数据库'};
const editable=(v,i,field='body')=>`<div class="editable" data-idx="${i}" data-key="${field}" contenteditable="true" spellcheck="false" data-hint="${field==='detail'?'输入折叠内容':'输入文字，按「/」使用命令'}">${v||''}</div>`;
function blockHTML(b,i){
 const k=b.kind;
 let prefix='';
 if(k==='todo')prefix=`<input type="checkbox" data-todo="${i}" aria-label="待办事项" ${b.checked?'checked':''}>`;
 if(k==='toggle')prefix=btn('fold:'+i,b.checked?'折叠':'展开',icon('arrowCaretDownFillSmall'),'caret');
 if(k==='number'){let n=1;while(D.blocks[i-n]?.kind==='number')n++;prefix='<span class="marker">'+n+'.</span>'}
 if(k==='bullet')prefix='<span class="marker">•</span>';
 if(k==='callout')prefix='<span>💡</span>';
 const controls=S.public?'':`<div class="handles">${tool('insert:'+i,'添加区块','plusSmall')}<button draggable="true" data-drag="${i}" data-do="block:${i}" aria-label="区块操作" title="拖动以移动，点击打开菜单">${icon('dragHandleFillSmall')}</button></div>`;
 const content=k==='divider'?'<hr>':k==='database'?database(b,i):k==='grid'?gridBlock(b,i):prefix+editable(b.body,i);
 const quoted=k==='bullet'&&D.blocks.slice(0,i).findLast(x=>x.kind!=='bullet')?.kind==='quote';
 return `<div id="b${i}" data-block="${i}" class="block ${k} ${quoted?'nested':''} ${b.checked?'checked':''}">${controls}${content}${k==='toggle'&&b.checked?editable(b.detail,i,'detail'):''}</div>`
}
function outline(){
 const heads=D.blocks.map((b,i)=>[b,i]).filter(([b])=>/^h[123]$/.test(b.kind));
 return heads.length?`<nav class="outline">${heads.map(([b,i])=>`<a href="#b${i}" title="${esc(plain(b.body))}" class="${b.kind}"><span>${esc(plain(b.body))}</span></a>`).join('')}</nav>`:''
}
function editor(){
 const wide=D.blocks.length===1&&D.blocks[0].kind==='database';
 const tools=S.public?'':`<div class="titleTools flex">${tool('icon',D.icon?'更换图标':'添加图标','grid')}${btn('cover',D.cover?'更换封面':'添加封面')}${btn('comments','添加评论')}</div>`;
 return `${D.cover?'<div class="banner '+D.cover+'"></div>':''}<main class="paper ${wide?'full':''} ${D.cover?'covered':''}">${D.icon?btn('icon','页面图标',esc(D.icon),'emoji'):''}${tools}<h1 id="title" contenteditable="true" data-hint="无标题" spellcheck="false">${esc(D.title)}</h1>
 <div id="blocks">${D.blocks.map(blockHTML).join('')}</div>
 ${S.public?'':active.filter(x=>x.parent===S.id).map(x=>link('/p/'+x.id,x.title||'无标题','page')).join('')+row('append','添加区块','plusSmall')}
 </main>${outline()}`
}
function focusEnd(el){
 if(!el)return;
 el.focus();const r=document.createRange();r.selectNodeContents(el);r.collapse(false);
 const sel=getSelection();sel.removeAllRanges();sel.addRange(r)
}
function refresh(index){
 close();$('.work').innerHTML=topbar()+editor();
 if(index!=null)focusEnd($('#b'+index+' .editable, #b'+index+' [data-grid]'));
 changed(true)
}
function insertAt(index,kind){
 D.blocks.splice(index,0,{kind,body:kind==='database'?'新数据库':'',detail:kind==='grid'?JSON.stringify([['',''],['','']]):'',view:'table',items:[]});
 refresh(index)
}
function picker(index,anchor,slash=false){
 const list=Object.entries(kinds);
 show(`<input id="command" autofocus class="field" placeholder="搜索区块类型…">${list.map(([k,v])=>btn((slash?'replace':'add')+':'+index+','+k,v,`<b>${({paragraph:'T',bullet:'•',number:'1.',todo:'☑',toggle:'▸',callout:'💡',code:'&lt;&gt;',quote:'❞',divider:'—',database:'▦'})[k]||k.toUpperCase()}</b>${v}`,'line')).join('')}`,'pop commands',anchor);
 const field=$('#command');
 field.oninput=()=>$$('button',overlay).forEach((x,j)=>x.hidden=!list[j].join('').includes(field.value.toLowerCase()));
 field.onkeydown=e=>{if(e.key==='Enter')$('button:not([hidden])',overlay)?.click()}
}
function moveBlock(from,to){
 if(to<0||to>=D.blocks.length||from===to)return;
 D.blocks.splice(to,0,D.blocks.splice(from,1)[0]);refresh(to)
}
function editAction(a,key,el){
 const [index,val]=String(key).split(','),i=Number(index),b=D?.blocks[i];
 switch(a){
 case 'icon':show(['📄','🌱','📐','🗂️','🧭','🔍','🚀','📚','💡','✨','🛠️','📝','🎨','🌊','🦉',''].map((x,j)=>btn('setIcon:'+x,x||'移除')).join(''),'pop icons',el);break;
 case 'setIcon':P.icon=D.icon=key;refresh();$('aside').outerHTML=sidebar();break;
 case 'cover':show(['dawn','sea','forest','night','sand',''].map((x,j)=>btn('setCover:'+x,['晨光','海岸','松林','夜幕','沙丘','移除封面'][j],'','swatch '+x)).join(''),'pop',el);break;
 case 'setCover':D.cover=key;refresh();break;
 case 'addRow':case 'addColumn':{
  const cells=JSON.parse(b.detail);
  if(a==='addRow')cells.push(Array(cells[0].length).fill(''));
  else cells.forEach(r=>r.push(''));
  b.detail=JSON.stringify(cells);refresh();
  const r=a==='addRow'?cells.length-1:0,c=a==='addColumn'?cells[0].length-1:0;
  focusEnd($('[data-grid="'+i+','+r+','+c+'"]'));break
 }
 case 'append':picker(D.blocks.length,el);break;
 case 'insert':picker(i+1,el);break;
 case 'add':insertAt(i,val);break;
 case 'replace':if(!plain(b.body).trim())D.blocks.splice(i,1);else return insertAt(i+1,val);insertAt(i,val);break;
 case 'block':show((i?btn('up:'+i,'上移','','line'):'')+(i<D.blocks.length-1?btn('down:'+i,'下移','','line'):'')+row('clone:'+i,'创建副本','copy')+row('del:'+i,'删除','trash'),'pop',el);break;
 case 'up':case 'down':moveBlock(i,i+(a==='up'?-1:1));break;
 case 'clone':D.blocks.splice(i+1,0,structuredClone(b));refresh(i+1);break;
 case 'del':D.blocks.splice(i,1);refresh();break;
 case 'fold':b.checked=!b.checked;refresh();break;
 default:dbAction(a,i,val,el)
 }
}
document.addEventListener('input',e=>{
 const t=e.target;
 if(t.id==='title'){
  D.title=P.title=t.textContent;
  $$('[data-name="'+P.id+'"]').forEach(el=>el.textContent=D.title||'无标题');document.title=D.title+' | Notion';changed()
 }
 if(t.matches('.editable')){
  const i=+t.dataset.idx,b=D.blocks[i];b[t.dataset.key]=t.innerHTML;
  if(t.textContent==='/'&&b.kind!=='code'&&t.dataset.key==='body'){b.body=t.innerHTML='';picker(i,t,true);return}
  changed()
 }
 if(t.hasAttribute('data-todo')){
  D.blocks[t.dataset.todo].checked=t.checked;t.closest('.block').classList.toggle('checked',t.checked);changed(true)
 }
});
document.addEventListener('keydown',e=>{
 const t=e.target;
 if(t.id==='title'&&e.key==='Enter'){e.preventDefault();insertAt(0,'paragraph');return}
 if(!t.matches('.editable'))return;
 const i=+t.dataset.idx,b=D.blocks[i];
 if(e.key==='/'&&b.kind!=='code'&&t.dataset.key==='body'){e.preventDefault();picker(i,t,true);return}
 if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&b.kind!=='code'&&t.dataset.key==='body'){
  e.preventDefault();
  if(!t.textContent&&b.kind!=='paragraph'){b.kind='paragraph';refresh(i);return}
  const sel=getSelection(),r=sel.getRangeAt(0);r.deleteContents();r.setEnd(t,t.childNodes.length);
  const tmp=document.createElement('div');tmp.append(r.extractContents());b.body=t.innerHTML;
  D.blocks.splice(i+1,0,{kind:['bullet','number','todo'].includes(b.kind)?b.kind:'paragraph',body:tmp.innerHTML});
  refresh(i+1);getSelection().collapse($('#b'+(i+1)+' .editable'),0)
 }
 if(e.key==='Backspace'&&!t.textContent&&t.dataset.key==='body'&&b.kind!=='database'&&D.blocks.length>1){e.preventDefault();D.blocks.splice(i,1);refresh(Math.max(0,i-1))}
});
document.addEventListener('paste',e=>{
 if(e.target.isContentEditable){e.preventDefault();document.execCommand('insertText',false,e.clipboardData.getData('text/plain'))}
});
document.addEventListener('mouseup',e=>{
 $('#format')?.remove();
 const sel=getSelection();if(!sel.toString()||!e.target.closest('.editable')||S.public)return;
 const r=sel.getRangeAt(0).getBoundingClientRect();
 const bar=document.createElement('div');bar.id='format';bar.style.left=Math.max(0,Math.min(r.left,innerWidth-160))+'px';bar.style.top=Math.max(0,r.top-42)+'px';
 for(const [key,label] of Object.entries({bold:'B',italic:'I',underline:'U',strikeThrough:'S'})){
  const b=document.createElement('button');b.textContent=label;b.title=key;b.onmousedown=ev=>{ev.preventDefault();document.execCommand(key)};bar.append(b)
 }
 document.body.append(bar)
});
document.addEventListener('dragstart',e=>{
 if(e.target.dataset.drag)e.dataTransfer.setData('block',e.target.dataset.drag)
});
document.addEventListener('dragover',e=>{if(e.target.closest('.block'))e.preventDefault()});
document.addEventListener('drop',e=>{
 const target=e.target.closest('.block');if(!target||S.public)return;
 e.preventDefault();const from=e.dataTransfer.getData('block');if(from)moveBlock(+from,+target.dataset.block)
})

// Simple tables keep free-form cells, independent of typed database properties.
function gridBlock(b,i){
 const rows=JSON.parse(b.detail);
 const html=rows.map((row,y)=>'<tr>'+row.map((text,x)=>{
  const tag=y?'td':'th';
  const attrs=S.public?'':'contenteditable="true" spellcheck="false" data-grid="'+[i,y,x].join(',')+'"';
  return '<'+tag+' '+attrs+'>'+esc(text)+'</'+tag+'>'
 }).join('')+'</tr>').join('');
 const tools=S.public?'':(rows.length<500?tool('addRow:'+i,'添加行','plusSmall','rowAdd'):'')+
   (rows[0].length<64?tool('addColumn:'+i,'添加列','plusSmall','colAdd'):'');
 return '<div class="gridScroll"><div class="gridBody"><table style="width:'+rows[0].length*120+'px"><tbody>'+html+'</tbody></table>'+tools+'</div></div>'
}
document.addEventListener('input',e=>{
 if(!e.target.dataset.grid||S.public)return;
 const [i,r,c]=e.target.dataset.grid.split(',').map(Number);
 const block=D.blocks[i],rows=JSON.parse(block.detail);
 rows[r][c]=e.target.innerText;block.detail=JSON.stringify(rows);changed()
});
document.addEventListener('keydown',e=>{
 if(!e.target.dataset?.grid||S.public||e.isComposing)return;
 const [i,r,c]=e.target.dataset.grid.split(',').map(Number);
 if(e.key==='Enter'&&!e.shiftKey){
  e.preventDefault();
  const next=$('[data-grid="'+[i,r+1,c].join(',')+'"]');
  if(next)focusEnd(next);
  else if(r<499)editAction('addRow',i,e.target)
 }
});
