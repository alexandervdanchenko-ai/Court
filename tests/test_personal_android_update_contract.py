"""Fail-closed personal APK metadata and public signature admission tests."""
from pathlib import Path
from dataclasses import replace
import importlib.util
import sys
import pytest

ROOT=Path(__file__).resolve().parents[1]
SPEC=importlib.util.spec_from_file_location("android_update_gate",ROOT/"android/tools/verify_personal_update.py")
gate=importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name]=gate
SPEC.loader.exec_module(gate)
TEXT=(ROOT/"android/personal/update-contract.properties").read_text(encoding="ascii")


def test_source_candidate_advances_the_exact_delivered_baseline():
    policy=gate.parse_contract(TEXT)
    assert policy.package=="ru.danchenko.courtmonitor.personal"
    assert policy.candidate_code>policy.last_code
    assert policy.candidate_name!=policy.last_name
    assert gate.DIGEST.fullmatch(policy.last_sha256) and gate.DIGEST.fullmatch(policy.signer_sha256)
    gradle=(ROOT/"android/personal/build.gradle.kts").read_text(encoding="utf-8")
    assert 'applicationId = "ru.danchenko.courtmonitor.personal"' in gradle
    assert 'versionCode = candidateVersionCode' in gradle and 'versionName = candidateVersionName' in gradle
    assert 'candidateVersionCode>lastDeliveredVersionCode' in gradle
    assert 'signingConfigs' not in gradle
    for corrupted in (TEXT+"\napplicationId=other",TEXT.replace(f"candidate.versionCode={policy.candidate_code}",f"candidate.versionCode={policy.last_code}"),
                      TEXT.replace(f"candidate.versionCode={policy.candidate_code}","candidate.versionCode=2100000001"),
                      TEXT.replace(f"candidate.versionName={policy.candidate_name}",f"candidate.versionName={policy.last_name}")):
        with pytest.raises(gate.VerificationError):gate.parse_contract(corrupted)


def test_parsers_reject_unknown_duplicate_or_missing_public_metadata():
    contract=gate.parse_contract(TEXT)
    line=f"package: name='{contract.package}' versionCode='{contract.candidate_code}' versionName='{contract.candidate_name}' platformBuildVersionName='16'"
    assert gate.parse_badging(line)==(contract.package,contract.candidate_code,contract.candidate_name)
    for bad in ("",line+"\n"+line,line.replace(f"versionCode='{contract.candidate_code}'","versionCode='0'")):
        with pytest.raises(gate.VerificationError):gate.parse_badging(bad)
    signer="Signer #1 certificate SHA-256 digest: "+contract.signer_sha256
    assert gate.parse_signers(signer)==(contract.signer_sha256,)
    assert gate.parse_signers(signer+"\nSigner #2 certificate SHA-256 digest: "+"a"*64)==(contract.signer_sha256,"a"*64)
    for bad in ("",signer+"\n"+signer,signer.replace("#1","#2")):
        with pytest.raises(gate.VerificationError):gate.parse_signers(bad)


def test_update_admission_requires_same_signer_and_strictly_newer_metadata():
    policy=gate.parse_contract(TEXT)
    prior=gate.Identity(policy.package,policy.last_code,policy.last_name,policy.last_sha256,(policy.signer_sha256,))
    candidate=gate.Identity(policy.package,policy.candidate_code,policy.candidate_name,"a"*64,(policy.signer_sha256,))
    assert gate.update_errors(policy,prior,candidate)==[]
    wrong=replace(candidate,code=policy.last_code,name=policy.last_name,signer_sha256s=("b"*64,))
    errors=gate.update_errors(policy,prior,wrong)
    assert len(errors)==3 and any("certificate" in e for e in errors) and any("versionCode" in e for e in errors)
    for bad in (replace(candidate,package="other"),replace(candidate,code=policy.candidate_code+1),
                replace(candidate,name="other"),replace(candidate,sha256=prior.sha256),
                replace(candidate,signer_sha256s=(policy.signer_sha256,"b"*64))):
        assert gate.update_errors(policy,prior,bad)
    assert gate.update_errors(policy,replace(prior,sha256="c"*64),candidate)
