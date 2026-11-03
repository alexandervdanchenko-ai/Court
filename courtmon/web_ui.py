"""Страница веб-версии (одна страница, всё в ней): интерфейс для iPhone, данные — через /api/*."""

PAGE = r"""<!doctype html>
<html lang="ru"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#1C3F66">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="Суды">
<meta name="format-detection" content="telephone=no">
<link rel="manifest" href="/manifest.json">
<link rel="apple-touch-icon" href="/icon.png">
<title>Мониторинг судебных дел</title>
<style>
:root{--bg:#F2F3F7;--card:#FFFFFF;--ink:#14171C;--ink2:#4A5260;--mute:#7B8494;--line:#E3E6EC;--accent:#1C5180;
--accent-soft:#E6EEF7;--head:#1C3F66;--green:#1E7A46;--green-soft:#E3F3E9;--red:#C0392B;--red-soft:#FBE7E4;
--amber:#A15C00;--amber-soft:#FFF1D6;--violet:#6A3FA0;--chip:#EEF0F4;--shadow:0 1px 2px rgba(16,24,40,.06),0 1px 3px rgba(16,24,40,.08)}
@media (prefers-color-scheme:dark){:root{--bg:#0E1116;--card:#181C23;--ink:#ECEFF4;--ink2:#B9C0CC;--mute:#8A93A3;
--line:#2A303A;--accent:#7FB2EA;--accent-soft:#1D2A3A;--head:#131A24;--green:#5CC98A;--green-soft:#15281D;--red:#F07A6C;
--red-soft:#33191A;--amber:#F2B252;--amber-soft:#2E2414;--violet:#C3A3F0;--chip:#232933;--shadow:none}
.btn.p,.seg button.on{color:#0E1116}}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.45 -apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI",Roboto,Arial,sans-serif;-webkit-text-size-adjust:100%}
button,input,select,textarea{font:inherit;color:inherit}
a{color:var(--accent);text-decoration:none}
header.top{position:sticky;top:0;z-index:5;background:var(--head);color:#fff;padding:calc(10px + env(safe-area-inset-top)) 16px 10px;display:flex;align-items:center;gap:10px}
header.top h1{font-size:17px;font-weight:600;margin:0;flex:1;letter-spacing:-.01em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ib{background:rgba(255,255,255,.14);border:0;color:#fff;border-radius:9px;padding:6px 10px;font-size:14px;font-weight:500}
.dot{width:8px;height:8px;border-radius:50%;background:#9AA3B2;display:inline-block;flex:none}
.dot.ok{background:#56D68A}.dot.bad{background:#FF7B6B}.dot.run{background:#FFC53D;animation:pulse 1s infinite alternate}
@keyframes pulse{to{opacity:.35}}
main{padding:12px 12px calc(86px + env(safe-area-inset-bottom));max-width:820px;margin:0 auto}
nav.tabs{position:fixed;bottom:0;left:0;right:0;z-index:6;background:var(--card);border-top:1px solid var(--line);display:flex;padding-bottom:env(safe-area-inset-bottom)}
nav.tabs button{flex:1;background:none;border:0;color:var(--mute);padding:7px 2px 6px;font-size:11px;font-weight:500;position:relative}
nav.tabs svg{display:block;margin:0 auto 2px;width:24px;height:24px;stroke:currentColor;fill:none;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
nav.tabs button.on{color:var(--accent)}
.badge{position:absolute;top:2px;left:calc(50% + 7px);background:var(--red);color:#fff;border-radius:9px;font-size:10px;padding:0 5px;min-width:16px;line-height:16px;font-weight:600}
.sec{font-size:13px;font-weight:600;text-transform:uppercase;letter-spacing:.04em;color:var(--mute);margin:18px 4px 8px;display:flex;justify-content:space-between;align-items:center}
.sec a{text-transform:none;letter-spacing:0;font-weight:500}
.card{background:var(--card);border-radius:12px;box-shadow:var(--shadow);margin-bottom:10px;overflow:hidden}
.pad{padding:12px 14px}
.row{padding:11px 14px;border-top:1px solid var(--line);display:block;color:inherit}
.row:first-child{border-top:0}
.row.tap{cursor:pointer}.row.tap:active{background:var(--chip)}
.t{font-weight:600;letter-spacing:-.005em}
.s{font-size:14px;color:var(--ink2)}
.m{font-size:13px;color:var(--mute);display:flex;gap:6px 10px;flex-wrap:wrap;align-items:center;margin-top:2px}
.chip{display:inline-block;background:var(--chip);border-radius:999px;padding:1px 9px;font-size:12px;color:var(--ink2);font-weight:500}
.chip.red{background:var(--red-soft);color:var(--red)}.chip.green{background:var(--green-soft);color:var(--green)}
.chip.amber{background:var(--amber-soft);color:var(--amber)}.chip.blue{background:var(--accent-soft);color:var(--accent)}
.money{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.money .card{margin:0;padding:12px 14px}
.money b{display:block;font-size:22px;letter-spacing:-.02em;font-variant-numeric:tabular-nums;margin-top:2px}
.money span{font-size:12.5px;color:var(--mute);font-weight:500}
.stats{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
.bar{display:flex;gap:8px;align-items:center;margin-bottom:10px;flex-wrap:wrap}
.search{flex:1;min-width:160px;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:9px 12px;outline:none}
.search:focus,.in:focus{border-color:var(--accent)}
select.sel{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:8px 10px;max-width:100%}
.seg{display:flex;gap:6px;overflow-x:auto;padding:2px 0 8px;scrollbar-width:none;-webkit-overflow-scrolling:touch}
.seg::-webkit-scrollbar{display:none}
.seg button{flex:none;border:1px solid var(--line);background:var(--card);border-radius:999px;padding:6px 12px;font-size:14px;color:var(--ink2);font-weight:500}
.seg button.on{background:var(--accent);border-color:var(--accent);color:#fff}
.empty{color:var(--mute);text-align:center;padding:36px 10px;font-size:15px}
.err{color:var(--red)}
.ok{color:var(--green)}
.when{font-variant-numeric:tabular-nums;font-weight:600;white-space:nowrap}
.kv{display:grid;grid-template-columns:minmax(96px,34%) 1fr;gap:6px 12px;padding:12px 14px;font-size:15px}
.kv div:nth-child(odd){color:var(--mute);font-size:13.5px;padding-top:1px}
.kv div:nth-child(even){word-break:break-word}
.txt{white-space:pre-wrap;word-wrap:break-word}
.btn{border:1px solid var(--accent);background:transparent;color:var(--accent);border-radius:10px;padding:9px 14px;font-size:15px;font-weight:600}
.btn.p{background:var(--accent);color:#fff}
.btn.d{border-color:var(--red);color:var(--red)}
.btn.sm{padding:5px 10px;font-size:13.5px;border-radius:8px}
.btns{display:flex;gap:8px;flex-wrap:wrap;padding:12px 14px}
.in,textarea.in{width:100%;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 12px;outline:none}
textarea.in{min-height:110px;resize:vertical}
label.f{display:block;font-size:13px;color:var(--mute);margin:10px 0 4px;font-weight:500}
.sheet{position:fixed;inset:0;z-index:20;background:var(--bg);overflow-y:auto;-webkit-overflow-scrolling:touch;transform:translateX(100%);transition:transform .22s ease}
.sheet.open{transform:none}
.sheet header.top{background:var(--card);color:var(--ink);border-bottom:1px solid var(--line)}
.sheet header.top .ib{background:transparent;color:var(--accent);padding:6px 4px;font-size:16px}
.sheet .body{padding:12px 12px calc(40px + env(safe-area-inset-bottom));max-width:820px;margin:0 auto}
.modal{position:fixed;inset:0;z-index:40;background:rgba(10,14,20,.45);display:none;align-items:flex-end;justify-content:center}
.modal.open{display:flex}
.modal .box{background:var(--card);width:100%;max-width:620px;border-radius:16px 16px 0 0;padding:16px 16px calc(16px + env(safe-area-inset-bottom));max-height:88vh;overflow-y:auto}
.modal h3{margin:0 0 6px;font-size:17px}
.toast{position:fixed;left:50%;transform:translateX(-50%);bottom:calc(92px + env(safe-area-inset-bottom));z-index:60;background:#1F2733;color:#fff;padding:11px 16px;border-radius:12px;font-size:14.5px;max-width:92%;display:none;box-shadow:0 6px 24px rgba(0,0,0,.25)}
#login{max-width:360px;margin:16vh auto 0;padding:0 18px;text-align:center}
#login img{width:72px;height:72px;border-radius:16px;box-shadow:var(--shadow)}
#login h2{font-size:21px;margin:14px 0 4px}
.check{display:flex;gap:10px;align-items:flex-start}
.check input{width:22px;height:22px;margin:1px 0 0;flex:none;accent-color:var(--accent)}
.done .t,.done .s{text-decoration:line-through;color:var(--mute)}
.md h1,.md h2,.md h3{font-size:16px;margin:14px 0 6px}.md h1{font-size:18px}
.md p{margin:6px 0}.md ul{margin:4px 0;padding-left:20px}.md li{margin:2px 0}
table.t2{width:100%;border-collapse:collapse;font-size:14px}
table.t2 td,table.t2 th{padding:7px 6px;border-top:1px solid var(--line);text-align:left;vertical-align:top}
table.t2 th{color:var(--mute);font-weight:500;font-size:12.5px;border-top:0}
td.r,th.r{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.spin{display:inline-block;width:18px;height:18px;border:2px solid var(--line);border-top-color:var(--accent);border-radius:50%;animation:sp .8s linear infinite;vertical-align:middle}
@keyframes sp{to{transform:rotate(360deg)}}
.kind{font-size:11.5px;font-weight:600;color:var(--accent);text-transform:uppercase;letter-spacing:.03em}
</style></head>
<body>
<div id="login" style="display:none">
  <img src="/icon.png" alt="">
  <h2>Мониторинг судебных дел</h2>
  <div class="s">Веб-версия программы</div>
  <input id="pw" class="in" type="password" placeholder="Пароль" autocomplete="current-password" style="margin:18px 0 10px;text-align:center">
  <button class="btn p" style="width:100%" onclick="login()">Войти</button>
  <div id="lerr" class="err" style="margin-top:10px"></div>
  <div class="s" style="margin-top:22px;font-size:12px">{{CREDIT}}</div>
</div>
<div id="app" style="display:none">
  <header class="top"><span id="dot" class="dot"></span><h1 id="title">Сводка</h1>
    <button class="ib" id="hbtn" onclick="headAction()">Обновить</button></header>
  <main id="main"></main>
  <nav class="tabs" id="tabs"></nav>
</div>
<div id="sheets"></div>
<div class="modal" id="modal" onclick="if(event.target===this)closeModal()"><div class="box" id="mbox"></div></div>
<div class="toast" id="toast"></div>
<script>
"use strict";
const VERSION="{{VERSION}}";
const ICONS={
 home:'<path d="M3 11l9-7 9 7"/><path d="M5 10v10h14V10"/>',
 cases:'<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/><path d="M3 12h18"/>',
 journal:'<path d="M4 6h16M4 12h16M4 18h10"/>',
 cal:'<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
 more:'<circle cx="5" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="19" cy="12" r="1.3"/>'};
const TABS=[["home","Сводка"],["cases","Дела"],["journal","Журнал"],["cal","Сроки"],["more","Ещё"]];
let TAB="home", OV=null;
const ST={cases:{q:"",state:"active",group:""},journal:{days:3,q:"",hidden:null},dl:{days:60}};
try{const s=JSON.parse(localStorage.getItem("cmweb")||"{}");if(s.journal)Object.assign(ST.journal,s.journal);if(s.cases)Object.assign(ST.cases,s.cases)}catch(e){}
function saveST(){try{localStorage.setItem("cmweb",JSON.stringify({journal:ST.journal,cases:ST.cases}))}catch(e){}}

const $=s=>document.querySelector(s);
function esc(s){return String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))}
function toast(t,ms){const e=$("#toast");e.textContent=t;e.style.display="block";clearTimeout(e._t);e._t=setTimeout(()=>e.style.display="none",ms||3200)}
function rub(v){v=Number(v||0);return v.toLocaleString("ru-RU",{maximumFractionDigits:0})+" ₽"}
function dt(s){if(!s)return"";const m=String(s).match(/^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}:\d{2}))?/);if(!m)return esc(s);return m[3]+"."+m[2]+"."+m[1]+(m[4]?" "+m[4]:"")}
function dshort(s){const m=String(s||"").match(/^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}:\d{2}))?/);if(!m)return esc(s||"");return m[3]+"."+m[2]+(m[4]?" "+m[4]:"")}
const WD=["вс","пн","вт","ср","чт","пт","сб"];
function wday(s){const m=String(s||"").match(/^(\d{4})-(\d{2})-(\d{2})/);if(!m)return"";return WD[new Date(+m[1],m[2]-1,+m[3]).getDay()]}
function daysLeft(n){if(n==null)return"";if(n<0)return'<span class="chip red">просрочен '+(-n)+" дн.</span>";if(n===0)return'<span class="chip red">сегодня</span>';if(n<=3)return'<span class="chip amber">'+n+" дн.</span>";return'<span class="chip">'+n+" дн.</span>"}
function spin(){return'<div class="empty"><span class="spin"></span></div>'}

async function api(action,data){
  const r=await fetch("/api/"+action,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data||{}),credentials:"same-origin"});
  if(r.status===401){showLogin();throw new Error("auth")}
  let j={};try{j=await r.json()}catch(e){}
  if(!r.ok)throw new Error(j.error||("ошибка "+r.status));
  return j}
function fail(e){if(e.message!=="auth")toast(e.message||String(e),5000)}

/* ---------------- вход ---------------- */
function showLogin(){$("#app").style.display="none";$("#login").style.display="block";setTimeout(()=>$("#pw").focus(),50)}
async function login(){
  $("#lerr").textContent="";
  const r=await fetch("/login",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({password:$("#pw").value}),credentials:"same-origin"});
  const j=await r.json().catch(()=>({}));
  if(!r.ok){$("#lerr").textContent=j.error||"Ошибка входа";return}
  $("#pw").value="";start()}
$("#pw").addEventListener("keydown",e=>{if(e.key==="Enter")login()});
async function logout(){await fetch("/logout",{method:"POST",credentials:"same-origin"});closeAll();showLogin()}

/* ---------------- каркас ---------------- */
function drawTabs(){
  $("#tabs").innerHTML=TABS.map(([k,l])=>'<button class="'+(k===TAB?"on":"")+'" onclick="go(\''+k+'\')"><svg viewBox="0 0 24 24">'+ICONS[k]+"</svg>"+l+(k==="cal"&&OV&&OV.deadlines&&OV.deadlines.filter(d=>d.days_left<=3).length?'<span class="badge">'+OV.deadlines.filter(d=>d.days_left<=3).length+"</span>":"")+"</button>").join("")}
function go(t){TAB=t;drawTabs();$("#title").textContent=TABS.find(x=>x[0]===t)[1];window.scrollTo(0,0);render()}
function headAction(){render(true)}
function setDot(){const d=$("#dot");if(!OV){d.className="dot";return}d.className="dot "+(OV.checking?"run":OV.failed?"bad":"ok")}
async function render(force){
  const m=$("#main");
  if(TAB==="home")return renderHome(m,force);
  if(TAB==="cases")return renderCases(m);
  if(TAB==="journal")return renderJournal(m);
  if(TAB==="cal")return renderDeadlines(m);
  if(TAB==="more")return renderMore(m)}
async function start(){
  $("#login").style.display="none";$("#app").style.display="block";drawTabs();
  try{OV=await api("overview");setDot();drawTabs()}catch(e){if(e.message==="auth")return}
  render()}

/* ---------------- сводка ---------------- */
async function renderHome(m,force){
  if(!OV||force){m.innerHTML=spin();try{OV=await api("overview")}catch(e){return fail(e)}setDot();drawTabs()}
  const o=OV;let h="";
  h+='<div class="money"><div class="card"><span>Осталось получить</span><b>'+esc(o.money.remaining_text)+'</b></div><div class="card"><span>Заявлено к взысканию</span><b>'+esc(o.money.planned_text)+"</b></div></div>";
  h+='<div class="stats"><span class="chip blue">дел в работе: '+o.cases_live+"</span>"+(o.failed?'<span class="chip red">сбои проверки: '+o.failed+"</span>":"")+(o.checking?'<span class="chip amber">идёт проверка…</span>':"")+(o.last_checked?'<span class="chip">проверено: '+dt(o.last_checked)+"</span>":"")+"</div>";
  h+='<div class="btns" style="padding:12px 0 0"><button class="btn p" onclick="checkAll()">Проверить все дела</button><button class="btn" onclick="addCaseForm()">Добавить дело</button></div>';
  h+='<div class="sec">Заседания на 14 дней</div>';
  h+=o.hearings.length?'<div class="card">'+o.hearings.map(x=>'<div class="row tap" onclick="openCase('+x.case_id+')"><div class="m" style="margin:0"><span class="when">'+dt(x.when)+"</span><span>"+wday(x.when)+'</span></div><div class="t">'+esc(x.client||x.number||"")+'</div><div class="s">'+esc([x.number,x.court].filter(Boolean).join(" · "))+(x.opponent?"<br>"+esc(x.opponent):"")+"</div></div>").join("")+"</div>":'<div class="card"><div class="empty">Заседаний нет</div></div>';
  if(o.deadlines.length){h+='<div class="sec">Сроки <a onclick="go(\'cal\')">все</a></div><div class="card">'+o.deadlines.slice(0,8).map(x=>'<div class="row tap" onclick="openCase('+x.case_id+')"><div class="m" style="margin:0"><span class="when">'+dt(x.due_date)+"</span>"+daysLeft(x.days_left)+'</div><div class="t">'+esc(x.title)+'</div><div class="s">'+esc([x.client,x.number].filter(Boolean).join(" · "))+"</div></div>").join("")+"</div>"}
  if(o.recent.length){h+='<div class="sec">Последние изменения <a onclick="go(\'journal\')">журнал</a></div><div class="card">'+o.recent.map(chRow).join("")+"</div>"}
  if(o.money.cases.length){h+='<div class="sec">Суммы по делам</div><div class="card"><table class="t2"><tr><th style="padding-left:14px">Дело</th><th class="r">Осталось</th><th class="r" style="padding-right:14px">Заявлено</th></tr>'+o.money.cases.map(x=>'<tr onclick="openCase('+x.case_id+',\'sums\')"><td style="padding-left:14px">'+esc(x.client||x.number)+'</td><td class="r">'+(x.remaining?rub(x.remaining):"—")+'</td><td class="r" style="padding-right:14px">'+(x.planned?rub(x.planned):"—")+"</td></tr>").join("")+"</table></div>"}
  h+='<div class="m" style="justify-content:center;margin:18px 0">Версия программы '+esc(o.version)+" · данные на "+dt(o.now)+"</div>";
  m.innerHTML=h}
function chRow(x){return'<div class="row'+(x.case_id?" tap":"")+'"'+(x.case_id?' onclick="openCase('+x.case_id+')"':"")+'><div class="m" style="margin:0"><span class="kind">'+esc(x.kind||"")+"</span><span>"+dt(x.when)+'</span></div><div class="s" style="color:var(--ink)">'+esc(x.text)+"</div>"+(x.number||x.client?'<div class="m">'+esc([x.client,x.number].filter(Boolean).join(" · "))+"</div>":"")+"</div>"}
async function checkAll(){if(!confirm("Проверить все отслеживаемые дела сейчас?"))return;try{const r=await api("check",{});toast(r.note);OV.checking=true;setDot();pollCheck()}catch(e){fail(e)}}
function pollCheck(){clearTimeout(pollCheck._t);pollCheck._t=setTimeout(async()=>{try{OV=await api("overview");setDot();if(OV.checking)pollCheck();else{toast("Проверка дел завершена");if(TAB==="home")renderHome($("#main"))}}catch(e){}},15000)}

/* ---------------- дела ---------------- */
let CASES=null;
async function renderCases(m){
  const s=ST.cases;
  m.innerHTML='<div class="bar"><input class="search" id="cq" type="search" placeholder="Поиск: доверитель, номер, суд, стороны" value="'+esc(s.q)+'"></div><div class="seg" id="cst"></div><div id="clist">'+spin()+"</div>";
  $("#cq").addEventListener("input",e=>{s.q=e.target.value;saveST();clearTimeout(renderCases._t);renderCases._t=setTimeout(loadCases,300)});
  loadCases()}
async function loadCases(){
  const s=ST.cases;
  try{CASES=await api("cases",{query:s.q,state:s.state,group:s.group})}catch(e){return fail(e)}
  const sts=[["active","В работе"],["all","Все"]].concat(CASES.states.map(x=>[x,x]));
  let seg=sts.map(([k,l])=>'<button class="'+(s.state===k?"on":"")+'" onclick="ST.cases.state=\''+esc(k)+'\';saveST();loadCases()">'+esc(l)+"</button>").join("");
  if(CASES.groups.length)seg+='<select class="sel" onchange="ST.cases.group=this.value;saveST();loadCases()"><option value="">Все группы</option>'+CASES.groups.map(g=>'<option'+(g===s.group?" selected":"")+">"+esc(g)+"</option>").join("")+"</select>";
  $("#cst").innerHTML=seg;
  const L=CASES.cases;
  $("#clist").innerHTML='<div class="m" style="margin:0 4px 8px">Найдено: '+CASES.total+"</div>"+(L.length?'<div class="card">'+L.map(caseRow).join("")+"</div>":'<div class="card"><div class="empty">Дел не найдено</div></div>')}
function caseRow(c){
  const bad=c.check_status==="error"||c.check_status==="partial";
  return'<div class="row tap" onclick="openCase('+c.case_id+')"><div class="t">'+esc(c.client||"(доверитель не указан)")+(bad?' <span class="chip red">⚠ сбой</span>':"")+'</div><div class="s">'+esc([c.number,c.court].filter(Boolean).join(" · "))+'</div><div class="m">'+(c.state?'<span class="chip">'+esc(c.state)+"</span>":"")+(c.instance&&c.instance!=="Первая инстанция"?'<span class="chip blue">'+esc(c.instance)+"</span>":"")+(c.next_hearing?'<span class="chip amber">'+dt(c.next_hearing)+"</span>":"")+(c.opponent?"<span>"+esc(c.opponent)+"</span>":"")+(c.groups?c.groups.map(g=>'<span class="chip">'+esc(g)+"</span>").join(""):"")+"</div></div>"}

/* ---------------- окна (стек) ---------------- */
const STACK=[];
function sheet(title,html,opts){
  const el=document.createElement("div");el.className="sheet";
  el.innerHTML='<header class="top"><button class="ib" onclick="back()">‹ Назад</button><h1>'+esc(title)+"</h1>"+((opts&&opts.right)||"")+'</header><div class="body">'+html+"</div>";
  $("#sheets").appendChild(el);requestAnimationFrame(()=>el.classList.add("open"));
  STACK.push(el);history.pushState({s:STACK.length},"");return el.querySelector(".body")}
function back(){history.back()}
window.addEventListener("popstate",()=>{const el=STACK.pop();if(el){el.classList.remove("open");setTimeout(()=>el.remove(),250)}});
function closeAll(){while(STACK.length){STACK.pop().remove()}}
function modal(html){$("#mbox").innerHTML=html;$("#modal").classList.add("open");const f=$("#mbox").querySelector("input,textarea");if(f)setTimeout(()=>f.focus(),60)}
function closeModal(){$("#modal").classList.remove("open")}

/* ---------------- карточка дела ---------------- */
const CTABS=[["info","Сведения"],["events","Движение"],["deadlines","Сроки"],["acts","Акты"],["sums","Суммы"],["writs","Исп. листы"],["parties","Стороны"],["plan","План"],["files","Файлы"],["brief","Анализ"],["contacts","Телефоны"],["log","Журнал"]];
let CASE=null;
async function openCase(id,tab){
  const b=sheet("Дело",spin());
  try{CASE=await api("case",{id:id})}catch(e){b.innerHTML='<div class="empty err">'+esc(e.message)+"</div>";return}
  b.parentNode.querySelector("h1").textContent=CASE.number||"Дело";
  b.innerHTML='<div class="pad" style="padding:4px 4px 10px"><div class="t" style="font-size:19px">'+esc(CASE.client||"(доверитель не указан)")+'</div><div class="s">'+esc([CASE.court,CASE.instance].filter(Boolean).join(" · "))+'</div></div><div class="seg" id="ctabs"></div><div id="cbody"></div>';
  b._tab=tab||"info";drawCaseTab(b)}
function drawCaseTab(b){
  b.querySelector("#ctabs").innerHTML=CTABS.map(([k,l])=>'<button class="'+(b._tab===k?"on":"")+'" data-k="'+k+'">'+l+"</button>").join("");
  b.querySelectorAll("#ctabs button").forEach(x=>x.onclick=()=>{b._tab=x.dataset.k;drawCaseTab(b)});
  const on=b.querySelector("#ctabs .on");if(on)on.scrollIntoView({inline:"center",block:"nearest"});
  const cb=b.querySelector("#cbody");const f=CT[b._tab];cb.innerHTML=spin();f(cb,CASE)}
function reloadCase(tab){const b=STACK[STACK.length-1].querySelector(".body");api("case",{id:CASE.case_id}).then(c=>{CASE=c;b._tab=tab||b._tab;drawCaseTab(b)}).catch(fail)}
function kv(pairs){return'<div class="kv">'+pairs.filter(p=>p[1]!=null&&p[1]!=="").map(p=>"<div>"+esc(p[0])+"</div><div>"+(p[2]?p[1]:esc(p[1]))+"</div>").join("")+"</div>"}
const CT={
 info(cb,c){
  let h='<div class="card">'+kv([["Номер",c.number],["УИД",c.uid],["Суд",c.court],["Инстанция",c.instance],["Вид дела",c.category],["Состояние",c.state],["Статус",c.status],["Судья",c.judge],["Доверитель",c.client],["Ответчик",c.opponent],["Стороны",c.parties],["Заседание",c.next_hearing?dt(c.next_hearing):""],["Результат",c.result],["Решение",c.decision_date],["Поступило",c.entry_date],["1-я инстанция",[c.first_instance_number,c.first_instance_court].filter(Boolean).join(", ")],["Группы",(c.groups||[]).join(", ")],["Отслеживается",c.monitored?"да":"нет"],["Проверено",c.last_checked?dt(c.last_checked):""],["Ошибка проверки",c.check_error]])+"</div>";
  if(c.sums_summary&&c.sums_summary.totals)h+='<div class="card row tap" onclick="caseTab(\'sums\')"><div class="m" style="margin:0">Суммы по делу</div><div class="t">Всего: '+esc(c.sums_summary.totals["Всего"])+" ₽</div></div>";
  if(c.writs&&c.writs.state)h+='<div class="card row tap" onclick="caseTab(\'writs\')"><div class="m" style="margin:0">Исполнительный лист</div><div class="t">'+esc(c.writs.state)+'</div><div class="s">'+esc(c.writs.detail||"")+"</div></div>";
  if(c.chain&&c.chain.length>1)h+='<div class="sec">Цепочка инстанций</div><div class="card">'+c.chain.map(x=>'<div class="row'+(x.case_id!==c.case_id?" tap":"")+'"'+(x.case_id!==c.case_id?' onclick="openCase('+x.case_id+')"':"")+'><div class="t">'+esc(x.instance||"")+(x.case_id===c.case_id?' <span class="chip blue">это дело</span>':"")+'</div><div class="s">'+esc([x.number,x.court,x.state].filter(Boolean).join(" · "))+"</div></div>").join("")+"</div>";
  if(c.notes)h+='<div class="sec">Примечания</div><div class="card pad txt">'+esc(c.notes)+"</div>";
  if(c.gas_appeals)h+='<div class="sec">Обращения ГАС «Правосудие»</div><div class="card">'+c.gas_appeals.map(x=>'<div class="row"><div class="t">'+esc(x.number)+" · "+esc(x.date||"")+'</div><div class="s">'+esc([x.kind,x.status].filter(Boolean).join(" · "))+"</div></div>").join("")+"</div>";
  if(c.mos_lk)h+='<div class="sec">Личный кабинет mos-gorsud.ru</div><div class="card">'+c.mos_lk.map(x=>'<div class="row"><div class="t">'+esc(x.kind)+" № "+esc(x.number)+'</div><div class="s">'+esc([x.filed,x.status].filter(Boolean).join(" · "))+"</div></div>").join("")+"</div>";
  h+='<div class="card"><div class="btns"><button class="btn p" onclick="checkCase()">Проверить</button>'+(c.url?'<a class="btn" href="'+esc(c.url)+'" target="_blank" rel="noopener">Сайт суда</a>':"")+'<button class="btn" onclick="editCase()">Изменить</button><button class="btn" onclick="noteForm()">Примечание</button><button class="btn" onclick="groupsForm()">Группы</button><button class="btn d" onclick="deleteCase()">Удалить</button></div></div>';
  cb.innerHTML=h},
 events(cb,c){
  const ev=(c.events||[]).slice().reverse();
  cb.innerHTML=(c.events_note?'<div class="m" style="margin:0 4px 8px">'+esc(c.events_note)+"</div>":"")+(ev.length?'<div class="card">'+ev.map(e=>'<div class="row"><div class="m" style="margin:0"><span class="when">'+esc(e.date||"")+(e.time?" "+esc(e.time):"")+"</span>"+(e.place?"<span>"+esc(e.place)+"</span>":"")+'</div><div class="t" style="font-weight:500">'+esc(e.name||"")+"</div>"+(e.result?'<div class="s">'+esc(e.result)+"</div>":"")+"</div>").join("")+"</div>":'<div class="card"><div class="empty">Событий нет</div></div>')},
 deadlines(cb,c){
  const L=c.deadlines||[];
  cb.innerHTML=(L.length?'<div class="card">'+L.map(d=>'<div class="row'+(d.done?" done":"")+'"><label class="check"><input type="checkbox"'+(d.done?" checked":"")+' onchange="dlDone('+d.deadline_id+',this.checked)"><span><div class="t">'+esc(d.title)+'</div><div class="s">до '+dt(d.due_date)+(d.basis?" · "+esc(d.basis):"")+"</div>"+(d.note?'<div class="m">'+esc(d.note)+"</div>":"")+"</span></label></div>").join("")+"</div>":'<div class="card"><div class="empty">Сроков нет</div></div>')+'<div class="btns" style="padding:4px 0"><button class="btn" onclick="deadlineForm()">Добавить срок</button></div>'},
 acts(cb,c){
  const L=c.acts||[];
  cb.innerHTML=L.length?'<div class="card">'+L.map(a=>'<div class="row"><div class="t" style="font-weight:500">'+esc(a.name||"Судебный акт")+'</div><div class="m">'+(a.detected_at?"<span>"+dt(a.detected_at)+"</span>":"")+(a.file?'<a href="/act?id='+a.act_id+'" target="_blank">Открыть файл</a><a onclick="readAct('+a.act_id+')">Текст</a>':"")+(a.url?'<a href="'+esc(a.url)+'" target="_blank" rel="noopener">На сайте суда</a>':"")+"</div></div>").join("")+"</div>":'<div class="card"><div class="empty">Судебных актов нет</div></div>'},
 async sums(cb,c){
  let s;try{s=await api("case_sums",{id:c.case_id})}catch(e){cb.innerHTML='<div class="empty err">'+esc(e.message)+"</div>";return}
  let h="";
  if(s.rows&&s.rows.length){h+='<div class="card"><table class="t2"><tr><th style="padding-left:14px">Требование</th><th class="r" style="padding-right:14px">Сумма, ₽</th></tr>'+s.rows.map(r=>'<tr><td style="padding-left:14px">'+esc(r.title||r.kind||"")+'<div class="m">'+esc([r.status,r.period_from&&r.period_to?r.period_from+" – "+r.period_to:"",r.basis].filter(Boolean).join(" · "))+'</div></td><td class="r" style="padding-right:14px">'+esc(r.amount_today||r.amount||"")+"</td></tr>").join("")+"</table></div>";
   const t=s.totals||{};h+='<div class="card">'+kv([["Итого имущественные",(t["Итого имущественные требования"]||"")+" ₽"],["Всего",(t["Всего"]||"")+" ₽"],["Расчёт на",s.totals_date],["Дата расчёта",s.calc_date],["Источник",s.source]])+"</div>";
   if(s.totals_by_status){h+='<div class="sec">По статусам</div><div class="card">'+kv(Object.entries(s.totals_by_status).map(([k,v])=>[k,v["Всего"]+" ₽"]))+"</div>"}
  }else h+='<div class="card"><div class="empty">Суммы по делу не внесены</div></div>';
  h+='<div class="sec">Получено</div>';
  if(s.received&&s.received.length){h+='<div class="card">'+s.received.map(r=>'<div class="row"><div class="t">'+esc(r.amount)+' ₽ <span class="m" style="display:inline">'+esc(r.date||"")+'</span></div><div class="s">'+esc([r.way,r.document,r.note].filter(Boolean).join(" · "))+'</div><div class="m"><a onclick="delReceipt('+r.receipt_id+')" class="err">Удалить</a></div></div>').join("")+"</div>";
   if(s.received_totals)h+='<div class="card">'+kv([["Осталось получить",s.received_totals["Осталось получить"]+" ₽"]])+"</div>"}
  h+='<div class="btns" style="padding:4px 0"><button class="btn" onclick="receiptForm()">Внести получение</button></div>';
  cb.innerHTML=h},
 writs(cb,c){
  const w=c.writs||{};let h="";
  h+='<div class="card">'+kv([["Состояние",w.state||"—"],["Подробно",w.detail],["Вступил в силу",w.entered_into_force],["Немедленное исполнение",w.immediate_execution?"да":""],["Документ",w.template]])+"</div>";
  const R=w.records||[];
  h+=R.length?'<div class="card">'+R.map(r=>'<div class="row"><div class="t">'+esc(r.kind||"")+(r.number?" · № "+esc(r.number):"")+'</div><div class="s">'+esc([r.requested?"запрошен "+r.requested:"",r.way,r.ref,r.issued?"выдан "+r.issued:"",r.recipient,r.sent?"направлен "+r.sent:"",r.received?"получен "+r.received:""].filter(Boolean).join(" · "))+"</div>"+(r.note?'<div class="m">'+esc(r.note)+"</div>":"")+'<div class="m"><a onclick="writForm('+r.writ_id+')">Изменить</a></div></div>').join("")+"</div>":"";
  h+='<div class="btns" style="padding:4px 0"><button class="btn" onclick="writForm()">Добавить запись</button></div>';
  cb.innerHTML=h},
 async parties(cb,c){
  let r;try{r=await api("case_parties",{id:c.case_id})}catch(e){cb.innerHTML='<div class="empty err">'+esc(e.message)+"</div>";return}
  const P=r.parties||[];
  cb.innerHTML=P.length?P.map(p=>{const skip=new Set(["party_id","name","missing_required","problems","role","is_client","source","kind","id"]);
   return'<div class="card"><div class="pad" style="padding-bottom:0"><div class="t">'+esc(p.name||"")+(p.is_client?' <span class="chip blue">доверитель</span>':"")+'</div><div class="s">'+esc(p.role||"")+"</div></div>"+kv(Object.entries(p).filter(([k,v])=>!skip.has(k)&&v!==null&&v!=="").map(([k,v])=>[PF[k]||k,String(v)]))+(p.missing_required?'<div class="pad m" style="padding-top:0">Не хватает: '+esc(p.missing_required.join(", "))+"</div>":"")+"</div>"}).join(""):'<div class="card"><div class="empty">Сведения о сторонах не внесены</div></div>'},
 plan(cb,c){
  const L=c.hearing_plan||[];
  cb.innerHTML=(L.length?'<div class="card">'+L.map(p=>'<div class="row'+(p.done?" done":"")+'"><label class="check"><input type="checkbox"'+(p.done?" checked":"")+' onchange="planDone('+(p.item_id||p.id)+',this.checked)"><span><div class="t" style="font-weight:500">'+esc(p.text)+'</div><div class="m">'+esc([p.kind,p.due?"до "+p.due:"",p.hearing?"к заседанию "+p.hearing:""].filter(Boolean).join(" · "))+"</div></span></label></div>").join("")+"</div>":'<div class="card"><div class="empty">План к заседанию не составлен</div></div>')+'<div class="btns" style="padding:4px 0"><button class="btn" onclick="planForm()">Добавить пункт</button></div>'},
 async files(cb,c){
  let r;try{r=await api("case_files",{id:c.case_id})}catch(e){cb.innerHTML='<div class="empty err">'+esc(e.message)+"</div>";return}
  if(r.error){cb.innerHTML='<div class="card"><div class="empty">'+esc(r.error)+"</div></div>";return}
  const F=r.files||[];
  cb.innerHTML='<div class="bar"><input class="search" id="fq" type="search" placeholder="Фильтр по имени файла"><button class="btn sm" onclick="searchFiles('+c.case_id+')">Поиск по тексту</button></div><div class="m" style="margin:0 4px 8px">Файлов: '+F.length+'</div><div class="card" id="flist"></div>';
  const draw=q=>{q=(q||"").toLowerCase();const L=F.filter(f=>!q||f.name.toLowerCase().includes(q)).slice(0,400);
   cb.querySelector("#flist").innerHTML=L.length?L.map(f=>'<div class="row"><a href="/file?p='+encodeURIComponent(f.path)+'" target="_blank" class="t" style="font-weight:500;color:var(--ink);word-break:break-word">'+esc(f.name)+'</a><div class="m"><span>'+esc(f.modified)+"</span><span>"+size(f.size)+'</span><a onclick="readFile(\''+encodeURIComponent(f.path)+'\')">Текст</a><a href="/file?p='+encodeURIComponent(f.path)+'&dl=1">Скачать</a></div></div>').join(""):'<div class="empty">Нет файлов</div>'};
  draw("");cb.querySelector("#fq").addEventListener("input",e=>draw(e.target.value))},
 async brief(cb,c){
  let r;try{r=await api("case_brief",{id:c.case_id})}catch(e){cb.innerHTML='<div class="empty err">'+esc(e.message)+"</div>";return}
  cb.innerHTML=r.brief?'<div class="m" style="margin:0 4px 8px">«Анализ дела» · обновлён '+dt(r.modified)+'</div><div class="card pad md">'+md(r.brief)+"</div>":'<div class="card"><div class="empty">'+esc(r.note||"Сводки нет")+"</div></div>"},
 async contacts(cb,c){
  let r;try{r=await api("case_contacts",{id:c.case_id})}catch(e){cb.innerHTML='<div class="card"><div class="empty">'+esc(e.message)+"</div></div>";return}
  cb.innerHTML=contactsHtml(r)},
 log(cb,c){const L=c.changes||[];cb.innerHTML=L.length?'<div class="card">'+L.map(chRow).join("")+"</div>":'<div class="card"><div class="empty">Изменений нет</div></div>'}
};
const PF={last_name:"Фамилия",first_name:"Имя",middle_name:"Отчество",org_name:"Наименование",birth_date:"Дата рождения",birth_place:"Место рождения",address_reg:"Адрес регистрации",address_live:"Адрес проживания",address:"Адрес",inn:"ИНН",ogrn:"ОГРН",snils:"СНИЛС",passport:"Паспорт",phone:"Телефон",email:"Эл. почта",kpp:"КПП",note:"Примечание",legal_address:"Юридический адрес"};
function caseTab(t){const b=STACK[STACK.length-1].querySelector(".body");b._tab=t;drawCaseTab(b)}
function size(n){n=+n||0;if(n<1024)return n+" Б";if(n<1048576)return Math.round(n/1024)+" КБ";return(n/1048576).toFixed(1)+" МБ"}
function telLinks(s){return esc(s).replace(/(\+?[78][\s\-(]*\d{3}[\s\-)]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2})/g,m=>'<a href="tel:'+m.replace(/[^\d+]/g,"")+'">'+m+"</a>")}
function contactsHtml(r){
  let h='<div class="card">'+kv([["Суд",r.court],["Адрес",r.address],["Телефоны",r.phones?telLinks(Array.isArray(r.phones)?r.phones.join(", "):r.phones):"",1],["Эл. почта",r.email],["Сайт",r.site?'<a href="'+esc(r.site)+'" target="_blank" rel="noopener">'+esc(r.site)+"</a>":"",1],["Судья",r.judge],["Обновлено",r.updated]])+"</div>";
  if(r.judge_staff&&r.judge_staff.length)h+='<div class="sec">Судья и аппарат</div><div class="card">'+r.judge_staff.map(e=>'<div class="row s" style="color:var(--ink)">'+telLinks(e)+"</div>").join("")+"</div>";
  if(r.entries&&r.entries.length)h+='<div class="sec">Справочник</div><div class="card">'+r.entries.map(e=>'<div class="row s" style="color:var(--ink)">'+telLinks(e)+"</div>").join("")+"</div>";
  if(r.note)h+='<div class="m" style="margin:8px 4px">'+esc(r.note)+"</div>";
  return h}
function md(t){
  const lines=String(t).split(/\r?\n/);let h="",ul=false;
  const inl=s=>esc(s).replace(/\*\*(.+?)\*\*/g,"<b>$1</b>").replace(/(^|\s)\*(.+?)\*(?=\s|$)/g,"$1<i>$2</i>");
  for(const ln of lines){
    const m=ln.match(/^(#{1,4})\s+(.*)/),li=ln.match(/^\s*(?:[-*•]|\d+[.)])\s+(.*)/);
    if(li){if(!ul){h+="<ul>";ul=true}h+="<li>"+inl(li[1])+"</li>";continue}
    if(ul){h+="</ul>";ul=false}
    if(m)h+="<h"+Math.min(3,m[1].length)+">"+inl(m[2])+"</h"+Math.min(3,m[1].length)+">";
    else if(ln.trim())h+="<p>"+inl(ln)+"</p>"}
  if(ul)h+="</ul>";return h}
async function readAct(id){const b=sheet("Судебный акт",spin());try{const r=await api("read_act",{act_id:id});b.innerHTML='<div class="m" style="margin:0 4px 8px">'+esc(r.name||"")+'</div><div class="card pad txt">'+esc(r.text)+"</div>"}catch(e){b.innerHTML='<div class="empty err">'+esc(e.message)+"</div>"}}
async function readFile(p){p=decodeURIComponent(p);const b=sheet(p.split(/[\\/]/).pop(),spin());try{const r=await api("read_file",{path:p});b.innerHTML='<div class="btns" style="padding:0 0 10px"><a class="btn sm" href="/file?p='+encodeURIComponent(p)+'" target="_blank">Открыть файл</a></div><div class="card pad txt">'+esc(r.text)+"</div>"}catch(e){b.innerHTML='<div class="empty err">'+esc(e.message)+"</div>"}}

/* ---------------- действия по делу ---------------- */
async function checkCase(){try{const r=await api("check",{case_id:CASE.case_id});toast(r.note);if(OV){OV.checking=true;setDot()}pollCheck()}catch(e){fail(e)}}
function noteForm(){modal('<h3>Примечание</h3><div class="s">Добавится к примечаниям дела с сегодняшней датой.</div><textarea class="in" id="ntext" style="margin-top:10px"></textarea><div class="btns" style="padding:12px 0 0"><button class="btn p" onclick="saveNote()">Сохранить</button><button class="btn" onclick="closeModal()">Отмена</button></div>')}
async function saveNote(){try{await api("add_note",{id:CASE.case_id,text:$("#ntext").value});closeModal();toast("Примечание добавлено");reloadCase("info")}catch(e){fail(e)}}
function editCase(){
  const v=CASE.values||{},E=CASE.editable||{};
  const sel=(k,opts)=>'<select class="in" id="e_'+k+'"><option value=""></option>'+opts.map(o=>'<option'+(o===v[k]?" selected":"")+">"+esc(o)+"</option>").join("")+"</select>";
  const nh=v.next_hearing?String(v.next_hearing).replace(" ","T").slice(0,16):"";
  let h="<h3>Изменить карточку</h3>";
  for(const k of ["client","opponent","status","judge","parties"])h+='<label class="f">'+esc(E[k]||k)+'</label><input class="in" id="e_'+k+'" value="'+esc(v[k]||"")+'">';
  h+='<label class="f">'+esc(E.state)+"</label>"+sel("state",CASE.states)+'<label class="f">'+esc(E.instance)+"</label>"+sel("instance",CASE.instances)+'<label class="f">'+esc(E.category)+"</label>"+sel("category",CASE.categories);
  h+='<label class="f">'+esc(E.next_hearing)+'</label><input class="in" type="datetime-local" id="e_next_hearing" value="'+esc(nh)+'">';
  h+='<label class="f">'+esc(E.number)+'</label><input class="in" id="e_number" value="'+esc(v.number||"")+'"><label class="f">'+esc(E.uid)+'</label><input class="in" id="e_uid" value="'+esc(v.uid||"")+'"><label class="f">'+esc(E.url)+'</label><input class="in" id="e_url" value="'+esc(v.url||"")+'">';
  h+='<label class="f">'+esc(E.notes)+'</label><textarea class="in" id="e_notes">'+esc(v.notes||"")+"</textarea>";
  h+='<label class="check" style="margin-top:12px"><input type="checkbox" id="e_monitored"'+(v.monitored?" checked":"")+"><span>Отслеживать (проверять на сайте суда)</span></label>";
  h+='<div class="btns" style="padding:14px 0 0"><button class="btn p" onclick="saveCase()">Сохранить</button><button class="btn" onclick="closeModal()">Отмена</button></div>';
  modal(h)}
async function saveCase(){
  const v=CASE.values||{},f={};
  for(const k of ["client","opponent","status","judge","parties","state","instance","category","number","uid","url","notes"]){const el=$("#e_"+k);if(el&&(el.value||"")!==(v[k]||""))f[k]=el.value}
  const nh=$("#e_next_hearing").value.replace("T"," ");if(nh!==(v.next_hearing||"").slice(0,16))f.next_hearing=nh;
  const mon=$("#e_monitored").checked;if(mon!==!!v.monitored)f.monitored=mon?1:0;
  if(!Object.keys(f).length){closeModal();return}
  try{await api("update_case",{id:CASE.case_id,fields:f});closeModal();toast("Карточка изменена");reloadCase("info")}catch(e){fail(e)}}
function groupsForm(){
  const mine=new Set(CASE.groups||[]);
  modal("<h3>Группы дела</h3>"+(CASE.all_groups.length?CASE.all_groups.map(g=>'<label class="check" style="margin:10px 0"><input type="checkbox" class="grp" value="'+esc(g)+'"'+(mine.has(g)?" checked":"")+"><span>"+esc(g)+"</span></label>").join(""):'<div class="s">Групп пока нет.</div>')+'<label class="f">Новая группа</label><input class="in" id="gnew"><div class="btns" style="padding:14px 0 0"><button class="btn p" onclick="saveGroups()">Сохранить</button><button class="btn" onclick="closeModal()">Отмена</button></div>')}
async function saveGroups(){
  const mine=new Set(CASE.groups||[]),add=[],remove=[];
  document.querySelectorAll(".grp").forEach(x=>{if(x.checked&&!mine.has(x.value))add.push(x.value);if(!x.checked&&mine.has(x.value))remove.push(x.value)});
  const n=$("#gnew").value.trim();if(n)add.push(n);
  try{await api("set_groups",{id:CASE.case_id,add:add,remove:remove});closeModal();toast("Группы изменены");reloadCase("info")}catch(e){fail(e)}}
async function deleteCase(){if(!confirm("Удалить дело "+(CASE.number||"")+" из реестра? Файлы в папке дела не удаляются. Удалённое дело не будет добавлено повторно автоматически."))return;
  try{await api("delete_case",{id:CASE.case_id,confirm:true});toast("Дело удалено");back();if(TAB==="cases")loadCases()}catch(e){fail(e)}}
function deadlineForm(){modal('<h3>Новый процессуальный срок</h3><label class="f">Что сделать</label><input class="in" id="dtitle" placeholder="например, подать апелляционную жалобу"><label class="f">Последний день срока</label><input class="in" type="date" id="ddue"><label class="f">Основание (необязательно)</label><input class="in" id="dbasis"><div class="btns" style="padding:14px 0 0"><button class="btn p" onclick="saveDeadline()">Добавить</button><button class="btn" onclick="closeModal()">Отмена</button></div>')}
async function saveDeadline(){try{await api("add_deadline",{id:CASE.case_id,title:$("#dtitle").value,due_date:$("#ddue").value,basis:$("#dbasis").value});closeModal();toast("Срок добавлен");reloadCase("deadlines")}catch(e){fail(e)}}
async function dlDone(id,on){try{await api("deadline_done",{deadline_id:id,done:on});toast(on?"Срок отмечен выполненным":"Отметка снята");if(STACK.length&&CASE)reloadCase("deadlines");else renderDeadlines($("#main"))}catch(e){fail(e)}}
async function planDone(id,on){try{await api("plan_item",{item_id:id,done:on});if(CASE&&STACK.length)reloadCase("plan")}catch(e){fail(e)}}
function planForm(){modal('<h3>Пункт плана к заседанию</h3><textarea class="in" id="ptext" placeholder="что подготовить"></textarea><label class="f">Срок (необязательно)</label><input class="in" type="date" id="pdue"><div class="btns" style="padding:14px 0 0"><button class="btn p" onclick="savePlan()">Добавить</button><button class="btn" onclick="closeModal()">Отмена</button></div>')}
async function savePlan(){try{await api("add_plan_item",{id:CASE.case_id,text:$("#ptext").value,due:$("#pdue").value});closeModal();reloadCase("plan")}catch(e){fail(e)}}
function receiptForm(){const t=new Date().toISOString().slice(0,10);modal('<h3>Получено по делу</h3><label class="f">Сумма, ₽</label><input class="in" id="ramt" inputmode="decimal" placeholder="например, 75000"><label class="f">Дата</label><input class="in" type="date" id="rdate" value="'+t+'"><label class="f">Способ (необязательно)</label><input class="in" id="rway" placeholder="банк, приставы, добровольно"><label class="f">Примечание</label><input class="in" id="rnote"><div class="btns" style="padding:14px 0 0"><button class="btn p" onclick="saveReceipt()">Внести</button><button class="btn" onclick="closeModal()">Отмена</button></div>')}
async function saveReceipt(){try{await api("add_receipt",{id:CASE.case_id,amount:$("#ramt").value,date:$("#rdate").value,way:$("#rway").value,note:$("#rnote").value});closeModal();toast("Получение внесено");reloadCase("sums")}catch(e){fail(e)}}
async function delReceipt(id){if(!confirm("Удалить запись о получении?"))return;try{await api("delete_receipt",{id:CASE.case_id,receipt_id:id});reloadCase("sums")}catch(e){fail(e)}}
function writForm(wid){
  const r=wid?(CASE.writs.records||[]).find(x=>x.writ_id===wid)||{}:{};
  const f=(k,l,t)=>'<label class="f">'+l+'</label><input class="in" id="w_'+k+'"'+(t?' type="'+t+'"':"")+' value="'+esc(r[k==="number_writ"?"number":k==="request_way"?"way":k==="request_ref"?"ref":k]||"")+'">';
  modal("<h3>"+(wid?"Исполнительный лист":"Новая запись об исполнительном листе")+"</h3>"+(wid?"":'<label class="f">Вид</label><select class="in" id="w_kind"><option value="main">взыскателю</option><option value="duty">госпошлина (в бюджет)</option><option value="other">иное</option></select>')+f("requested","Запрошен (дата)")+f("request_way","Способ запроса")+f("request_ref","Номер / ссылка запроса")+f("issued","Выдан (дата)")+f("number_writ","Номер листа")+f("recipient","Кому выдан")+f("sent","Направлен (дата)")+f("received","Получен (дата)")+f("note","Примечание")+'<div class="btns" style="padding:14px 0 0"><button class="btn p" onclick="saveWrit('+(wid||0)+')">Сохранить</button>'+(wid?'<button class="btn d" onclick="saveWrit('+wid+',true)">Удалить</button>':"")+'<button class="btn" onclick="closeModal()">Отмена</button></div>')}
async function saveWrit(wid,del){
  const a={};if(wid)a.writ_id=wid;else{a.case_id=CASE.case_id;a.kind=$("#w_kind").value}
  if(del){if(!confirm("Удалить запись?"))return;a.delete=true}
  else for(const k of ["requested","request_way","request_ref","issued","number_writ","recipient","sent","received","note"])a[k]=$("#w_"+k).value;
  try{await api("set_writ",a);closeModal();reloadCase("writs")}catch(e){fail(e)}}

/* ---------------- журнал ---------------- */
async function renderJournal(m){
  const s=ST.journal;
  m.innerHTML='<div class="bar"><input class="search" id="jq" type="search" placeholder="Поиск в журнале" value="'+esc(s.q)+'"><button class="btn sm" onclick="kindsForm()">Виды</button></div><div class="seg" id="jdays"></div><div id="jlist">'+spin()+"</div>";
  $("#jq").addEventListener("input",e=>{s.q=e.target.value;saveST();clearTimeout(renderJournal._t);renderJournal._t=setTimeout(loadJournal,300)});
  $("#jdays").innerHTML=[[1,"Сутки"],[3,"3 дня"],[7,"Неделя"],[30,"Месяц"],[90,"3 месяца"]].map(([d,l])=>'<button class="'+(s.days===d?"on":"")+'" onclick="ST.journal.days='+d+';saveST();renderJournal($(\'#main\'))">'+l+"</button>").join("");
  loadJournal()}
let JR=null;
async function loadJournal(){
  const s=ST.journal;
  try{JR=await api("changes",{days:s.days,query:s.q,hidden:s.hidden})}catch(e){return fail(e)}
  const n=(JR.hidden||[]).length;
  $("#jlist").innerHTML='<div class="m" style="margin:0 4px 8px">Записей: '+JR.total+(n?" · скрыто видов: "+n:"")+"</div>"+(JR.items.length?'<div class="card">'+JR.items.map(chRow).join("")+"</div>":'<div class="card"><div class="empty">Изменений нет</div></div>')}
function kindsForm(){
  const hid=new Set(JR?JR.hidden:[]);const K=JR?JR.kinds:[];
  modal('<h3>Виды изменений</h3><div class="s">Отмеченные виды показываются в журнале.</div><div class="btns" style="padding:8px 0"><button class="btn sm" onclick="document.querySelectorAll(\'.kd\').forEach(x=>x.checked=true)">Все</button><button class="btn sm" onclick="document.querySelectorAll(\'.kd\').forEach(x=>x.checked=false)">Ничего</button><button class="btn sm" onclick="kindsHearing()">Только заседания</button><button class="btn sm" onclick="kindsDefault()">По умолчанию</button></div>'+K.map(k=>'<label class="check" style="margin:9px 0"><input type="checkbox" class="kd" value="'+esc(k)+'"'+(hid.has(k)?"":" checked")+"><span>"+esc(k)+"</span></label>").join("")+'<div class="btns" style="padding:14px 0 0"><button class="btn p" onclick="saveKinds()">Применить</button><button class="btn" onclick="closeModal()">Отмена</button></div>')}
function kindsHearing(){document.querySelectorAll(".kd").forEach(x=>x.checked=["Назначено заседание","Дата заседания"].includes(x.value))}
function kindsDefault(){const d=new Set(JR.hidden_default);document.querySelectorAll(".kd").forEach(x=>x.checked=!d.has(x.value))}
function saveKinds(){const h=[];document.querySelectorAll(".kd").forEach(x=>{if(!x.checked)h.push(x.value)});ST.journal.hidden=h;saveST();closeModal();loadJournal()}

/* ---------------- сроки ---------------- */
async function renderDeadlines(m){
  m.innerHTML='<div class="seg" id="ddays"></div><div id="dlist">'+spin()+"</div>";
  $("#ddays").innerHTML=[[14,"2 недели"],[30,"Месяц"],[60,"2 месяца"],[365,"Год"]].map(([d,l])=>'<button class="'+(ST.dl.days===d?"on":"")+'" onclick="ST.dl.days='+d+';renderDeadlines($(\'#main\'))">'+l+"</button>").join("");
  let r;try{r=await api("deadlines",{days:ST.dl.days})}catch(e){return fail(e)}
  let hs=[];try{const o=OV||await api("overview");hs=o.hearings||[]}catch(e){}
  let h='<div class="sec">Процессуальные сроки</div>';
  h+=r.items.length?'<div class="card">'+r.items.map(d=>'<div class="row"><label class="check"><input type="checkbox" onchange="dlDone('+d.deadline_id+',this.checked)"><span onclick="openCase('+d.case_id+',\'deadlines\')"><div class="m" style="margin:0"><span class="when">'+dt(d.due_date)+"</span>"+daysLeft(d.days_left)+'</div><div class="t">'+esc(d.title)+'</div><div class="s">'+esc([d.client,d.number,d.court].filter(Boolean).join(" · "))+"</div></span></label></div>").join("")+"</div>":'<div class="card"><div class="empty">Открытых сроков нет</div></div>';
  h+='<div class="sec">Заседания (14 дней)</div>'+(hs.length?'<div class="card">'+hs.map(x=>'<div class="row tap" onclick="openCase('+x.case_id+')"><div class="m" style="margin:0"><span class="when">'+dt(x.when)+"</span><span>"+wday(x.when)+'</span></div><div class="t">'+esc(x.client||x.number||"")+'</div><div class="s">'+esc([x.number,x.court].filter(Boolean).join(" · "))+"</div></div>").join("")+"</div>":'<div class="card"><div class="empty">Заседаний нет</div></div>');
  h+='<div class="btns" style="padding:8px 0"><a class="btn" href="/ics">Скачать календарь (.ics)</a></div>';
  $("#dlist").innerHTML=h}

/* ---------------- ещё ---------------- */
const MORE=[["writsAll","Исполнительные листы","задержка выдачи, не запрошены"],["planAll","План к заседаниям","что подготовить на 2 недели"],["gasAll","ГАС «Правосудие»","поданные обращения и статусы"],["mosAll","Мосгорсуд: личный кабинет","поданные документы и ходатайства"],["staleAll","Зависшие обращения","давно без ответа"],["courtsAll","Телефоны судов","справочник"],["calcForm","Калькулятор ст. 236 ТК РФ","проценты за задержку выплат"],["searchFiles","Поиск по материалам дел","текст документов в папках дел"],["addCaseForm","Добавить дело","по ссылке на карточку суда"],["programAll","Состояние программы","сбои, дела без доверителя и т. п."]];
function renderMore(m){
  m.innerHTML='<div class="card">'+MORE.map(([f,t,s])=>'<div class="row tap" onclick="'+f+'()"><div class="t">'+t+'</div><div class="s">'+s+"</div></div>").join("")+'</div><div class="card"><div class="row tap" onclick="logout()"><div class="t err">Выйти</div></div></div><div class="m" style="justify-content:center;margin:14px 0">Настройки программы меняются на компьютере.<br>Версия '+esc(VERSION)+"</div>"}
async function writsAll(){const b=sheet("Исполнительные листы",spin());try{const r=await api("writs");b.innerHTML=(r.items.length?'<div class="card">'+r.items.map(x=>'<div class="row tap" onclick="openCase('+x.case_id+',\'writs\')"><div class="t">'+esc(x.client||x.number)+'</div><div class="s">'+esc([x.number,x.court].filter(Boolean).join(" · "))+'</div><div class="m"><span class="chip '+(/задерж|не запрош/i.test(x.state||"")?"amber":"")+'">'+esc(x.state||"")+"</span>"+(x.days!=null?"<span>"+x.days+" дн.</span>":"")+"</div>"+(x.detail?'<div class="m">'+esc(x.detail)+"</div>":"")+"</div>").join("")+"</div>":'<div class="card"><div class="empty">Нет дел, требующих внимания</div></div>')+(r.note?'<div class="m" style="margin:8px 4px">'+esc(r.note)+"</div>":"")}catch(e){b.innerHTML='<div class="empty err">'+esc(e.message)+"</div>"}}
async function planAll(){const b=sheet("План к заседаниям",spin());try{const r=await api("plan",{days:14});b.innerHTML=r.cases.length?r.cases.map(c=>'<div class="sec" onclick="openCase('+c.case_id+',\'plan\')">'+esc(c.client||c.number)+" · "+esc(c.hearing||"")+'</div><div class="card">'+(c.items.length?c.items.map(p=>'<div class="row'+(p.done?" done":"")+'"><label class="check"><input type="checkbox"'+(p.done?" checked":"")+' onchange="planDone('+(p.item_id||p.id)+',this.checked)"><span><div class="t" style="font-weight:500">'+esc(p.text)+'</div><div class="m">'+esc(p.kind||"")+"</div></span></label></div>").join(""):'<div class="row s">План не составлен</div>')+"</div>").join(""):'<div class="card"><div class="empty">Заседаний в ближайшие 2 недели нет</div></div>'}catch(e){b.innerHTML='<div class="empty err">'+esc(e.message)+"</div>"}}
async function gasAll(){const b=sheet("ГАС «Правосудие»",'<div class="bar"><input class="search" id="gq" type="search" placeholder="Номер, суд, дело, статус"></div><div id="gl">'+spin()+"</div>");
  const load=async()=>{try{const r=await api("gas",{query:b.querySelector("#gq").value});b.querySelector("#gl").innerHTML='<div class="m" style="margin:0 4px 8px">Обращений: '+r.total+'</div><div class="card">'+(r.appeals.map(x=>'<div class="row'+(x.case_id?" tap":"")+'"'+(x.case_id?' onclick="openCase('+x.case_id+')"':"")+'><div class="t">'+esc(x.number)+' <span class="m" style="display:inline">'+esc(x.date||"")+'</span></div><div class="s">'+esc([x.kind,x.court,x.case_number].filter(Boolean).join(" · "))+'</div><div class="m"><span class="chip">'+esc(x.status||"")+"</span></div></div>").join("")||'<div class="empty">Нет обращений</div>')+"</div>"}catch(e){fail(e)}};
  b.querySelector("#gq").addEventListener("input",()=>{clearTimeout(b._t);b._t=setTimeout(load,300)});load()}
async function mosAll(){const b=sheet("Мосгорсуд",spin());try{const r=await api("moslk");const part=(t,x)=>'<div class="sec">'+esc(t)+" ("+x.total+')</div><div class="card">'+(x.items.map(i=>'<div class="row'+(i.case_id?" tap":"")+'"'+(i.case_id?' onclick="openCase('+i.case_id+')"':"")+'><div class="t">№ '+esc(i.number)+' <span class="m" style="display:inline">'+esc(i.filed||"")+'</span></div><div class="s">'+esc([i.court,i.party,i.case_number].filter(Boolean).join(" · "))+'</div><div class="m"><span class="chip">'+esc(i.status||"")+"</span>"+(i.comment?"<span>"+esc(i.comment)+"</span>":"")+"</div></div>").join("")||'<div class="empty">Нет записей</div>')+"</div>";b.innerHTML=(r.last?'<div class="m" style="margin:0 4px 8px">Личный кабинет прочитан: '+esc(r.last)+"</div>":"")+part("Поданные документы",r.docs)+part("Ходатайства об ознакомлении",r.access)}catch(e){b.innerHTML='<div class="empty err">'+esc(e.message)+"</div>"}}
async function staleAll(){const b=sheet("Зависшие обращения",spin());try{const r=await api("stale");b.innerHTML=r.items.length?'<div class="card">'+r.items.map(x=>'<div class="row'+(x.case_id?" tap":"")+'"'+(x.case_id?' onclick="openCase('+x.case_id+')"':"")+'><div class="t">'+esc(x.problem||"")+'</div><div class="s">'+esc([x.source,x.number?"№ "+x.number:"",x.filed,x.court,x.case_number].filter(Boolean).join(" · "))+'</div><div class="m">'+(x.status?'<span class="chip">'+esc(x.status)+"</span>":"")+(x.days!=null?'<span class="chip amber">'+x.days+" дн.</span>":"")+(x.template?"<span>шаблон: "+esc(x.template)+"</span>":"")+"</div></div>").join("")+"</div>":'<div class="card"><div class="empty">Зависших обращений нет</div></div>'}catch(e){b.innerHTML='<div class="empty err">'+esc(e.message)+"</div>"}}
async function programAll(){const b=sheet("Состояние программы",spin());try{const r=await api("overview_program");b.innerHTML='<div class="card">'+kv(r.facts.map(f=>[f[0],String(f[1])]))+"</div>"+r.sections.map(s=>'<div class="sec">'+esc(s.title)+" ("+s.items.length+')</div><div class="card">'+(s.items.length?s.items.map(x=>'<div class="row tap" onclick="openCase('+x.case_id+')"><div class="t">'+esc(x.title)+'</div><div class="s">'+esc(x.note||"")+"</div></div>").join(""):'<div class="row s">нет</div>')+"</div>").join("")}catch(e){b.innerHTML='<div class="empty err">'+esc(e.message)+"</div>"}}
async function courtsAll(){const b=sheet("Телефоны судов",'<div class="bar"><input class="search" id="sq" type="search" placeholder="Название суда"></div><div id="sl"></div>');
  const load=async()=>{const q=b.querySelector("#sq").value.trim();if(q.length<2){b.querySelector("#sl").innerHTML='<div class="empty">Введите часть названия суда</div>';return}try{const r=await api("courts",{query:q});b.querySelector("#sl").innerHTML=r.courts.length?'<div class="card">'+r.courts.map(c=>'<div class="row tap" data-n="'+esc(c.name)+'"><div class="t">'+esc(c.name)+'</div><div class="s">'+esc(c.region||"")+"</div></div>").join("")+"</div>":'<div class="empty">Не найдено</div>';b.querySelectorAll("[data-n]").forEach(x=>x.onclick=()=>courtCard(x.dataset.n))}catch(e){fail(e)}};
  b.querySelector("#sq").addEventListener("input",()=>{clearTimeout(b._t);b._t=setTimeout(load,300)});load()}
async function courtCard(n){const b=sheet(n,spin());try{b.innerHTML=contactsHtml(await api("court_contacts",{court:n}))}catch(e){b.innerHTML='<div class="empty err">'+esc(e.message)+"</div>"}}
function calcForm(){const b=sheet("Калькулятор ст. 236 ТК РФ",'<div class="card pad"><div class="s">Компенсация за задержку выплат: 1/150 ключевой ставки Банка России за каждый день задержки.</div><label class="f">Сумма задолженности, ₽</label><input class="in" id="camt" inputmode="decimal"><label class="f">Последний день срока выплаты</label><input class="in" type="date" id="cdue"><label class="f">По какую дату (включительно)</label><input class="in" type="date" id="cuntil" value="'+new Date().toISOString().slice(0,10)+'"><div class="btns" style="padding:14px 0 0"><button class="btn p" id="cgo">Рассчитать</button></div></div><div id="cres"></div>');
  b.querySelector("#cgo").onclick=async()=>{try{const r=await api("calc236",{amount:b.querySelector("#camt").value,due:b.querySelector("#cdue").value,until:b.querySelector("#cuntil").value});b.querySelector("#cres").innerHTML='<div class="card pad"><div class="m" style="margin:0">Компенсация</div><div class="t" style="font-size:22px">'+Number(r.interest).toLocaleString("ru-RU",{minimumFractionDigits:2,maximumFractionDigits:2})+' ₽</div></div><div class="card"><table class="t2"><tr><th style="padding-left:14px">Период</th><th class="r">Дней</th><th class="r">Ставка</th><th class="r" style="padding-right:14px">Сумма</th></tr>'+r.periods.map(p=>'<tr><td style="padding-left:14px">'+dt(p.from)+" – "+dt(p.to)+'</td><td class="r">'+p.days+'</td><td class="r">'+p.rate+'%</td><td class="r" style="padding-right:14px">'+Number(p.sum).toLocaleString("ru-RU",{minimumFractionDigits:2,maximumFractionDigits:2})+"</td></tr>").join("")+"</table></div>"}catch(e){fail(e)}}}
function searchFiles(caseId){const b=sheet("Поиск по материалам",'<div class="bar"><input class="search" id="xq" type="search" placeholder="Слова из текста документа"><button class="btn sm" id="xgo">Найти</button></div><div id="xl"><div class="empty">Поиск идёт по тексту документов в папках дел'+(caseId?" (только это дело)":"")+"</div></div>");
  const go=async()=>{const q=b.querySelector("#xq").value.trim();if(!q)return;b.querySelector("#xl").innerHTML=spin();try{const r=await api("search_files",{query:q,case_id:caseId||null});const R=r.results||[];b.querySelector("#xl").innerHTML=R.length?'<div class="card">'+R.map(x=>{const p=x.path||x.file||"";return'<div class="row"><a href="/file?p='+encodeURIComponent(p)+'" target="_blank" class="t" style="font-weight:500;color:var(--ink);word-break:break-word">'+esc(x.name||p.split(/[\\/]/).pop())+'</a><div class="s">'+esc(x.snippet||x.summary||"")+'</div><div class="m">'+esc(x.case||x.folder||"")+'<a onclick="readFile(\''+encodeURIComponent(p)+'\')">Текст</a></div></div>'}).join("")+"</div>":'<div class="empty">Ничего не найдено</div>'}catch(e){b.querySelector("#xl").innerHTML='<div class="empty err">'+esc(e.message)+"</div>"}};
  b.querySelector("#xgo").onclick=go;b.querySelector("#xq").addEventListener("keydown",e=>{if(e.key==="Enter")go()});setTimeout(()=>b.querySelector("#xq").focus(),250)}
function addCaseForm(){modal('<h3>Добавить дело</h3><div class="s">Ссылка на карточку дела на сайте суда (sudrf.ru, mos-gorsud.ru, КСОЮ). Дело будет поставлено в мониторинг.</div><label class="f">Ссылка</label><input class="in" id="aurl" type="url" placeholder="https://…"><label class="f">Доверитель (необязательно)</label><input class="in" id="acli"><label class="f">Статус (необязательно)</label><input class="in" id="ast" placeholder="истец, ответчик, представитель"><div class="btns" style="padding:14px 0 0"><button class="btn p" onclick="saveAddCase()">Добавить</button><button class="btn" onclick="closeModal()">Отмена</button></div>')}
async function saveAddCase(){try{const r=await api("add_case",{url:$("#aurl").value,client:$("#acli").value,status:$("#ast").value});closeModal();toast(r.note,5000)}catch(e){fail(e)}}

document.addEventListener("visibilitychange",()=>{if(!document.hidden&&$("#app").style.display!=="none"&&TAB==="home")renderHome($("#main"),true)});
start();
</script></body></html>
"""
