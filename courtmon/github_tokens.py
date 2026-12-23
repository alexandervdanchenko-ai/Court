"""Select only the credential explicitly configured for a GitHub purpose.

Credentials are not copied between settings and never included in errors.
Equal nonempty values in different roles are rejected, even if explicit.
GitHub still determines the actual token permissions.
"""
TOKEN_KEYS = ("gh_token", "cal_feed_token", "mobile_token", "web_pages_token")


def dedicated_token(db, key):
    if key not in TOKEN_KEYS or key == "gh_token":
        raise ValueError("Неизвестный тип отдельного токена GitHub")
    candidate = (db.get_setting(key, "") or "").strip()
    if not candidate:
        return ""
    if any(candidate == (db.get_setting(other, "") or "").strip()
           for other in TOKEN_KEYS if other != key):
        return ""
    return candidate
