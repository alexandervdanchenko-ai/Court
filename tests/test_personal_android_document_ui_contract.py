"""Static source wiring guard only; real SAF/Keystore/device acceptance remains separate."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "android/personal/src/main/java/ru/danchenko/courtmonitor/personal"


def read(name):
    return (BASE / name).read_text(encoding="utf-8")


def section(s, start, end):
    return s.split(start, 1)[1].split(end, 1)[0]


def test_picker_and_confirmed_stream_only():
    flow = read("LocalDocumentFlow.kt")
    assert "Intent.ACTION_OPEN_DOCUMENT" in flow and "Intent.CATEGORY_OPENABLE" in flow
    assert 'arrayOf("application/pdf","image/png","image/jpeg")' in flow
    assert "Intent.EXTRA_ALLOW_MULTIPLE,false" in flow
    assert 'uri.scheme!="content"' in flow and "clips.itemCount!=1" in flow
    assert "FLAG_GRANT_READ_URI_PERMISSION" in flow
    assert "FLAG_GRANT_WRITE_URI_PERMISSION" not in flow
    assert "takePersistableUriPermission" not in flow
    assert "openInputStream" not in section(flow, "private fun inspect(", "private fun confirmImport(")
    assert flow.count("openInputStream") == 1
    confirm = section(flow, "private fun confirmImport(", "private fun confirmDelete(")
    assert "setPositiveButton" in confirm and "controller.importSelected(id,spec,true" in confirm
    assert "controller.delete(id,item.id,true)" in flow
    assert "FLAG_SECURE" in flow and "controller.hide()" in flow
    assert "ACTION_SEND" not in flow and "ACTION_VIEW" not in flow


def test_vault_key_is_distinct_and_parent_deletion_guarded():
    storage = read("PersonalStorage.kt")
    assert '"courtmonitor.local-documents.v1"' in storage
    assert 'File(context.noBackupFilesDir,"local-documents-v1")' in storage
    assert "existing document key unavailable" in storage
    assert "registry.load()?.find(it)!=null" in storage
    activity = read("PersonalActivity.kt")
    assert "synchronized(localRegistryDocumentGate)" in activity
    assert "LocalRegistryController(store,registryDocumentWorker)" in activity
    assert "LocalDocumentController(vault,registryDocumentWorker)" in activity
    assert "require(!vault().hasStoredEntries(caseId))" in activity
    registry = read("LocalRegistryPanel.kt")
    assert "requireNoDocuments(record.id);it.delete(record.id" in registry
    assert 'openDocuments?.let' in registry
    assert "documentFlow?.pause()" in section(activity, "override fun onPause()", "override fun onDestroy()")
    assert "documentFlow?.close();documentFlow=null" in section(activity, "override fun onDestroy()", "private fun store()")
    assert "requestCode==LocalDocumentFlow.REQUEST" in activity
    manifest = (ROOT / "android/personal/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
    assert "READ_EXTERNAL_STORAGE" not in manifest and "WRITE_EXTERNAL_STORAGE" not in manifest
    assert "MANAGE_EXTERNAL_STORAGE" not in manifest and "<provider" not in manifest
