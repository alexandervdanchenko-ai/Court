"use strict";
const assert = require("node:assert/strict");
const test = require("node:test");
const vm = require("node:vm");
const source = require("node:fs").readFileSync(require("node:path").join(__dirname,"../admincenter/static/account_cabinet.js"),"utf8");
const profile = {
  subscription_kind:"complimentary", active:true, paid_until:null, payment_review:false,
  trial_payment_allowed:false, trial_active:false, trial_status:"unavailable",
  trial_until:"2026-03-01T10:00:00+00:00", email:"test@example.invalid", auto_renew:false,
  new_checkout_available:true, period_days:30, price_rub:"500"
};
const unknown = "Не удалось подтвердить состояние пробного периода. Обновите кабинет.";
const owner = "Бессрочный доступ владельца";
const noTrial = "Пробный период не применяется";
const stage = "Оплата и сверка платежей пока недоступны. История сохранена.";
async function render(me,readOnly=false,orders=[]) {
  const elements = {}, calls = [];
  const element = () => ({textContent:"", dataset:{}, addEventListener(){}, replaceChildren(){}, append(){}});
  const document = {
    createElement:element, getElementById:id=>elements[id]??=element(),
    querySelector:key=>key.includes("court-csrf") ? {content:"fixture"} :
      readOnly && key.includes("court-account-stage") ? {content:"read-only"} : null
  };
  async function fetch(url,options){
    calls.push([url,options.method || "GET"]);
    return {ok:true,json:async()=>({"/api/account/orders":{orders},"/api/account/me":me,
      "/api/account/support/reports":{reports:[]}}[url])};
  }
  vm.runInNewContext(source,{document,fetch});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(elements.message.textContent,"");
  assert.deepEqual(calls,["orders","me","support/reports"].map(path=>["/api/account/"+path,"GET"]));
  return elements;
}
for(const readOnly of [false,true]) {
  test("owner, readOnly="+readOnly,async()=>{
    const e=await render(profile,readOnly);
    console.log([e.status,e.until,e.trial,e["payment-note"]].map(el=>el.textContent));
    assert.equal(e.status.textContent,owner);
    assert.equal(e.trial.textContent,noTrial);
    assert.equal(e.until.textContent,"—");
    assert.ok(!e["payment-note"].textContent.includes(unknown));
    if(readOnly) assert.equal(e["payment-note"].textContent,stage);
    assert.equal(e.pay.disabled,true);
    assert.equal(e.reconcile.disabled,true);
  });
  test("pending order unchanged, readOnly="+readOnly,async()=>{
    const e=await render(profile,readOnly,[{mode:"manual",state:"pending",amount:"500",order_id:"12345678-1234-4123-a123-123456789012"}]);
    assert.equal(e.pay.disabled,true);
    assert.equal(e.reconcile.disabled,readOnly);
    assert.ok(e["payment-note"].textContent.includes(readOnly ? stage : "незавершённый платёж"));
  });
}
const invalid = {
  subscription_kind:["unknown","inactive","blocked","trial","paid",null],
  active:[false,1,"true"], payment_review:[true,0,"false"], paid_until:["",profile.trial_until,false],
  trial_payment_allowed:[true,0,"false"], trial_active:[true,0,"false"], trial_status:["active","expired","replaced","unknown"],
  trial_until:[null,0,"bad","2026-02-30T10:00:00Z","2026-03-01T24:00:00Z"],
  blocked:[true,"false"],status:["blocked","inactive"],firm_status:["blocked"]
};
for(const [field,values] of Object.entries(invalid)){
  if(Object.hasOwn(profile,field)) values.push(undefined);
  for(const value of values) test("fallback "+field+"="+JSON.stringify(value),async()=>{
    const me={...profile,[field]:value};
    if(value===undefined) delete me[field];
    const e=await render(me);
    assert.equal(e.trial.textContent,unknown);
    assert.equal(e.status.textContent,me.payment_review?"Требуется проверка платежа":me.active?"Активна":"Неактивна");
    assert.ok(e["payment-note"].textContent.includes(unknown));
    assert.equal(e.pay.disabled,true);
  });
}
for(const [state,kind,label] of [["active","trial","7 дней бесплатно"],["expired","inactive","Бесплатный период завершён:"],["replaced","paid","Бесплатный период завершён при переходе"]]){
  test("ordinary "+state,async()=>{
    const e=await render({...profile,trial_status:state,trial_active:state==="active",trial_payment_allowed:true,
      subscription_kind:kind,active:state!=="expired",paid_until:kind==="paid"?profile.trial_until:null});
    assert.ok(e.trial.textContent.startsWith(label));
    assert.equal(e.pay.disabled,false);
  });
}
