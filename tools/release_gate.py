#!/usr/bin/env python3
"""Воспроизводимый гейт пяти приоритетных групп SECURITY_CHECKLIST.

Автотесты запускаются только через текущий интерпретатор и явно перечисленные
pytest node ids. Зелёные автотесты не разрешают выпуск: без подтверждённых
ручных проверок итог BLOCKED / PENDING MANUAL и код выхода 2.

Коды выхода: 0 — все автоматические и ручные проверки подтверждены;
1 — падение/ошибка автотестов или отрицательная ручная проверка;
2 — автотесты зелёные, но ручные проверки ожидаются; 3 — ошибка самого гейта.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Mapping, Sequence

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REPORT = ROOT / "docs" / "releases" / "0.69.3-commercial-gate.md"
DEFAULT_TIMEOUT_S = 900

PASS = "PASS"
FAILED = "FAILED"
NO_TESTS = "NO_TESTS"
ERROR = "ERROR"


@dataclass(frozen=True)
class Coverage:
    """Что именно доказывает набор тестов для одного пункта чек-листа."""

    nodes: tuple[str, ...]
    note: str


@dataclass(frozen=True)
class GateGroup:
    key: str
    title: str
    checklist: tuple[str, ...]
    coverage: Mapping[str, Coverage]
    manual: tuple[str, ...]

    @property
    def nodes(self) -> tuple[str, ...]:
        # Один тест может подтверждать несколько пунктов, но запускается в группе один раз.
        return tuple(dict.fromkeys(node for item in self.checklist for node in self.coverage[item].nodes))


@dataclass(frozen=True)
class ManualCheck:
    key: str
    checklist: str
    text: str


GROUPS: tuple[GateGroup, ...] = (
    GateGroup(
        "update-rollback",
        "Автообновление и откат",
        ("46", "47"),
        {
            "46": Coverage(
                (
                    "tests/test_security.py::test_update_digest_checked",
                    "tests/test_security.py::test_update_rejects_manual_upload",
                    "tests/test_w3a2_paths.py::test_latest_reports_package",
                    "tests/test_w3a2_paths.py::test_download_rejects_wrong_signature",
                    "tests/test_w3a2_layout.py::test_install_package_corrupt_does_not_switch",
                    "tests/test_w3a2_layout.py::test_install_package_rejects_bad_archive",
                    "tests/test_w3a3_rollback.py::test_rejected_release_not_installed_again",
                    "tests/test_w3a3_rollback.py::test_rollback_refuses_damaged_previous",
                ),
                "SHA-256, происхождение asset от GitHub Actions, сигнатура ZIP, манифест и запрет отменённой версии; "
                "это не проверка Authenticode реального EXE/установщика.",
            ),
            "47": Coverage(
                (
                    "tests/test_updater.py::test_install_retries_busy_file",
                    "tests/test_updater.py::test_install_explains_onedrive",
                    "tests/test_w3a2_layout.py::test_install_package_interrupted_extraction",
                    "tests/test_w3a3_migrate.py::test_migrate_installs_layout_and_retargets",
                    "tests/test_w3a3_migrate.py::test_interrupted_migration_leaves_working_install",
                    "tests/test_w3a3_rollback.py::test_rollback_switches_and_rejects",
                    "tests/test_w3a3_rollback.py::test_rollback_refused_when_previous_cannot_open_database",
                    "tests/test_w3a3_rollback.py::test_auto_rollback_after_repeated_start_failures",
                    "tests/test_w3a3_rollback.py::test_no_auto_rollback_to_version_that_cannot_open_database",
                    "tests/test_w3a3_schema.py::test_install_makes_backup_before_switch",
                ),
                "Модели прерывания распаковки и миграции, переключение current/previous, сторож запуска и резервная "
                "копия перед сменой версии; реальное выключение питания и старая производственная база не моделируются.",
            ),
        },
        ("M02", "M03", "M04", "M05"),
    ),
    GateGroup(
        "profiles-secrets",
        "Защита профилей браузера и кодов Госуслуг",
        ("10", "14", "16"),
        {
            "10": Coverage(
                (
                    "tests/test_security.py::test_read_file_boundaries",
                    "tests/test_security.py::test_sync_cannot_touch_private_settings",
                    "tests/test_sync.py::test_merge_and_edit",
                ),
                "Границы чтения файлов программы и неперенос личных настроек между базами; права ACL другого "
                "пользователя Windows этими тестами не проверяются.",
            ),
            "14": Coverage(
                (
                    "tests/test_security.py::test_secret_keys",
                    "tests/test_security.py::test_secrets_encrypted_at_rest",
                    "tests/test_security.py::test_foreign_secret_is_empty",
                    "tests/test_security.py::test_dpapi_roundtrip_windows",
                    "tests/test_gas_login.py::test_login_config_defaults",
                ),
                "Классификация секретов, шифрование на диске, чужой DPAPI-ключ и реальный DPAPI roundtrip на Windows; "
                "аргументы процессов и все артефакты поставки требуют отдельного осмотра.",
            ),
            "16": Coverage(
                (
                    "tests/test_otp_dialog.py::test_code_from_program_window",
                    "tests/test_otp_dialog.py::test_wrong_code_asks_again_then_browser",
                    "tests/test_otp_dialog.py::test_background_never_asks",
                    "tests/test_actionlog.py::test_report_contains_error_and_actions",
                    "tests/test_actionlog.py::test_clicks_recorded",
                ),
                "Жизненный цикл ввода OTP и общие ограничения журнала действий; прямого теста отсутствия реального "
                "одноразового кода во всех логах, отчётах и уведомлениях нет.",
            ),
        },
        ("M01", "M06"),
    ),
    GateGroup(
        "mcp-boundaries",
        "Границы доступа MCP",
        ("31", "32", "33", "34", "35"),
        {
            "31": Coverage(
                (
                    "tests/test_appctl.py::test_tools_registered",
                    "tests/test_mcp.py::test_protocol_roundtrip",
                    "tests/test_mcp.py::test_read_tools",
                    "tests/test_mcp.py::test_write_tools",
                    "tests/test_mcp.py::test_delete_deadline_calendar_and_parallel",
                ),
                "Регистрация readOnlyHint для app_status/app_update, отдельные сценарии чтения/записи и confirm для "
                "удаления; полный матричный аудит каждого read-only инструмента остаётся ручной проверкой.",
            ),
            "32": Coverage(
                (
                    "tests/test_security.py::test_read_file_boundaries",
                    "tests/test_security.py::test_save_document_rejects_programs",
                    "tests/test_mcp.py::test_write_tools",
                ),
                "Отказ при чтении вне папки дела, обходе через '..', доступе к базе и сохранении исполняемых файлов; "
                "реальные junction/symlink и каждый инструмент отдельно не покрыты.",
            ),
            "33": Coverage(
                (),
                "Прямого автотеста prompt injection из сайта, письма, PDF или ответа модели не найдено; пункт нельзя "
                "считать подтверждённым смежными тестами MCP.",
            ),
            "34": Coverage(
                (
                    "tests/test_mcp.py::test_write_tools",
                    "tests/test_gas_letter.py::test_file_checks",
                ),
                "Только предварительная проверка вложений и ошибка prepare_gas_appeal до заполнения формы; показ "
                "получателя/аккаунта и подтверждение в программе перед реальной отправкой не проверяются.",
            ),
            "35": Coverage(
                (
                    "tests/test_mcp.py::test_main_mcp_subprocess",
                    "tests/test_w4c_mcp_lazy.py::test_calls_succeed",
                    "tests/test_w4c_mcp_lazy.py::test_case_card_without_network_stack",
                ),
                "MCP и типовые вызовы работают без модели, карточка дела не загружает сетевой стек; минимизация "
                "материалов клиента и продолжение обычного мониторинга при отказе модели проверяются вручную.",
            ),
        },
        ("M07",),
    ),
    GateGroup(
        "act-submission",
        "Привязка акта и отсутствие двойной подачи",
        ("22", "28"),
        {
            "22": Coverage(
                (
                    "tests/test_kad_chrono.py::test_acts_from_chronology_and_electronic_case",
                    "tests/test_kad_chrono.py::test_arbitration_case_not_chained_with_general_court",
                    "tests/test_arb.py::test_apply_arb_card_registers_acts_and_dedup",
                    "tests/test_services.py::test_gas_sync_links_case_and_closes_deadline",
                    "tests/test_writs_links.py::test_appeal_linking",
                    "tests/test_templates_stale.py::test_moslk_link_by_status_number",
                ),
                "Инстанция и уникальный идентификатор актов КАД, запрет смешения арбитражной/общей юрисдикции, связь "
                "обращений по УИД/номеру и суду; реальные одноимённые акты разных дел требуют выборочной сверки.",
            ),
            "28": Coverage(
                (
                    "tests/test_relay_channel.py::test_relay_success_sends_v2_once_and_acknowledges_queue",
                    "tests/test_relay_channel.py::test_retry_after_restart_preserves_exact_bytes_id_and_exponential_backoff",
                ),
                "Только смежный транспортный инвариант: повтор relay после тайм-аута сохраняет upload_id и байты, "
                "успешная отправка не дублируется. Это не тест повторной подачи документа на судебный портал.",
            ),
        },
        ("M08", "M09"),
    ),
    GateGroup(
        "sqlite-restore",
        "Восстановление SQLite вместе с документами, включая WAL",
        ("39", "40"),
        {
            "39": Coverage(
                (
                    "tests/test_services.py::test_backup_restore_roundtrip",
                    "tests/test_datamove.py::test_move_home",
                    "tests/test_w6a_datamove.py::test_move_copies_db_by_backup",
                ),
                "backup/restore проверяет запись дела и целостность SQLite; datamove отдельно проверяет сохранение "
                "документа и путей при переносе. Полного восстановления документов на чистом профиле здесь нет.",
            ),
            "40": Coverage(
                (
                    "tests/test_w6a_datamove.py::test_move_keeps_uncheckpointed_wal",
                    "tests/test_w6a_datamove.py::test_writes_blocked_during_copy",
                    "tests/test_w6a_datamove.py::test_copy_db_timeout_and_check",
                ),
                "Незачекпоинченная WAL-запись попадает в копию через sqlite3 backup API при datamove, записи "
                "блокируются, целостность копии проверяется; отдельный WAL-тест backup.make_backup отсутствует.",
            ),
        },
        ("M10",),
    ),
)


MANUAL_CHECKS: tuple[ManualCheck, ...] = (
    ManualCheck("M01", "10", "На реальной Windows второй обычный пользователь пытается открыть чужие базу, профиль "
                             "браузера и резервные копии; зафиксировать ACL и отказ доступа для установленной схемы."),
    ManualCheck("M02", "46–47", "Установить реальный установщик на чистой Windows под обычным пользователем, "
                                "запустить все пять функций и проверить отсутствие лишних прав, файлов и секретов."),
    ManualCheck("M03", "46–47", "На собранной программе прервать обновление при загрузке, распаковке, переключении "
                                "и перезапуске; проверить восстановление, рабочий current/previous и откат после запуска."),
    ManualCheck("M04", "47", "Провести миграцию копии реальной старой базы с делами, актами, документами и настройками; "
                             "сверить количество записей, открытие документов и возможность отката."),
    ManualCheck("M05", "46", "Проверить Authenticode и ожидаемого издателя реальных EXE и установщика; отдельно "
                             "подтвердить отказ повреждённого пакета, пакета другого издателя и непредусмотренного downgrade."),
    ManualCheck("M06", "10, 14, 16", "При реальном входе Госуслуг осмотреть аргументы процессов, SQLite/JSON, профиль, "
                                     "MCP/action/error logs, отчёты, уведомления и диагностику: OTP не сохраняется и не "
                                     "раскрывается; профиль не уходит в синхронизацию, Telegram или relay."),
    ManualCheck("M07", "31–35", "Провести adversarial-проверку MCP: каждый read-only инструмент, выход за папки через "
                                "junction/symlink, prompt injection из сайта/PDF/письма/модели, показ документа, получателя "
                                "и аккаунта с подтверждением самой программой, минимизацию материалов и отказ модели без "
                                "остановки обычного мониторинга."),
    ManualCheck("M08", "22", "На реальных копиях актов сверить привязку к делу, суду и инстанции, включая одинаковые или "
                             "похожие номера в разных судах; тема письма или совпадение номера не должны быть единственным основанием."),
    ManualCheck("M09", "28", "На тестовом обращении смоделировать тайм-аут/потерянный ответ после отправки: сначала "
                             "сверить реестр/квитанцию, затем повторить; на портале должна остаться одна подача."),
    ManualCheck("M10", "39–40", "Восстановить реальную резервную копию на чистом профиле при активной SQLite WAL: "
                                "проверить дела, настройки, связи актов, открытие и хеши документов, а также последнюю "
                                "подтверждённую незачекпоинченную запись; datamove не засчитывать как restore."),
)

MANUAL_BY_ID = {item.key: item for item in MANUAL_CHECKS}


@dataclass
class GroupResult:
    group: GateGroup
    status: str
    returncode: int | None
    command: tuple[str, ...] = ()
    tests: int = 0
    failures: int = 0
    errors: int = 0
    skipped: int = 0
    duration_s: float = 0.0
    output: str = ""
    problem: str = ""

    @property
    def passed(self) -> int:
        return max(0, self.tests - self.failures - self.errors - self.skipped)


@dataclass
class GateRun:
    results: list[GroupResult]
    manual: dict[str, dict[str, str]]
    report_path: Path
    report_text: str
    exit_code: int
    overall: str


def validate_mapping() -> None:
    """Ошибка в декларативной карте должна блокировать гейт до запуска pytest."""
    expected = {"46", "47", "10", "14", "16", "31", "32", "33", "34", "35", "22", "28", "39", "40"}
    actual = {item for group in GROUPS for item in group.checklist}
    if len(GROUPS) != 5 or actual != expected:
        raise ValueError(f"неполная карта чек-листа: {sorted(actual)}")
    if len(MANUAL_BY_ID) != len(MANUAL_CHECKS):
        raise ValueError("дублируются идентификаторы ручных проверок")
    for group in GROUPS:
        if set(group.coverage) != set(group.checklist):
            raise ValueError(f"{group.key}: coverage не совпадает с пунктами")
        if not group.nodes:
            raise ValueError(f"{group.key}: пустой набор автотестов")
        if any(node not in group.nodes for item in group.checklist for node in group.coverage[item].nodes):
            raise ValueError(f"{group.key}: ошибка объединения node ids")
        for manual in group.manual:
            if manual not in MANUAL_BY_ID:
                raise ValueError(f"{group.key}: неизвестная ручная проверка {manual}")
    mapped_manual = {key for group in GROUPS for key in group.manual}
    if mapped_manual != set(MANUAL_BY_ID):
        raise ValueError("не все ручные проверки отнесены к группам")


def _junit_counts(path: Path) -> tuple[int, int, int, int]:
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.findall("testsuite"))
    if not suites:
        raise ValueError("JUnit XML не содержит testsuite")
    values = []
    for name in ("tests", "failures", "errors", "skipped"):
        values.append(sum(int(float(suite.attrib.get(name, "0"))) for suite in suites))
    tests, failures, errors, skipped = values
    if min(values) < 0 or failures + errors + skipped > tests:
        raise ValueError("некорректные счётчики JUnit XML")
    return tests, failures, errors, skipped


def _command(xml_path: Path, nodes: Sequence[str]) -> tuple[str, ...]:
    return (
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "--color=no",
        "--tb=short",
        f"--junitxml={xml_path}",
        *nodes,
    )


def run_group(group: GateGroup, root: Path = ROOT, timeout_s: int = DEFAULT_TIMEOUT_S) -> GroupResult:
    """Запускает одну группу и независимо проверяет JUnit, даже если pytest вернул 0."""
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="court-monitor-gate-") as tmp:
        xml_path = Path(tmp) / "pytest.xml"
        command = _command(xml_path, group.nodes)
        env = os.environ.copy()
        # Внешние -k/--deselect/другие addopts не должны незаметно менять состав гейта.
        env.pop("PYTEST_ADDOPTS", None)
        env["PYTHONIOENCODING"] = "utf-8"
        env["QT_QPA_PLATFORM"] = "offscreen"
        try:
            proc = subprocess.run(
                list(command),
                cwd=str(root),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired as ex:
            output = ex.stdout or ""
            if isinstance(output, bytes):
                output = output.decode("utf-8", "replace")
            return GroupResult(group, ERROR, None, command, duration_s=time.monotonic() - started,
                               output=output, problem=f"pytest превысил timeout {timeout_s} с")
        except OSError as ex:
            return GroupResult(group, ERROR, None, command, duration_s=time.monotonic() - started,
                               problem=f"не удалось запустить pytest: {type(ex).__name__}: {ex}")

        result = GroupResult(group, ERROR, proc.returncode, command, output=proc.stdout or "")
        try:
            result.tests, result.failures, result.errors, result.skipped = _junit_counts(xml_path)
        except (OSError, ValueError, ET.ParseError) as ex:
            result.problem = f"не удалось проверить собранные тесты по JUnit XML: {ex}"
        else:
            if proc.returncode == 5 or (proc.returncode == 0 and result.tests == 0):
                result.status = NO_TESTS
                result.problem = "pytest не собрал ни одного теста"
            elif proc.returncode != 0:
                result.status = FAILED
                result.problem = f"pytest завершился с кодом {proc.returncode}"
            elif result.failures or result.errors:
                result.status = ERROR
                result.problem = "код pytest 0 противоречит ошибкам в JUnit XML"
            elif proc.returncode == 0 and result.passed == 0:
                result.status = NO_TESTS
                result.problem = "все собранные тесты пропущены; положительного результата нет"
            else:
                result.status = PASS
        result.duration_s = time.monotonic() - started
        return result


def load_manual_results(path: Path | None) -> dict[str, dict[str, str]]:
    if path is None:
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("файл ручных проверок должен содержать JSON-объект")
    unknown = set(data) - set(MANUAL_BY_ID)
    if unknown:
        raise ValueError("неизвестные ручные проверки: " + ", ".join(sorted(unknown)))
    out: dict[str, dict[str, str]] = {}
    for key, value in data.items():
        if not isinstance(value, dict):
            raise ValueError(f"{key}: ожидается объект status/evidence")
        status = str(value.get("status", "pending")).lower()
        if status not in {"passed", "failed", "pending"}:
            raise ValueError(f"{key}: status должен быть passed, failed или pending")
        out[key] = {"status": status, "evidence": str(value.get("evidence", "")).strip()}
    return out


def _manual_states(supplied: Mapping[str, Mapping[str, str]]) -> dict[str, dict[str, str]]:
    states = {}
    for item in MANUAL_CHECKS:
        value = dict(supplied.get(item.key, {}))
        status = value.get("status", "pending")
        evidence = str(value.get("evidence", "")).strip()
        if status == "passed" and not evidence:
            status = "pending"
            evidence = "Статус passed не принят: не указано проверяемое доказательство."
        states[item.key] = {"status": status, "evidence": evidence}
    return states


def _overall(results: Sequence[GroupResult], manual: Mapping[str, Mapping[str, str]]) -> tuple[str, int]:
    if any(result.status != PASS for result in results):
        return "BLOCKED — автотесты не пройдены или не собраны", 1
    if any(value["status"] == "failed" for value in manual.values()):
        return "BLOCKED — обязательная ручная проверка не пройдена", 1
    if any(value["status"] != "passed" for value in manual.values()):
        return "BLOCKED / PENDING MANUAL — автотесты пройдены, ручные проверки не подтверждены", 2
    return "PASS — все автоматические и ручные проверки подтверждены", 0


def _escape_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _console_line(result: GroupResult) -> str:
    counts = (f"{result.passed} passed, {result.failures} failed, {result.errors} errors, "
              f"{result.skipped} skipped")
    suffix = f"; {result.problem}" if result.problem else ""
    return f"{result.group.title}: {result.status} ({counts}){suffix}"


def _display_command(command: Sequence[str]) -> str:
    # Каталог TemporaryDirectory намеренно случаен; в протоколе сохраняем стабильное,
    # воспроизводимое обозначение, а не фиктивный постоянный путь к файлу.
    shown = ["--junitxml=<временный-файл-junit.xml>" if part.startswith("--junitxml=") else part
             for part in command]
    return subprocess.list2cmdline(shown)


def render_report(
    results: Sequence[GroupResult],
    manual: Mapping[str, Mapping[str, str]],
    overall: str,
    exit_code: int,
    root: Path,
    generated_at: datetime,
) -> str:
    version = _version()
    lines = [
        f"# CourtMonitor {version} — протокол коммерческого релизного гейта",
        "",
        f"**Итог: {overall}.**",
        "",
        "Этот итог не является разрешением на выпуск при статусе BLOCKED или PENDING MANUAL.",
        "Положительный результат автотестов подтверждает только перечисленные ниже инварианты.",
        "",
        "## Условия запуска",
        "",
        f"- Дата и время: `{generated_at.isoformat(timespec='seconds')}`.",
        f"- Корень репозитория: `{root}`.",
        f"- Интерпретатор: `{sys.executable}`.",
        f"- Код выхода runner: `{exit_code}` (0 — полный PASS, 1 — блокирующая ошибка, 2 — ожидание ручных проверок).",
        "- Живые браузерные проверки и полный `tests/test_ui.py` в гейт не включены.",
        "",
        "## Сводка по пяти группам",
        "",
        "| Группа | Пункты | Автотесты | Passed | Failed | Errors | Skipped | Ручной статус |",
        "|---|---|---|---:|---:|---:|---:|---|",
    ]
    for result in results:
        states = {manual[key]["status"] for key in result.group.manual}
        manual_status = "failed" if "failed" in states else "passed" if states == {"passed"} else "pending manual"
        lines.append(
            f"| {_escape_cell(result.group.title)} | {', '.join(result.group.checklist)} | {result.status} | "
            f"{result.passed} | {result.failures} | {result.errors} | {result.skipped} | {manual_status} |"
        )

    lines.extend(["", "## Декларативная карта и фактические запуски", ""])
    for index, result in enumerate(results, 1):
        group = result.group
        lines.extend([
            f"### {index}. {group.title} (пп. {', '.join(group.checklist)})",
            "",
            f"**Автоматический результат: {result.status}.** {result.problem}".rstrip(),
            "",
        ])
        for item in group.checklist:
            coverage = group.coverage[item]
            lines.append(f"- **Пункт {item}.** {coverage.note}")
            if coverage.nodes:
                lines.extend(f"  - `{node}`" for node in coverage.nodes)
            else:
                lines.append("  - Прямые автотесты: **отсутствуют**; обязательна ручная проверка.")
        lines.extend([
            "",
            f"- Команда (временный JUnit обозначен плейсхолдером): `{_display_command(result.command)}`",
            f"- Код pytest: `{result.returncode if result.returncode is not None else 'не запущен'}`.",
            f"- Длительность: `{result.duration_s:.3f}` с.",
            f"- Счётчики JUnit: tests={result.tests}, passed={result.passed}, failures={result.failures}, "
            f"errors={result.errors}, skipped={result.skipped}.",
            f"- Обязательные ручные проверки: {', '.join(group.manual)}.",
            "",
            "<details><summary>Фактический объединённый stdout/stderr pytest</summary>",
            "",
            "````text",
            result.output.rstrip() if result.output.strip() else "[вывод отсутствует]",
            "````",
            "",
            "</details>",
            "",
        ])

    lines.extend([
        "## Обязательные ручные проверки",
        "",
        "Для подтверждения каждой проверки нужны `status=passed` и непустое `evidence` в JSON, переданном через "
        "`--manual-results`. Сам runner не повышает pending до passed.",
        "",
        "| ID | Пункты | Статус | Проверка и требуемое доказательство | Evidence |",
        "|---|---|---|---|---|",
    ])
    for item in MANUAL_CHECKS:
        state = manual[item.key]
        lines.append(f"| {item.key} | {item.checklist} | {state['status']} | {_escape_cell(item.text)} | "
                     f"{_escape_cell(state['evidence']) or '—'} |")
    lines.extend([
        "",
        "## Правило выпуска",
        "",
        "При любом FAILED, NO_TESTS или ERROR выпуск блокируется. При PASS всех автотестов и отсутствии evidence "
        "хотя бы по одной обязательной ручной проверке итог остаётся **BLOCKED / PENDING MANUAL**. Нельзя удалять "
        "падающий релевантный node id из карты ради зелёного результата: необходимо исправление или новый протокол "
        "с явно зафиксированной блокировкой.",
        "",
    ])
    return "\n".join(lines)


def _version() -> str:
    init = ROOT / "courtmon" / "__init__.py"
    try:
        for line in init.read_text(encoding="utf-8").splitlines():
            if line.startswith("__version__"):
                return line.split("=", 1)[1].strip().strip("\"'")
    except OSError:
        pass
    return "0.69.3"


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def run_gate(
    root: Path = ROOT,
    report_path: Path = DEFAULT_REPORT,
    manual_results: Mapping[str, Mapping[str, str]] | None = None,
    timeout_s: int = DEFAULT_TIMEOUT_S,
    progress: Callable[[GroupResult], None] | None = None,
    now: datetime | None = None,
) -> GateRun:
    validate_mapping()
    manual = _manual_states(manual_results or {})
    results = []
    for group in GROUPS:
        result = run_group(group, root, timeout_s)
        results.append(result)
        if progress:
            progress(result)
    overall, exit_code = _overall(results, manual)
    generated_at = now or datetime.now().astimezone()
    text = render_report(results, manual, overall, exit_code, root, generated_at)
    _write_atomic(report_path, text)
    return GateRun(results, dict(manual), report_path, text, exit_code, overall)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT,
                        help=f"путь фактического Markdown-протокола (по умолчанию {DEFAULT_REPORT})")
    parser.add_argument("--manual-results", type=Path,
                        help="JSON {M01: {status: passed|failed|pending, evidence: ...}, ...}")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_S,
                        help=f"timeout каждой группы в секундах (по умолчанию {DEFAULT_TIMEOUT_S})")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.timeout <= 0:
        print("Ошибка гейта: --timeout должен быть положительным", file=sys.stderr)
        return 3
    try:
        manual = load_manual_results(args.manual_results)
        run = run_gate(ROOT, args.report, manual, args.timeout,
                       progress=lambda result: print(_console_line(result), flush=True))
    except Exception as ex:  # ошибка runner не должна выглядеть как успешный выпуск
        print(f"Ошибка гейта: {type(ex).__name__}: {ex}", file=sys.stderr)
        return 3
    print(run.overall)
    print(f"Фактический протокол: {run.report_path}")
    return run.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
