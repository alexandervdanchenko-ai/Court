/* Production cabinet script executed in disposable synthetic DOM, no browser or network. */
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const code = fs.readFileSync(path.join(__dirname, "../admincenter/static/account_cabinet.js"),"utf8");

function harness(profile, orders) {
  const elements = new Map(), posts = [], locations = [];
  function make() {
    return {textContent:"",disabled:false,checked:false,dataset:{},handlers:{},children:[],
      addEventListener(name,fn){this.handlers[name]=fn;},replaceChildren(){this.children=[];},
      append(row){this.children.push(row);},querySelector(){return make();}};
  }
  function get(id) {if(!elements.has(id))elements.set(id,make());return elements.get(id);}
  const c = {document:{getElementById:get,querySelector:()=>({content:"synthetic-csrf"}),createElement:make},
    fetch:async (url,init)=>{
      if(init.method==="POST"){posts.push({url,body:JSON.parse(init.body)});return {ok:true,json:async()=>({state:"credited"})};}
      const responses={"/api/account/me":profile,"/api/account/orders":{orders},"/api/account/support/reports":{reports:[]}};
      assert.ok(Object.hasOwn(responses,url),"unexpected synthetic fetch");
      return {ok:true,json:async()=>responses[url]};
    },
    location:{assign:v=>locations.push(v),replace:v=>locations.push(v)},window:{confirm:()=>true},
    URL,Date,crypto:{randomUUID:()=>"11111111-1111-4111-8111-111111111111"}};
  vm.createContext(c);vm.runInContext(code,c);
  return {get,posts,locations,settle:()=>new Promise(resolve=>setImmediate(resolve))};
}
const base={email:"fixture@example.invalid",active:true,payment_review:false,
  paid_until:"2027-01-30T00:00:00Z",trial_until:"2027-01-07T00:00:00Z",trial_status:"replaced",trial_active:false,trial_payment_allowed:true,subscription_kind:"paid",
  auto_renew:false,saved_payment_method:true,price_rub:"2000.00",period_days:30,new_checkout_available:true};
const preview={...base,price_rub:"2500.37",new_checkout_available:false,
  tariff_preview:{state:"synthetic-preview",version:1},next_charge_at:null};
const pending={order_id:"12345678-1234-4234-8234-123456789abc",mode:"manual",state:"pending",amount:"2000.00",created_at:"2027-01-01"};
(async()=>{
  let h=harness(preview,[]);await h.settle();
  assert.match(h.get("price").textContent,/2500\.37.*тестовый тариф/);
  assert.equal(h.get("pay").disabled,true);assert.equal(h.get("renew").disabled,true);
  await h.get("pay").handlers.click();await h.settle();
  await h.get("renew").handlers.click();await h.settle();
  assert.equal(h.posts.length,0);

  h=harness(preview,[pending]);await h.settle();
  assert.equal(h.get("pay").disabled,false);assert.equal(h.get("reconcile").disabled,false);
  assert.match(h.get("payment-note").textContent,/2000\.00/);
  await h.get("pay").handlers.click();await h.settle();
  assert.equal(h.posts[0].body.order_id,pending.order_id);

  h=harness(preview,[{...pending,retry_available:false,amount:"2500.37"}]);await h.settle();
  assert.equal(h.get("pay").disabled,true);assert.equal(h.get("reconcile").disabled,true);
  await h.get("pay").handlers.click();await h.get("reconcile").handlers.click();await h.settle();
  assert.equal(h.posts.length,0);

  h=harness({...base,price_rub:null,period_days:null,new_checkout_available:false,tariff_preview:{state:"unavailable"}},[]);await h.settle();
  assert.equal(h.get("price").textContent,"Новый тариф пока недоступен");
  assert.equal(h.get("pay").disabled,true);

  h=harness(base,[]);await h.settle();
  assert.match(h.get("price").textContent,/2000\.00/);assert.equal(h.get("pay").disabled,false);
  console.log("5 synthetic DOM scenarios passed");
})().catch(error=>{console.error(error);process.exitCode=1;});
