function activateTab(tab){
 const target=document.getElementById(tab.getAttribute('aria-controls')||tab.hash.slice(1));
 if(!target)return;
 for(const item of target.parentElement.children){
   if(item.classList.contains('tab-pane')) for(const name of ['active','show'])item.classList.toggle(name,item===target)
 }
 for(const other of tab.closest('.nav')?.querySelectorAll('[role=tab]')||[]){
   other.classList.toggle('active',other===tab);other.setAttribute('aria-selected',other===tab)
 }
}
document.addEventListener('click',event=>{
 const el=event.target.closest('button,a,[role=option]');
 const dropdown=el?.closest('.dropdown');
 for(const menu of $$('.navbar .dropdown')){
   const open=menu===dropdown && !!el.closest('[data-bs-toggle=dropdown]') && !menu.querySelector('.dropdown-menu')?.classList.contains('show');
   menu.querySelector('.dropdown-menu')?.classList.toggle('show',open);
   menu.querySelector('button')?.setAttribute('aria-expanded',open);
 }
 if(!el)return;
 if(el.hasAttribute('data-logout'))return accountLinks['Log out']();
 if(el.dataset.bsToggle==='collapse'){
   const node=document.getElementById(el.getAttribute('aria-controls'));
   if(node){const open=node.classList.toggle('show');el.classList.toggle('collapsed',!open);el.setAttribute('aria-expanded',open)}
 }
 if(el.dataset.bsToggle==='tab'){event.preventDefault();activateTab(el)}
 if(el.matches('.plans-new-group-member-picker-button')){
   const ul=el.parentElement.querySelector('ul'); ul.hidden=!ul.hidden;el.setAttribute('aria-expanded',!ul.hidden)
 }
 if(el.matches('li[role=option]')){
   const picker=el.closest('.plans-new-group-member-picker-form');
   const b=picker.querySelector('button');
   b.firstElementChild.textContent=el.getAttribute('data-ol-plans-new-group-member-picker-option-label');
   picker.querySelector('ul').hidden=true;b.setAttribute('aria-expanded',false);
   for(const li of picker.querySelectorAll('li'))li.setAttribute('aria-selected',li===el);
   updatePlan(picker.closest('.price-plan-card'));
 }
});
const plans=$('.plans-2026');
function updatePlan(card){
 if(!card)return;
 const seats=Number(card.querySelector('li[aria-selected=true]')?.getAttribute('data-ol-plans-new-group-member-picker-option')||1);
 const annual=card.querySelector('.annual-total');
 const amount=card.querySelector('.show-for-plan-period-annual .card-title > span');
 if(!amount||!annual)return;
 const picker=card.querySelector('.plans-educational-discount-checkbox');
 card.querySelector('.plans-educational-discount').hidden=seats===1;
 if(seats===1)picker.checked=false;
 const prices=planRates[card.classList.contains('price-plan-card-collaborator')?'collaborator':'professional'][seats];
 const offset=picker.checked?2:0;
 annual.textContent=prices[offset];amount.textContent=prices[offset+1].split('/')[0];
 for(const link of card.querySelectorAll('a[href^="/user/subscription/new"]')){
  const url=new URL(link.href);url.searchParams.set('seats',seats);url.searchParams.set('academic',picker.checked?'1':'0');link.href=url
 }
}
if(plans){
 const period=$('#input-period-toggle'), student=$('#input-student-toggle');
 student.checked=plans.dataset.olCurrentPlanType==='student';
 $('.plans-cards-section').dataset.olStudentMode=String(student.checked);
 period.checked=plans.dataset.olCurrentPlanPeriod==='monthly';
 period.onchange=()=>plans.dataset.olCurrentPlanPeriod=period.checked?'monthly':'annual';
 student.onchange=()=>{plans.dataset.olCurrentPlanType=student.checked?'student':'individual';$('.plans-cards-section').dataset.olStudentMode=String(student.checked)};
 for(const ctrl of $$('.plans-educational-discount-checkbox'))ctrl.onchange=()=>{const box=ctrl.closest('.price-plan-card');box.classList.toggle('educational-discount',ctrl.checked);updatePlan(box)};
}
if($('#contact'))bindForm('#contact','/api/account/inquiry',()=>{location.hash='messages';location.reload()});
// The original muted demos load on intersection. Keep their idle poster until playback.
const playback = new WeakMap();
const observeDemos = new IntersectionObserver(entries=>{
 for(const {target:video,intersectionRatio} of entries){
  clearInterval(playback.get(video));
  if(intersectionRatio<0.2)continue;
  if(!video.poster && video.dataset.poster)video.poster=video.dataset.poster;
  const frames=video.dataset.frames.split(' ').filter(Boolean);
  if(frames.length<2||matchMedia('(prefers-reduced-motion: reduce)').matches)continue;
  let current=Math.max(0,frames.indexOf(video.getAttribute('poster')));
  playback.set(video,setInterval(()=>{
   if(!document.hidden)video.poster=frames[++current%frames.length];
  },5000));
 }
},{threshold:0.2});
for(const video of $$('video[data-frames]'))observeDemos.observe(video);

const languagePicker=$('#language-picker-toggle');
if(languagePicker){
 const list=languagePicker.nextElementSibling;
 const expand=open=>{list.classList.toggle('show',open);languagePicker.setAttribute('aria-expanded',String(open))};
 document.addEventListener('click',e=>expand(languagePicker.contains(e.target)&&!list.classList.contains('show')));
 languagePicker.addEventListener('keydown',e=>{if(e.key==='ArrowDown'){e.preventDefault();expand(true);list.querySelector('a').focus()}});
 languagePicker.parentElement.addEventListener('keydown',e=>{if(e.key==='Escape'){expand(false);languagePicker.focus()}});
}
