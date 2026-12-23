"""Строки участников арбитражной карточки: ни ФИО, ни одинаковый текст не являются идентификатором."""
import json
import re
from collections import Counter
from datetime import datetime

_INN = re.compile(r"\bИНН\s*[:№]?\s*(\d{12}|\d{10})(?!\d)", re.I)


def text(value):
    return " ".join((value or "").split())


def identity_text(value):
    return text(value).casefold().replace("ё", "е")


def parse(soup, roles):
    """Каждый элемент списка участников — отдельная строка. Даже при совпадении ФИО и роли."""
    # Официальный контейнер участников; запасной вариант для старой разметки.
    scope = soup.select_one("#gr_case_partps") or soup
    out = []
    for css, role in roles.items():
        for td in scope.select(f"tbody td.{css}, tr td.{css}"):
            # Одна строка списка может содержать дополнительные ссылки в подсказке;
            # берём только первое имя, но не удаляем одноимённых соседних участников.
            for li in td.select("li"):
                if li.find_parent("li") is not None:
                    continue
                a = li.select_one("a")
                name = text(a.get_text(" ", strip=True)) if a else text(li.get_text(" ", strip=True))
                if not name:
                    continue
                # ИНН берём только из явно подписанного реквизита, не предполагаем его по URL/адресу.
                found = set(_INN.findall(li.get_text(" ", strip=True)))
                inn = next(iter(found)) if len(found) == 1 else ""
                out.append((role, name, inn))
    return out


def normalize_rows(rows):
    out = []
    for row in rows or ():
        if not isinstance(row, (tuple, list)) or len(row) != 3 or not all(isinstance(v, str) for v in row):
            continue
        role, name, inn = (text(v) for v in row)
        if role and name:
            out.append((role, name, inn if re.fullmatch(r"\d{10}|\d{12}", inn) else ""))
    return out


def snapshot(c):
    try:
        p = json.loads(c["site_snapshot"] or "{}")
        return p if isinstance(p, dict) else {}
    except (KeyError, IndexError, TypeError, ValueError):
        return {}


def snapshot_rows(c):
    p = snapshot(c)
    if "arb_parties" not in p:
        return None
    return normalize_rows(p["arb_parties"])


def snapshot_update(c, rows):
    """Сохраняем непустые сведения отдельно от редактируемых локальных реквизитов; при сбое не стираем."""
    rows = normalize_rows(rows)
    if not rows:
        return None
    old = snapshot(c)
    old_rows = normalize_rows(old.get("arb_parties"))
    if old_rows == rows:
        return None
    old["arb_parties"] = rows
    old["arb_parties_changed_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    previous_max = old.get("arb_parties_seen_max")
    previous_max = previous_max if isinstance(previous_max, int) else len(old_rows)
    old["arb_parties_seen_max"] = max(previous_max, len(rows))
    old["arb_parties_possible_partial"] = len(rows) < old["arb_parties_seen_max"]
    return json.dumps(old, ensure_ascii=False, separators=(",", ":"))


def role_counts(rows):
    return Counter(role for role, _name, _inn in rows)


def compact_summary(rows):
    counts = role_counts(rows)
    return "; ".join(f"{r}: {n}" for r, n in counts.items())

 
def snapshot_note(c):
    p = snapshot(c)
    if "arb_parties" not in p:
        return "Состав по опубликованным сведениям; полнота зависит от сайта."
    stamp = p.get("arb_parties_changed_at") or "не указана"
    partial = " Список стал короче: возможна неполная выдача; локальные записи сохранены." if p.get("arb_parties_possible_partial") else ""
    return f"Изменение опубликованного списка: {stamp}. Полнота зависит от выдачи сайта." + partial
