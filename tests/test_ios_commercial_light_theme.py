"""Portable light-theme and access-state contracts; not native SwiftUI layout."""
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "ios" / "CourtMobile" / "Sources"


def read(name):
    return (IOS / name).read_text(encoding="utf-8")


def luminance(rgb):
    values = [(int(rgb[i:i+2],16) / 255.0) for i in (0,2,4)]
    values = [value / 12.92 if value <= 0.04045 else ((value+0.055)/1.055)**2.4 for value in values]
    return 0.2126*values[0] + 0.7152*values[1] + 0.0722*values[2]


def contrast(a,b):
    one,two = sorted((luminance(a),luminance(b)))
    return (two+0.05)/(one+0.05)


class CommercialIosLightThemeTests(unittest.TestCase):
    def palette(self):
        design = read("CourtDesign.swift")
        commercial = design.split("#if COURTMON_PERSONAL_MOBILE",1)[1].split("#else",1)[0]
        legacy = design.split("#else",1)[1].split("#endif",1)[0]
        colors = dict(re.findall(r"static let (\w+) = (?:adaptive\(|Color\(uiColor: rgb\()0x([0-9A-F]{6})",commercial))
        return design, commercial, legacy, colors

    def test_exact_commercial_palette_and_legacy_separation(self):
        design,commercial,legacy,colors = self.palette()
        self.assertEqual({name:colors[name] for name in ("graphite","accent","canvas","surface","text")},
                         {"graphite":"252A34","accent":"5B3980","canvas":"F6F7FA","surface":"FFFFFF","text":"252A34"})
        self.assertEqual(colors["warning"],"8A5708")
        for token in ("0x39404B","0x910029","0xECF4F7","0x2A3039"):
            self.assertIn(token,legacy)
        self.assertNotIn("0x910029",commercial)
        self.assertIn("warning ? CourtDesign.warning : (emphasis ? CourtDesign.accent : CourtDesign.muted)",design)
        source = read("PersonalMobileViews.swift")
        self.assertIn(".preferredColorScheme(.light)",source)
        self.assertIn(".tint(CourtDesign.accent)",source)
        self.assertNotIn(".preferredColorScheme(.light)",read("CourtMobileApp.swift"))

    def test_text_action_and_warning_contrast_meets_aa_light(self):
        _,_,_,colors = self.palette()
        for background in ("surface","canvas","raised","selected"):
            for foreground in ("text","muted","accent","warning"):
                with self.subTest(background=background, foreground=foreground):
                    self.assertGreaterEqual(contrast(colors[background],colors[foreground]),4.5)
        self.assertGreaterEqual(contrast(colors["accent"],colors["surface"]),4.5)
        self.assertGreaterEqual(contrast(colors["graphite"],"FFFFFF"),4.5)

    def test_states_are_distinct_and_data_is_guarded(self):
        source=read("PersonalMobileViews.swift")
        screen=source.split("struct PersonalCaseList",1)[1].split("struct PersonalReaderStatus",1)[0]
        branch=screen.split("if !reader.configured {",1)[1]
        stages=("Сервер пока не настроен","Проверяем доступ","reader.checked,reader.access != nil,let snapshot=reader.snapshot",
                "В снимке пока нет дел","Нет совпадений","agenda(matching)","Снимка пока нет","Доступ не подтверждён","Телефон не подключён")
        positions=[branch.index(marker) for marker in stages]
        self.assertEqual(positions,sorted(positions))
        self.assertIn("Это не означает отсутствия дел в судах.",branch)
        self.assertIn("Поиск выполняется только по подтверждённому снимку.",branch)
        self.assertIn(".disabled(reader.loading || !reader.configured)",screen)
        self.assertIn("Время не указано",screen)
        self.assertIn("пояс не указан",screen)

    def test_account_actions_native_dynamic_type_and_minimum_geometry(self):
        source=read("PersonalMobileViews.swift")
        label=source.split("private struct PersonalActionLabel",1)[1].split("@MainActor",1)[0]
        self.assertIn("Label(title,systemImage:icon)",label)
        self.assertIn(".font(.body.weight(.medium))",label)
        self.assertIn("minHeight:44",label)
        self.assertIn(".fixedSize(horizontal:false,vertical:true)",label)
        self.assertIn(".contentShape(Rectangle())",label)
        account=source.split("struct PersonalAccountView",1)[1]
        for action in ("Применить код","Сканировать QR подключения","Отключить телефон","Обновить статус"):
            self.assertIn(f'PersonalActionLabel(title:"{action}"',account)
        self.assertIn('Text("Код подключения").font(.subheadline.weight(.semibold))',account)
        self.assertIn('SecureField("Вставьте код с ПК"',account)
        self.assertIn('accessibilityLabel("Код подключения")',account)
        self.assertIn(".buttonStyle(.borderedProminent)",account)
        self.assertIn(".confirmationDialog",account)
        self.assertNotIn(".font(.custom",source)
        self.assertIn("subscription_until",account)
        self.assertIn("access_until",account)

    def test_no_payment_cta_and_privacy_overlay_and_search_clear_remain(self):
        source=read("PersonalMobileViews.swift")
        for forbidden in ("StoreKit","ExternalPurchaseLink","checkout","Оплатить","Продлить","Купить",
                          "Link(destination:", "openURL("):
            self.assertNotIn(forbidden,source)
        self.assertIn(".privacySensitive()",source)
        self.assertIn("if phase != .active",source)
        self.assertIn("Личные сведения скрыты",source)
        self.assertIn("reader.deactivate()",source)
        self.assertIn('.onChange(of:reader.message) { value in if value != nil && !reader.checked { query="" } }',source)
        self.assertIn('.onChange(of:reader.loading) { value in if !value && !reader.checked { query="" } }',source)
        self.assertNotIn('.onChange(of:reader.checked) { value in if !value { query="" } }',source)
        self.assertIn('if value != .active { code=""; scanning=false; disconnecting=false }',source)
        self.assertIn("reader.disconnect()",source)
        # No unsupported server revoke claim or local independent monitoring.
        self.assertIn("Отзыв серверного доступа выполняется на ПК.",source)
        self.assertIn("Снимок не является подтверждением непрерывной работы мониторинга.",source)

    def test_warnings_not_colour_only_or_fake_health(self):
        source=read("PersonalMobileViews.swift")
        for text in ("Сервер не настроен","Снимок старше 45 минут","Нет подтверждённого доступа"):
            line=next(line for line in source.splitlines() if text in line and "CourtStatusLabel" in line)
            self.assertIn("warning:true",line)
            self.assertIn("icon:",line)
            self.assertIn("title:",line)
        self.assertIn("reader.checked,let a=reader.access",source)
        self.assertIn("Обновите данные после формирования снимка на ПК",source)


if __name__=="__main__":
    unittest.main()
