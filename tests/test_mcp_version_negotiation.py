"""Synthetic stdio negotiation (not a ChatGPT or HTTPS integration test)."""
import io
import json
import pytest
from courtmon import mcp_server as M
from test_mcp_read_pages import fixture, cases

@pytest.mark.parametrize("requested,expected",[
    ("2024-11-05","2024-11-05"),
    ("2025-03-26","2025-03-26"),
    ("2025-06-18","2025-06-18"),
    ("2025-11-25","2025-06-18"),
    ("unimplemented-fixture-version","2025-06-18"),
    (None,"2025-06-18"),
    (["2025-06-18"],"2025-06-18"),
])
def test_stdio_tools_only_negotiation(requested,expected,fixture):
    db,_,_=fixture
    cases(db,2)
    messages=[
        {"jsonrpc":"2.0","id":1,"method":"initialize","params":{
            "protocolVersion":requested,"capabilities":{},"clientInfo":{"name":"fixture-host","version":"1"}}},
        {"jsonrpc":"2.0","method":"notifications/initialized"},
        {"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}},
        {"jsonrpc":"2.0","id":3,"method":"tools/call","params":{
            "name":"list_cases_page","arguments":{"limit":1}}},
        {"jsonrpc":"2.0","id":4,"method":"ping","params":{}},
    ]
    inp=io.BytesIO(("\n".join(json.dumps(x) for x in messages)+"\n").encode())
    out=io.BytesIO()
    M.serve(inp,out,db_factory=lambda:db,srv=M.COURT)
    responses=[json.loads(line) for line in out.getvalue().splitlines()]
    assert [r["id"] for r in responses]==[1,2,3,4]
    init=responses[0]["result"]
    assert init["protocolVersion"]==expected
    assert init["capabilities"]=={"tools":{"listChanged":False}}
    names={x["name"]:x for x in responses[1]["result"]["tools"]}
    for name in ("list_cases_page","case_records_page","case_documents_page","read_case_document_page"):
        tool=names[name]
        assert tool["annotations"]=={"readOnlyHint":True,"destructiveHint":False,"openWorldHint":False}
        assert tool["inputSchema"]["type"]=="object"
        assert tool["inputSchema"]["additionalProperties"] is False
    result=responses[2]["result"]
    assert result["isError"] is False
    content=json.loads(result["content"][0]["text"])
    assert len(content["cases"])==1 and content["next_cursor"]
    assert responses[3]["result"]=={}
