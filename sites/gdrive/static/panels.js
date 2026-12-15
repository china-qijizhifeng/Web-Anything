"use strict";

const today = state.baseline.slice(0,10);
let activeDay = today;
function calendarPanel(events, focusHour) {
  const date = new Date(activeDay+"T12:00:00Z");
  const title = date.toLocaleDateString("en-US",{weekday:"short",month:"short",day:"numeric",timeZone:"UTC"});
  const hours=Array.from({length:24},(_,hour)=>{
    const hourStr=String(hour).padStart(2,"0");
    const label=(hour%12||12)+(hour<12?" AM":" PM");
    const rows=events.filter(x=>x.due.slice(0,10)===activeDay && (x.due.slice(11,13)||"00")===hourStr);
    const current=activeDay===today&&hour===Number(state.baseline.slice(11,13));
    return `<div class="calendar-slot ${current?"current-hour":""}">
      <small>${label}</small>
      <div><button data-hour="${hourStr}" aria-label="Create event at ${label}"></button>
      ${rows.map(x=>`<div class="event"><span>${esc(x.due.slice(11))} ${esc(x.text)}</span>
        ${round("trash","Delete event","remove-"+x.id)}</div>`).join("")}</div></div>`;
  }).join("");
  showDrawer("Calendar","", "calendar");
  drawer.innerHTML=`<div class="between panel-heading">
    <h3><small>Calendar</small><button class="date-picker">${esc(title)} ${icon("down",18)}</button></h3>
    ${round("close","Close","close")}</div>
    <div class="calendar-nav">
      <button class="today">Today</button>${round("right","Previous day","prevDay")}${round("right","Next day","nextDay")}
      <div class="spacer"></div>${round("more","More options","calendarMenu")}
    </div><input type="date" hidden aria-label="Go to date" value="${activeDay}">
    <div class="calendar-zone">GMT+8</div><section class="schedule">${hours}</section>`;
  const picker=$('input[type=date]',drawer);
  $(".date-picker",drawer).onclick=()=>{picker.hidden=!picker.hidden;if(!picker.hidden)picker.focus()};
  picker.onchange=()=>{if(picker.value){activeDay=picker.value;calendarPanel(events)}};
  $(".today",drawer).onclick=()=>{activeDay=today;calendarPanel(events)};
  for(const [cmd,dir] of [["prevDay",-1],["nextDay",1]]) {
    $("button[data-do="+cmd+"]",drawer).onclick=()=>{
      date.setUTCDate(date.getUTCDate()+dir);
      activeDay=date.toISOString().slice(0,10);
      calendarPanel(events);
    };
  }
  const schedule=$(".schedule",drawer);
  schedule.scrollTop=Math.max(0,(focusHour==null?8:focusHour-2)*48-18);
  function create(hour) {
    dialog("Add event",`<input name="text" required maxlength="255" aria-label="Event title" placeholder="Add title">
      <p><input type="datetime-local" name="due" required aria-label="Date and time" value="${activeDay}T${hour}:00"></p>`,
      "Save",async form=>{
        activeDay=form.get("due").slice(0,10);
        await organizer("calendar", Object.fromEntries(form));
      });
  }
  $$("[data-hour]",drawer).forEach(b=>b.onclick=()=>create(b.dataset.hour));
  $("[data-do=calendarMenu]",drawer).onclick=e=>menu(e.currentTarget,[
    ["add","Create event",()=>create(state.baseline.slice(11,13))],
    ["date","Go to date",()=>$(".date-picker",drawer).click()],
    ["tasks","My Tasks",()=>organizer("tasks")],
  ]);
}

function panelFilter(selector) {
  const input=$(".panel-query",drawer);
  input.hidden=!input.hidden;
  input.value="";
  if(!input.hidden)input.focus();
  input.oninput=()=>{
    const query=input.value.toLowerCase().trim();
    for(const row of $$(selector,drawer))row.hidden=!row.textContent.toLowerCase().includes(query);
    $(".panel-no-results",drawer).hidden=!query || !!$(selector+":not([hidden])",drawer);
  };
  input.oninput();
}
function addPanelSearch(){
  $(".panel-heading h3",drawer).insertAdjacentHTML("afterend",round("search","Search","panelSearch"));
  $(".panel-heading",drawer).insertAdjacentHTML("afterend",'<input hidden class="panel-query" type="search" placeholder="Search" aria-label="Search"><p hidden class="panel-no-results">No results</p>');
  $("[data-do=panelSearch]",drawer).onclick=()=>panelFilter(".personrow");
}
function contactPanel(){
  showDrawer("Contacts",people.map(u=>`<a href="/drive/search?owner=${u.id}" class="personrow" title="Files owned by ${esc(u.name)}">
    ${avatar(u)}<div>${esc(u.name)}<small>${esc(u.email)}</small></div></a>`).join(""),"contacts");
  $(".between",drawer).classList.add("panel-heading");
  addPanelSearch();
}
function appsPanel(anchor){
  const entries=[
    ["person","Account",()=>go("/accounts/SignOutOptions")],
    ["drive","Drive",gotoDirectory],
    ["gemini","Gemini Apps",()=>go("/gemini")],
    ["calendar","Calendar",()=>organizer("calendar")],
    ["contacts","Contacts",contactPanel],
    ["keep","Keep",()=>organizer("keep")],
    ["tasks","Tasks",()=>organizer("tasks")],
    ["quota","Google One",()=>go("/one/home")],
    ["recent","Gemini History",()=>go("/myactivity/product/gemini")],
    ["sheet","Sheets",()=>go("/drive/search?type=sheet")],
    ["doc","Docs",()=>go("/drive/search?type=doc")],
    ["slide","Slides",()=>go("/drive/search?type=slide")],
  ];
  menu(anchor,entries);
  popup.className="launcher";
  popup.insertAdjacentHTML("afterbegin","<strong>Your favorites</strong>");
  for(const b of $("body").querySelectorAll("#popup [data-index]")){
    const [key,label]=entries[b.dataset.index];
    const img=["drive","gemini","contacts","calendar","tasks","keep"].includes(key)?"/static/captured/"+key+".png":
      key==="quota"?state.upgrade:null;
    const mark=key==="person"?avatar(people.find(u=>u.id===1)):img?`<img src="${esc(img)}" alt="" width="36" height="36">`:icon(key,36);
    b.innerHTML=mark+esc(label);
  }
  popup.style.left=Math.max(4,innerWidth-popup.offsetWidth-16)+"px";
  popup.style.top=Math.min(63,Math.max(4,innerHeight-popup.offsetHeight-8))+"px";
}
