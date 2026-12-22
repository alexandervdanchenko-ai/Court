"""Выбор GitHub-учётных данных по назначению, без подстановки токена обновлений.

Сравнение обнаруживает явно продублированное значение. Проверка реальных прав токена остаётся за GitHub;
секреты не выводятся в сообщениях об ошибках и не копируются в другие настройки.
"""

TOKEN_KEYS = ("gh_token", "mobile_token", "cal_feed_token", "web_pages_token")


def dedicated_token(db, key):
    if key not in TOKEN_KEYS or key == "gh_token":
        raise ValueError("Неизвестный тип отдельного токена GitHub")
    candidate = (db.get_setting(key, "") or "").strip()
    if not candidate:
        return ""
    # Pages требует иной набор прав; токен поставщика обновлений не может быть использован в Gist/Pages.
    # В личном аккаунте одинаковые явно указанные Gist-токены календаря/снимка допускаются.
    others = ("gh_token", "web_pages_token") if key != "web_pages_token" else (
        "gh_token", "mobile_token", "cal_feed_token")
    if any(candidate == (db.get_setting(other, "") or "").strip() for other in others):
        return ""
    return candidate
