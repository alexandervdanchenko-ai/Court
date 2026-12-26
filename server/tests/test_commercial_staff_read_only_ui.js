"use strict";
const vm=require("node:vm"),fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const source=fs.readFileSync(path.join(__dirname,"../admincenter/static/staff.js"),"utf8");
const absent=new Set(["owner-tools","block","extend","mail-import","mail-file","days","reason","summary-apply"]);
const nodes=new Map(),posts=[],errors=[];
function node(tag="div"){
  return {tag,children:[],dataset:{},handlers:{},textContent:"",hidden:false,
    append(...x){this.children.push(...x)},replaceChildren(){this.children=[]},
    setAttribute(){},addEventListener(k,v){this.handlers[k]=v},
    querySelectorAll(tag){return this.children.flatMap(n=>[(n.tag===tag)?n:null,...n.querySelectorAll(tag)].filter(Boolean))}};
}
function get(id){if(absent.has(id))return null;if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);}
const account={id:1,email:"fixture@example.invalid",open_reports:1,status:"active",access_state:"owner_complimentary"};
const detail={...account,entitlement:{active:true,subscription_kind:"complimentary"},desktop_permits:[],orders:[],
  reports:[{report_id:"fixture",status:"new",received_at:null,report:{os:"fixture",os_build:"fixture",app_version:"fixture",build:"fixture",events:[]}}]};
const c=vm.createContext({document:{getElementById:get,createElement:node,querySelector(q){
  if(q.includes("court-staff-stage"))return{content:"read-only"};if(q.includes("court-staff-csrf"))return{content:"fixture"};return null;
}},URLSearchParams,location:{replace(){},assign(){}},confirm(){throw Error("write prompt unavailable")},
fetch:async(url,init)=>{if(init.method==="POST"){posts.push(url);return{ok:true,json:async()=>({ok:true})}}
  const p=url.replace("/api/staff/","");
  const data=p==="me"?{role:"owner",email:"fixture@example.invalid"}:p.startsWith("accounts?")?{accounts:[account]}:p==="accounts/1"?detail:p==="audit"?{audit:[]}:p.startsWith("payments?")?{payments:[],next:null}:null;
  assert.ok(data,p);return{ok:true,json:async()=>data};
}});
(async()=>{
  vm.runInContext(source,c);
  await new Promise(resolve=>setImmediate(resolve));
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(get("message").textContent,"");
  const button=get("accounts").querySelectorAll("button")[0];assert.ok(button);
  button.handlers.click();
  await new Promise(resolve=>setImmediate(resolve));
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(get("message").textContent,"");
  assert.equal(get("reports").querySelectorAll("button").length,0);
  assert.ok(get("reports").children.length);
  for(const p of ["accounts/1/license","reports/fixture/status","reports/import-email"])await assert.rejects(c.api(p,{}));
  assert.deepEqual(posts,[]);
  await c.api("logout",{});assert.deepEqual(posts,["/api/staff/logout"]);
  console.log("read-only staff DOM, report controls and forced POST guard passed");
})().catch(err=>{console.error(err);process.exitCode=1});
