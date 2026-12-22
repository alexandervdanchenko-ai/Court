"""Telegram pairing: QR переносит только публичный bot user_id, не секреты TDLib/Bot API."""
from urllib.parse import parse_qs, urlsplit

import pytest

from courtmon import license as LIC
from courtmon import mobile, telegram_channel
from courtmon.db import Database


def _db(tmp_path, channel="telegram"):
    db = Database(tmp_path / "pair.db")
    db.set_setting("sync_node", "pc-pair")
    db.set_setting("sync_key", "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=")
    db.set_setting("sync_channel", channel)
    db.set_setting("tg_sync_enabled", "1")
    db.set_setting("tg_token", "123456789:private-bot-secret")
    return db


def test_telegram_only_pair_has_one_v2_and_public_bot_id(tmp_path):
    db = _db(tmp_path)
    try:
        code = mobile.pair_code(db)
        query = parse_qs(urlsplit(code).query)
        assert query["v"] == ["2"]
        assert query["tg"] == ["123456789"]
        assert "private-bot-secret" not in code and "tg_token" not in query
        assert "a" not in query and "r" not in query
        assert telegram_channel.pair_bootstrap(db) == {"tg": "123456789"}
    finally:
        db.conn.close()


def test_telegram_and_relay_pair_reuses_existing_v2(tmp_path):
    db = _db(tmp_path, channel="auto")
    try:
        db.set_setting(LIC.SETTING_ENABLED, "1")
        db.set_setting(LIC.SETTING_SERVER, "https://admin.test")
        db.set_setting(LIC.SETTING_KEY, "Aa" * 30)
        code = mobile.pair_code(db)
        query = parse_qs(urlsplit(code).query)
        assert query["v"] == ["2"]
        assert query["tg"] == ["123456789"]
        assert query["r"] == ["https://admin.test"]
        assert "private-bot-secret" not in code
    finally:
        db.conn.close()


def test_telegram_pair_is_opt_in_and_does_not_change_legacy_code(tmp_path):
    db = _db(tmp_path, channel="")
    try:
        db.set_setting("tg_sync_enabled", "0")
        code = mobile.pair_code(db)
        query = parse_qs(urlsplit(code).query)
        assert "v" not in query and "tg" not in query
        assert telegram_channel.pair_bootstrap(db) == {}
    finally:
        db.conn.close()


@pytest.mark.parametrize("token", ["", "123456789", "not-a-number:secret", "0:secret", "123456789:"])
def test_telegram_pair_rejects_invalid_token_without_leaking_it(tmp_path, token):
    db = _db(tmp_path)
    try:
        db.set_setting("tg_token", token)
        with pytest.raises(ValueError) as caught:
            mobile.pair_code(db)
        assert token not in str(caught.value) or not token
    finally:
        db.conn.close()
