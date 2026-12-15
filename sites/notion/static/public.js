const one=q=>document.querySelector(q);
function filter(input,selector,message){
 const q=input.value.trim().toLowerCase();
 let count=0;
 for(const x of document.querySelectorAll(selector)){
   x.hidden=!x.textContent.toLowerCase().includes(q);if(!x.hidden)count++
 }
 one(message).hidden=count!==0
}
one('#helpSearch')?.addEventListener('input',e=>{
 one('aside nav').hidden=!!e.target.value;one('.matches').hidden=!e.target.value;
 filter(e.target,'.matches a','.matches p')
});
one('#hideNav')?.addEventListener('click',e=>{
 const hidden=document.body.classList.toggle('compact');
 e.target.textContent=hidden?'›':'‹';e.target.setAttribute('aria-label',hidden?'打开侧边栏':'折叠侧边栏')
})
one('#book')?.addEventListener('submit',async e=>{
 e.preventDefault()
 const reply=await fetch('/api/public-actions',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'book',path:location.pathname,body:e.target.email.value})})
 if(reply.ok)location.replace(location.pathname)
})
one('#applyTemplate')?.addEventListener('click',async e=>{
 const id=e.currentTarget.dataset.id
 const r=await fetch('/api/use-template',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id})})
 if(r.ok)location.assign('/p/'+(await r.json()).id)
})
one('#support')?.addEventListener('click',()=>one('#contactSupport').showModal())
one('#ticket')?.addEventListener('submit',async e=>{
 e.preventDefault()
 const form=e.currentTarget,body=form.body.value
 if(!body.trim())return
 const r=await fetch('/api/public-actions',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'support',path:location.pathname,body})})
 if(r.ok){const p=document.createElement('p');p.textContent=body;form.before(p);form.reset()}
})
