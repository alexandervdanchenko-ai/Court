"""Окно «ИИ-помощник»: разговор с Claude (или другой моделью из настроек) о делах и о программе.
Помощник сам получает сведения программы, вносит изменения в карточки дел по просьбе пользователя, сохраняет
документы в папку дела и заполняет формы на сайтах (без отправки)."""
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QTextBrowser, QVBoxLayout,
)

from . import ai, assistant as A, ai_policy as P
from .ui_jobs import AdmissionClosed, application_jobs

TOOL_TITLES = {
    "list_cases": "смотрю реестр дел", "get_case": "открываю карточку дела", "upcoming": "смотрю заседания и сроки",
    "list_changes": "смотрю журнал изменений", "read_act": "читаю судебный акт", "case_files": "смотрю папку дела",
    "read_file": "читаю файл", "list_gas_appeals": "смотрю обращения ГАС «Правосудие»",
    "list_mos_lk": "смотрю личный кабинет mos-gorsud.ru", "find_court": "ищу суд", "court_contacts": "смотрю контакты суда",
    "save_document": "сохраняю документ в папку дела", "add_note": "добавляю примечание", "add_deadline": "добавляю срок",
    "add_case": "добавляю дело", "prepare_gas_appeal": "заполняю форму обращения в ГАС «Правосудие»",
    "prepare_mos_access": "заполняю ходатайство на mos-gorsud.ru", "prepare_mos_document": "заполняю форму на mos-gorsud.ru",
    "update_case": "изменяю карточку дела", "set_case_groups": "изменяю группы дела", "link_cases": "связываю дела",
    "program_overview": "смотрю состояние программы", "list_templates": "смотрю шаблоны документов",
    "get_template": "открываю шаблон", "brief_status": "открываю сводку по делу", "save_brief": "сохраняю сводку по делу", "hearing_plan": "смотрю план к заседанию", "set_hearing_plan": "записываю план к заседанию", "plan_item": "отмечаю пункт плана", "writs": "смотрю исполнительные листы", "case_parties": "смотрю стороны спора", "set_party": "записываю сведения об участнике", "set_writ": "записываю сведения об исполнительном листе", "stale_requests": "ищу зависшие обращения", "delete_case": "удаляю дело из реестра",
    "set_deadline_done": "отмечаю срок", "export_calendar": "выгружаю календарь",
}
QUICK = [("Заседания и сроки", "Что у меня по заседаниям и срокам на ближайшие две недели? Что нужно подготовить?"),
         ("Проверить реестр", "Проверь реестр дел: где не хватает сведений (доверитель, ссылка, папка), есть ли сбои "
                              "проверки, нерассмотренные сроки. Предложи исправления — сначала перечисли, потом спроси."),
         ("Зависшие обращения", "Проверь зависшие обращения и документы (ГАС «Правосудие», mos-gorsud.ru): по каждому "
                                "сверь движение дела и скажи, где действительно нужна жалоба и по какому шаблону."),
         ("Сводки к заседаниям", "Подготовь сводки «Анализ дела.md» по делам с заседаниями в ближайшие 7 дней: по каждому "
                                 "делу вызови brief_status, прочитай только новые и изменённые файлы и судебные акты, "
                                 "дополни сводку и сохрани её через save_brief, а план действий к заседанию запиши "
                                 "через set_hearing_plan."),
         ("Исполнительные листы", "Проверь исполнительные листы по делам (writs): где акт вступил в силу, а лист не "
                                  "запрошен, где выдача задерживается. По каждому — что сделать и по какому шаблону."),
         ("Советы по программе", "Посмотри состояние программы и дай рекомендации: какие функции и настройки мне стоит "
                                 "использовать, чтобы меньше тратить времени на рутину.")]


class _Worker(QObject):
    event = Signal(str)
    done = Signal(str, str)


class AssistantWindow(QDialog):
    def __init__(self, db, cases_tab=None, parent=None):
        super().__init__(parent)
        self.db, self.cases_tab = db, cases_tab
        self.setWindowTitle("ИИ-помощник")
        self.cfg = ai.settings(db)
        self.session = A.Session()
        self.conv = None
        self.busy = False
        self.md = ""
        prov = ai.PROVIDERS.get(self.cfg["provider"], {}).get("title", self.cfg["provider"])
        head = QLabel(f"Модель: <b>{prov}</b>, {self.cfg['model'] or 'не указана'} (Настройки → «ИИ-помощник»). "
                      "Пишите своими словами: помощник найдёт дело, изменит карточку, подготовит документ, заполнит форму "
                      "на сайте (отправляете вы), подскажет по делам и по программе. Сведения о делах передаются сервису модели.")
        head.setWordWrap(True); head.setTextFormat(Qt.RichText)
        self.view = QTextBrowser(); self.view.setOpenLinks(False)     # ссылки из ответа модели — только веб-адреса
        self.view.anchorClicked.connect(lambda u: __import__("courtmon.browser", fromlist=["x"]).open_link(u, self.db, allow_local=False))
        self.input = QPlainTextEdit(); self.input.setMaximumHeight(110)
        self.input.setPlaceholderText("Например: «у дела 2-8198/2026 доверитель — Юхимук Ольга Петровна, добавь в группу "
                                      "„Семейные“» или «составь ходатайство об отложении по делу Сычёвой». Ctrl+Enter — отправить.")
        self.send = QPushButton("Отправить"); self.send.clicked.connect(self.ask)
        QShortcut(QKeySequence("Ctrl+Return"), self.input, self.ask)
        self.undo = QPushButton("Отменить изменения"); self.undo.clicked.connect(self.revert)
        self.undo.setToolTip("Вернуть карточки дел, группы и сроки в состояние до изменений, внесённых помощником в этом разговоре")
        new = QPushButton("Новый разговор"); new.clicked.connect(self.reset)
        copy = QPushButton("Копировать ответ"); copy.clicked.connect(self.copy_last)
        self.state = QLabel(""); self.state.setWordWrap(True)
        quick = QHBoxLayout()
        for title, text in QUICK:
            b = QPushButton(title); b.clicked.connect(lambda _=False, t=text: (self.input.setPlainText(t), self.ask()))
            quick.addWidget(b)
        quick.addStretch()
        bl = QHBoxLayout(); bl.addWidget(new); bl.addWidget(self.undo); bl.addWidget(copy); bl.addStretch(); bl.addWidget(self.send)
        lay = QVBoxLayout(self)
        lay.addWidget(head); lay.addLayout(quick); lay.addWidget(self.view, 1); lay.addWidget(self.state)
        lay.addWidget(self.input); lay.addLayout(bl)
        self.worker = _Worker()
        self.worker.event.connect(self._event); self.worker.done.connect(self._done)
        self.last = ""
        self._update_undo()
        from .ui_common import fit_to_screen
        fit_to_screen(self, 980, 780)

    # ---------- разговор ----------
    def _current_case(self):
        try:
            cid = self.cases_tab.current_id() if self.cases_tab is not None else None
            return self.db.case(cid) if cid is not None else None
        except Exception:  # noqa
            return None

    def _append(self, md):
        self.md += md + "\n\n"
        self.view.setMarkdown(self.md)
        sb = self.view.verticalScrollBar(); sb.setValue(sb.maximum())

    def ask(self):
        text = self.input.toPlainText().strip()
        if not text or self.busy:
            return
        cfg = ai.settings(self.db)
        if cfg["provider"] == "anthropic" and not cfg["key"]:
            QMessageBox.information(self, "ИИ-помощник", "Укажите ключ Claude API: Настройки → «ИИ-помощник» → сервис "
                                    "«Claude (Anthropic)», ключ доступа (console.anthropic.com → API Keys)."); return
        try:
            notice = P.consent_text(cfg, "Запрос, история диалога, сведения о выбранном деле и результаты инструментов могут быть переданы модели.")
            grant = P.approve(self.db, cfg, "text")
        except P.Denied as ex:
            QMessageBox.warning(self, "ИИ", str(ex)); return
        if not P.destination(cfg)[1] and QMessageBox.question(self, "Передача данных", notice,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        # Consent has already been checked above. Keep the existing conversation
        # and input intact until the GUI owner actually admits the new worker.
        displayed = text
        conv = self.conv if getattr(self, "_provider_grant", None) == grant else None
        current = self._current_case()
        if conv is None:
            tools = A.tools(self.session)
            conv = ai.Conversation(cfg, A.system_prompt(self.db, current), tools)
        else:
            tools = self.tool_list
            if current is not None:
                text = f"(В реестре выбрано дело case_id={current['id']}, {current['number'] or ''}.)\n{text}"
        worker = self.worker

        def work():
            from .db import Database
            from .paths import db_path
            tdb = Database(db_path())
            try:
                # The exact existing grant is revalidated against current
                # settings inside the worker, before any external request.
                with P.operation(tdb, cfg, grant):
                    return A.run_turn(conv, tools, tdb, text,
                                      lambda kind, data: worker.event.emit(
                                          f"_→ {TOOL_TITLES.get(data[0], data[0])}_" if kind == "tool" else data))
            finally:
                tdb.conn.close()

        def done(result, error):
            # Terminal callback remains owned while the existing GUI handler
            # updates the conversation, undo controls and the case registry.
            if error is not None:
                worker.done.emit("", str(error) or type(error).__name__)
            else:
                worker.done.emit(result, "")

        try:
            application_jobs().start(work, on_done=done, name="assistant-turn")
        except AdmissionClosed:
            self.state.setText("Новый запрос сейчас недоступен. Текст сохранён; повторите позже.")
            return
        except RuntimeError:
            self.state.setText("Запуск запроса не подтверждён. Текст сохранён.")
            return

        self.conv, self.tool_list = conv, tools
        self._provider_grant = grant
        self.busy = True; self.send.setEnabled(False); self.state.setText("Помощник работает…")
        self._update_undo()
        self.input.clear()
        self._append(f"**Вы:** {displayed}")

    def _event(self, md):
        self._append(md)

    def _done(self, text, err):
        self.busy = False; self.send.setEnabled(True)
        u = self.conv.usage if self.conv else {}
        self.state.setText(f"Готово. Токенов за разговор: запрос {u.get('in', 0)}, ответ {u.get('out', 0)}." if not err else "")
        if err:
            self._append(f"**Ошибка:** {err}")
            if self.conv is not None and self.conv.messages and self.conv.messages[-1]["role"] == "user":
                self.conv.messages.pop()       # неудачный запрос не остаётся в истории
        else:
            self.last = text
            self._append(f"**Помощник:** {text}")
        self._update_undo()
        self._refresh_main()

    def _refresh_main(self):
        try:
            if self.cases_tab is not None:
                self.cases_tab.refresh()
        except Exception:  # noqa
            pass

    def _update_undo(self):
        n = len(self.session.undo)
        self.undo.setEnabled(n > 0 and not self.busy)
        self.undo.setText(f"Отменить изменения ({n})" if n else "Отменить изменения")

    def revert(self):
        if self.busy:
            return
        n = len(self.session.undo)
        if not n or QMessageBox.question(self, "Отменить изменения",
                                         f"Отменить изменения, внесённые помощником в этом разговоре ({n})?") != QMessageBox.Yes:
            return
        done = self.session.revert(self.db)
        self._append(f"_Изменения помощника отменены ({done})._")
        if self.conv is not None:
            self.conv.say("(Пользователь отменил все изменения, внесённые тобой в этом разговоре.)")
            self.conv.messages.append({"role": "assistant", "content": "Понял, изменения отменены."})
        self._update_undo(); self._refresh_main()

    def reset(self):
        if self.busy:
            return
        self.conv = None
        self.session = A.Session()
        self.md = ""; self.view.clear(); self.state.setText(""); self._update_undo()

    def copy_last(self):
        QGuiApplication.clipboard().setText(self.last)
