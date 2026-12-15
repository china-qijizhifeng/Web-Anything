for(const el of $$('#ol-cookie-banner button'))el.onclick=()=>post('/api/account/consent',{value:el.id==='btn-essential'?'essential':'all'}).then(()=>$('#ol-cookie-banner').remove());
for(const el of $$('.header-link--dropdown')){
 el.onclick=()=>el.setAttribute('aria-expanded',el.getAttribute('aria-expanded')!=='true');
 el.onmouseleave=()=>el.setAttribute('aria-expanded','false')
}
$('.ll-nav-hamburger').onclick=()=>$('.nav-links').classList.toggle('open');
if($('#catalogSearchInput')){
 const query=$('#catalogSearchInput');
 const filter=()=>{
  if(!$('#courses')){location.href='/learn?q='+encodeURIComponent(query.value)+'#courses';return}
  for(const card of $$('.ll-card,.ll-featured-card'))card.hidden=!card.textContent.toLowerCase().includes(query.value.toLowerCase());
  $('#courses').scrollIntoView()
 };
 $('.catalog-search-input-button').onclick=filter;
 query.onkeydown=e=>{if(e.key==='Enter')filter()};
 const q=new URLSearchParams(location.search).get('q');if(q){query.value=q;filter()}
}
if($('#calendar')){
 const now=new Date(clock*1000);
 let day=new Date(now),view='month';
 const zone=$('#timezone_picker');
 const stamp=d=>[d.getFullYear(),d.getMonth()+1,d.getDate()].join('/');
 const pretty=d=>d.toLocaleDateString('en-US',{month:'long',year:'numeric',...(['day','week'].includes(view)?{day:'numeric'}:{})});
 function draw(){
   $('#title').textContent=pretty(day);
   const root=$('#calendar');root.replaceChildren();
   const start=new Date(day),columns=view==='day'?1:7;
   if(view==='month')start.setDate(1);
   if(view==='month'||view==='week')start.setDate(start.getDate()-start.getDay());
   const table=document.createElement('table');root.classList.toggle('compact-view',view!=='month');
   const eventsHere=events.map(e=>({...e,date:new Date(new Date(e.starts).toLocaleString('en-US',{timeZone:zone.value||'UTC'}))}));
   function add(parent,e){
    const link=document.createElement('a');link.href='/learn/course/'+e.course;
    link.textContent=e.date.toLocaleString('en-US',{month:'short',day:'numeric',hour:'numeric',minute:'numeric'})+' '+e.title;parent.append(link)
   }
   if(view==='month'){
    root.append($('#month-grid').content.cloneNode(true));
    const grid=root.querySelector('.fc-day-grid');
    for(let w=0;w<6;w++){
     const row=document.createElement('div');
     row.className='fc-row fc-week fc-widget-content';row.style.height=(w===5?121:120)+'px';
     row.innerHTML='<div class="fc-bg"><table><tbody><tr></tr></tbody></table></div><div class="fc-content-skeleton"><table><thead><tr></tr></thead><tbody><tr></tr></tbody></table></div>';
     const [bg,nums,slots]=row.querySelectorAll('tr');
     grid.append(row);
     for(let i=0;i<7;i++){
      const dow=['sun','mon','tue','wed','thu','fri','sat'][i];
      const cls=' fc-'+dow+(day.getMonth()!==start.getMonth()?' fc-other-month':'')+
                (stamp(start)===stamp(now)?' fc-today':start<now?' fc-past':' fc-future');
      bg.insertCell().className='fc-day fc-widget-content'+cls;
      const num=nums.insertCell();num.className='fc-day-top'+cls;
      const n=document.createElement('span');n.className='fc-day-number';n.textContent=start.getDate();num.append(n);
      const slot=slots.insertCell();
      for(const e of eventsHere.filter(e=>stamp(e.date)===stamp(start))){
       slot.className='fc-event-container';
       const link=document.createElement('a');link.href='/learn/course/'+e.course;
       link.className='fc-day-grid-event fc-h-event fc-event fc-start fc-end sj-calendar-'+(e.registered?'registered':'unregistered')+'-event';
       link.innerHTML='<div class="fc-content"><span class="fc-time"></span> <span class="fc-title"></span></div>';
       link.querySelector('.fc-time').textContent=e.date.toLocaleTimeString('en-US',{hour:'numeric',minute:'2-digit',hour12:true}).replace(' PM','p').replace(' AM','a');
       link.querySelector('.fc-title').textContent=e.title+' - '+e.date.toLocaleDateString('en-US',{month:'long',day:'numeric'});
       slot.append(link);
      }
      start.setDate(start.getDate()+1);
     }
    }
    return;
   }
   if(view==='list'){for(const e of eventsHere)if(e.date.getTime()+86400000>=day.getTime())add(root,e);if(!root.textContent)root.textContent='No events';return}
   root.append(table);
   const header=table.createTHead().insertRow();
   for(let i=0;i<columns;i++){const th=document.createElement('th');th.textContent=['Sun','Mon','Tue','Wed','Thu','Fri','Sat'][(start.getDay()+i)%7];header.append(th)}
   const body=table.createTBody();
   for(let w=0;w<(view==='month'?6:1);w++){
    const row=body.insertRow();
    for(let x=0;x<columns;x++){
     const cell=row.insertCell();cell.textContent=start.getDate();
     cell.classList.toggle('today',stamp(start)===stamp(now));cell.classList.toggle('other',start.getMonth()!==day.getMonth());
     for(const e of eventsHere)if(stamp(e.date)===stamp(start))add(cell,e);
     start.setDate(start.getDate()+1)
    }
   }
 }
 zone.onchange=draw;
 for(const control of $$('.calendar-header li')){
  control.tabIndex=0;control.role='button';control.ariaLabel=control.textContent||control.id;
  control.onclick=()=>{
    const key=control.id;
    if(key==='today')day=new Date(now);
    else if(['next','prev'].includes(key)){
      const delta=key==='next'?1:-1;
      if(view==='month'||view==='list')day.setMonth(day.getMonth()+delta,1);
      else day.setDate(day.getDate()+delta*(view==='week'?7:1))
    }else{
     view=key;for(const v of $$('.view-controls li'))v.classList.toggle('active',v===control)
    }
    draw()
  };control.onkeydown=e=>{if(e.key==='Enter')control.click()}
 }
 draw()
}
