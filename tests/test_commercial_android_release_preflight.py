"""Offline synthetic commercial release metadata contract tests."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

TOOLS=Path(__file__).resolve().parents[1]/"android"/"tools"
sys.path.insert(0,str(TOOLS))
from commercial_release_preflight import (
    ApkFacts, ReleaseReview, admission_errors, Identity, PACKAGE, ORIGIN,
    INTERNET, LAUNCHER, PERSONAL_PACKAGE, PREVIEW_PACKAGE,
)

HEX="a"*64
SIGNER="b"*64
SOURCE="c"*40
INVENTORY="d"*64
SIGN_PERMISSION=PACKAGE+".DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION"
PERMISSIONS=(INTERNET,SIGN_PERMISSION)
EXPORTS=(LAUNCHER,)

def fixture():
    # Entirely synthetic public metadata. These digests are NOT real release keys.
    identity=Identity(PACKAGE,2,"0.1.1-commercial",HEX,(SIGNER,))
    spec=ReleaseReview(SOURCE,INVENTORY,2,identity.name,HEX,SIGNER,True,True,None,
                       PERMISSIONS,EXPORTS,True,True,True,True)
    facts=ApkFacts(identity,SOURCE,INVENTORY,"release",False,False,False,False,
                   26,36,(LAUNCHER,),PERMISSIONS,EXPORTS,True,ORIGIN,True,False)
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

    def test_no_actual_release_gates_can_be_substituted(self):
        for name in ("integrated_source_accepted","device_install_update_accepted","release_authorized"):
            self.assert_rejects_review(**{name:False})

if __name__=="__main__":
    unittest.main(verbosity=2)
