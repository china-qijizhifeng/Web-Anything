'use strict'
const courseFilter=document.querySelector('.course-filter')
if(courseFilter){
 const inputs=Array.from(courseFilter.querySelectorAll('input[type=checkbox]'))
 const searchBox=courseFilter.querySelector('[name=q]')
 const cards=Array.from(document.querySelectorAll('.coursebox'))
 const params=new URLSearchParams(location.search)
 inputs.forEach(x=>x.checked=params.getAll(x.name).includes(x.value))
 function update(){
  const query=searchBox?.value.trim().toLowerCase()||''
  const filters=new Map(), url=new URL(location.href)
  url.search=''
  if(query)url.searchParams.set('q',searchBox.value.trim())
  for(const x of inputs.filter(x=>x.checked)){
   url.searchParams.append(x.name,x.value)
   const group=filters.get(x.name)||[]
   group.push(x.value)
   filters.set(x.name,group)
  }
  let count=0
  for(const card of cards){
   const tags=JSON.parse(card.dataset.tags)
   card.hidden=!card.textContent.toLowerCase().includes(query)||[...filters.values()].some(group=>!group.some(v=>tags.includes(v)))
   if(!card.hidden)count++
  }
  document.getElementById('emptyCourses').hidden=count>0
  history.replaceState(null,'',url)
 }
 courseFilter.addEventListener('input',update)
 courseFilter.onsubmit=e=>{e.preventDefault();update()}
 courseFilter.onreset=e=>{e.preventDefault();inputs.forEach(x=>x.checked=false);if(searchBox)searchBox.value='';update()}
 update()
}
document.querySelectorAll('[data-activity]').forEach(btn=>{
 btn.disabled=false
 btn.onclick=async()=>{
  const action=btn.dataset.activity,active=btn.getAttribute('aria-pressed')!=='true'
  const slug=btn.closest('[data-course]').dataset.course
  btn.disabled=true
  try{
   const r=await fetch('/api/academy/activity',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,active,slug})})
   if(!r.ok)return
   btn.setAttribute('aria-pressed',String((await r.json()).active))
   if(action==='saved')btn.setAttribute('aria-label',active?'Remove from Saved List':'Add to Saved List')
   else btn.textContent=active?btn.dataset.on:btn.dataset.off
  }finally{btn.disabled=false}
 }
})
document.getElementById('academyCookies')?.addEventListener('click',()=>document.getElementById('academicPrivacy').showModal())
