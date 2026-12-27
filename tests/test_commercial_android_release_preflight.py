"""Offline synthetic commercial release metadata contract tests."""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import sys
import unittest

TOOLS=Path(__file__).resolve().parents[1]/"android"/"tools"
sys.path.insert(0,str(TOOLS))
from commercial_release_preflight import (
    ApkFacts, ReleaseReview, admission_errors, Identity, PACKAGE, ORIGIN,
    INTERNET, LAUNCHER, PERSONAL_PACKAGE, PREVIEW_PACKAGE, PROFILE_RECEIVER,
    PROFILE_PERMISSION, PROFILE_ACTIONS, EXPECTED_RECEIVER, manifest_export_evidence,
)

HEX="a"*64
SIGNER="b"*64
SOURCE="c"*40
INVENTORY="d"*64
SIGN_PERMISSION=PACKAGE+".DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION"
PERMISSIONS=(INTERNET,SIGN_PERMISSION)
EXPORTS=(LAUNCHER,PROFILE_RECEIVER)
RECEIVERS=(EXPECTED_RECEIVER,)
MANIFEST=Path(__file__).resolve().parent/"fixtures"/"android"/"commercial_release_merged_manifest_d0378fa.xml"
MANIFEST_SHA256="1012ecf25111b3aa600ef0ed855f7704f6f260d53f280df39f64ca424b939d9d"

def fixture():
    # Entirely synthetic public metadata. These digests are NOT real release keys.
    identity=Identity(PACKAGE,2,"0.1.1-commercial",HEX,(SIGNER,))
    spec=ReleaseReview(SOURCE,INVENTORY,2,identity.name,HEX,SIGNER,True,True,None,
                       PERMISSIONS,EXPORTS,RECEIVERS,True,True,True,True)
    facts=ApkFacts(identity,SOURCE,INVENTORY,"release",False,False,False,False,
                   26,36,(LAUNCHER,),PERMISSIONS,EXPORTS,RECEIVERS,True,ORIGIN,True,False)
    return spec,facts

class CommercialAndroidPreflightTests(unittest.TestCase):
    def assert_rejects_review(self, **kw):
        r,f=fixture()
        self.assertTrue(admission_errors(replace(r,**kw),f))

    def assert_rejects_facts(self, **kw):
        r,f=fixture()
        self.assertTrue(admission_errors(r,replace(f,**kw)))

    def test_synthetic_first_release_with_all_review_facts(self):
        self.assertEqual(admission_errors(*fixture()),[])
        self.assert_rejects_review(first_commercial_release=False)
        self.assert_rejects_review(first_commercial_release=None)

    def test_wrong_edition_and_ambiguous_signature(self):
        r,f=fixture()
        for bad in (replace(f.identity,package=PERSONAL_PACKAGE),
                    replace(f.identity,package=PREVIEW_PACKAGE),
                    replace(f.identity,package=PACKAGE+".debug"),
                    replace(f.identity,signer_sha256s=()),
                    replace(f.identity,signer_sha256s=(SIGNER,"e"*64))):
            self.assertTrue(admission_errors(r,replace(f,identity=bad)))

    def test_unsigned_or_debug_certificate(self):
        self.assert_rejects_facts(signature_verified=False)
        self.assert_rejects_facts(debug_cert=True)
        self.assert_rejects_review(signer_authorized_for_commercial=False)
        self.assert_rejects_review(signer_sha256="e"*64)

    def test_exact_prior_signer_and_increasing_version(self):
        r,f=fixture()
        prior=Identity(PACKAGE,1,"0.1.0-commercial","e"*64,(SIGNER,))
        update=replace(r,first_commercial_release=False,previous_delivered=prior)
        self.assertEqual(admission_errors(update,f),[])
        for bad in (replace(prior,package=PERSONAL_PACKAGE),
                    replace(prior,signer_sha256s=("d"*64,)),
                    replace(prior,code=2),replace(prior,code=3),
                    replace(prior,name=f.identity.name),replace(prior,sha256=HEX)):
            self.assertTrue(admission_errors(replace(update,previous_delivered=bad),f))
        self.assertTrue(admission_errors(replace(r,previous_delivered=prior),f))

    def test_exact_artifact_version_and_source(self):
        self.assert_rejects_review(version_code=3)
        self.assert_rejects_review(version_name="0.1.2-commercial")
        self.assert_rejects_review(apk_sha256="f"*64)
        self.assert_rejects_facts(source_commit="d"*40)
        self.assert_rejects_facts(inventory_sha256="f"*64)

    def test_release_variant_not_preview_or_debug(self):
        for variant in ("debug","agendaPreview","personal","unknown"):
            self.assert_rejects_facts(variant=variant)
        self.assert_rejects_facts(debuggable=True)
        self.assert_rejects_facts(test_only=True)

    def test_reader_requires_exact_approved_https_origin(self):
        self.assert_rejects_facts(reader_enabled=False)
        self.assert_rejects_facts(reader_origin="")
        self.assert_rejects_facts(reader_origin="http://courtmonitor.ru")
        self.assert_rejects_facts(reader_origin="https://courtmonitor.ru.example.invalid")
        self.assert_rejects_review(production_reader_accepted=False)

    def test_manifest_privacy_and_supported_sdk(self):
        self.assert_rejects_facts(backup_allowed=True)
        self.assert_rejects_facts(cleartext_allowed=True)
        self.assert_rejects_facts(min_sdk=25)
        self.assert_rejects_facts(target_sdk=35)

    def test_permissions_exact_review_and_no_broad_access(self):
        r,f=fixture()
        self.assert_rejects_facts(permissions=(INTERNET,INTERNET,SIGN_PERMISSION))
        self.assert_rejects_facts(permissions=())
        self.assert_rejects_facts(permissions=PERMISSIONS+("android.permission.CAMERA",))
        # CAMERA accepted only after independently reviewing that actual permission.
        optional=PERMISSIONS+("android.permission.CAMERA",)
        self.assertEqual(admission_errors(replace(r,reviewed_permissions=optional),
                                         replace(f,permissions=optional)),[])
        # Never pass broad access merely because a new checklist lists it.
        for permission in ("android.permission.MANAGE_EXTERNAL_STORAGE",
                           "android.permission.READ_SMS","android.permission.QUERY_ALL_PACKAGES",
                           "android.permission.ACCESS_FINE_LOCATION"):
            excessive=PERMISSIONS+(permission,)
            self.assertTrue(admission_errors(replace(r,reviewed_permissions=excessive),
                                            replace(f,permissions=excessive)))

    def test_launcher_and_exported_reader(self):
        self.assert_rejects_facts(launcher_activities=(PACKAGE+".CommercialAgendaPreviewActivity",))
        self.assert_rejects_facts(launcher_activities=(LAUNCHER,PACKAGE+".Other"))
        self.assert_rejects_facts(exported_components=EXPORTS+(PACKAGE+".Other",))
        r,f=fixture()
        exported=EXPORTS+(PACKAGE+".CommercialReaderActivity",)
        self.assertTrue(admission_errors(replace(r,reviewed_exported_components=exported),
                                         replace(f,exported_components=exported)))

    def test_exact_native_merged_manifest_fixture(self):
        raw=MANIFEST.read_bytes()
        self.assertEqual(sha256(raw).hexdigest(),MANIFEST_SHA256)
        exports,receivers=manifest_export_evidence(raw)
        self.assertEqual(set(exports),set(EXPORTS))
        self.assertEqual(receivers,RECEIVERS)
        self.assertEqual(receivers[0].permission,PROFILE_PERMISSION)
        self.assertEqual(receivers[0].actions,PROFILE_ACTIONS)
        # Native d0378fa manifest is factual compile evidence only. The current
        # generated BuildConfig has reader=false, origin="" and no APK exists.
        r,f=fixture()
        self.assertEqual(admission_errors(r,replace(f,exported_components=exports,
                                                    exported_receivers=receivers)),[])
        self.assertTrue(admission_errors(r,replace(f,exported_components=exports,
            exported_receivers=receivers,reader_enabled=False,reader_origin="")))

    def test_receiver_permission_required_and_exact(self):
        raw=MANIFEST.read_bytes()
        for bad in (raw.replace(b' android:permission="android.permission.DUMP"',b''),
                    raw.replace(b'android.permission.DUMP',b'android.permission.INTERNET')):
            with self.subTest(bad=sha256(bad).hexdigest()):
                try:
                    exports,receivers=manifest_export_evidence(bad)
                except ValueError:
                    continue
                r,f=fixture()
                self.assertTrue(admission_errors(replace(r,reviewed_exported_components=exports,
                    reviewed_exported_receivers=receivers),replace(f,exported_components=exports,
                    exported_receivers=receivers)))
        self.assert_rejects_review(reviewed_exported_receivers=())
        self.assert_rejects_facts(exported_receivers=())
        self.assert_rejects_facts(exported_receivers=(replace(EXPECTED_RECEIVER,permission=""),))

    def test_receiver_actions_and_attribute_shape_fail_closed(self):
        raw=MANIFEST.read_bytes()
        # Extra legitimate-looking action, unknown action and changed count.
        for bad in (
            raw.replace(b'androidx.profileinstaller.action.SAVE_PROFILE',
                        b'androidx.profileinstaller.action.OTHER'),
            raw.replace(b'</receiver>',
                        b'<intent-filter><action android:name="androidx.profileinstaller.action.OTHER" /></intent-filter></receiver>'),
            raw.replace(b'androidx.profileinstaller.action.SAVE_PROFILE',
                        b'androidx.profileinstaller.action.SKIP_FILE'),
            raw.replace(b'</intent-filter>', b'<data android:scheme="https" /></intent-filter>'),
            raw.replace(b'android:directBootAware="false"',b'android:directBootAware="true"'),
            raw.replace(b'android:enabled="true"',b'android:enabled="false"'),
        ):
            with self.subTest(bad=sha256(bad).hexdigest()):
                try:
                    exports,receivers=manifest_export_evidence(bad)
                except ValueError:
                    continue
                r,f=fixture()
                self.assertTrue(admission_errors(replace(r,reviewed_exported_components=exports,
                    reviewed_exported_receivers=receivers),replace(f,exported_components=exports,
                    exported_receivers=receivers)))
        self.assert_rejects_facts(exported_receivers=(replace(EXPECTED_RECEIVER,enabled=1),))

    def test_arbitrary_export_cannot_be_authorized_by_matching_checklist(self):
        raw=MANIFEST.read_bytes()
        # Extra activity/service and extra DUMP-protected receiver are denied
        # even if both records match the decoded manifest exactly.
        extras=(
            b'<activity android:name="ru.danchenko.courtmonitor.Other" android:exported="true" />',
            b'<service android:name="ru.danchenko.courtmonitor.OtherService" android:exported="true" />',
            b'<receiver android:name="ru.danchenko.courtmonitor.OtherReceiver" android:exported="true" android:enabled="true" android:directBootAware="false" android:permission="android.permission.DUMP"><intent-filter><action android:name="test.OTHER" /></intent-filter></receiver>',
        )
        for extra in extras:
            exports,receivers=manifest_export_evidence(raw.replace(b'</application>',extra+b'</application>'))
            r,f=fixture()
            self.assertTrue(admission_errors(replace(r,reviewed_exported_components=exports,
                reviewed_exported_receivers=receivers),replace(f,exported_components=exports,
                exported_receivers=receivers)))
        r,f=fixture()
        self.assertTrue(admission_errors(replace(r,reviewed_exported_components=(LAUNCHER,)),
                                         replace(f,exported_components=(LAUNCHER,))))

    def test_manifest_evidence_rejects_malformed_and_ambiguous(self):
        raw=MANIFEST.read_bytes()
        for bad in (b'',b'<!DOCTYPE manifest>'+raw,
                    raw.replace(b'package="ru.danchenko.courtmonitor"',b'package="different.package"'),
                    raw.replace(b'android:exported="false"',b''),
                    raw.replace(b'android:name="ru.danchenko.courtmonitor.CommercialReaderActivity"',
                                b'android:name="ru.danchenko.courtmonitor.MainActivity"')):
            with self.assertRaises(ValueError):
                manifest_export_evidence(bad)

    def test_no_actual_release_gates_can_be_substituted(self):
        for name in ("integrated_source_accepted","device_install_update_accepted","release_authorized"):
            self.assert_rejects_review(**{name:False})

if __name__=="__main__":
    unittest.main(verbosity=2)
