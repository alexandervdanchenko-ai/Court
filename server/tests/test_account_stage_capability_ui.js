/* Exact cabinet code in a disposable DOM: account-only capabilities are display-only. */
"use strict";
const fs=require("node:fs"),path=require("node:path"),vm=require("node:vm"),assert=require("node:assert/strict");
const code=fs.readFileSync(path.join(__dirname,"../admincenter/static/account_cabinet.js"),"utf8");
const profile={email:"fixture@example.invalid",active:true,payment_review:false,
  paid_until:"2027-01-30T00:00:00Z",trial_until:"2027-01-07T00:00:00Z",trial_status:"replaced",
  trial_active:false,trial_payment_allowed:true,subscription_kind:"paid",price_rub:"2000.00",period_days:30,
  auto_renew:false,auto_renew_allowed:false,legacy_auto_renew_consent:false,next_charge_at:null};
const pending={order_id:"12345678-1234-4234-8234-123456789abc",mode:"manual",state:"pending",amount:"1870.00",
  currency:"RUB",period_days:30,created_at:"2027-01-01"};
function harness({current=profile,orders=[],stage=true,mail=false,registration="disabled",authenticated=true,postResponse=null}={}) {
  const elements=new Map(),posts=[],destinations=[];
  function make(){return{textContent:"",disabled:false,hidden:false,value:"fixture@example.invalid",dataset:{},handlers:{},children:[],
    addEventListener(name,fn){this.handlers[name]=fn},replaceChildren(){this.children=[]},append(row){this.children.push(row)},
    querySelector(){return make()},reportValidity(){return true}}}
  const get=id=>{if(!elements.has(id))elements.set(id,make());return elements.get(id)};
  const meta={"court-csrf":authenticated?"fixture-csrf":null,
    "court-account-stage":stage?"read-only":null,"court-registration":stage?registration:null,
    "court-reset":stage?(mail?"enabled":"disabled"):null};
  const c={document:{getElementById:get,querySelector(selector){
      const key=/meta\[name="([^"]+)"\]/.exec(selector)?.[1];
      return meta[key]?{content:meta[key]}:null;
    },createElement:make},
    fetch:async(url,init)=>{
      if(init.method==="POST"){posts.push(url);return postResponse || {ok:false,status:404,json:async()=>({error:"Функция недоступна на данном этапе."})}}
      const data={"/api/account/me":current,"/api/account/orders":{orders},"/api/account/support/reports":{reports:[]}};
      assert.ok(Object.hasOwn(data,url),url);return{ok:true,json:async()=>data[url]};
    },
    location:{assign:v=>destinations.push(v),replace:v=>destinations.push(v)},window:{confirm:()=>true},
    URL,Date,crypto:{randomUUID:()=>pending.order_id}};
  vm.createContext(c);vm.runInContext(code,c);
  return{get,posts,destinations,settle:()=>new Promise(r=>setImmediate(r))};
}
async function forceClick(h,id){h.get(id).handlers.click();await h.settle();await h.settle()}
(async()=>{
  let h=harness({orders:[pending]});await h.settle();
  for(const id of ["pay","reconcile","renew"])assert.equal(h.get(id).disabled,true);
  assert.match(h.get("payment-note").textContent,/1870\.00.*недоступны/);
  assert.match(h.get("orders").children[0].textContent,/1870\.00.*Ожидает подтверждения/);
  await forceClick(h,"pay");await forceClick(h,"reconcile");await forceClick(h,"renew");
  assert.deepEqual(h.posts,[]);assert.deepEqual(h.destinations,[]);
  assert.match(h.get("message").textContent,/недоступно/);

  h=harness({current:{...profile,legacy_auto_renew_consent:true},orders:[pending]});await h.settle();
  assert.equal(h.get("previous-renewal").hidden,false);
  assert.equal(h.get("renew").disabled,true);assert.equal(h.get("renew").hidden,true);
  assert.match(h.get("renew-status").textContent,/Прежнее согласие сохранено/);
  await forceClick(h,"renew");assert.deepEqual(h.posts,[]);

  h=harness({current:{...profile,new_checkout_available:true}});await h.settle();
  assert.equal(h.get("pay").disabled,true);assert.match(h.get("price").textContent,/недоступна/);
  await forceClick(h,"pay");assert.deepEqual(h.posts,[]);

  h=harness({current:{...profile,active:false,payment_review:true,subscription_kind:"inactive"},orders:[{...pending,state:"credited"}]});await h.settle();
  assert.equal(h.get("status").textContent,"Требуется проверка платежа");
  assert.match(h.get("orders").children[0].textContent,/Зачислен/);
  assert.equal(h.get("message").textContent,"");

  h=harness({current:{...profile,trial_status:"active",trial_active:true,subscription_kind:"trial",paid_until:"2027-01-07T00:00:00Z"}});await h.settle();
  assert.equal(h.get("status").textContent,"Бесплатный период");assert.match(h.get("trial").textContent,/7 дней бесплатно/);
  assert.equal(h.get("pay").disabled,true);
  h=harness({current:{...profile,active:false,trial_status:"expired",trial_active:false,subscription_kind:"inactive",paid_until:null}});await h.settle();
  assert.match(h.get("payment-note").textContent,/весь интерфейс программы блокируется, кроме личного кабинета; локальные файлы сохраняются/);
  assert.equal(h.get("pay").disabled,true);

  h=harness({authenticated:false});assert.equal(h.get("enter").disabled,false);
  assert.equal(h.get("register").disabled,true);assert.equal(h.get("reset").disabled,true);
  await forceClick(h,"register");await forceClick(h,"reset");assert.deepEqual(h.posts,[]);

  h=harness({authenticated:false,mail:true});assert.equal(h.get("register").disabled,true);assert.equal(h.get("reset").disabled,false);
  await forceClick(h,"register");await forceClick(h,"reset");assert.deepEqual(h.posts,["/api/account/reset"]);

  h=harness({authenticated:false,mail:true,registration:"enabled"});
  assert.equal(h.get("register").disabled,false);assert.equal(h.get("enter").disabled,false);
  assert.equal(h.get("reset").disabled,false);
  await forceClick(h,"register");assert.deepEqual(h.posts,["/api/account/register"]);
  assert.deepEqual(h.destinations,[]);
  h=harness({authenticated:false,mail:true,registration:"unknown"});assert.equal(h.get("register").disabled,true);
  await forceClick(h,"register");assert.deepEqual(h.posts,[]);
  h=harness({stage:true,mail:true,registration:"enabled",orders:[pending]});await h.settle();
  assert.equal(h.get("pay").disabled,true);assert.equal(h.get("reconcile").disabled,true);

  for (const json of [
    async()=>{throw new SyntaxError("private HTML response fixture")},
    async()=>null,
    async()=>["private fixture"],
    async()=>"<html>private fixture</html>",
  ]) {
    h=harness({authenticated:false,mail:true,registration:"enabled",postResponse:{ok:false,status:502,json}});
    await forceClick(h,"register");
    assert.equal(h.get("message").textContent,"Сервер временно недоступен. Повторите позже.");
    assert.equal(h.get("register").disabled,false);
    assert.deepEqual(h.posts,["/api/account/register"]);
    assert.deepEqual(h.destinations,[]);
  }
  h=harness({stage:false,orders:[pending]});await h.settle();
  assert.equal(h.get("pay").disabled,false);assert.equal(h.get("reconcile").disabled,false);
  assert.match(h.get("payment-note").textContent,/1870\.00/);
  await forceClick(h,"pay");assert.deepEqual(h.posts,["/api/account/checkout"]);
  console.log("15 account-stage capability DOM scenarios passed");
})().catch(err=>{console.error(err);process.exitCode=1});
