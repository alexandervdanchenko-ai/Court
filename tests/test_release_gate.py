"""Автотесты release_gate без рекурсивного запуска реальных пяти групп."""
from __future__ import annotations

import ast
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from tools import release_gate as RG


ROOT = Path(__file__).resolve().parent.parent


def _xml(path: Path, tests=1, failures=0, errors=0, skipped=0):
    path.write_text(
        f'<testsuites><testsuite tests="{tests}" failures="{failures}" errors="{errors}" '
        f'skipped="{skipped}"></testsuite></testsuites>',
        encoding="utf-8",
    )


def _fake_pytest(monkeypatch, *, returncode=0, tests=1, failures=0, errors=0, skipped=0, output="1 passed\n"):
    calls = []

    def run(command, **kwargs):
        calls.append((list(command), kwargs))
        xml = next(Path(x.split("=", 1)[1]) for x in command if x.startswith("--junitxml="))
        _xml(xml, tests, failures, errors, skipped)
        return subprocess.CompletedProcess(command, returncode, stdout=output)

    monkeypatch.setattr(RG.subprocess, "run", run)
    return calls


def _passed_manual():
    return {item.key: {"status": "passed", "evidence": f"evidence/{item.key}.txt"} for item in RG.MANUAL_CHECKS}


def test_mapping_covers_exactly_five_declared_groups_and_real_functions():
    assert [(g.key, g.checklist) for g in RG.GROUPS] == [
        ("update-rollback", ("46", "47")),
        ("profiles-secrets", ("10", "14", "16")),
        ("mcp-boundaries", ("31", "32", "33", "34", "35")),
        ("act-submission", ("22", "28")),
        ("sqlite-restore", ("39", "40")),
    ]
    RG.validate_mapping()
    for group in RG.GROUPS:
        assert len(group.nodes) == len(set(group.nodes)), group.key
        for node in group.nodes:
            relative, function = node.split("::", 1)
            assert not relative.startswith("tests/test_ui.py")
            source = (ROOT / relative).read_text(encoding="utf-8")
            functions = {n.name for n in ast.parse(source).body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
            assert function in functions, node
    # Пустое отображение п. 33 — осознанное отсутствие прямого теста, а не потерянный пункт.
    mcp = next(g for g in RG.GROUPS if g.key == "mcp-boundaries")
    assert mcp.coverage["33"].nodes == ()


def test_selected_nodes_do_not_include_live_browser_scenarios():
    forbidden = {
        "tests/test_gas_login.py::test_password_login_with_authenticator_key",
        "tests/test_gas_login.py::test_password_login_waits_for_manual_code",
        "tests/test_mosforms.py::test_fill_access",
        "tests/test_mosforms.py::test_fill_document",
        "tests/test_w5b_browser_idle.py::test_window_closed_after_idle",
    }
    assert forbidden.isdisjoint({node for group in RG.GROUPS for node in group.nodes})
    assert "tests/test_gas_login.py::test_login_config_defaults" in RG.GROUPS[1].nodes


def test_run_group_uses_current_interpreter_explicit_nodes_and_clean_addopts(monkeypatch, tmp_path):
    monkeypatch.setenv("PYTEST_ADDOPTS", "--deselect=tests/test_security.py::test_update_digest_checked")
    calls = _fake_pytest(monkeypatch, tests=3, output="3 passed\n")
    result = RG.run_group(RG.GROUPS[0], tmp_path, timeout_s=17)
    assert result.status == RG.PASS
    assert result.passed == 3
    command, kwargs = calls[0]
    assert command[:3] == [sys.executable, "-m", "pytest"]
    assert command[-len(RG.GROUPS[0].nodes):] == list(RG.GROUPS[0].nodes)
    assert "--deselect" not in kwargs["env"].get("PYTEST_ADDOPTS", "")
    assert "PYTEST_ADDOPTS" not in kwargs["env"]
    assert kwargs["cwd"] == str(tmp_path)
    assert kwargs["timeout"] == 17
    assert kwargs["check"] is False


def test_failed_pytest_is_failed_and_output_is_preserved(monkeypatch, tmp_path):
    _fake_pytest(monkeypatch, returncode=1, tests=2, failures=1,
                 output="FAILED tests/test_security.py::test_update_digest_checked\ndefect details\n")
    result = RG.run_group(RG.GROUPS[0], tmp_path)
    assert result.status == RG.FAILED
    assert result.returncode == 1
    assert result.failures == 1
    assert "defect details" in result.output
    assert "кодом 1" in result.problem


@pytest.mark.parametrize("returncode", [0, 5])
def test_no_collected_tests_is_never_success(monkeypatch, tmp_path, returncode):
    _fake_pytest(monkeypatch, returncode=returncode, tests=0, output="no tests ran\n")
    result = RG.run_group(RG.GROUPS[0], tmp_path)
    assert result.status == RG.NO_TESTS
    assert result.problem


def test_all_skipped_is_not_a_positive_gate_result(monkeypatch, tmp_path):
    _fake_pytest(monkeypatch, returncode=0, tests=2, skipped=2, output="2 skipped\n")
    result = RG.run_group(RG.GROUPS[1], tmp_path)
    assert result.status == RG.NO_TESTS
    assert "пропущены" in result.problem


def test_zero_exit_without_junit_is_runner_error(monkeypatch, tmp_path):
    def run(command, **_kwargs):
        return subprocess.CompletedProcess(command, 0, stdout="no tests ran\n")

    monkeypatch.setattr(RG.subprocess, "run", run)
    result = RG.run_group(RG.GROUPS[0], tmp_path)
    assert result.status == RG.ERROR
    assert "JUnit XML" in result.problem


def test_contradictory_junit_failure_with_zero_exit_is_error(monkeypatch, tmp_path):
    _fake_pytest(monkeypatch, returncode=0, tests=1, failures=1)
    result = RG.run_group(RG.GROUPS[0], tmp_path)
    assert result.status == RG.ERROR
    assert "противоречит" in result.problem


def test_launch_error_is_caught_and_nonzero_at_gate_level(monkeypatch, tmp_path):
    def deny(*_args, **_kwargs):
        raise OSError("pytest executable unavailable")

    monkeypatch.setattr(RG.subprocess, "run", deny)
    result = RG.run_group(RG.GROUPS[0], tmp_path)
    assert result.status == RG.ERROR
    assert result.returncode is None
    assert "pytest executable unavailable" in result.problem

    run = RG.run_gate(tmp_path, tmp_path / "report.md", now=datetime(2026, 12, 21, tzinfo=timezone.utc))
    assert run.exit_code != 0
    assert "pytest executable unavailable" in run.report_text


def test_timeout_is_caught_and_partial_output_saved(monkeypatch, tmp_path):
    def slow(*_args, **_kwargs):
        raise subprocess.TimeoutExpired("pytest", 5, output=b"partial pytest output")

    monkeypatch.setattr(RG.subprocess, "run", slow)
    result = RG.run_group(RG.GROUPS[0], tmp_path, timeout_s=5)
    assert result.status == RG.ERROR
    assert "превысил timeout" in result.problem
    assert "partial pytest output" in result.output


def test_green_autotests_with_default_manual_state_are_pending(monkeypatch, tmp_path):
    _fake_pytest(monkeypatch, tests=1)
    report = tmp_path / "actual.md"
    run = RG.run_gate(tmp_path, report, now=datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc))
    assert run.exit_code == 2
    assert run.overall.startswith("BLOCKED / PENDING MANUAL")
    assert all(r.status == RG.PASS for r in run.results)
    assert {v["status"] for v in run.manual.values()} == {"pending"}
    assert report.read_text(encoding="utf-8") == run.report_text
    assert "PASS — все автоматические" not in run.report_text.split("## Правило выпуска")[0]


def test_manual_passed_requires_evidence(monkeypatch, tmp_path):
    _fake_pytest(monkeypatch)
    manual = _passed_manual()
    manual["M01"] = {"status": "passed", "evidence": ""}
    run = RG.run_gate(tmp_path, tmp_path / "report.md", manual)
    assert run.exit_code == 2
    assert run.manual["M01"]["status"] == "pending"
    assert "не указано" in run.manual["M01"]["evidence"]


def test_all_manual_confirmations_allow_zero_only_with_green_autotests(monkeypatch, tmp_path):
    _fake_pytest(monkeypatch)
    run = RG.run_gate(tmp_path, tmp_path / "report.md", _passed_manual())
    assert run.exit_code == 0
    assert run.overall.startswith("PASS")


def test_manual_failure_blocks_even_when_autotests_are_green(monkeypatch, tmp_path):
    _fake_pytest(monkeypatch)
    manual = _passed_manual()
    manual["M09"] = {"status": "failed", "evidence": "две одинаковые подачи на портале"}
    run = RG.run_gate(tmp_path, tmp_path / "report.md", manual)
    assert run.exit_code == 1
    assert "ручная проверка не пройдена" in run.overall
    assert "две одинаковые подачи" in run.report_text


def test_automatic_failure_cannot_be_overridden_by_manual_confirmations(monkeypatch, tmp_path):
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        failed = len(calls) == 1
        xml = next(Path(x.split("=", 1)[1]) for x in command if x.startswith("--junitxml="))
        _xml(xml, tests=2, failures=int(failed))
        return subprocess.CompletedProcess(command, int(failed), stdout="specific failure" if failed else "2 passed")

    monkeypatch.setattr(RG.subprocess, "run", run)
    run_result = RG.run_gate(tmp_path, tmp_path / "report.md", _passed_manual())
    assert run_result.exit_code == 1
    assert run_result.results[0].status == RG.FAILED
    assert len(calls) == 5  # остальные группы не скрыты и не пропущены после первого падения
    assert "specific failure" in run_result.report_text


def test_report_is_grouped_deterministic_and_does_not_replace_release_notes(monkeypatch, tmp_path):
    _fake_pytest(monkeypatch, tests=1, output="1 passed in 0.01s\n")
    path = tmp_path / "gate.md"
    first = RG.run_gate(tmp_path, path, now=datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc))
    second = RG.run_gate(tmp_path, path, now=datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc))
    normalized_1 = "\n".join(x for x in first.report_text.splitlines() if not x.startswith("- Длительность:"))
    normalized_2 = "\n".join(x for x in second.report_text.splitlines() if not x.startswith("- Длительность:"))
    assert normalized_1 == normalized_2
    positions = [first.report_text.index(f"### {i}.") for i in range(1, 6)]
    assert positions == sorted(positions)
    assert first.report_text.index("Фактический объединённый stdout/stderr pytest")
    assert RG.DEFAULT_REPORT.name == "0.69.3-commercial-gate.md"
    assert RG.DEFAULT_REPORT != ROOT / "docs" / "releases" / "0.69.3.md"


def test_manual_json_schema_rejects_unknown_or_invalid_values(tmp_path):
    path = tmp_path / "manual.json"
    path.write_text(json.dumps({"UNKNOWN": {"status": "passed", "evidence": "x"}}), encoding="utf-8")
    with pytest.raises(ValueError, match="неизвестные"):
        RG.load_manual_results(path)
    path.write_text(json.dumps({"M01": {"status": "green", "evidence": "x"}}), encoding="utf-8")
    with pytest.raises(ValueError, match="status"):
        RG.load_manual_results(path)
