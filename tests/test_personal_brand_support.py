"""Offline personal branding/support privacy and route contract; no real contact values."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import inspect
import re

from courtmon import author, bot, webdemo
from courtmon.ui_main import MainWindow
from courtmon.ui_settings import SettingsTab, SETTINGS_PAGES

ROOT=Path(__file__).resolve().parents[1]


def test_title_legal_attribution_and_metadata_without_contact():
    assert author.BRAND_TITLE=="Судебный мониторинг – календарь юриста"
    assert not any(hasattr(author,k) for k in ("EMAIL","PHONE","CONTACTS"))
    about=author.about_html("1.2.3")
    assert author.AUTHOR in about and author.COPYRIGHT in about and author.COMPANY in about
    assert "mailto:" not in about and "tel:" not in about
    vi=author.version_info("1.2.3",213)
    assert author.BRAND_TITLE in vi and "LegalCopyright" in vi and "CourtMonitor.exe" in vi
    assert not re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}",vi)
    assert "Связь:" not in vi
    installer=(ROOT/"installer/CourtMonitor.iss").read_text(encoding="utf-8")
    assert "AppContact=" not in installer and "AppSupportPhone=" not in installer
    assert '#define MyAppExeName "CourtMonitor.exe"' in installer
    assert '#define MyAppUserModelID "Danchenko.CourtMonitor"' in installer
    assert 'AppId={{B7E3B2B4-7B4E-4C2E-9E3B-COURTMON54000}}' in installer
    assert 'DefaultDirName={localappdata}\\CourtMonitor' in installer
    assert '#define MyAppName "Мониторинг судебных дел"' in installer # preserve existing shortcut identity
    readme=(ROOT/"README.md").read_text(encoding="utf-8")
    assert author.BRAND_TITLE in readme and "Официальные контакты" in readme
    assert not re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}",readme.split("##",1)[0])


def test_main_support_routes_to_settings_without_visible_author_credit():
    tab=object()
    panel=SimpleNamespace(show_support_page=Mock())
    window=SimpleNamespace(_lazy_tabs={"settings":tab},tabs=Mock(),_lazy_tab=Mock(return_value=panel))
    MainWindow.show_about(window)
    window.tabs.setCurrentWidget.assert_called_once_with(tab)
    window._lazy_tab.assert_called_once_with("settings")
    panel.show_support_page.assert_called_once_with()
    sub=Mock()
    SettingsTab.show_support_page(SimpleNamespace(subtabs=sub))
    sub.setCurrentIndex.assert_called_once_with(next(i for i,(key,_title) in enumerate(SETTINGS_PAGES) if key=="look"))
    brand=inspect.getsource(MainWindow._brand_bar)
    assert "BRAND_TITLE" in brand and "author.CREDIT" not in brand and "brandAuthor" not in brand


def test_settings_placeholders_and_pairing_not_download_link():
    support=inspect.getsource(SettingsTab._build_support_page)
    assert "Поддержка и сотрудничество" in support and "Информация и предложения" in support
    assert "SUPPORT_NOTICE" in support and "COOPERATION_NOTICE" in support
    assert "Разработчик и правообладатель" in support and "about_html" in support
    assert "mailto:" not in support and "https://" not in support and "qrcode" not in support
    assert "пока не опубликован" in author.SUPPORT_NOTICE and "пока не опубликован" in author.COOPERATION_NOTICE
    settings=inspect.getsource(SettingsTab.__init__)
    assert "перезапускать после завершения работы" in settings
    assert "qrcode" in inspect.getsource(SettingsTab.sync_phone)


def test_demo_and_bot_have_brand_but_no_active_contact_or_developer_ad():
    page=webdemo.demo_page()
    bar=page.split('<div class="demobar">',1)[1].split("</div>",1)[0]
    assert webdemo.DEMO_CONTACT_NOTICE in bar and "href=" not in bar
    assert "mailto:" not in bar and "tel:" not in bar
    assert "DEMO_ORDER_CONTACT" not in webdemo.demo_js() and "Заказать у разработчика" not in webdemo.demo_js()
    assert author.BRAND_TITLE in bot.HELP and author.CREDIT not in bot.HELP
