"""Offline unit checks for the test-only Windows acceptance harness."""
import socket
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import pytest

from tools.packaging import acceptance_network_guard as guard
from tools.packaging import locked_resource_probe as probe
from tools.packaging import windows_acceptance_report as report


def test_required_junit_cannot_silently_skip_or_omit_cases():
    required={"test_browser":("test_local","test_other")}
    root=ET.fromstring("""
    <testsuites><testsuite>
      <testcase classname="tests.test_browser" name="test_local[1]"/>
      <testcase classname="tests.test_browser" name="test_local[2]"><skipped/></testcase>
    </testsuite></testsuites>""")
    result=report.check_required(root,required)
    assert not result["passed"]
    assert [r["status"] for r in result["required"]]==["SKIPPED","MISSING"]


def test_required_junit_reports_only_names_and_pass_status():
    root=ET.fromstring('<testsuite><testcase classname="tests.test_browser" name="test_local"><system-out>private data</system-out></testcase></testsuite>')
    result=report.check_required(root,{"test_browser":("test_local",)})
    assert result["passed"] and "private data" not in repr(result)
    root=ET.fromstring('<testsuite><testcase classname="tests.test_browser" name="test_local"><failure>secret</failure></testcase></testsuite>')
    result=report.check_required(root,{"test_browser":("test_local",)})
    assert not result["passed"] and result["required"][0]["status"]=="FAILED" and "secret" not in repr(result)


def test_required_real_browser_parametrizations_all_present():
    root=ET.fromstring('<testsuite><testcase classname="tests.test_w5b_browser_idle" name="test_not_closed_on_form_login_captcha[1]"/></testsuite>')
    result=report.check_required(root,{"test_w5b_browser_idle":("test_not_closed_on_form_login_captcha",)})
    assert not result["passed"] and result["required"][0]["status"]=="MISSING"


def test_acceptance_socket_guard_denies_external_before_connect():
    sock=SimpleNamespace(family=socket.AF_INET)
    guard._check(sock,("127.0.0.1",1234))
    guard._check(SimpleNamespace(family=socket.AF_INET6),("::1",1234,0,0))
    with pytest.raises(OSError,match="non-loopback"):
        guard._check(sock,("kad.arbitr.ru",443))
    with pytest.raises(OSError,match="non-loopback"):
        guard._check(sock,("192.0.2.1",443))
    assert guard._loopback("localhost") and not guard._loopback("example.invalid")
    assert guard._loopback("::ffff:127.0.0.1")
    assert not guard._loopback("::ffff:192.0.2.1")


def test_collection_checks_exact_required_nodes_and_parameter_count():
    required={"test_browser":("test_local","test_other")}
    assert report.required_node_key("tests/test_browser.py::test_local[private::value]",required)==("test_browser","test_local")
    assert report.required_node_key("tests/test_browser.py::test_not_required",required) is None
    assert report.missing_collected(["tests/test_browser.py::test_local[1]"],required)==["test_browser::test_other"]


def test_full_gate_collection_orders_required_once(monkeypatch):
    monkeypatch.setenv("COURTMON_ACCEPTANCE_FULL","1")
    nodes=[SimpleNamespace(nodeid=f"tests/{m}.py::{n}[{i}]")
           for m,names in report.REQUIRED.items() for n in names
           for i in range(report.MIN_INSTANCES.get((m,n),1))]
    unrelated=SimpleNamespace(nodeid="tests/test_other.py::test_misc")
    items=[unrelated,*nodes]
    report.pytest_collection_modifyitems(None,items)
    assert items==[*nodes,unrelated]
    with pytest.raises(pytest.UsageError,match="missing from collection"):
        report.pytest_collection_modifyitems(None,[unrelated])


def test_full_gate_stops_only_on_required_skip_without_raising(monkeypatch):
    monkeypatch.setenv("COURTMON_ACCEPTANCE_FULL","1")
    session=SimpleNamespace(shouldstop=False)
    monkeypatch.setattr(report,"_session",session)
    report.pytest_sessionstart(session)
    try:
        report.pytest_runtest_logreport(SimpleNamespace(nodeid="tests/test_irrelevant.py::test_skip",
                                                       failed=False,skipped=True))
        assert not session.shouldstop
        report.pytest_runtest_logreport(SimpleNamespace(nodeid="tests/test_docsearch.py::test_explicit_start_requires_successful_setup",
                                                       failed=False,skipped=True))
        assert "test_docsearch::test_explicit_start_requires_successful_setup" in session.shouldstop
    finally:
        report.pytest_sessionfinish(session,1)


def test_locked_probe_does_not_make_missing_memory_counter_zero():
    rows={(1,1.0):{"name":"courtmonitor.exe","private_bytes":100,"working_set_bytes":50,"uss_bytes":20,
                    "private_working_set_bytes":None,"cpu_seconds":1.0}}
    result=probe.summarize(rows)
    assert result["private_bytes"]==100 and result["private_working_set_bytes"] is None
    assert result["process_count"]==1 and not probe.forbidden_children(rows)
    rows[(2,2.0)]={"name":"chrome.exe"}
    assert probe.forbidden_children(rows)==["chrome.exe"]
    assert probe.summarize(rows)["private_bytes"] is None


def test_locked_probe_never_compares_cpu_across_changed_process_identities():
    a={(1,1.0):{"cpu_seconds":1.0}}
    b={(1,2.0):{"cpu_seconds":2.0}}
    assert probe.cpu_percent(a,b,10) is None
    assert probe.cpu_percent(a,{(1,1.0):{"cpu_seconds":2.0}},10)>0
