"""Portable Python/source checks only; not Swift, native DOM or actual I/O."""
from pathlib import Path
import unittest
from courtmon.shared_link_view import canonical_link, LinkContractError

ROOT=Path(__file__).resolve().parents[1]
IOS=ROOT/'ios';CORE=IOS/'CourtCore/Sources/CourtCore';MON=IOS/'CourtPublicMonitor/Sources/CourtPublicMonitor'

class LocalFixtureSelection(unittest.TestCase):
    def test_exact_existing_wire_membership_output_vectors(self):
        uuid='11111111-2222-3333-4444-555555555555'
        vectors={
            'https://kad.arbitr.ru/Card/'+uuid:'https://kad.arbitr.ru/Card/'+uuid,
            'https://mos-gorsud.ru/rs/synthetic/services/cases/civil/details/'+uuid:'https://www.mos-gorsud.ru/rs/synthetic/services/cases/civil/details/'+uuid,
            'https://vsrf.ru/lk/practice/claims/123':'https://www.vsrf.ru/lk/practice/claims/123',
            'https://synthetic.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=123':'https://synthetic.sudrf.ru/modules.php?case_id=123&name=sud_delo&name_op=case&srv_num=1',
        }
        for raw,wanted in vectors.items():
            with self.subTest(raw=raw): self.assertEqual(canonical_link(raw),wanted)
        for invalid in ['https://vsrf.ru/lk/practice/claims/123-45','https://vsrf.ru/lk/practice/claims/'+uuid,
            'https://synthetic.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_uid=50RS0021-01-2026-000001-01',
            'https://synthetic.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=1&unknown=2']:
            with self.subTest(invalid=invalid),self.assertRaises(LinkContractError):canonical_link(invalid)
        # The Swift code must use a single existing predicate, not a second
        # broader VS/SUDRF wire/HTTP allowance. Local manual aliases are reduced
        # to exact output before this call; it is not permission to fetch.
        source=(CORE/'PublicCaseLink.swift').read_text()
        self.assertIn('return SharedLinkPageReceiver.canonicalWireLink(candidate) ? candidate : nil',source)
        self.assertNotIn('/lk/practice/claims/',source)
        self.assertNotIn('private static func validSudrfQuery',source)
        self.assertIn('privateHosts.contains(String($0))',source)
        self.assertIn('mosSearchKeys.contains(String(pair[0]))',source)
        self.assertIn('safe.hasPrefix("https://www.mos-gorsud.ru/")',source)

    def test_standalone_fixture_package_not_app_or_network(self):
        package=(IOS/'CourtPublicMonitor/Package.swift').read_text()
        self.assertIn('.package(path:"../CourtCore")',package)
        self.assertIn('revision:"55eb40465437a832f1d1c8b633fae1ee4adac5f4"',package)
        self.assertNotIn('CourtLocalRegistryUI',package)
        project=(IOS/'project.yml').read_text(); workflow=(ROOT/'.github/workflows/apple-native-validation.yml').read_text()
        self.assertNotIn('CourtPublicMonitor',project);self.assertNotIn('CourtPublicMonitor',workflow)
        sources='\n'.join(path.read_text() for path in MON.glob('*.swift'))
        for forbidden in ('URLSessionConfiguration','URLSession(','URLRequest(','PublicDirectTransport','SecItem','FileManager','UserDefaults','Data(contentsOf:','write(to:','BGTaskScheduler','StoreKit','checkout','import SwiftUI','import CryptoKit','JSONEncoder','JSONDecoder','Codable'):
            self.assertNotIn(forbidden,sources)
        self.assertNotIn('public func check(',sources)
        self.assertIn('transport:PublicCourtTransport',sources)
        self.assertIn('guard enabled,let canonical=canonical',sources)
        self.assertIn('guard !Task.isCancelled',sources)
        self.assertIn('!busy,nextAllowed.map',sources)
        self.assertIn('[401,403,429].contains(response.status)',sources)
        self.assertFalse((MON/'LocalProtectedRegistryStore.swift').exists())

    def test_fields_only_and_manual_confirm_preserve_last_good(self):
        mgs=(MON/'MosgorsudPublicParser.swift').read_text()
        sud=(MON/'SudrfPublicFixtureAdapter.swift').read_text()
        state=(MON/'LocalRegistryState.swift').read_text()
        self.assertIn('guard numberField || ["Уникальный идентификатор дела","Состояние дела","Результат рассмотрения"',mgs)
        self.assertIn('let value=try text(right[0])',mgs)
        self.assertIn('input[name=captcha]',mgs)
        self.assertIn('guard cards.count==1',mgs)
        self.assertIn('guard foundHearingTable || explicitEmpty',mgs)
        self.assertIn('guard response.finalURL.absoluteString==safe',sud)
        self.assertIn('host.hasSuffix(".mo.sudrf.ru") || host.hasSuffix("--mo.sudrf.ru") || host=="2kas.sudrf.ru"',sud)
        self.assertIn('guard known.contains(field)',sud)
        self.assertIn('manualEnabled=false',state)
        self.assertIn('guard manualEnabled',state)
        self.assertIn('entries[index].identity==nil',state)
        self.assertIn('observation.checkedAt>old.checkedAt || observation==old',state)
        self.assertIn('old.hearings.allSatisfy({ keys.contains($0.key) })',state)
        self.assertIn('removeManually',state)
        self.assertNotIn('SharedLinkPageReceiver.View',state)
        self.assertNotIn('LocalRegistryCodec',state)

    def test_existing_qr_and_agenda_not_replaced(self):
        for p in (IOS/'CourtMobile/Sources').glob('*.swift'):
            source=p.read_text()
            self.assertNotIn('CourtPublicMonitor',source)
            self.assertNotIn('LocalRegistryState',source)
            self.assertNotIn('PublicManualMonitor',source)
        reader=(CORE/'PersonalReader.swift').read_text()
        self.assertIn('case today, calendarWeek, nextSevenDays, thisMonth, upcoming',reader)
        self.assertIn('url.path="/api/sync/snapshot"',reader)
        self.assertIn('PersonalReaderPair',reader)
        self.assertIn('enum SharedLinkPageReceiver', (CORE/'SharedLinkPageReceiver.swift').read_text())

if __name__=='__main__':unittest.main()
