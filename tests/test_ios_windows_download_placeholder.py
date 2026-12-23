"""Informational Windows installer placeholder, no URL or purchase CTA."""
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

class IOSWindowsDownloadPlaceholderTests(unittest.TestCase):
    def test_account_has_truthful_pending_availability_only(self):
        source=(ROOT / "ios/CourtMobile/Sources/PersonalMobileViews.swift").read_text(encoding="utf-8")
        account=source.split("struct PersonalAccountView:",1)[1]
        panel=account.split('CourtSectionHeading(title:"Программа для Windows")',1)[1].split('.navigationTitle("Аккаунт")',1)[0]
        self.assertIn("Скачать на компьютер · Скоро",panel)
        self.assertIn("Официальная ссылка на загрузку пока не настроена.",panel)
        for forbidden in ("https://","http://","Link(","Button","openURL","URLSession","checkout","Оплатить","Купить"):
            self.assertNotIn(forbidden,panel)
        self.assertIn('CourtSectionHeading(title:"Подключение телефона")',account)
        self.assertIn('CourtSectionHeading(title:"Доступ и подписка")',account)

if __name__=="__main__":
    unittest.main()
