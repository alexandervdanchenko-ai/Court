"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const { createHash, webcrypto } = require("node:crypto");
const { TextEncoder } = require("node:util");
const SOURCE = fs.readFileSync(path.join(__dirname, "../admincenter/static/account_challenge.js"), "utf8");
const CONTRACT = "courtmon-registration/2";
const MODE = "ordinary-contract-v2";
function doc(version, text) { return {version,sha256:createHash("sha256").update(text,"utf8").digest("hex"),text}; }
function preview(version="2026-12-27") { return {registration_policy:{contract:CONTRACT,terms:doc(version,"Условия бесплатной регистрации"),privacy_notice:doc(version,"Политика обработки персональных данных <b>текст</b>")}}; }
function response(data,ok=true){ return {ok,json:async()=>data}; }
function plain(value){return JSON.parse(JSON.stringify(value));}
function element(){const handlers=new Map();return {textContent:"",value:"",checked:false,disabled:false,hidden:false,addEventListener(event,handler){handlers.set(event,handler);},async fire(event){await handlers.get(event)?.({preventDefault(){}});}};}
function harness({challenge=false,mode=MODE,pathname="/account/verify",hash="#token="+"A".repeat(43),crypto=webcrypto}={}){
 const ids=["registration-policy","policy-status","policy-terms","policy-privacy-notice","accept-terms","acknowledge-privacy-notice","refresh-policy"];
 if(challenge) ids.push("challenge","message","password","submit");
 const elements=Object.fromEntries(ids.map(id=>[id,element()])),calls=[],replies=[],historyCalls=[];
 const context=vm.createContext({crypto,TextEncoder,URLSearchParams,location:{pathname,hash},history:{replaceState(...args){historyCalls.push(args);}},document:{getElementById(id){return elements[id]||null;},querySelector(){return {content:mode};}},async fetch(url,options){calls.push({url,method:options.method,body:JSON.parse(options.body),credentials:options.credentials,cache:options.cache});assert.ok(replies.length,`Unexpected request: ${url}`);const next=replies.shift();return typeof next==="function"?next():next;}});
 function start(){vm.runInContext(SOURCE,context);return context.CourtRegistrationPolicy;}
 return {elements,calls,replies,historyCalls,start};
}
function selected(expected){const {terms,privacy_notice}=expected.registration_policy;return {contract:CONTRACT,terms:{accepted:true,version:terms.version,sha256:terms.sha256},privacy_notice:{acknowledged:true,version:privacy_notice.version,sha256:privacy_notice.sha256}};}
async function tickBoth(h){h.elements["accept-terms"].checked=true;await h.elements["accept-terms"].fire("change");h.elements["acknowledge-privacy-notice"].checked=true;await h.elements["acknowledge-privacy-notice"].fire("change");}
async function waitFor(predicate){for(let attempt=0;attempt<100;attempt++){if(predicate())return;await new Promise(resolve=>setTimeout(resolve,5));}assert.fail("Expected UI state not reached");}

test("V2 requires two separate acknowledgements and preserves literal text",async()=>{
 const h=harness(),data=preview();h.replies.push(response(data));const controller=h.start().controller(()=>{});assert.equal(await controller.load(),true);assert.equal(controller.selection(),null);assert.equal(h.elements["policy-privacy-notice"].textContent,data.registration_policy.privacy_notice.text);
 assert.deepEqual(h.calls[0],{url:"/api/account/register",method:"POST",body:{policy_preview:true},credentials:"same-origin",cache:"no-store"});
 h.elements["accept-terms"].checked=true;assert.equal(controller.selection(),null);h.elements["accept-terms"].checked=false;h.elements["acknowledge-privacy-notice"].checked=true;assert.equal(controller.selection(),null);await tickBoth(h);assert.deepEqual(plain(controller.selection()),selected(data));assert.equal(Object.hasOwn(controller.selection().privacy_notice,"accepted"),false);
});
test("legacy, malformed, wrong-contract and invalid hashes fail closed",async t=>{
 const cases=[
 ["legacy offer/consent",{registration_policy:{offer:doc("1","Оферта"),consent:doc("1","Согласие")}}],
 ["wrong contract",{registration_policy:{...preview().registration_policy,contract:"courtmon-registration/1"}}],
 ["unknown extra field",{registration_policy:{...preview().registration_policy,extra:true}}],
 ["hash mismatch",{registration_policy:{...preview().registration_policy,terms:{...preview().registration_policy.terms,sha256:"0".repeat(64)}}}],
 ["identical documents",{registration_policy:{...preview().registration_policy,privacy_notice:preview().registration_policy.terms}}],
 ["malformed privacy document",{registration_policy:{...preview().registration_policy,privacy_notice:{version:"1",sha256:"0".repeat(64)}}}],
 ];for(const [label,invalid] of cases)await t.test(label,async()=>{const h=harness();h.replies.push(response(invalid));const controller=h.start().controller(()=>{});assert.equal(await controller.load(),false);assert.equal(controller.selection(),null);assert.equal(h.elements["accept-terms"].disabled,true);assert.equal(h.elements["acknowledge-privacy-notice"].disabled,true);assert.equal(h.elements["policy-terms"].textContent,"");assert.equal(h.elements["policy-privacy-notice"].textContent,"");});
});
test("without browser SHA-256 support, registration stays disabled",async()=>{const h=harness({crypto:null});h.replies.push(response(preview()));const controller=h.start().controller(()=>{});assert.equal(await controller.load(),false);assert.equal(controller.selection(),null);assert.equal(h.elements["accept-terms"].disabled,true);});
test("refresh invalidates old acknowledgements before loading new documents",async()=>{
 const h=harness(),first=preview("version-1"),second=preview("version-2");second.registration_policy.terms=doc("version-2","Обновлённые условия бесплатной регистрации");h.replies.push(response(first));const controller=h.start().controller(()=>{});assert.equal(await controller.load(),true);await tickBoth(h);assert.deepEqual(plain(controller.selection()),selected(first));let finish;h.replies.push(()=>new Promise(resolve=>{finish=resolve;}));const pending=controller.load();assert.equal(controller.selection(),null);assert.equal(h.elements["accept-terms"].checked,false);assert.equal(h.elements["acknowledge-privacy-notice"].checked,false);finish(response(second));assert.equal(await pending,true);assert.equal(controller.selection(),null);await tickBoth(h);assert.deepEqual(plain(controller.selection()),selected(second));
});
test("email verification fetches fresh V2 documents and sends exact payload",async()=>{
 const h=harness({challenge:true}),data=preview("verification-version");h.replies.push(response(data),response({ok:true}));h.start();await waitFor(()=>!h.elements["accept-terms"].disabled);assert.equal(h.elements.submit.disabled,true);h.elements.password.value="fixture-password";await h.elements.challenge.fire("submit");assert.equal(h.calls.length,1);await tickBoth(h);assert.equal(h.elements.submit.disabled,false);await h.elements.challenge.fire("submit");assert.deepEqual(h.calls.map(call=>call.url),["/api/account/register","/api/account/verify"]);assert.deepEqual(h.calls[1].body,{token:"A".repeat(43),password:"fixture-password",acceptance:selected(data)});assert.equal(h.elements.challenge.hidden,true);assert.equal(h.elements.password.value,"");
});
test("old registration mode is not accepted as owner mode",()=>{const h=harness({challenge:true,mode:"ordinary"});h.start();assert.equal(h.elements.challenge.hidden,true);assert.equal(h.calls.length,0);});
test("owner verification and password reset keep prior payload shape",async t=>{for(const scenario of [{mode:"owner",pathname:"/account/verify",expected:"/api/account/verify"},{mode:"reset",pathname:"/account/reset",expected:"/api/account/reset/complete"}])await t.test(scenario.expected,async()=>{const h=harness({challenge:true,...scenario});h.replies.push(response({ok:true}));h.start();h.elements.password.value="fixture-password";await h.elements.challenge.fire("submit");assert.equal(h.calls.length,1);assert.equal(h.calls[0].url,scenario.expected);assert.deepEqual(h.calls[0].body,{token:"A".repeat(43),password:"fixture-password"});});});
