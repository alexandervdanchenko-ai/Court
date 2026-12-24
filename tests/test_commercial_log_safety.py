"""Fixture-only commercial metadata sinks, no real profile or network."""
import ast
from collections import deque
from pathlib import Path
import os
import traceback
import threading
import pytest
from courtmon import actionlog as A, build_config, log_safety as S

SECRET="SYNTHETIC_UNLABELLED_PASSWORD_VALUE_ONLY"
LABELED="Authorization: Bearer SYNTHETIC_BEARER_ONLY; x-api-key=SYNTHETIC_API_KEY_ONLY"


@pytest.fixture
def env(tmp_path,monkeypatch):
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(A,"_actions",deque(maxlen=A.KEEP_ACTIONS))
    monkeypatch.setattr(A,"_state",{"dir":None,"log":None,"crash":None,"crash_file":None,"theme":""})
    monkeypatch.setattr(threading,"excepthook",threading.excepthook)
    yield tmp_path
    A.shutdown()


def test_unknown_actions_and_raw_exception_details_not_persisted(env):
    A.setup(env)
    A.set_theme(SECRET)
    A.record(SECRET)
    A.record("Кнопка: "+LABELED)
    A._actions.append("2099-01-01 00:00:00  "+SECRET)  # legacy in-memory tail must not export
    try:
        raise RuntimeError(SECRET+" "+LABELED)
    except RuntimeError as err:
        report=A.write_report(type(err),err,err.__traceback__,title=SECRET,details=LABELED)
    text=report.read_text(encoding="utf-8")
    journal=(env/"Журнал действий.log").read_text(encoding="utf-8")
    for value in (SECRET,LABELED,"SYNTHETIC_BEARER_ONLY","SYNTHETIC_API_KEY_ONLY"):
        assert value not in text and value not in journal
    assert "RuntimeError" in text and "Нажата кнопка" in text and "подробности скрыты" in text
    assert "Запуск программы" in journal


def test_old_crash_and_journal_not_read_into_new_report(env,monkeypatch):
    oldlog=env/"Журнал действий.log"
    crash=env/"аварийное завершение.tmp"
    oldlog.write_text(SECRET+" "+LABELED,encoding="utf-8")
    crash.write_text(SECRET+" "+LABELED,encoding="utf-8")
    original=Path.read_text
    def guard(self,*args,**kwargs):
        if self in (oldlog,crash):
            pytest.fail("commercial old raw log must not be read")
        return original(self,*args,**kwargs)
    with monkeypatch.context() as m:
        m.setattr(Path,"read_text",guard)
        path=A.setup(env)
        text=Path(path).read_text(encoding="utf-8")
    assert SECRET not in text and LABELED not in text
    assert "не завершён штатно" in text
    assert crash.read_text(encoding="utf-8")=="commercial session pending\n"


def _main_function(name,globals_):
    # Extract the exact source function without running main.py launcher hooks.
    root=Path(__file__).resolve().parents[1]
    source=ast.parse((root/"main.py").read_text(encoding="utf-8"))
    fn=next(n for n in source.body if isinstance(n,ast.FunctionDef) and n.name==name)
    exec(compile(ast.Module(body=[fn],type_ignores=[]),"main.py","exec"),globals_)
    return globals_[name]


def test_main_error_log_uses_safe_metadata_not_exception_value(env,monkeypatch):
    A.setup(env)
    monkeypatch.setenv("COURTMON_NONINTERACTIVE","1")
    hook=_main_function("excepthook",{"os":os,"traceback":traceback,"app_dir":lambda:env})
    try:
        raise ValueError(SECRET+" "+LABELED)
    except ValueError as err:
        hook(type(err),err,err.__traceback__)
    text=(env/"error.log").read_text(encoding="utf-8")
    assert "ValueError" in text and SECRET not in text and LABELED not in text
    reports=list(A.reports_dir().glob("Ошибка *.txt"))
    assert reports and all(SECRET not in p.read_text(encoding="utf-8") for p in reports)


def test_exit_fault_old_raw_body_not_imported(env,monkeypatch):
    A.setup(env)
    p=env/"synthetic-exit.log"
    p.write_text(SECRET+" "+LABELED,encoding="utf-8")
    report=_main_function("report_exit_fault",{"os":os,"EXIT_FAULT_LOG":p.name})
    original=Path.read_text
    with monkeypatch.context() as m:
        def guard(self,*args,**kw):
            if self==p:
                pytest.fail("old exit fault read")
            return original(self,*args,**kw)
        m.setattr(Path,"read_text",guard)
        result=report(env)
    assert SECRET not in result and LABELED not in result
    assert SECRET not in "\n".join(A.recent())


def test_commercial_mcp_raw_stream_and_web_log_suppressed(env,monkeypatch):
    from courtmon import mcp_server as M, web, paths
    monkeypatch.setattr(paths,"app_dir",lambda:env)
    M._log_append(SECRET+" "+LABELED+"\n")
    M._log(SECRET+" "+LABELED)
    M._log("сервер synthetic запущен")
    web.log(SECRET+" "+LABELED)
    text=(env/"mcp.log").read_text(encoding="utf-8")+(env/"web.log").read_text(encoding="utf-8")
    assert SECRET not in text and LABELED not in text
    assert "MCP: сервер запущен" in text and "подробности скрыты" in text


def test_personal_actions_and_raw_mcp_behavior_unchanged(env,monkeypatch):
    from courtmon import mcp_server as M,paths
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",False)
    monkeypatch.setattr(paths,"app_dir",lambda:env)
    A.setup(env)
    A.record("ordinary personal detail")
    M._log_append("ordinary personal detail\n")
    assert "ordinary personal detail" in (env/"Журнал действий.log").read_text(encoding="utf-8")
    assert "ordinary personal detail" in (env/"mcp.log").read_text(encoding="utf-8")
