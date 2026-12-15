"use strict";
const appsToggle=one('[popovertarget="app-links"]');
if(appsToggle)appsToggle.onclick=()=>appsToggle.setAttribute("aria-expanded",!one("#app-links").matches(":popover-open"));
const product=document.body.dataset.product;
function placePanel(el,title,style="",center=false) {
  modal.close();
  view.replaceChildren();
  if(title)node("h2",title);
  modal.className="anchored "+style;
  modal.removeAttribute("style");
  modal.show();
  const r=el.getBoundingClientRect();
  const x=center?(innerWidth-modal.offsetWidth)/2:style?r.left:r.right-modal.offsetWidth;
  modal.style.left=Math.max(8,Math.min(x,innerWidth-modal.offsetWidth-8))+"px";
  modal.style.top=(center?innerHeight/2-104:Math.max(8,Math.min(r.bottom,innerHeight-250)))+"px";
}
document.addEventListener("pointerdown",e=>{
  if(modal.open&&modal.classList.contains("anchored")&&!modal.contains(e.target))modal.close();
});
document.addEventListener("keydown",e=>{
  if(e.key==="Escape"&&modal.open)modal.close();
});
commands.referenceBack=()=>{
  if(document.referrer && new URL(document.referrer).origin===location.origin && history.length>1)history.back();
  else location.assign("/drive/home");
};
commands.storageInfo=()=>{
  show("Your Google Account storage");
  node("p","Your storage is shared across Google Photos, Google Drive, and Gmail.");
  action("Close",()=>modal.close());
};
commands.closeTip=el=>el.closest(".tip").hidden=true;
commands.nextTopic=el=>{
  const nav=el.parentElement;
  nav.scrollBy({left:nav.scrollLeft+nav.clientWidth>=nav.scrollWidth-3?-nav.scrollWidth:440,behavior:"smooth"});
};
commands.notifications=el=>{
  one(".tip").hidden=true;
  const account=product==="accounts";
  placePanel(el,account?"3 Notifications":"1 Notification");
  const messages=account?[
    ["Your account, alex@local.invalid, doesn’t have a recovery phone number. If you’re locked out of your account, a recovery phone number helps you get back in.","Add recovery phone","/accounts/ManageAccount#phone"],
    ["Your account, alex@local.invalid, has a recovery email set up. Make sure your recovery info is updated in case you get locked out of your account.","Confirm recovery email","/accounts/ManageAccount#email"],
    ["Your account, alex@local.invalid, has 2-Step Verification set up. Backup codes can help you sign in to your account.","Get backup codes","/accounts/ManageAccount#security"]
  ]:product==="gemini"?[["Learn how to use Gemini Apps","Get started","/support/gemini/answer/13278668"],["Ask Gemini","Ask Gemini","/gemini"]]:
  product==="googleone"?[["Learn how to manage your Google One Account.","Get started","/support/googleone"],["Google Home Premium","Google Home Premium","/one/benefits/8d8465239ba8"]]:
  [["Learn how to use Google Meet","Get started","/support/meet"]];
  for(const [copy,label,path] of messages){
    if(copy!==label){
      const row=node("div",copy);row.className="message";
      row.insertAdjacentHTML("afterbegin",'<svg width="20" height="20" fill="#5f6368"><use href="#i-'+(label==="Add recovery phone"?"warning":"info")+'"/></svg>');
    }
    link(label,path);
  }
  action("Feedback",()=>{modal.close();feedback()});
};
if(product)commands.index=()=>{
  const heading=one('.product-name').textContent;
  show(heading);
  link("Help Center","/support/"+product);
  if(one(".support-tabs a[href$='/community']"))link("Community","/support/"+product+"/community");
  const seen=new Set();
  for(const a of all(".sibling-link,.article-link")){
    if(a.href&&!seen.has(a.href)){link(a.innerText,a.getAttribute("href"));seen.add(a.href)}
  }
  action("Send feedback",feedback);
};
for(const el of all("[data-meet]")){
  const list=meetTopics[el.dataset.meet];
  if(!list)continue;
  el.onclick=()=>{
    placePanel(el,"","meet-popup");
    const order=el.dataset.meet==="0"?[list[2],list[0],list[1],...list.slice(3)]:list;
    for(const name of order)link(name,"/support/meet?topic="+encodeURIComponent(name));
  };
}
commands.add=()=>location.assign("/accounts/v3/signin/identifier");
commands.manage=()=>location.assign("/accounts/ManageAccount");
function deletePeriod(scope,caption,turnOff=false){
  modal.close();
  show("Delete activity?",caption);
  const range=scope==="custom";
  let from,to;
  if(range){
    from=node("input","");to=node("input","");
    for(const [el,label] of [[from,"After"],[to,"Before"]]){el.type="date";el.setAttribute("aria-label",label);el.required=true}
    from.oninput=()=>to.min=from.value;
  }
  action("Cancel",()=>modal.close());
  action("Delete",async()=>{
    if(range&&(!from.reportValidity()||!to.reportValidity()))return;
    await write("/api/history/delete",{period:scope,after:from?.value,before:to?.value,turnOff});
    location.reload();
  });
}
function periodMenu(el,turnOff){
  placePanel(el,"","period",true);
  for(const [scope,label] of [["hour","Last hour"],["day","Last day"],["all","All time"],["custom","Custom range"]]){
    action(label,()=>deletePeriod(scope,label,turnOff));
  }
}
const removeAll=one('[data-delete="all"]');
if(removeAll)removeAll.onclick=()=>periodMenu(removeAll,false);
commands.history=el=>{
  if(opts.history!=="1"){show("Gemini History");action("Turn on",()=>save("history",1));return}
  placePanel(el,"","off-menu");
  action("Turn off",()=>save("history",0));node("small","1 step",view.lastElementChild);
  action("Turn off and delete activity",()=>periodMenu(el,true));node("small","2 steps",view.lastElementChild);
  link("Help","/support/gemini");
};
function checkoutNotice(){
  modal.close();one(".checkout-note")?.remove();
  const bar=node("div","Can’t complete checkout right now. Try refreshing the page.",document.body);
  bar.className="checkout-note";bar.setAttribute("role","alert");
  node("a","Contact support",bar).href="/support/googleone";
  const close=node("button","",bar);close.setAttribute("aria-label","Dismiss");close.innerHTML='<svg width="20" height="20" fill="white"><use href="#i-dismiss"/></svg>';close.onclick=()=>bar.remove();
}
function billing(label,monthly,yearly){
  if(dynamic)return checkoutNotice();
  show("Choose how you pay");
  modal.className="pay";
  node("img","").src=one("#options").dataset.offer;
  node("h3",label);
  for(const [name,cost] of [["Monthly",monthly],["Annual",yearly]]){
    if(!cost)continue;
    const row=node("label","");node("strong",name,row);
    node("span",cost,row);
    node("small",name==="Annual"?"Billed every year":"Billed every month",row);
    if(name==="Annual")node("b","Save "+Math.floor(100*(1-Number(cost.slice(1))/(12*Number(monthly.slice(1)))))+"%",row);
    const radio=node("input","",row);radio.type="radio";radio.name="payment";radio.value=name;radio.checked=(name==="Annual")===annual;
  }
  action("Close",()=>modal.close());
  action("Continue",()=>{
    const next=one("input:checked",view)?.value;
    const target=all("button[role=radio]").find(el=>next&&el.textContent.includes(next));
    if(target)target.click();
    checkoutNotice();
  });
}
function planInfo(){
  show("Get more storage");
  modal.className="plan-info";
  for(const [title,copy] of [
    ["Use storage for Google Photos, Drive, and Gmail","Securely store your photos, files, emails, and more in the cloud"],
    ["Share with up to 5 other people","Your photos, files, and emails will remain private to you, even if you’re sharing storage."]]){
    const row=node("section","");row.insertAdjacentHTML("beforeend",'<svg width="22" height="22"><use href="#i-check"/></svg>');
    node("b",title,row);node("p",copy,row);
  }
  action("Close",()=>modal.close());
}

const tiers=all(".ai-tiers article");
function selectCycle(year){
  annual=year;
  for(const option of all("[data-cycle]")){
    option.setAttribute("aria-checked",String(annual===(option.dataset.cycle==="yearly")));
  }
  for(const card of tiers){
    const {title,monthly,yearly}=card.dataset;
    const active=annual&&yearly;
    const buy=one(".buy-plan",card);
    buy.disabled=annual&&!yearly;
    buy.textContent=buy.disabled?"Monthly billing only":"Get "+title;
    one(".ai-price strong",card).textContent=active?yearly:monthly;
    one(".ai-price span",card).textContent=active?"/yr":"/mo";
    one(".ai-price small",card).hidden=!active;
    for(const d of all(".ai-price del,.ai-price div",card))d.hidden=annual;
    buy.onclick=()=>billing(title,one("del",card)?.textContent||monthly,yearly);
  }
}
if(tiers.length){
  for(const option of all("[data-cycle]"))option.onclick=()=>selectCycle(option.dataset.cycle==="yearly");
  selectCycle(false);
}

commands.relatedHelp=el=>search(el.textContent.replace(/ Help( Center)?$/,"").replace(/^Google /,""));
