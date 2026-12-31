"use strict";
const $=id=>document.getElementById(id);
const GROUPS=["farm","soon","done","unlinked","past"], SIDE_ROWS=4, OTHER_ROWS=3, DAY=24*60;
let labels={}, timer=null, busy=false, dirty=false, hydrated=false, last=null, group="all";
const drawn={};
const t=(key,values={})=>(labels[key]||key).replace(/\{(\w+)\}/g,(whole,name)=>name in values?values[name]:whole);
async function api(path,body){
  const options={credentials:"same-origin",cache:"no-store"};
  if(body!==undefined){options.method="POST";options.headers={"Content-Type":"application/json"};options.body=JSON.stringify(body)}
  const response=await fetch(path,options);
  if(!response.ok){const error=new Error(String(response.status));error.status=response.status;throw error}
  return response.json();
}
function message(id,text,error=false){$(id).textContent=text;$(id).classList.toggle("error",error)}
function authenticated(yes){
  $("login").hidden=yes;$("app").hidden=!yes;$("badge").hidden=!yes;
  if(yes)return;
  clearTimeout(timer);last=null;$("code").value="";
  for(const id of ["campaigns","history","log-list","soon","ending","groups"]){$(id).replaceChildren();delete drawn[id]}
}
function element(tag,text="",className=""){const node=document.createElement(tag);node.textContent=text;if(className)node.className=className;return node}
/* Список перемальовується лише коли змінився: стан приходить що три секунди. */
function draw(id,value,build){
  const key=JSON.stringify(value);
  if(drawn[id]===key)return;
  drawn[id]=key;$(id).replaceChildren(...build());
}
function span(minutes){
  minutes=Math.max(0,Math.floor(minutes));const hours=Math.floor(minutes/60),rest=minutes%60;
  if(!hours)return t("minutes_left_short",{minutes});
  if(hours>=48)return t("days_left_short",{days:Math.floor(hours/24)});
  if(!rest||hours>=10)return t("hours_left_short",{hours});
  return t("hours_minutes_short",{hours,minutes:rest});
}
const share=drop=>drop.required>0?Math.min(100,Math.max(0,drop.minutes/drop.required*100)):0;
const clock=value=>value.toLocaleTimeString([],{hour:"2-digit",minute:"2-digit"});
function when(value){
  const stamp=new Date(value);
  if(Number.isNaN(stamp.valueOf()))return "";
  return stamp.toDateString()===new Date().toDateString()?clock(stamp):stamp.toLocaleDateString([],{day:"2-digit",month:"2-digit"});
}
function track(drop){const bar=element("div","","track"),fill=element("div","","fill");fill.style.width=share(drop)+"%";bar.append(fill);return bar}
function row(title,note,side,className=""){
  const line=element("div","","row "+className);line.append(element("strong",title));
  if(note)line.append(element("span",note,"muted"));
  if(side)line.append(side);
  return line;
}

/* ---- тема з ПК ---- */
const channels=colour=>[1,3,5].map(at=>parseInt(colour.slice(at,at+2),16));
function luminance(colour){const [r,g,b]=channels(colour).map(v=>{v/=255;return v<=.03928?v/12.92:((v+.055)/1.055)**2.4});return .2126*r+.7152*g+.0722*b}
function contrast(a,b){const [x,y]=[luminance(a),luminance(b)].sort((p,q)=>q-p);return (x+.05)/(y+.05)}
function mix(a,b,amount){const [x,y]=[channels(a),channels(b)];return "#"+x.map((v,i)=>Math.round(v+(y[i]-v)*amount).toString(16).padStart(2,"0")).join("")}
function theme(palette){
  const names=["page","card","alt","line","hover","fg","muted","accent","ok","warn","err"], root=document.documentElement;
  if(!names.every(name=>/^#[0-9a-f]{6}$/i.test(palette[name]||"")))return;
  const key=JSON.stringify(palette);if(drawn.theme===key)return;drawn.theme=key;
  for(const name of names)root.style.setProperty("--"+name,palette[name]);
  let text=palette.accent;
  for(let step=0;step<10&&contrast(text,palette.hover)<4.5;step++)text=mix(text,palette.fg,.15);
  root.style.setProperty("--accent-text",text);
  root.style.setProperty("--on-accent",contrast("#ffffff",palette.accent)>=contrast("#15131c",palette.accent)||contrast("#ffffff",palette.accent)>=4.5?"#ffffff":"#15131c");
  const light=luminance(palette.page)>.4;
  root.style.colorScheme=light?"light":"dark";root.style.setProperty("--snow",light?"#8fa8dc":"#ffffff");
  document.querySelector("meta[name=theme-color]").content=palette.page;
}

/* ---- свято ---- */
function festive(data){
  document.body.classList.toggle("festive",data.festive);
  $("version").textContent="v"+data.version+(data.festive?" · "+t("festive_greeting"):"");
  if(!data.festive||$("snow").childElementCount)return;
  for(let i=0;i<18;i++){
    const flake=element("i"), size=2+Math.random()*4, time=9+Math.random()*10, look=flake.style;
    look.width=look.height=size+"px";look.left=Math.random()*100+"%";look.opacity=.25+Math.random()*.4;
    look.animationDuration=time+"s";look.animationDelay=-Math.random()*time+"s";look.setProperty("--drift",(Math.random()*80-40)+"px");
    $("snow").append(flake);
  }
}

/* ---- вкладки ---- */
function hero(data){
  const list=data.growing, drop=data.idle?null:list[0]||data.drop, state=data.offline?"offline":data.farm;
  $("badge").className="badge "+state;$("badge-text").textContent=data.offline?t("panel_offline"):t("farm_"+data.farm);
  $("drop-name").textContent=data.idle?t("idle_progress"):drop?drop.name:t("drop_unknown");
  $("drop-where").textContent=drop?[...new Set([drop.campaign,drop.game])].filter(Boolean).join(" · "):"";
  $("drop-numbers").hidden=!drop||!drop.required;
  if(drop&&drop.required){
    const left=Math.max(0,drop.required-drop.minutes), percent=Math.floor(share(drop)), fill=$("progress").firstElementChild;
    $("drop-left").textContent=span(left);
    $("drop-eta").textContent=data.farm==="going"?t("eta_at",{time:clock(new Date(Date.now()+left*60000))}):"";
    $("drop-minutes").textContent=t("inv_min",{have:drop.minutes,need:drop.required});$("drop-percent").textContent=percent+"%";
    fill.style.width=share(drop)+"%";
    const look="fill "+(data.farm==="going"&&data.rainbow?"rainbow":data.farm);
    if(fill.className!==look)fill.className=look;
    $("progress").setAttribute("aria-valuenow",percent);$("progress").setAttribute("aria-label",drop.name);
  }
  const others=data.idle?[]:list.slice(1);
  draw("others",others,()=>{
    const rows=others.slice(0,OTHER_ROWS).map(o=>element("div",t("growing_line",{name:o.name,game:o.campaign||o.game,have:o.minutes,need:o.required})));
    if(others.length>OTHER_ROWS)rows.push(element("div",t("growing_more",{n:others.length-OTHER_ROWS})));
    return rows;
  });
  $("channel-name").textContent=data.channel?data.channel.name+" · "+(data.channel.game||t("no_game")):t("panel_no_channel");
  $("stream-title").textContent=data.channel?data.channel.title:"";
  $("status").textContent=data.status;
  $("toggle").textContent=t(data.paused?"resume":"pause");$("toggle").dataset.command=data.paused?"resume":"pause";
}
function side(data){
  const soon=data.campaigns.filter(c=>c.active).flatMap(c=>c.drops.map(d=>({...d,game:c.game})))
    .filter(d=>!d.claimed&&d.required>0&&d.minutes>0).sort((a,b)=>(a.required-a.minutes)-(b.required-b.minutes)).slice(0,SIDE_ROWS);
  draw("soon",soon,()=>soon.length?soon.map(d=>{
    const left=d.required-d.minutes, line=row(d.name,d.game,element("b",span(left),left<=30?"good":""));line.append(track(d));return line;
  }):[element("p",t("soon_empty"),"empty")]);
  const ending=data.campaigns.map(c=>({game:c.game,name:c.name,group:c.group,active:c.active,left:minutesTo(c.ends_at)}))
    .filter(c=>c.active&&c.group==="farm"&&c.left>0).sort((a,b)=>a.left-b.left).slice(0,SIDE_ROWS);
  draw("ending",ending,()=>ending.length?ending.map(c=>row(c.game,c.name,element("span",span(c.left),"pill"+(c.left<DAY?" hot":"")))):[element("p",t("soon_empty"),"empty")]);
}
const minutesTo=value=>Math.floor((new Date(value)-Date.now())/60000);
function deadline(c){
  if(c.group==="past")return element("span",t("inv_past"),"pill");
  if(c.group==="done")return element("span",t("inv_done"),"pill");
  if(c.group==="soon")return element("span",t("inv_soon"),"pill");
  const left=minutesTo(c.ends_at);
  return element("span",span(left),"pill"+(left<DAY&&c.group==="farm"?" hot":""));
}
function inventory(data){
  const counts={};for(const c of data.campaigns)counts[c.group]=(counts[c.group]||0)+1;
  const names=["all",...GROUPS.filter(name=>counts[name])];
  if(!names.includes(group))group="all";
  draw("groups",[group,counts],()=>names.map(name=>{
    const button=element("button",t("inv_group_"+name)+" · "+(name==="all"?data.campaigns.length:counts[name]),name===group?"selected":"");
    button.type="button";button.setAttribute("aria-pressed",name===group);
    button.addEventListener("click",()=>{group=name;inventory(last)});
    return button;
  }));
  const shown=data.campaigns.filter(c=>group==="all"||c.group===group).sort((a,b)=>GROUPS.indexOf(a.group)-GROUPS.indexOf(b.group));
  /* Хвилина в ключі: строк на картці спливає й тоді, коли прогрес стоїть. */
  draw("campaigns",[shown,Math.floor(Date.now()/60000)],()=>shown.length?shown.map(c=>{
    const card=element("article","","card campaign"+(["farm","soon"].includes(c.group)?"":" quiet"));
    card.append(row(c.game,c.name,deadline(c)));
    for(const d of c.drops){
      const line=row(d.name,"",element("b",d.claimed?"✓":d.required?t("inv_min",{have:d.minutes,need:d.required}):""),"drop"+(d.claimed?" claimed":""));
      if(!d.claimed&&d.minutes>0)line.append(track(d));
      card.append(line);
    }
    return card;
  }):[element("p",t("soon_empty"),"empty")]);
}
function journal(data){
  const entry=(at,text,tone="")=>{const line=element("div");line.append(element("time",when(at)),element("span",text,tone));return line};
  draw("log-list",data.logs,()=>data.logs.slice().reverse().map(r=>entry(r.at,r.text,r.tone)));
  draw("history",data.history,()=>data.history.length?data.history.slice().reverse().map(r=>entry(r.at,r.drop+(r.game?" · "+r.game:""))):[element("p",t("soon_empty"),"empty")]);
  const today=new Date().toDateString(), taken=data.history.filter(r=>new Date(r.at).toDateString()===today).length;
  $("claimed").textContent=taken?t("claimed_today",{n:taken}):"";
}
function preferences(value){
  if(dirty||hydrated)return;
  $("idle-enabled").checked=value.idle_enabled;$("idle-channels").value=value.idle_channels.join("\n");
  const schedule=value.farm_schedule;$("schedule-enabled").checked=schedule.enabled;$("schedule-start").value=schedule.start;$("schedule-end").value=schedule.end;
  document.querySelectorAll("#weekdays input").forEach(input=>input.checked=schedule.days.includes(Number(input.value)));hydrated=true;
}
function render(data){
  last=data;authenticated(true);document.body.classList.remove("stale");$("connection").hidden=true;
  theme(data.palette);festive(data);hero(data);side(data);inventory(data);journal(data);preferences(data.preferences);
  $("updated").textContent=t("panel_updated")+": "+new Date(data.at).toLocaleTimeString();
}

/* ---- зв'язок ---- */
async function refresh(){
  clearTimeout(timer);
  if(document.hidden)return;
  let data;
  try{data=await api("/api/state")}
  catch(error){
    if(error.status===401){authenticated(false);return}
    $("connection").textContent=t("panel_connection_lost");$("connection").hidden=false;document.body.classList.add("stale");
  }
  /* Поза catch: помилка малювання не має вдавати втрату зв'язку. */
  timer=setTimeout(refresh,3000);
  if(data)render(data);
}
async function command(name,argument=""){
  if(busy)return;busy=true;
  try{await api("/api/command",{command:name,argument});message("command-message",t("panel_sent"));await refresh()}
  catch(error){if(error.status===401)authenticated(false);else message("command-message",t("panel_connection_lost"),true)}
  finally{busy=false}
}
$("pair-form").addEventListener("submit",async event=>{
  event.preventDefault();const button=event.currentTarget.querySelector("button");button.disabled=true;
  try{await api("/api/pair",{code:$("code").value});$("code").value="";message("login-error","");hydrated=false;dirty=false;await refresh()}
  catch(error){message("login-error",error.status===429?t("panel_rate_limit"):t("panel_invalid_code"),true)}
  finally{button.disabled=false}
});
$("logout").addEventListener("click",async()=>{try{await api("/api/logout",{})}finally{authenticated(false)}});
$("toggle").addEventListener("click",()=>command($("toggle").dataset.command));
$("reload").addEventListener("click",()=>command("reload"));
$("switch-form").addEventListener("submit",event=>{event.preventDefault();const name=$("switch-channel").value.trim();if(name)command("switch",name)});
document.querySelectorAll("[data-tab]").forEach(button=>button.addEventListener("click",()=>{
  document.querySelectorAll(".tab-page").forEach(page=>page.hidden=page.id!==button.dataset.tab);
  document.querySelectorAll("[data-tab]").forEach(tab=>{tab.classList.toggle("selected",tab===button);if(tab===button)tab.setAttribute("aria-current","page");else tab.removeAttribute("aria-current")});
  scrollTo(0,0);
}));
$("preferences-form").addEventListener("input",()=>dirty=true);
$("preferences-form").addEventListener("submit",async event=>{
  event.preventDefault();const button=event.currentTarget.querySelector("button[type=submit]");button.disabled=true;
  const settings={idle_enabled:$("idle-enabled").checked,idle_channels:$("idle-channels").value.split(/[\s,;]+/).filter(Boolean),
    farm_schedule:{enabled:$("schedule-enabled").checked,start:$("schedule-start").value,end:$("schedule-end").value,
      days:[...document.querySelectorAll("#weekdays input:checked")].map(input=>Number(input.value))}};
  try{await api("/api/preferences",settings);message("preferences-message",t("panel_sent"));dirty=false;hydrated=false;await refresh()}
  catch(error){message("preferences-message",error.status===401?t("panel_invalid_code"):t("panel_bad_settings"),true)}
  finally{button.disabled=false}
});
document.addEventListener("visibilitychange",()=>{if(document.hidden)clearTimeout(timer);else refresh()});
async function initialize(){
  /* У застосунку телефон відкликають на екрані прив'язки, а не виходом. */
  const phone=navigator.userAgent.includes("TwitchDropFarmRemote");$("setup").hidden=!phone;$("logout").hidden=phone;
  try{
    const meta=await api("/api/meta");labels=meta.labels;$("version").textContent="v"+meta.version;
    document.querySelectorAll("[data-i18n]").forEach(node=>node.textContent=t(node.dataset.i18n));
    $("switch-go").setAttribute("aria-label",t("panel_switch"));
    ["mon","tue","wed","thu","fri","sat","sun"].forEach((day,index)=>{const label=element("label"),input=document.createElement("input");input.type="checkbox";input.value=index;label.append(input,element("span",t("weekday_"+day)));$("weekdays").append(label)});
  }catch{$("login").hidden=false;message("login-error","Немає з’єднання / Connection unavailable",true);return}
  await refresh();
}
initialize();
