"use strict";
const get=id=>document.getElementById(id);
const csrf=document.querySelector('meta[name="court-staff-csrf"]')?.content;
const readOnly=document.querySelector('meta[name="court-staff-stage"]')?.content==="read-only";
const notify=text=>{get("message").textContent=text;};
let busy=false,role="",selected=null,cursor=0,emailFilter="",paymentCursor=null;
// Read-only presentation of server-issued permission state; never infer online
// status or the number of phones. Unknown or older API versions fail visibly.
function renderDeviceAccess(access,time){
  const desktop=access?.desktop;
  const states={issued:"Подписанное разрешение выдано",
    previous_session:"Ранее выданное разрешение ещё действует",
    awaiting_desktop:"Ожидается разрешение для компьютера",
    blocked:"Учётная запись заблокирована",review:"Требуется сверка платежа",
    inactive:"Срок подписки не действует"};
  const state=Object.prototype.hasOwnProperty.call(states,desktop?.state)?desktop.state:null;
  get("device-desktop-state").textContent=state?states[state]:"Состояние не подтверждено";
  get("device-desktop-state").dataset.state=state||"unknown";
  get("device-desktop-until").textContent=Number.isSafeInteger(desktop?.lease_until)&&desktop.lease_until>0
    ?"Ранее выданное разрешение до "+time(desktop.lease_until):"";
  get("device-mobile-state").textContent=access?.mobile?.visibility==="local_only"
    ?"Локальные устройства не отображаются на сервере":"Сведения о телефонах не подтверждены";
  get("device-access-checked").textContent=Number.isSafeInteger(access?.checked_at)&&access.checked_at>0
    ?"Проверено сервером: "+time(access.checked_at):"Время проверки не подтверждено";
}
async function api(path,body){
  const init={headers:{"Accept":"application/json"},credentials:"same-origin",cache:"no-store"};
  if(body!==undefined){
    if(readOnly&&path!=="login"&&path!=="logout")throw new Error("Панель доступна только для просмотра.");
    init.method="POST";init.headers["Content-Type"]="application/json";
    if(csrf)init.headers["X-Court-Staff-CSRF"]=csrf;
    init.body=JSON.stringify(body);
  }
  const r=await fetch("/api/staff/"+path,init),data=await r.json();
  if(!r.ok){
    if(csrf&&r.status===401)location.replace("/staff");
    throw new Error(data.error||"Действие не выполнено.");
  }
  return data;
}
async function task(work){
  if(busy)return;
  busy=true;notify("Выполняется...");
  try{await work();notify("");}catch(e){notify(e instanceof Error?e.message:"Не удалось связаться с сервером.");}
  finally{busy=false;}
}
if(!csrf){
  get("login").addEventListener("submit",e=>{
    e.preventDefault();task(async()=>{
      try{await api("login",{email:get("email").value,password:get("password").value,otp:get("otp").value});location.replace("/staff");}
      finally{get("password").value="";get("otp").value="";}
    });
  });
}else{
  const time=value=>{
    if(!value)return "-";
    const parsed=new Date(typeof value==="number"?value*1000:value.includes("T")?value:value.replace(" ","T")+"Z");
    return Number.isNaN(parsed.valueOf())?"-":parsed.toLocaleString("ru-RU");
  };
  function row(list,text){
    const node=document.createElement("li");node.textContent=text;list.append(node);
  }
  function displayList(id,items,render){
    const list=get(id);list.replaceChildren();
    if(!items.length)row(list,"Нет записей.");
    for(const item of items)row(list,render(item));
  }
  function field(label,value){
    const key=document.createElement("dt"),val=document.createElement("dd");
    key.textContent=label;val.textContent=value;get("license").append(key,val);
  }
  async function accounts(after=0){
    const url="accounts?after="+after+(emailFilter?"&email="+encodeURIComponent(emailFilter):"");
    const {accounts:data}=await api(url);
    const list=get("accounts");list.replaceChildren();
    for(const item of data){
      const li=document.createElement("li"),button=document.createElement("button");
      button.type="button";
      const title=document.createElement("span"),meta=document.createElement("span"),state=document.createElement("span");
      title.className="account-row-main";title.textContent=item.email;
      meta.className="account-row-meta";
      const detailLabel=document.createElement("span");
      detailLabel.textContent="№ "+item.id+" · "+item.open_reports+" обращ.";
      state.className="account-state";
      const known=item.status==="active"||item.status==="blocked"?item.status:"unknown";
      state.dataset.state=known;
      const accessLabel={trial:"Бесплатный период",active_subscription:"Платный доступ",owner_complimentary:"Владелец · бессрочно",expired:"Доступ истёк",blocked:"Заблокирована",review:"Требуется сверка",unavailable:"Доступ не подтверждён"};
      state.textContent=accessLabel[item.access_state]||(known==="blocked"?"Заблокирована":"Доступ не подтверждён");
      state.title=known==="active"?"Учётная запись открыта":known==="blocked"?"Заблокирована":"Статус не подтверждён";
      meta.append(detailLabel,state);button.append(title,meta);
      button.dataset.account=String(item.id);button.setAttribute("aria-current",String(selected?.id===item.id));
      button.addEventListener("click",()=>task(()=>detail(item.id)));li.append(button);list.append(li);
    }
    if(!data.length)row(list,"Пользователи не найдены.");
    get("accounts-count").textContent="На странице: "+data.length;
    cursor=data.length?data.at(-1).id:after;get("next").disabled=data.length<50;
  }
  async function detail(id){
    const data=await api("accounts/"+id);selected=data;
    get("placeholder").hidden=true;get("detail").hidden=false;
    get("selected-email").textContent=data.email+" · № "+data.id;
    get("license").replaceChildren();
    field("Учётная запись",data.status==="active"?"Открыта":data.status==="blocked"?"Заблокирована":"Не подтверждена");
    const entitlementKind={trial:"Бесплатный период",paid:"Платный доступ",complimentary:"Бессрочный доступ владельца",inactive:"Нет действующего доступа",unavailable:"Доступ не подтверждён"};
    const trialState={active:"Действует",replaced:"Заменён платным доступом",expired:"Истёк",unavailable:"Не подтверждён"};
    const entitlement=data.entitlement||{};
    field("Доступ",entitlementKind[entitlement.subscription_kind]||"Не подтверждён");
    field("Действует до",entitlement.active===true?(entitlement.subscription_kind==="complimentary"?"Бессрочно":time(entitlement.effective_until)):"Нет действующего доступа");
    field("Пробный срок",entitlement.subscription_kind==="complimentary"?"Не применяется":time(data.trial_until)+" · "+(trialState[entitlement.trial_status]||"Не подтверждён"));
    field("Автопродление",data.auto_renew?"Включено":"Выключено");
    field("Сверка возврата",data.payment_review?"Требуется":"Нет");
    if(get("owner-tools"))get("owner-tools").hidden=readOnly||role!=="owner";
    if(get("block"))get("block").textContent=data.status==="active"?"Заблокировать":"Разблокировать";
    renderDeviceAccess(data.device_access,time);
    displayList("permits",data.desktop_permits,p=>{
      const now=data.device_access?.checked_at;
      const outstanding=Number.isSafeInteger(now)&&p.lease_until>now&&!p.released_at;
      const label=p.released_at?"Завершено":p.revoked_at&&outstanding
        ?"Сессия отозвана; ранее выданное разрешение ещё действует"
        :p.revoked_at?"Сессия отозвана":outstanding?"Разрешение выдано":"Разрешение не действует";
      return label+(p.lease_until?" · до "+time(p.lease_until):"");
    });
    const orderState={credited:"Зачисление в журнале",pending:"Ожидает подтверждения",refunded:"Возврат",canceled:"Отменён",reconciliation:"Требуется сверка"};
    displayList("payments",data.orders,p=>time(p.created_at)+" · "+({tochka:"Точка",yookassa:"ЮKassa"}[p.provider]||"Провайдер не подтверждён")+" · "+p.amount+" ₽ · "+(orderState[p.payment_state]||"Статус не подтверждён")+(p.provider==="tochka"?"":" · Кассовый чек не подтверждён")+(p.refunded_amount!=="0.00"?" · Возврат "+p.refunded_amount+" ₽":""));
    const reports=get("reports");reports.replaceChildren();
    if(!data.reports.length){const p=document.createElement("p");p.textContent="Нет обращений.";reports.append(p);}
    for(const r of data.reports){
      const card=document.createElement("article");card.className="report";
      const head=document.createElement("strong");head.textContent="№ "+r.report_id+" · "+({new:"Получен",reviewing:"В работе",resolved:"Решён"}[r.status]||r.status);card.append(head);
      const summary=document.createElement("p");summary.textContent=time(r.received_at)+" · "+r.report.os+" "+r.report.os_build+" · "+r.report.app_version+" / "+r.report.build;card.append(summary);
      const events=document.createElement("ul");for(const e of r.report.events)row(events,e.component+" / "+e.code+" × "+e.count);card.append(events);
      if(!readOnly)for(const [status,label] of [["reviewing","Взять в работу"],["resolved","Решено"]]){
        const b=document.createElement("button");b.type="button";b.textContent=label;b.disabled=r.status===status;
        b.addEventListener("click",()=>task(async()=>{await api("reports/"+r.report_id+"/status",{status});await detail(id);}));
        card.append(b);
      }
      reports.append(card);
    }
    for(const button of get("accounts").querySelectorAll("button"))button.setAttribute("aria-current",String(button.dataset.account===String(id)));
  }
  async function recentPayments(before=null){
    if(role!=="owner"||!get("recent-payments-panel"))return;
    const params=new URLSearchParams({limit:"30"});
    if(before){params.set("before_at",before.before_at);params.set("before_seq",String(before.before_seq));}
    const data=await api("payments?"+params.toString());
    const list=get("recent-payments");list.replaceChildren();
    if(!data.payments.length)row(list,"Нет записей в исторической ленте ЮKassa.");
    for(const payment of data.payments){
      const li=document.createElement("li"),title=document.createElement("strong"),status=document.createElement("p"),lease=document.createElement("p");
      title.textContent=time(payment.event_at)+" · "+payment.email+" · "+payment.amount+" ₽";
      const paidState={credited:"Зачислен",pending:"Ожидает подтверждения",refunded:"Возврат",canceled:"Отменён",reconciliation:"Требуется сверка"};
      status.textContent=({tochka:"Точка",yookassa:"ЮKassa"}[payment.provider]||"ЮKassa")+" · "+(paidState[payment.payment_state]||"Неизвестный статус")+(payment.provider==="tochka"?"":" · Кассовый чек не подтверждён")
        +" · "+(payment.mode==="renew"?"Автопродление":"Ручная оплата")
        +(payment.credited_at?" · Запись в платёжном журнале "+time(payment.credited_at):"")
        +(payment.credited_until?" · По этому платежу до "+time(payment.credited_until):"")
        +(payment.refunded_amount!=="0.00"?" · Возвращено "+payment.refunded_amount+" ₽":"");
      const leaseState={issued:"Подписанное разрешение сформировано",awaiting_desktop:"Ожидается подключение ПК для выдачи разрешения",previous_session:"Сохраняется ранее выданное разрешение",blocked:"Учётная запись заблокирована",review:"Сверка возврата: выдача приостановлена",inactive:"Срок подписки закончился"};
      lease.textContent="Подписка сейчас до "+time(payment.paid_until)+" · "
        +(leaseState[payment.lease_state]||"Неизвестное состояние")
        +(payment.lease_until?" · Разрешение до "+time(payment.lease_until):"")
        +(payment.payment_review&&payment.lease_state!=="review"?" · Требуется сверка возврата":"");
      const open=document.createElement("button");open.type="button";open.textContent="Открыть пользователя";
      open.addEventListener("click",()=>task(()=>detail(payment.account_id)));
      li.append(title,status,lease,open);list.append(li);
    }
    paymentCursor=data.next;get("next-payments").disabled=!paymentCursor;
  }
  async function audit(){
    if(role!=="owner")return;
    const {audit:data}=await api("audit");
    displayList("audit",data,a=>time(a.created_at)+" · "+a.email+" · "+a.action+" · "+a.target+" · "+a.reason+" · "+(a.before_value||"-")+" → "+(a.after_value||"-"));
  }
  get("mail-import")?.addEventListener("submit",e=>{
    e.preventDefault();task(async()=>{
      get("mail-result").textContent="";
      const input=get("mail-file"),file=input.files?.[0];
      if(!file||file.size<2||file.size>8192||!file.name.toLowerCase().endsWith(".json")){
        input.value="";throw new Error("Выберите JSON-отчёт размером до 8 КБ.");
      }
      try{
        let envelope;
        try{envelope=JSON.parse(await file.text());}catch{throw new Error("Некорректный JSON.");}
        if(!envelope||typeof envelope!=="object"||Array.isArray(envelope)||
          Object.keys(envelope).sort().join(",")!=="report,ticket"){
          throw new Error("Файл должен содержать только номер обращения и отчёт.");
        }
        const result=await api("reports/import-email",envelope);
        get("mail-result").textContent="Отчёт принят, № "+result.report_id;
        await detail(result.account_id);await accounts();await audit();
      }finally{input.value="";}
    });
  });
  get("summary-apply")?.addEventListener("click",()=>{
    const month=get("summary-month").value;
    if(/^\d{4}-\d{2}$/.test(month))location.assign("/staff?month="+encodeURIComponent(month));
  });
  get("search").addEventListener("submit",e=>{e.preventDefault();emailFilter=get("email-search").value;task(()=>accounts());});
  get("reset-search").addEventListener("click",()=>{emailFilter="";get("email-search").value="";task(()=>accounts());});
  get("next").addEventListener("click",()=>task(()=>accounts(cursor)));
  get("logout").addEventListener("click",()=>task(async()=>{await api("logout",{});location.replace("/staff");}));
  get("refresh-audit").addEventListener("click",()=>task(audit));
  get("refresh-payments")?.addEventListener("click",()=>task(()=>recentPayments()));
  get("next-payments")?.addEventListener("click",()=>{if(paymentCursor)task(()=>recentPayments(paymentCursor));});
  get("extend")?.addEventListener("click",()=>task(async()=>{
    if(role!=="owner"||!selected||!get("days").reportValidity())return;
    const days=Number(get("days").value);
    if(!Number.isInteger(days)||days<1||days>365)return;
    const id=selected.id;
    if(!confirm("Продлить подписку "+selected.email+" на "+days+" дней?"))return;
    await api("accounts/"+id+"/license",{action:"extend",reason:get("reason").value,days,expected_paid_until:selected.paid_until});
    await detail(id);await audit();
  }));
  get("block")?.addEventListener("click",()=>task(async()=>{
    if(role!=="owner"||!selected)return;
    const id=selected.id,action=selected.status==="active"?"block":"unblock";
    if(!confirm((action==="block"?"Заблокировать ":"Разблокировать ")+selected.email+"?"))return;
    await api("accounts/"+id+"/license",{action,reason:get("reason").value,expected_status:selected.status});
    await detail(id);await audit();
  }));
  task(async()=>{
    const me=await api("me");role=me.role;get("identity").textContent=me.email+" · "+(role==="owner"?"Владелец":"Поддержка");
    get("audit-panel").hidden=role!=="owner";await accounts();await audit();await recentPayments();
  });
}
