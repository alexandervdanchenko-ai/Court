"""Opt-in, source-only two-card pilot over the genuine local-preview license.

Only explicitly supplied public Moscow appellate civil detail URLs are accepted.
No production profile, documents, notifications, accounts or background court checks.
This is a Python guard, not an operating-system sandbox.
"""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import sys
import threading
import time
from urllib.parse import urljoin, urlsplit
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
HOSTS = frozenset(("mos-gorsud.ru", "www.mos-gorsud.ru"))
DETAIL = re.compile(r"/mgs/services/cases/appeal-civil/details/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")
NUMBER = re.compile(r"33-\d{1,8}/20\d{2}")
MAX_BYTES = 2 * 1024 * 1024
DEADLINE = 25
_NET = threading.local()


class PilotError(RuntimeError):
    pass


@dataclass(frozen=True)
class Case:
    number: str
    url: str


def _detail(url):
    if not isinstance(url,str) or any(ord(v)<33 for v in url) or "\\" in url:
        raise PilotError("Нужна точная публичная ссылка на карточку апелляции.")
    try:
        p = urlsplit(url)
        m = DETAIL.fullmatch(p.path)
        if (p.scheme != "https" or p.netloc not in HOSTS or not m
                or p.query or p.fragment or str(uuid.UUID(m.group(1))) != m.group(1)):
            raise ValueError()
    except (ValueError,TypeError):
        raise PilotError("Допустимы только точные HTTPS-карточки апелляционных гражданских дел МГС, без параметров.") from None
    return p


def cases_from_args(values):
    if len(values)!=2:
        raise PilotError("Для пилота нужны ровно два номера и две ссылки.")
    cases=[]
    for value in values:
        number,sep,url=value.partition("=")
        if not sep or not NUMBER.fullmatch(number):
            raise PilotError("Укажите номер апелляционного дела и точную ссылку: НОМЕР=URL.")
        p=_detail(url)
        cases.append(Case(number, "https://www.mos-gorsud.ru"+p.path))
    if len({c.number for c in cases})!=2 or len({c.url for c in cases})!=2:
        raise PilotError("Укажите два разных дела.")
    return tuple(cases)


@contextmanager
def _court_network():
    # Permission exists only in this worker's synchronous direct request.
    if getattr(_NET,"ips",None) is not None:
        raise PilotError("Повторный сетевой вызов запрещён.")
    _NET.ips=set()
    try:
        yield
    finally:
        _NET.ips=None


def install_pilot_guard(preview):
    """Reuse the preview guard; narrowly permit court DNS/TLS in request scope."""
    connect, connect_ex, addrinfo = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo
    preview.install_python_guard()
    denied_connect, denied_connect_ex, denied_addrinfo = (socket.socket.connect,socket.socket.connect_ex,socket.getaddrinfo)

    def permitted(sock, address):
        addresses=getattr(_NET,"ips",None)
        if addresses is None or sock.family not in (socket.AF_INET,socket.AF_INET6):
            return False
        return isinstance(address,tuple) and len(address)>=2 and address[1]==443 and address[0] in addresses

    def safe_connect(sock,address):
        if permitted(sock,address):
            return connect(sock,address)
        return denied_connect(sock,address)

    def safe_connect_ex(sock,address):
        if permitted(sock,address):
            return connect_ex(sock,address)
        return denied_connect_ex(sock,address)

    def safe_addrinfo(host,port,*args,**kw):
        addresses=getattr(_NET,"ips",None)
        if addresses is None or host not in HOSTS or str(port)!="443":
            return denied_addrinfo(host,port,*args,**kw)
        result=addrinfo(host,port,*args,**kw)
        safe=[]
        for item in result:
            try:
                ip=ipaddress.ip_address(item[4][0])
                if ip.is_global and item[0] in (socket.AF_INET,socket.AF_INET6):
                    safe.append(item)
                    addresses.add(item[4][0])
            except (ValueError,IndexError):
                continue
        if not safe:
            raise OSError("Court pilot: public address unavailable.")
        return safe

    socket.socket.connect=safe_connect
    socket.socket.connect_ex=safe_connect_ex
    socket.getaddrinfo=safe_addrinfo


def fetch_html(case, allowed, *, transport=None):
    """Exact selected path, no cookie/credential input or external fallback."""
    import requests
    if case not in allowed:
        raise PilotError("Эта карточка не выбрана для пилота.")
    p=_detail(case.url)
    url=case.url
    deadline=time.monotonic()+DEADLINE
    # Fresh direct session per card. No inherited proxy/netrc/cookies.
    session=transport if transport is not None else requests.Session()
    try:
        session.trust_env=False
        for hop in range(2):
            session.cookies.clear()
            with _court_network():
                with session.get(url,timeout=(5,10),allow_redirects=False,stream=True,
                                 headers={"User-Agent":"CourtMonitor public case monitor",
                                          "Accept":"text/html,application/xhtml+xml","Accept-Language":"ru-RU,ru;q=0.9"},
                                 verify=True) as response:
                    final=_detail(response.url)
                    if final.path!=p.path or response.url!=url:
                        raise PilotError("Ответ относится к другой карточке.")
                    if response.status_code in (301,302,307,308) and hop==0:
                        target=urljoin(url,response.headers.get("Location",""))
                        q=_detail(target)
                        if q.path!=p.path or q.netloc==final.netloc:
                            raise PilotError("Переход за пределы выбранной карточки запрещён.")
                        url=target
                        continue
                    if response.status_code!=200:
                        raise PilotError(f"Сайт вернул HTTP {response.status_code}. Проверка остановлена.")
                    mime=response.headers.get("Content-Type","").split(";",1)[0].strip().lower()
                    if mime not in ("text/html","application/xhtml+xml"):
                        raise PilotError("Сайт не вернул HTML карточки.")
                    data=bytearray()
                    for chunk in response.iter_content(chunk_size=65536):
                        if time.monotonic()>deadline or len(data)+len(chunk)>MAX_BYTES:
                            raise PilotError("Превышено время или размер ответа суда.")
                        data.extend(chunk)
                    if time.monotonic()>deadline:
                        raise PilotError("Превышено время ответа суда.")
                    if not data:
                        raise PilotError("Сайт вернул пустой ответ.")
                    return data.decode("utf-8",errors="strict")
        raise PilotError("Не удалось получить выбранную карточку.")
    except (requests.RequestException,UnicodeError,OSError) as exc:
        # Never surface raw exception/URL/request text or save HTML dumps.
        raise PilotError("Сайт недоступен или ответ не читается. Повторите вручную позже.") from None
    finally:
        session.close()


def parse_verified(html, case):
    from courtmon import mosgorsud as MG
    from courtmon.cabinet_links import case_number, norm
    from courtmon.sudrf import SudrfError
    try:
        card=MG.parse_card(html,case.url)
    except SudrfError:
        raise PilotError("Карточка не распознана или сайт запросил ручную проверку. Пилот остановил загрузку.") from None
    court=norm(card.court_name)
    if (case_number(card.number)!=case_number(case.number)
            or card.url!=case.url or card.instance!="Апелляция"
            or court not in ("московский городской суд", "московский городской суд г. москвы")):
        raise PilotError("Номер, суд или инстанция не совпали с выбранным делом.")
    if not card.info or len(card.info)<2:
        raise PilotError("Карточка содержит недостаточно сведений.")
    # No public document fetch or external navigation, even if a link exists.
    return card


def seed(db, selected):
    if db.cases():
        raise PilotError("Пилот запускается только с новой пустой базой.")
    court=[c for c in db.courts() if c["name"]=="Московский городской суд"]
    if len(court)!=1:
        raise PilotError("Не найден однозначный суд в локальном справочнике.")
    result={}
    for c in selected:
        result[c]=db.save_case({"category":"Гражданское дело (ГПК РФ)","court_id":court[0]["id"],
            "number":c.number,"url":c.url,"instance":"Апелляция","monitored":1,
            "notes":"Локальный пилот: проверка только вручную."})
    return result


def _fingerprint(c):
    return tuple(c[k] for k in ("id","number","url","court_id","instance","site_snapshot","folder"))


def _partial(db, row, card):
    if not row["site_snapshot"]:
        return False
    old=json.loads(row["site_snapshot"])
    if old.get("tabs") and any(t not in card.tabs or t in card.empty_tabs for t in old["tabs"]):
        return True
    if any(v and not card.info.get(k) for k,v in old.get("info",{}).items()):
        return True
    if {tuple(p) for p in old.get("parties",[])}-{tuple(p) for p in card.parties}:
        return True
    new={(e.name,e.date,e.time or "") for e in card.events}
    return any((e["name"],e["event_date"],e["event_time"] or "") not in new
               for e in db.all_events(row["id"]) if not e["removed"])


def check_one(db, selected, case, case_id, *, fetch=fetch_html):
    """Local source monitoring only, no generic search or cross-case attachment."""
    from courtmon import monitor as mon, license as lic
    from courtmon.sudrf import SudrfError
    if case not in selected:
        raise PilotError("Эта карточка не выбрана.")
    row=db.case(case_id)
    if row is None or row["number"]!=case.number or row["url"]!=case.url or row["folder"]:
        raise PilotError("Локальная карточка изменилась.")
    identity=_fingerprint(row)
    try:
        with lic.paid_operation(db):
            card=parse_verified(fetch(case,selected),case)
            current=db.case(case_id)
            if current is None or _fingerprint(current)!=identity:
                raise PilotError("Локальная карточка изменилась за время загрузки.")
            if lic.is_blocked(db):
                raise PilotError("Тестовая лицензия больше не действует.")
            if _partial(db,current,card):
                mon.record_check(db,case_id,mon.CHECK_PARTIAL,"Ответ неполный; прежние сведения сохранены.")
                return False
            mon.apply_card(db,current,card,None,download_acts=False)
            return db.case(case_id)["check_status"]==mon.CHECK_OK
    except (PilotError,SudrfError,lic.LicenseDenied) as exc:
        current=db.case(case_id)
        if current is not None and _fingerprint(current)==identity:
            message=str(exc) if isinstance(exc,PilotError) else "Проверка не завершена; прежние сведения сохранены."
            mon.record_check(db,case_id,mon.CHECK_ERROR,message)
        return False


def main():
    parser=argparse.ArgumentParser(description="Локальный пилот CourtMonitor, две выбранные карточки МГС.")
    parser.add_argument("--case",action="append",default=[],help="НОМЕР=HTTPS_КАРТОЧКА, ровно два.")
    args=parser.parse_args()
    selected=cases_from_args(args.case)
    from courtmon import build_config as cfg
    from tools.packaging import local_preview_ui as preview
    if (os.name!="nt" or getattr(sys,"frozen",False) or not cfg.LOCAL_PREVIEW_BUILD
            or not cfg.COMMERCIAL_BUILD or cfg.DEFAULT_SERVER!=f"https://127.0.0.1:{preview.PORT}"
            or not cfg.LOCAL_PREVIEW_CA_PEM):
        raise PilotError("Нужна отдельная исходная конфигурация локального теста Windows.")
    install_pilot_guard(preview)
    # New fixed local sibling on every launch; cannot point at a user DB.
    folder=preview._new_home()/"functional-pilot"
    folder.mkdir()
    from courtmon.product_scope import home_env
    os.environ[home_env()]=str(folder)
    preview._service_preview()
    from courtmon import browser,cdp,ego
    browser.find=lambda *_a,**_k:None
    cdp.ChromeWindow.launch=preview._deny
    ego.Ego.launch=preview._deny
    ego.available=lambda:False
    ego.exe_path=lambda:None
    from PySide6.QtCore import QObject, Signal, Slot
    from PySide6.QtWidgets import QApplication,QPushButton
    from courtmon import license as lic,theme
    from courtmon.db import Database
    from courtmon.ui_license import LockDialog
    from courtmon.ui_main import MainWindow
    from courtmon.personal_settings_import import DISABLED
    app=QApplication([])
    app.setApplicationName("CourtMonitor Functional Pilot")
    app.setApplicationDisplayName("CourtMonitor — локальный пилот")
    app.setQuitOnLastWindowClosed(False)
    db=Database(folder/"court_monitor.db")
    for key,value in DISABLED.items():
        db.set_setting(key,value)
    db.set_setting("close_to_tray","0")
    db.set_setting("claude_desktop","0")
    db.set_setting("theme","burgundy")
    ids=seed(db,selected)
    theme.apply(app,"burgundy")
    login=LockDialog(db)
    for name in ("b_cabinet","b_register","b_reset"):
        if hasattr(login.form,name):
            getattr(login.form,name).hide()
    if hasattr(login,"b_support"):
        login.b_support.hide()
    login.form.b_refresh.setText("Проверить лицензию")
    login.form.email.setText("preview@example.invalid")
    login.form.email.setReadOnly(True)
    login.showFullScreen()
    login.exec()
    if lic.hard_locked(db):
        db.conn.close()
        return 2
    MainWindow._start_unpack_watch=lambda *_:None
    window=MainWindow(db)
    window.setWindowTitle("CourtMonitor — локальный пилот • 2 публичных дела • проверка только вручную")
    button=QPushButton("Проверить два дела")
    window.statusBar().addPermanentWidget(button)
    window.show_normal()
    read_filter=preview._readonly_ui(app,window)
    previous=read_filter.local_control
    # Exact one button identity; every other control stays on the established
    # preview local-calendar allowlist. No normal monitor service admission.
    read_filter.local_control=lambda obj,view=None: obj is button or previous(obj,view)
    button.setEnabled(True)

    class Controller(QObject):
        done=Signal(object)
        def __init__(self):
            super().__init__(window)
            self.busy=False
            self.done.connect(self.finish)
            button.clicked.connect(self.start)
        @Slot()
        def start(self):
            if self.busy or lic.hard_locked(db):
                return
            self.busy=True
            button.setEnabled(False)
            window.statusBar().showMessage("Проверка двух выбранных карточек МГС…",0)
            def work():
                worker_db=None
                result=[]
                try:
                    worker_db=Database(folder/"court_monitor.db")
                    for case in selected:
                        try:
                            result.append(check_one(worker_db,selected,case,ids[case]))
                        except Exception:
                            result.append(False)
                            # Each card is independent; continue only within this
                            # already selected pair, never a search/fallback.
                except Exception:
                    result=[]
                finally:
                    if worker_db is not None:
                        worker_db.conn.close()
                    self.done.emit(result)
            threading.Thread(target=work,name="CourtMonitor-pilot-check",daemon=False).start()
        @Slot(object)
        def finish(self,result):
            self.busy=False
            button.setEnabled(not lic.hard_locked(db))
            window.cases_tab.refresh()
            window.changes_tab.refresh()
            window.deadlines_tab.refresh()
            window._calendar_dirty()
            window.statusBar().showMessage(
                f"Проверка завершена: {sum(result)} из 2. Смотрите состояние в реестре."
                if result else "Проверка не завершена. Рабочие данные не затронуты.",15000)
    controller=Controller()
    return app.exec()


if __name__=="__main__":
    sys.exit(main())
