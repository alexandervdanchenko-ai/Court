"""Execute exact send JavaScript with a synthetic browser. No real network."""
import ast
import contextlib
from types import SimpleNamespace
import json
from pathlib import Path
import shutil
import subprocess
import pytest

SOURCE=Path(__file__).parents[1]/"courtmon"/"gas.py"
TREE=ast.parse(SOURCE.read_text(encoding="utf-8"))
JS=next(ast.literal_eval(n.value) for n in TREE.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="SEND_JS" for t in n.targets))
NODE=r"""
const fs=require("fs");
const input=JSON.parse(fs.readFileSync(0,"utf8"));
let clicks=0, after=false;
const start="https://ej.sudrf.ru/letters/";
global.location={href:start,origin:"https://ej.sudrf.ru",pathname:"/letters/"};
if(input.mode==="wrong_origin") location={href:"https://example.invalid/letters/",origin:"https://example.invalid",pathname:"/letters/"};
global.setTimeout=(fn)=>{fn();return 1};
const btn={
 textContent:"\u041e\u0442\u043f\u0440\u0430\u0432\u0438\u0442\u044c",disabled:false,closest:()=>null,getClientRects:()=>[1],
 getAttribute:()=>null,
 click(){clicks++;after=true;
  if(input.mode==="login") location={href:"https://esia.gosuslugi.ru/login",origin:"https://esia.gosuslugi.ru",pathname:"/login"};
  if(input.mode==="history") location={href:"https://ej.sudrf.ru/history/letters/",origin:"https://ej.sudrf.ru",pathname:"/history/letters/"};
 }
};
global.document={
 getElementById(id){
  if(id==="notification-container") return {innerText:after&&input.mode==="generic_success"?"\u0423\u0441\u043f\u0435\u0448\u043d\u043e":" "};
  if(id==="subject") return after&&input.mode==="gone"?null:{value:"subject",getClientRects:()=>[1]};
  if(id==="text") return {value:"draft text"};
  return null;
 },
 querySelectorAll(sel){
  if(sel==="button") return input.mode==="multiple"?[btn,btn]:[btn];
  if(sel.includes("alert-danger")) return after&&input.mode==="error"?[{innerText:"Validation error"}]:[];
  if(sel.includes("alert-success")) return after&&input.mode==="negative_message"?[{innerText:"\u041d\u0435 \u043f\u0440\u0438\u043d\u044f\u0442\u043e"}]:[];
  return [];
 }
};
(async()=>{let result=await eval(input.js); console.log(JSON.stringify({result,clicks}));})().catch(err=>{console.error(err);process.exit(1)});
"""
@pytest.mark.parametrize("mode,expected_clicks",[
 ("login",1),("history",1),("gone",1),("generic_success",1),("negative_message",1),
 ("error",1),("timeout",1),("wrong_origin",0),("multiple",0)])
def test_send_js_never_confirms_unbound_ack(mode,expected_clicks):
    node=shutil.which("node")
    if not node: pytest.skip("Node required for synthetic JS execution")
    proc=subprocess.run([node,"-e",NODE],input=json.dumps({"mode":mode,"js":JS}),text=True,encoding="utf-8",capture_output=True,timeout=10)
    assert proc.returncode==0,proc.stderr
    output=json.loads(proc.stdout)
    assert output["clicks"]==expected_clicks
    assert output["result"]["ok"] is False
    if expected_clicks:
        assert output["result"]["uncertain"] is True

def test_driver_unbound_success_result_cannot_escape():
    func=next(n for n in TREE.body if isinstance(n,ast.FunctionDef) and n.name=="send_letter")
    class Tab:
        def eval(self,js,**kw):
            return {"ok":True,"message":"generic"} if js==JS else True
    class Chrome:
        def running(self):return True
        def tab(self,*args):return contextlib.nullcontext(Tab())
    scope=dict(chrome=lambda db:Chrome(),_hold=lambda *args:contextlib.nullcontext(),LETTERS_URL="https://ej.sudrf.ru/letters/",SEND_JS=JS,
        snapshot=lambda *args:None,_test_scope=SimpleNamespace(deny_unverified_external_operation=lambda:None))
    exec(compile(ast.Module(body=[func],type_ignores=[]),str(SOURCE),"exec"),scope)
    with pytest.raises(RuntimeError):
        scope["send_letter"](None)
