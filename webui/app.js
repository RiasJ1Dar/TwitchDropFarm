"use strict";
const $=id=>document.getElementById(id);
let labels={}, timer=null, busy=false, dirty=false, hydrated=false;
const t=key=>labels[key]||key;
async function api(path,body){
  const options={credentials:"same-origin",cache:"no-store"};
  if(body!==undefined){options.method="POST";options.headers={"Content-Type":"application/json"};options.body=JSON.stringify(body)}
  const response=await fetch(path,options);
  if(!response.ok){const error=new Error(String(response.status));error.status=response.status;throw error}
  return response.json();
}
function message(id,text,error=false){$(id).textContent=text;$(id).classList.toggle("error",error)}
function authenticated(yes){$("login").hidden=yes;$("app").hidden=!yes;$("logout").hidden=!yes;if(!yes){clearTimeout(timer);$("campaigns").replaceChildren();$("history").replaceChildren();$("log-list").replaceChildren();$("code").value=""}}
function element(tag,text,className=""){const node=document.createElement(tag);node.textContent=text;if(className)node.className=className;return node}
function date(value){const stamp=new Date(value);return Number.isNaN(stamp.valueOf())?"":stamp.toLocaleString()}
function progress(parent,minutes,required){const bar=document.createElement("progress");bar.max=Math.max(1,required);bar.value=Math.max(0,minutes);bar.setAttribute("aria-label",minutes+"/"+required);parent.append(bar)}
function inventory(data){
  const cards=[];
  for(const campaign of data.campaigns){
    const card=element("article","","card");card.append(element("h2",campaign.name),element("p",campaign.game,"muted"));
    for(const drop of campaign.drops){
      const row=element("div","","drop-row"+(drop.claimed?" claimed":""));
      const title=element("p","");title.append(element("span",drop.name),element("span",drop.minutes+"/"+drop.required,"numeric"));row.append(title);progress(row,drop.minutes,drop.required);card.append(row);
    }
    cards.push(card);
  }
  $("campaigns").replaceChildren(...cards);
  $("history").replaceChildren(...data.history.slice().reverse().map(row=>{const item=element("div",row.drop+(row.game?" · "+row.game:""));item.append(element("time",date(row.at)));return item}));
}
function preferences(value){
  if(dirty||hydrated)return;
  $("idle-enabled").checked=value.idle_enabled;$("idle-channels").value=value.idle_channels.join("\n");
  const schedule=value.farm_schedule;$("schedule-enabled").checked=schedule.enabled;$("schedule-start").value=schedule.start;$("schedule-end").value=schedule.end;
  document.querySelectorAll("#weekdays input").forEach(input=>input.checked=schedule.days.includes(Number(input.value)));hydrated=true;
}
function render(data){
  authenticated(true);document.body.classList.remove("stale");$("connection").hidden=true;
  $("channel-name").textContent=data.channel?data.channel.name:t("panel_no_channel");
  $("channel-game").textContent=data.channel?data.channel.game:"";$("stream-title").textContent=data.channel?data.channel.title:"";
  $("drop-name").textContent=data.idle?t("idle_progress"):data.drop?data.drop.name:"—";
  $("drop-minutes").textContent=data.drop?data.drop.minutes+"/"+data.drop.required:"";
  $("progress").max=data.drop?Math.max(1,data.drop.required):100;$("progress").value=data.drop?data.drop.minutes:0;
  $("status").textContent=data.status;$("badge").textContent=data.offline?t("panel_offline"):data.paused?t("pause"):data.idle?t("idle_title"):t("panel_online");
  $("badge").classList.toggle("paused",data.paused||data.offline);$("updated").textContent=t("panel_updated")+": "+date(data.at);
  $("pause").disabled=data.paused;$("resume").disabled=!data.paused;
  inventory(data);preferences(data.preferences);
  $("log-list").replaceChildren(...data.logs.slice().reverse().map(row=>{const item=element("div",row.text);item.append(element("time",date(row.at)));return item}));
}
async function refresh(){
  clearTimeout(timer);
  if(document.hidden)return;
  try{render(await api("/api/state"))}
  catch(error){if(error.status===401){authenticated(false);return}$("connection").textContent=t("panel_connection_lost");$("connection").hidden=false;document.body.classList.add("stale")}
  timer=setTimeout(refresh,3000);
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
document.querySelectorAll("[data-command]").forEach(button=>button.addEventListener("click",()=>command(button.dataset.command)));
$("switch-form").addEventListener("submit",event=>{event.preventDefault();if($("switch-channel").value.trim())command("switch",$("switch-channel").value.trim())});
document.querySelectorAll("[data-tab]").forEach(button=>button.addEventListener("click",()=>{
  document.querySelectorAll(".tab-page").forEach(page=>page.hidden=page.id!==button.dataset.tab);
  document.querySelectorAll("[data-tab]").forEach(tab=>tab.classList.toggle("selected",tab===button));
}));
$("preferences-form").addEventListener("input",()=>dirty=true);
$("preferences-form").addEventListener("submit",async event=>{
  event.preventDefault();const button=event.currentTarget.querySelector("button");button.disabled=true;
  const settings={idle_enabled:$("idle-enabled").checked,idle_channels:$("idle-channels").value.split(/[\s,;]+/).filter(Boolean),
    farm_schedule:{enabled:$("schedule-enabled").checked,start:$("schedule-start").value,end:$("schedule-end").value,
      days:[...document.querySelectorAll("#weekdays input:checked")].map(input=>Number(input.value))}};
  try{await api("/api/preferences",settings);message("preferences-message",t("panel_sent"));dirty=false;hydrated=false;await refresh()}
  catch(error){message("preferences-message",error.status===401?t("panel_invalid_code"):t("panel_bad_settings"),true)}
  finally{button.disabled=false}
});
document.addEventListener("visibilitychange",()=>{if(document.hidden)clearTimeout(timer);else refresh()});
async function initialize(){
  try{
    const meta=await api("/api/meta");labels=meta.labels;$("version").textContent="v"+meta.version;document.title="Twitch Drop Farm";
    document.querySelectorAll("[data-i18n]").forEach(node=>node.textContent=t(node.dataset.i18n));
    ["mon","tue","wed","thu","fri","sat","sun"].forEach((day,index)=>{const label=element("label","");const input=document.createElement("input");input.type="checkbox";input.value=index;label.append(input,element("span",t("weekday_"+day)));$("weekdays").append(label)});
    await refresh();
  }catch{message("login-error","Немає з’єднання / Connection unavailable",true)}
}
initialize();
