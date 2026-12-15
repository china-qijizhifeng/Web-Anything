"use strict";
const one=(sel,scope=document)=>scope.querySelector(sel);
const all=(sel,scope=document)=>Array.from(scope.querySelectorAll(sel));
const modal=one("#surface-modal"),view=one("#dialog-view");
const opts=JSON.parse(one("#options").textContent);
function node(tag,text,parent=view){
  const el=document.createElement(tag);
  el.textContent=text; parent.append(el); return el;
}
function show(title,copy){
  modal.removeAttribute("style");modal.className="";
  view.replaceChildren();
  node("h2",title);
  if(copy) node("p",copy);
  if(!modal.open) modal.showModal();
}
function link(title,href){node("a",title).href=href;}
function action(title,fn){node("button",title).onclick=fn;}
function links(list){for(const [label,path] of list) link(label,path);}
async function write(url,data){
  const r=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
  if(!r.ok) throw new Error("Could not save changes");
  return r.json();
}
async function save(key,value){
  await write("/api/options/"+key,{value});location.reload();
}
function accountBoundary(){location.assign("/accounts/v3/signin/identifier");}
async function search(q=""){
  show("Help Center");
  const box=node("input","");box.type="search";box.placeholder="Describe your issue";box.value=q;
  const area=node("div","");
  async function update(){
    const query=box.value;
    const articles=await (await fetch("/api/help?q="+encodeURIComponent(query))).json();
    if(box.value!==query)return;
    area.replaceChildren();
    if(!articles.length){
      node("p","No results found",area);
      node("button","Browse help topics",area).onclick=()=>search();
    }
    for(const r of articles) {
      const entry=node("a",r.title,area);
      entry.href=r.route;
      if (r.excerpt) node("small",r.excerpt,entry).style.display="block";
    }
  }
  box.oninput=update;box.focus();await update();
}
function feedback(){
  show("Send feedback");
  const input=node("textarea","");input.rows=5;input.required=true;input.placeholder="Describe your feedback";
  action("Send",async()=>{
    if(!input.reportValidity() || !input.value.trim())return;
    await write("/api/feedback",{route:location.pathname,message:input.value});
    show("Thanks for your feedback");action("Close",()=>modal.close());
  });
}
const commands={
  about:()=>{show("About Google");links([["Google Drive","/drive/home"],["Google One","/one/home"],["Google Privacy Policy","/policies/privacy#intro"],["Google Help","/support/googleone"]]);},
  index:()=>search(),
  apps:()=>{show("Google apps");links([["Drive","/drive/home"],["Google One","/one/home"],["Gemini History","/myactivity/product/gemini"],["Colaboratory","/research/colaboratory/faq.html"],["Help","/support/googleone"]]);},
  community:()=>{show("Help Community");action("Browse help topics",()=>search());action("Send feedback",feedback);},
  feedback,
  manage:()=>{show("Google Account");links([["Privacy Policy","/policies/privacy"],["Gemini History","/myactivity/product/gemini"],["Storage","/drive/quota"],["Settings","/drive/settings"]]);},
  add:accountBoundary,
  history:()=>{show("Gemini History");action(opts.history==="1"?"Turn off":"Turn on",()=>save("history",opts.history==="1"?0:1));},
  retention:()=>{show("Auto-delete activity");for(const n of [3,18,36,0])action(n?"Auto-delete activity older than "+n+" months":"Don't auto-delete activity",()=>save("retention",n));},
  verification:()=>{show("Manage My Activity verification");action("Verify",accountBoundary);},
  activity:el=>show("Details",el.closest("article").innerText),
};
for(const el of all("[data-op]"))el.onclick=()=>commands[el.dataset.op](el);
for(const el of all("[data-pref]"))el.onchange=()=>save(el.dataset.pref,+el.checked);
for(const el of all("[data-delete],[data-day]"))el.onclick=()=>{
  const d=el.dataset;
  show("Delete activity?",el.closest("article")?.innerText||d.day||"All time");
  action("Cancel",()=>modal.close());
  action("Delete",async()=>{
    await write("/api/history/delete",d.day?{day:d.day}:d.delete==="all"?{all:true}:{id:Number(d.delete)});
    location.reload();
  });
};
one(".languages select")?.addEventListener("change",e=>e.target.form.requestSubmit());
for(const form of all(".support-form,.promoted-search__form")) form.onsubmit=e=>{
  e.preventDefault();search(one("input",form).value);
};
for(const el of all(".parent>h3[role=button]"))el.onclick=()=>{
  const expanded=el.parentElement.classList.toggle("selected");
  el.setAttribute("aria-expanded",expanded);
  el.nextElementSibling.firstElementChild?.setAttribute("aria-hidden",!expanded);
};
for(const el of all(".zippy")){
  el.onclick=()=>{
    const panel=one(".zippy-content",el.closest(".zippy-container").nextElementSibling);
    const opened=panel.classList.toggle("open");
    panel.classList.toggle("zippy-hidden",!opened);panel.setAttribute("aria-hidden",!opened);
    el.classList.toggle("goog-zippy-collapsed",!opened);el.classList.toggle("goog-zippy-expanded",opened);
    el.setAttribute("aria-expanded",opened);
  };
}
for(const el of all(".q-a-group>b")){
  el.tabIndex=0;el.setAttribute("role","link");
  el.onclick=()=>{
    location.hash=el.parentElement.id;
    navigator.clipboard.writeText(location.href).then(()=>{
      const icons=all("i",el);
      if(icons.length===2){icons[0].hidden=true;icons[1].style.display="inline";setTimeout(()=>{icons[0].hidden=false;icons[1].style.display="none";},1500);}
    }).catch(()=>show("Link",location.href));
  };
}
for(const el of all("[tabindex='0']:not(input,button,a[href])"))el.onkeydown=e=>{
  if((e.key==="Enter"||e.key===" ")&&e.target===el){e.preventDefault();el.click();}
};
for(const el of all("[data-lookup]")){
  if(el.classList.contains("zippy")||el.hasAttribute("href"))continue;
  el.onclick=()=>{
    const label=el.dataset.lookup;
    const target=all(".q-a-group>b,article h2,article h3,.vwhFIf h2,.vwhFIf h3").find(t=>t!==el&&t.innerText.trim().toLowerCase()===label.toLowerCase());
    if(target){target.scrollIntoView({block:"center"});return;}
    if(el.closest(".vwhFIf")){
      const context=el.closest("p,li,section");
      show(label,context?.innerText);action("Search Help Center",()=>search(label));return;
    }
    if (el.closest(".accordion-homepage")) {
      show(label);
      if (/backup|back up/i.test(label)) link("Backups","/drive/backups");
      if (/storage|space|clean up/i.test(label)) link("Files using Drive storage","/drive/quota");
      if (/family|benefit|share|premium/i.test(label)) link("Benefits","/one/benefits");
      if (/purchase|plan|billing|sign up|payment|upgrade|membership/i.test(label)) link("Compare plans","/one/plans");
      if (/account|sign in/i.test(label)) link("Google Account","/accounts/SignOutOptions");
      if (/terms|cancel|billing|trial/i.test(label)) link("Recurring billing & cancellations","/one/offer/specialoffer#offer-terms");
      link("Google One benefit restrictions","/support/googleone/answer/16105039");
      action("Search Help Center",()=>search(label));
      return;
    }
    search(label);
  };
}
for(const el of all(".support article button"))if(/feedback/i.test(el.getAttribute("aria-label")||el.textContent))el.onclick=feedback;
for(const el of all("[data-open]"))el.onclick=e=>{if(!e.target.closest("a,button"))location.assign(el.dataset.open);};
for(const el of all("[data-detail=app]")) el.onclick=()=>{show("Google One",el.getAttribute("aria-label"));link("Learn more","/support/googleone");};
for(const el of all(".one [role=switch]")){
  const key=["news","offers","research"][all(".one [role=switch]").indexOf(el)];
  const checked=opts[key]==="1";
  el.setAttribute("aria-checked",checked);
  el.classList.toggle("eBlXUe-scr2fc-OWXEXe-gk6SMd",checked);
  el.onclick=()=>save(key,+!checked);
}
const heading=one(".one .OnzeXc");
if(heading)heading.onclick=()=>{
  const expanded=heading.getAttribute("aria-expanded")!=="false";
  heading.setAttribute("aria-expanded",!expanded);
  heading.nextElementSibling.style.display=expanded?"none":"block";
};
for(const el of all(".one .fbEUWc [role=button]"))el.onclick=()=>location.assign("/one/storage");
for(const el of all("button[aria-label='Try Again']"))el.onclick=()=>{
  const card=el.closest(".aHij0b-WsjYwc");
  location.assign(card?.innerText.includes("Backup")?"/drive/backups":"/drive/quota");
};
for(const el of all("button[aria-label^='Navigate to']"))el.onclick=()=>{
  const row=one(".SJyhnc",el.closest(".dNXs4b")||document);
  if(row)row.scrollBy({left:el.ariaLabel.includes("left")?-330:330,behavior:"smooth"});
};
one("button[aria-label='See all benefits']")?.addEventListener("click",()=>location.assign("/one/benefits"));
const plans=all(".one .aHij0b-WsjYwc").filter(c=>one(".demj3",c));
const dynamic=location.pathname==="/one/dynamic-plans";
let annual=false;
function updatePlans(){
  plans.forEach((card,i)=>{
    const price=one(".demj3",card);
    const cycle=one(".xIn9se",card);
    const selected=one(".T4ACf .HhUn9",card)?.textContent;
    const variant=selected==="200 GB";
    const monthly=variant?"$2.99":price.dataset.monthly;
    const yearly=variant?"$29.99":(dynamic?["$19.99","$29.99","$49.99"]:["$19.99","$49.99","$199.99",null])[i];
    let badge=one(".annual-discount",card);
    if(annual&&yearly){
      if(!badge){badge=node("small","",card);badge.className="annual-discount"}
      badge.textContent="Save "+Math.floor(100*(1-Number(yearly.slice(1))/(12*Number(monthly.slice(1)))))+"%";
    }else badge?.remove();
    price.textContent=annual&&yearly?yearly:monthly;
    cycle.textContent=annual&&yearly?"/yr":"/mo";
    for(const d of all(".TrfCJc",card))d.style.display=annual?"none":"";
    for(const btn of all("button:not([role]):not([aria-label])",card)){
      btn.disabled=annual&&!yearly;
      const text=all("span",btn).find(t=>t.childElementCount===0&&/Get |Monthly billing/.test(t.textContent));
      if(text)text.textContent=btn.disabled?"Monthly billing only":!annual&&!dynamic&&i===2?"Get discount":"Get started";
      btn.onclick=()=>{
        const label=variant?"Google One Standard":dynamic?["Google One Basic","Google One Standard","Google AI Plus"][i]:["Google One Basic","Google AI Plus","Google AI Pro","Google AI Ultra"][i];
        billing(label,monthly,yearly);
      };
    }
    const storage=all(".HwxaL",card).find(el=>el.children.length<3&&/total storage/.test(el.textContent)&&el.textContent.length<90);
    if(storage&&selected&&selected.includes("B")){
      const walker=document.createTreeWalker(storage,NodeFilter.SHOW_TEXT);
      while(walker.nextNode())walker.currentNode.textContent=walker.currentNode.textContent.replace(/^\d+ [GT]B/,selected);
    }
    for(const btn of all("button[aria-label='View more information']",card)){
      btn.onclick=()=>{
        planInfo();
      };
    }
  });
}
for(const card of plans)one(".demj3",card).dataset.monthly=one(".demj3",card).textContent;
for(const el of all("button[role=radio]"))el.onclick=()=>{
  const group=el.closest(".uG4DKd")||el.parentElement;
  for(const btn of all("button[role=radio]",group)){
    btn.setAttribute("aria-checked",btn===el);
    btn.classList.toggle("T4ACf",btn===el);btn.classList.toggle("pVxgue",btn!==el);
  }
  if(el.textContent.includes("Annual")||el.textContent.includes("Monthly"))annual=el.textContent.includes("Annual");
  updatePlans();
};
updatePlans();
const up=one("[aria-label='Back to top']");if(up)up.onclick=()=>window.scrollTo({top:0,behavior:"smooth"});
const navClose=one("[aria-label='Close navigation menu']");
if(navClose)navClose.onclick=()=>{navClose.closest("[role=navigation]").hidden=true;};
for(const el of all("[data-note]")){
  el.onclick=()=>{
    const term=document.getElementById(el.dataset.note);
    const text=[];
    for(let n=term?.nextElementSibling;n&&!/^H[23]$/.test(n.tagName);n=n.nextElementSibling)text.push(n.textContent);
    show(term?.textContent||el.innerText,text.join(" ")||el.closest("p,li")?.innerText);
    el.setAttribute("aria-expanded","true");
    modal.addEventListener("close",()=>el.setAttribute("aria-expanded","false"),{once:true});
  };
}
commands.dismiss=()=>save("recovery",0);

const meetTopics={
  "0": [
    "Learn how to use Google Meet",
    "Meet tutorials",
    "Set up Google Meet",
    "Use Meet on other Google products and devices",
    "Use Meet on third party products and devices"
  ],
  "1": [
    "Create a video meeting",
    "Join a video meeting",
    "Livestream a meeting"
  ],
  "3": [
    "Accessibility",
    "Activities in Google Meet",
    "Background and reactions",
    "Change how you view yourself and others",
    "Chat in a Meeting",
    "Host controls"
  ],
  "5": [
    "Basic features in Google Meet",
    "Premium features in Google Meet"
  ]
};
commands.workspaceMore=()=>{
  show("Google Workspace search history");
  link("Google Drive","/drive/settings?tab=2");
  link("Privacy Policy","/policies/privacy");
  action("Send feedback",feedback);
};
commands.faqToggle=el=>{
  const faq=one("#workspace-questions");
  faq.hidden=!faq.hidden;
  el.setAttribute("aria-expanded",!faq.hidden);
  one(".faq-label span",el).textContent=faq.hidden?"Show FAQs":"Hide FAQs";
};
async function workspacePreference(key,value){
  await write("/api/preferences",{[key]:value});
  location.reload();
}
commands.workspaceHistory=()=>{
  const on=opts.workspace_history==="open";
  show("Google Workspace search history",one(".history-card>span").textContent);
  action("Cancel",()=>modal.close());
  action(on?"Turn off":"Turn on",()=>workspacePreference("workspace_history",on?"closed":"open"));
};
commands.workspaceRetention=()=>{
  show("Auto-delete");
  for(const n of ["3","18","36","0"])
    action(n==="0"?"Don't auto-delete activity":"Auto-delete activity older than "+n+" months",()=>workspacePreference("workspace_months",n));
};
commands.workspaceDelete=el=>{
  const id=Number(el.dataset.id);
  if(!one(".workspace-history article")){
    show("No activity");action("Close",()=>modal.close());return;
  }
  show(id?"Delete search?":"Delete all activity?",el.closest("article")?.innerText);
  action("Cancel",()=>modal.close());
  action("Delete",async()=>{
    await write("/api/workspace/delete",id?{id}:{all:true});
    location.reload();
  });
};
