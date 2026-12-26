"use strict";
const {test}=require("node:test"), assert=require("node:assert/strict"), fs=require("node:fs"), vm=require("node:vm"), path=require("node:path");
const {webcrypto,createHash}=require("node:crypto");
const {TextEncoder}=require("node:util");
const base=path.join(__dirname,"../admincenter/static");
const cabinet=fs.readFileSync(path.join(base,"account_cabinet.js"),"utf8");
const challenge=fs.readFileSync(path.join(base,"account_challenge.js"),"utf8");
function doc(text, version){return {text,version,sha256:createHash("sha256").update(text,"utf8").digest("hex")}}
const first={offer:doc("Фиктивная оферта <img src=x onerror=alert(1)>\nстрока", "fixture-v1"),consent:doc("Отдельное фиктивное согласие <script>literal</script>","fixture-c1")};
const second={offer:doc("Фиктивная новая оферта", "fixture-v2"),consent:doc("Фиктивное новое согласие", "fixture-c2")};
const token="a".repeat(43);
const expected=p=>Object.fromEntries(Object.entries(p).map(([k,v])=>[k,{accepted:true,version:v.version,sha256:v.sha256}]));
function harness({mode="ordinary",stage=false,invite=false,kind="cabinet",policy=first,secure=true,badToken=false}={}){
  const elements=new Map(), posts=[], queue=[], history=[], destinations=[];
  const state={policy,previewUnavailable:false};
  function make(id){return{id,hidden:false,disabled:false,checked:false,textContent:"",value:id==="email"?"fixture@example.invalid":id==="password"?"fixture-only-password":"",handlers:{},
    set innerHTML(_) {throw new Error("Unsafe HTML write")}, reportValidity(){return true},addEventListener(k,f){this.handlers[k]=f}}}
  const get=id=>{if(id==="challenge"&&kind==="cabinet")return null;if(!elements.has(id))elements.set(id,make(id));return elements.get(id)};
  const meta={"court-registration-mode":mode,"court-account-stage":stage?"read-only":null,"court-registration":stage?(invite?"enabled":"disabled"):null,"court-reset":stage?"enabled":null};
  const location={pathname:kind==="cabinet"?"/account":kind==="verify"?"/account/verify":"/account/reset",hash:badToken?"#token=invalid":kind==="cabinet"?"":"#token="+token,replace:v=>destinations.push(v)};
  const c={document:{getElementById:get,querySelector(sel){const k=/meta\[name="([^"]+)"\]/.exec(sel)?.[1];return meta[k]?{content:meta[k]}:null}},location,
    history:{replaceState(...a){history.push(a)}},URLSearchParams,TextEncoder,crypto:secure?webcrypto:undefined,console,
    fetch:async(url,init)=>{
      const body=JSON.parse(init.body);posts.push({url,body,cache:init.cache});
      if(body.policy_preview===true){let p=state.policy;return {ok:!state.previewUnavailable,json:async()=>({registration_policy:p})};}
      if(queue.length){const q=queue.shift();if(q.policy)state.policy=q.policy;return{ok:q.ok,json:async()=>q.data}}
      return {ok:true,json:async()=>({ok:true,message:"Проверьте почту"})};
    }};
  vm.createContext(c); if(mode==="ordinary"||kind!=="cabinet")vm.runInContext(challenge,c); if(kind==="cabinet")vm.runInContext(cabinet,c);
  return {get,posts,queue,history,state,destinations,fire(id,event){return get(id).handlers[event]({preventDefault(){}})},check(id){get(id).checked=true;this.fire(id,"change")}};
}
async function until(fn){for(let i=0;i<100;i++){if(fn())return;await new Promise(r=>setTimeout(r,5))}throw Error("UI did not settle")}
async function preview(h){h.fire("register","click");await until(()=>h.get("refresh-policy").disabled===false&&h.posts.length===1)}
function submissionPosts(h){return h.posts.filter(x=>!x.body.policy_preview)}

test("ordinary cabinet previews before email or checkbox; literal safe text and two separate choices",async()=>{
  const h=harness();await preview(h);
  assert.deepEqual(h.posts[0].body,{policy_preview:true});assert.equal(h.posts[0].cache,"no-store");
  assert.equal(h.get("policy-offer").textContent,first.offer.text);assert.equal(h.get("policy-consent").textContent,first.consent.text);
  assert.equal(h.get("accept-offer").checked,false);assert.equal(h.get("accept-consent").checked,false);
  assert.equal(h.get("register").disabled,true);h.fire("register","click");assert.equal(submissionPosts(h).length,0);
  h.check("accept-offer");assert.equal(h.get("register").disabled,true);h.fire("register","click");assert.equal(submissionPosts(h).length,0);
  h.check("accept-consent");assert.equal(h.get("register").disabled,false);h.fire("register","click");await until(()=>h.get("accept-offer").checked===false);
  assert.deepEqual(submissionPosts(h),[{url:"/api/account/register",body:{email:"fixture@example.invalid",acceptance:expected(first)},cache:"no-store"}]);
});
test("stale registration reloads policy and requires renewed choices without auto-request",async()=>{
  const h=harness();await preview(h);h.check("accept-offer");h.check("accept-consent");
  h.queue.push({ok:false,data:{error:"Документы обновились"},policy:second});h.fire("register","click");
  await until(()=>h.get("policy-offer").textContent===second.offer.text&&h.get("refresh-policy").disabled===false);
  assert.equal(h.get("accept-offer").checked,false);assert.equal(h.get("accept-consent").checked,false);
  assert.equal(submissionPosts(h).length,1);h.check("accept-offer");h.check("accept-consent");h.fire("register","click");await until(()=>submissionPosts(h).length===2);
  assert.deepEqual(submissionPosts(h)[1].body.acceptance,expected(second));
});
test("mismatched digest or insecure crypto fails closed and never sends email",async()=>{
  for(const opts of [{policy:{...first,offer:{...first.offer,sha256:"0".repeat(64)}}},{secure:false}]){
    const h=harness(opts);await preview(h);assert.equal(h.get("policy-offer").textContent,"");assert.equal(h.get("accept-offer").disabled,true);
    assert.match(h.get("policy-status").textContent,/Регистрация недоступна/);h.fire("register","click");await until(()=>h.posts.length===2);assert.equal(submissionPosts(h).length,0);
  }
});
test("unavailable preview fails closed, refresh allows recovery without prechecking",async()=>{
  const h=harness();h.state.previewUnavailable=true;await preview(h);assert.equal(h.get("accept-consent").disabled,true);assert.equal(submissionPosts(h).length,0);
  h.state.previewUnavailable=false;h.fire("refresh-policy","click");await until(()=>h.get("policy-offer").textContent===first.offer.text);
  assert.equal(h.get("accept-offer").checked,false);assert.equal(h.get("accept-consent").checked,false);
});
test("ordinary verification clears fragment and requires current docs; stale reload retains exact token",async()=>{
  const h=harness({kind:"verify"});await until(()=>h.get("policy-offer").textContent===first.offer.text);
  assert.equal(h.history.length,1);assert.equal(h.history[0][2],"/account/verify");assert.equal(h.get("submit").disabled,true);
  h.fire("challenge","submit");assert.equal(submissionPosts(h).length,0);h.check("accept-offer");h.fire("challenge","submit");assert.equal(submissionPosts(h).length,0);
  h.check("accept-consent");h.queue.push({ok:false,data:{error:"Документы обновились"},policy:second});h.fire("challenge","submit");
  await until(()=>h.get("policy-offer").textContent===second.offer.text&&h.get("refresh-policy").disabled===false);
  assert.equal(h.get("accept-offer").checked,false);assert.equal(h.get("accept-consent").checked,false);assert.equal(submissionPosts(h).length,1);
  assert.equal(submissionPosts(h)[0].body.token,token);assert.deepEqual(submissionPosts(h)[0].body.acceptance,expected(first));
  h.get("password").value="fixture-only-password";h.check("accept-offer");h.check("accept-consent");h.fire("challenge","submit");await until(()=>h.get("challenge").hidden===true);
  assert.deepEqual(submissionPosts(h)[1].body.acceptance,expected(second));assert.equal(submissionPosts(h)[1].body.token,token);assert.equal(h.get("password").value,"");
});
test("closed default and invite-only owner path preserve legacy distinct requests",async()=>{
  let h=harness({mode:"disabled"});assert.equal(h.get("register").disabled,true);h.fire("register","click");assert.equal(h.posts.length,0);
  h=harness({mode:"owner",stage:true,invite:true});h.fire("register","click");await until(()=>h.posts.length===1);assert.deepEqual(h.posts[0].body,{email:"fixture@example.invalid"});
  h=harness({mode:"owner",kind:"verify"});h.fire("challenge","submit");await until(()=>h.get("challenge").hidden===true);assert.deepEqual(h.posts[0].body,{token,password:"fixture-only-password"});
  h=harness({mode:"reset",kind:"reset"});h.fire("challenge","submit");await until(()=>h.get("challenge").hidden===true);assert.deepEqual(h.posts[0].body,{token,password:"fixture-only-password"});assert.equal(h.posts[0].url,"/api/account/reset/complete");
  h=harness({mode:"disabled",kind:"verify"});assert.equal(h.get("challenge").hidden,true);assert.equal(h.posts.length,0);
  h=harness({kind:"verify",badToken:true});assert.equal(h.get("challenge").hidden,true);assert.equal(h.posts.length,0);
});
