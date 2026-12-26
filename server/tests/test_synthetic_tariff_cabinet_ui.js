/* Actual client code, disposable DOM and local synthetic endpoint responses. */
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const code = fs.readFileSync(path.join(__dirname,"../admincenter/static/account_cabinet.js"),"utf8");
const template = fs.readFileSync(path.join(__dirname,"../admincenter/account_pages.py"),"utf8");
assert.doesNotMatch(template,/id="save-method"|Включить автопродление|href="#section-auto"/);
assert.match(template,/id="previous-renewal" hidden/);
assert.match(template,/без сохранения способа оплаты и автоматических списаний/);
const QID="12345678-1234-4234-8234-123456789abc", OID="11111111-1111-4111-8111-111111111111";
const effective="2027-01-15T00:00:00Z";
const base={email:"fixture@example.invalid",active:true,payment_review:false,
  paid_until:"2027-01-07T00:00:00Z",trial_until:"2027-01-07T00:00:00Z",trial_status:"active",trial_active:true,trial_payment_allowed:true,subscription_kind:"trial",
  auto_renew:false,saved_payment_method:false,price_rub:"2500.37",period_days:30,
  tariff_preview:{state:"synthetic-preview",version:2,effective_at:effective},
  new_checkout_available:false,fixture_checkout_mode:true,synthetic_checkout_available:true,synthetic_local_preview_available:true};
const quote={quote_id:QID,version:2,amount_minor:250037,currency:"RUB",period_days:30,
 effective_at:effective,state:"synthetic-preview",can_pay:false};
function reference(kind, id, amount) {
 return {kind,reference:id,amount,currency:"RUB",period_days:30,can_pay:false,confirmation_url:null};
}
function historical() {
 return {order_id:QID,mode:"manual",state:"pending",amount:"2000.00",currency:"RUB",period_days:30,
   created_at:"2027-01-01",local_confirmation:reference("historical-order",QID,"2000.00")};
}
function harness({profile={...base},orders=[],confirm=true,issue={...quote},failFirst=false,wrongRef=false,loseAfterCommit=false,actual=null,manualFixture=false}={}) {
 const elements=new Map(),posts=[],confirms=[],locations=[];
 function make(){return {textContent:"",disabled:false,checked:false,dataset:{},handlers:{},children:[],
   addEventListener(name,fn){this.handlers[name]=fn;},replaceChildren(){this.children=[];},
   append(row){this.children.push(row);},querySelector(){return make();}};}
 function get(id){if(id==="save-method")return null;if(!elements.has(id))elements.set(id,make());return elements.get(id);}
 function ok(data){return {ok:true,json:async()=>data};}
 let failures=failFirst?1:0, lost=loseAfterCommit?1:0;
 const ctx={document:{getElementById:get,querySelector:()=>({content:"synthetic-csrf"}),createElement:make},
  fetch:async(url,init)=>{
   assert.ok(url.startsWith("/api/account/"),"only fixture routes");
   if(init.method==="POST"){
    const body=JSON.parse(init.body);posts.push({url,body,csrf:init.headers["X-Court-CSRF"]});
    if(url.endsWith("/tariff-preview/quote"))return ok(actual?.quote || issue);
    if(url.endsWith("/tariff-preview/local-order"))return ok(actual?.local || orders[0].local_confirmation);
    if(url.endsWith("/tariff-preview/accept")){
     if(actual){
       assert.deepEqual(body,actual.body);
       orders=actual.after.orders;profile=actual.after.profile;
       return ok(actual.accepted);
     }
     if(failures-->0)throw new Error("synthetic transport loss before commit");
     const ref=reference("synthetic-order",body.order_id,wrongRef?"999.00":"2500.37");
     orders=[{order_id:body.order_id,mode:"manual",state:"pending",amount:"2500.37",currency:"RUB",period_days:30,
      created_at:"2027-01-15",retry_available:false,local_confirmation:ref}];
     if(lost-->0)throw new Error("synthetic transport loss after canonical commit");
     return ok({state:"synthetic-order",can_pay:false,amount:"2500.37",currency:"RUB",period_days:30,local_confirmation:ref});
    }
    if(manualFixture && url.endsWith("/autorenew")) {
     assert.deepEqual(body,{enabled:false});profile={...profile,auto_renew:false};
     if(Object.hasOwn(profile,"legacy_auto_renew_consent"))profile.legacy_auto_renew_consent=false;
     return ok({});
    }
    if(manualFixture && url.endsWith("/checkout")) {
     assert.deepEqual(body,{order_id:OID,save_payment_method:false});return ok({state:"canceled"});
    }
    throw new Error("canonical payment POST prohibited");
   }
   const responses={"/api/account/me":profile,"/api/account/orders":{orders},"/api/account/support/reports":{reports:[]}};
   assert.ok(Object.hasOwn(responses,url));return ok(responses[url]);
  },
  location:{assign:v=>locations.push(v),replace:v=>locations.push(v),search:"?status=APPROVED"},
  window:{confirm:s=>{confirms.push(s);return confirm;}}, URL,Date,crypto:{randomUUID:()=>actual?.body?.order_id || OID}};
 vm.createContext(ctx);vm.runInContext(code,ctx);
 return {get,posts,confirms,locations,orders:()=>orders,update:(p,o)=>{profile=p;orders=o;},settle:()=>new Promise(resolve=>setImmediate(resolve))};
}
(async()=>{
 let h=harness();await h.settle();
 assert.equal(h.get("pay").disabled,false);assert.equal(h.get("pay").textContent,"Создать тестовый заказ");
 await h.get("pay").handlers.click();await h.settle();
 assert.deepEqual(h.posts.map(x=>x.url),["/api/account/tariff-preview/quote","/api/account/tariff-preview/accept"]);
 assert.equal(h.posts[1].csrf,"synthetic-csrf");assert.equal(h.posts[1].body.confirmed,true);
 assert.deepEqual(h.posts[1].body.acknowledgement,{quote_id:QID,version:2,amount_minor:250037,currency:"RUB",period_days:30,effective_at:effective});
 assert.match(h.confirms[0],/2500\.37 ₽ \/ 30 дней.*версия 2.*2027-01-15T00:00:00Z.*UTC/);
 assert.equal(h.get("pay").disabled,false);assert.match(h.get("payment-note").textContent,/Реальная оплата и QR недоступны/);
 assert.match(h.get("trial").textContent,/7 дней бесплатно после регистрации, без карты и автосписаний/);
 assert.equal(h.get("previous-renewal").hidden,true);assert.equal(h.get("renew").hidden,true);
 assert.match(h.get("orders").children[0].textContent,/Тестовый заказ \(без оплаты\)/);
 assert.deepEqual(h.locations,["/account/tariff-preview/order/"+OID]);

 h=harness({confirm:false});await h.settle();await h.get("pay").handlers.click();
 assert.equal(h.posts.length,1);assert.equal(h.posts[0].url,"/api/account/tariff-preview/quote");

 h=harness({issue:{...quote,amount_minor:300001,version:3}});await h.settle();await h.get("pay").handlers.click();
 assert.equal(h.posts.length,1);assert.equal(h.confirms.length,0);assert.match(h.get("message").textContent,/Тариф изменился/);

 h=harness({orders:[historical()],profile:{...base,synthetic_checkout_available:false}});await h.settle();
 assert.equal(h.get("pay").disabled,false);assert.equal(h.get("reconcile").disabled,true);
 await h.get("pay").handlers.click();
 assert.deepEqual(h.posts.map(x=>x.url),["/api/account/tariff-preview/local-order"]);
 assert.match(h.get("message").textContent,/2000\.00.*QR и оплата недоступны/);assert.deepEqual(h.locations,[]);

 h=harness({failFirst:true});await h.settle();await h.get("pay").handlers.click();await h.get("pay").handlers.click();await h.settle();
 const accepts=h.posts.filter(x=>x.url.endsWith("/accept"));
 assert.equal(accepts.length,2);assert.equal(accepts[0].body.order_id,accepts[1].body.order_id);

 h=harness({wrongRef:true});await h.settle();await h.get("pay").handlers.click();
 assert.match(h.get("message").textContent,/Недопустимый тестовый ответ/);assert.deepEqual(h.locations,[]);

 h=harness({profile:{...base,synthetic_checkout_available:false,synthetic_local_preview_available:false}});
 await h.settle();assert.equal(h.get("pay").disabled,true);await h.get("pay").handlers.click();
 assert.equal(h.posts.length,0);
 // Lost response *after* commit, recovered after process/page crash; no
 // second quote or accept and no redirect/query claim of payment.
 h=harness({loseAfterCommit:true});await h.settle();await h.get("pay").handlers.click();
 const recovered=h.orders();assert.equal(recovered.length,1);
 h=harness({orders:recovered});await h.settle();
 assert.match(h.get("orders").children[0].textContent,/Тестовый заказ \(без оплаты\)/);
 await h.get("pay").handlers.click();assert.deepEqual(h.posts.map(x=>x.url),["/api/account/tariff-preview/local-order"]);
 assert.deepEqual(h.locations,["/account/tariff-preview/order/"+OID]);
 await h.get("reconcile").handlers.click();assert.match(h.get("message").textContent,/ожидает подтверждения/);
 assert.equal(h.posts.length,1);
 // UI settlement/cancel/review projections are mocked authenticated server
 // results. The actual synthetic DB intentionally cannot settle these orders.
 // Do not infer entitlement from a credited order alone or return query.
 for(const state of ["credited","canceled","refunded"]){
   h=harness({orders:recovered,profile:{...base,active:false,paid_until:null}});await h.settle();
   h.update({...base,active:false,paid_until:null},[{...recovered[0],state,local_confirmation:null}]);
   await h.get("reconcile").handlers.click();
   assert.equal(h.get("status").textContent,"Неактивна");
   assert.match(h.get("orders").children[0].textContent,new RegExp({credited:"Зачислен",canceled:"Отменён",refunded:"Возврат"}[state]));
   assert.equal(h.posts.length,0);
 }
 h=harness({orders:recovered,profile:{...base,active:false,paid_until:null}});await h.settle();
 h.update({...base,active:true},[{...recovered[0],state:"credited",local_confirmation:null}]);
 await h.get("reconcile").handlers.click();assert.equal(h.get("status").textContent,"Активна");
 assert.equal(h.posts.length,0);assert.deepEqual(h.locations,[]);
 console.log("12 synthetic browser cabinet scenarios passed");
 // Non-fixture screen shape is simulated, never a bank or actual route.
 const manual={...base,trial_status:"replaced",trial_active:false,subscription_kind:"paid",paid_until:"2027-02-01T00:00:00Z",fixture_checkout_mode:false,new_checkout_available:true,saved_payment_method:true,tariff_preview:null};
 h=harness({profile:manual,manualFixture:true});await h.settle();
 assert.equal(h.get("save-method"),null);assert.equal(h.get("previous-renewal").hidden,true);
 assert.equal(h.get("renew").disabled,true);await h.get("renew").handlers.click();assert.equal(h.posts.length,0);
 await h.get("pay").handlers.click();assert.deepEqual(h.posts.map(x=>x.body),[{order_id:OID,save_payment_method:false}]);
 assert.deepEqual(h.locations,[]);assert.equal(h.confirms.length,0);
 h=harness({profile:{...manual,auto_renew:true},manualFixture:true});await h.settle();
 assert.equal(h.get("previous-renewal").hidden,false);assert.equal(h.get("renew").disabled,false);assert.equal(h.get("pay").disabled,true);
 await h.get("pay").handlers.click();assert.equal(h.posts.length,0);
 await h.get("renew").handlers.click();assert.deepEqual(h.posts.map(x=>x.body),[{enabled:false}]);
 assert.equal(h.get("previous-renewal").hidden,true);assert.match(h.get("message").textContent,/согласие отключено/);
 h=harness({profile:manual,orders:[{...historical(),save_payment_method:true}],manualFixture:true});await h.settle();
 assert.equal(h.get("pay").disabled,true);assert.match(h.get("payment-note").textContent,/2000\.00.*не повторяйте заказ/);
 await h.get("pay").handlers.click();assert.equal(h.posts.length,0);assert.deepEqual(h.locations,[]);
 h=harness({profile:{...manual,new_checkout_available:false},manualFixture:true});await h.settle();
 assert.equal(h.get("pay").disabled,true);await h.get("pay").handlers.click();assert.equal(h.posts.length,0);
 h=harness({profile:{...manual,auto_renew:true},manualFixture:true});await h.settle();
 h.update({...manual,auto_renew:false},[]);await h.get("renew").handlers.click();assert.equal(h.posts.length,0);
 assert.equal(h.get("previous-renewal").hidden,true);
 console.log("5 manual-renewal DOM regression scenarios passed");
 const explicitPolicy={...manual,auto_renew:false,auto_renew_allowed:false,next_charge_at:null,legacy_auto_renew_consent:true};
 h=harness({profile:explicitPolicy,manualFixture:true});await h.settle();
 assert.equal(h.get("previous-renewal").hidden,false);assert.equal(h.get("renew").disabled,false);
 assert.equal(h.get("pay").disabled,true);await h.get("pay").handlers.click();assert.equal(h.posts.length,0);
 await h.get("renew").handlers.click();assert.deepEqual(h.posts.map(x=>x.body),[{enabled:false}]);
 assert.equal(h.get("previous-renewal").hidden,true);assert.match(h.get("message").textContent,/согласие отключено/);
 h=harness({profile:{...explicitPolicy,legacy_auto_renew_consent:false},manualFixture:true});await h.settle();
 assert.equal(h.get("previous-renewal").hidden,true);await h.get("renew").handlers.click();assert.equal(h.posts.length,0);
 h=harness({profile:{...explicitPolicy,auto_renew:true,legacy_auto_renew_consent:false},manualFixture:true});await h.settle();
 assert.equal(h.get("previous-renewal").hidden,false);assert.equal(h.get("renew").hidden,true);assert.equal(h.get("pay").disabled,true);
 await h.get("renew").handlers.click();await h.get("pay").handlers.click();assert.equal(h.posts.length,0);
 console.log("3 explicit historical-consent marker scenarios passed");
 const unknown={...manual,price_rub:"2000.00"};delete unknown.new_checkout_available;
 for(const claim of [undefined,null,false,"true",1]) {
   const state={...unknown};if(claim!==undefined)state.new_checkout_available=claim;
   h=harness({profile:state,manualFixture:true});await h.settle();
   assert.equal(h.get("pay").disabled,true);assert.match(h.get("price").textContent,/Новый тариф пока недоступен/);
   assert.doesNotMatch(h.get("price").textContent,/2000/);
   await h.get("pay").handlers.click();assert.equal(h.posts.length,0);
 }
 for(const state of ["synthetic-preview","unavailable"]){
   h=harness({profile:{...manual,new_checkout_available:true,tariff_preview:{state}},manualFixture:true});await h.settle();
   assert.equal(h.get("pay").disabled,true);assert.match(h.get("price").textContent,state==="synthetic-preview"?/тестовый тариф, не для оплаты/:/недоступен/);
   await h.get("pay").handlers.click();assert.equal(h.posts.length,0);
 }
 h=harness({profile:unknown,orders:[historical()],manualFixture:true});await h.settle();
 assert.match(h.get("price").textContent,/Новый тариф пока недоступен/);
 assert.match(h.get("payment-note").textContent,/Прежний заказ сохраняет свою цену: 2000\.00/);
 assert.equal(h.get("pay").disabled,false);assert.equal(h.get("reconcile").disabled,false);
 assert.match(h.get("pay").textContent,/Продолжить прежнюю оплату/);
 h=harness({profile:manual,manualFixture:true});await h.settle();assert.equal(h.get("pay").disabled,false);
 h.update(unknown,[]);await h.get("pay").handlers.click();assert.equal(h.posts.length,0);
 assert.equal(h.get("pay").disabled,true);assert.match(h.get("message").textContent,/Новая оплата пока недоступна/);
 console.log("9 explicit checkout availability and historical-price scenarios passed");
 // Trial end and paid entitlement are authoritative server claims. Neither
 // a historical paid_until value nor the local clock changes their meaning.
 const trialManual={...manual,trial_status:"active",trial_active:true,subscription_kind:"trial",
    paid_until:manual.trial_until};
 h=harness({profile:trialManual,manualFixture:true,confirm:false});await h.settle();
 assert.equal(h.get("pay").disabled,false);
 assert.equal(h.get("status").textContent,"Бесплатный период");
 assert.match(h.get("trial").textContent,/7 дней бесплатно после регистрации.*2027-01-07T00:00:00Z/);
 assert.match(h.get("payment-note").textContent,/Оплата добровольна.*30 дней.*бесплатные дни не прибавляются/);
 await h.get("pay").handlers.click();
 assert.equal(h.posts.length,0);assert.equal(h.confirms.length,1);assert.match(h.get("message").textContent,/не начата/);
 h=harness({profile:trialManual,manualFixture:true});await h.settle();
 await h.get("pay").handlers.click();assert.equal(h.posts.length,1);assert.equal(h.confirms.length,1);
 assert.deepEqual(h.posts[0].body,{order_id:OID,save_payment_method:false});
 // Actual settlement is never inferred from checkout response or timer.
 const expired={...manual,trial_status:"expired",subscription_kind:"inactive",active:false,
    paid_until:manual.trial_until};
 h=harness({profile:expired,manualFixture:true});await h.settle();
 assert.equal(h.get("pay").disabled,false);assert.equal(h.get("status").textContent,"Неактивна");
 assert.match(h.get("trial").textContent,/Бесплатный период завершён/);
 await h.get("pay").handlers.click();assert.equal(h.posts.length,1);assert.equal(h.confirms.length,0);
 h=harness({profile:manual,manualFixture:true});await h.settle();
 assert.match(h.get("trial").textContent,/переходе на оплаченный доступ/);
 assert.equal(h.get("pay").disabled,false);assert.equal(h.get("status").textContent,"Активна");
 for(const broken of [
    {...manual,trial_status:undefined},
    {...manual,trial_payment_allowed:false},
    {...manual,trial_active:true},
    {...manual,subscription_kind:"unavailable"},
    {...manual,trial_until:null}
 ]){
   h=harness({profile:broken,manualFixture:true,orders:[historical()]});await h.settle();
   assert.equal(h.get("pay").disabled,true);assert.equal(h.get("reconcile").disabled,false);
   assert.match(h.get("orders").children[0].textContent,/2000\.00/);
   assert.match(h.get("trial").textContent,/Не удалось подтвердить/);
   await h.get("pay").handlers.click();assert.equal(h.posts.length,0);
 }
 h=harness({profile:manual,manualFixture:true});await h.settle();
 h.update({...manual,trial_status:"unavailable"},[]);await h.get("pay").handlers.click();
 assert.equal(h.posts.length,0);assert.equal(h.get("pay").disabled,true);
 console.log("10 optional early payment and unpaid expiry DOM scenarios passed");
 if(process.argv.includes("--api-fixture")){
   // Exact JSON responses from actual Flask test client and SQLite (not
   // hand-authored response shapes); no HTTP socket or provider transport.
   const a=JSON.parse(fs.readFileSync(0,"utf8"));
   h=harness({...a.before,actual:a});await h.settle();
   assert.match(h.get("price").textContent,/2500\.37/);
   const initialUntil=h.get("until").textContent;
   await h.get("pay").handlers.click();
   assert.match(h.confirms[0],/2500\.37 ₽ \/ 30 дней/);
   assert.deepEqual(h.posts[1].body,a.body);
   assert.deepEqual(h.locations,["/account/tariff-preview/order/"+a.body.order_id]);
   assert.equal(h.get("until").textContent,initialUntil);
   h=harness({...a.after,actual:a});await h.settle();
   await h.get("pay").handlers.click();
   assert.deepEqual(h.posts.map(x=>x.url),["/api/account/tariff-preview/local-order"]);
   assert.deepEqual(h.locations,["/account/tariff-preview/order/"+a.body.order_id]);
   h=harness({...a.unknown,actual:{...a,local:a.historical}});await h.settle();
   assert.match(h.get("payment-note").textContent,/Ожидается подтверждение: проверьте позже, не создавая новый заказ/);
   assert.equal(h.get("reconcile").disabled,true);
   await h.get("pay").handlers.click();
   assert.deepEqual(h.posts.map(x=>x.url),["/api/account/tariff-preview/local-order"]);
   assert.deepEqual(h.locations,[]);
   console.log("3 actual HTTP transcript UI contract scenarios passed");
 }
})().catch(err=>{console.error(err);process.exitCode=1;});
