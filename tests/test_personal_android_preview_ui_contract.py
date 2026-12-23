"""Static source contract; the isolated renderer needs a real Android acceptance run."""
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "android/personal/src/main/java/ru/danchenko/courtmonitor/personal"
CORE = ROOT / "android/core/src/main/kotlin/ru/danchenko/courtmonitor/core"


def read(name):
    return (BASE / name).read_text(encoding="utf-8")


def test_preview_renderer_is_nonexported_and_disposable():
    manifest = ET.parse(ROOT / "android/personal/src/main/AndroidManifest.xml").getroot()
    ns = "{http://schemas.android.com/apk/res/android}"
    services = manifest.find("application").findall("service")
    renderer = next(x for x in services if x.get(ns + "name") == ".IsolatedDocumentRenderer")
    assert renderer.get(ns + "exported") == "false"
    assert renderer.get(ns + "isolatedProcess") == "true"
    assert renderer.get(ns + "process") == ":document_preview"
    assert renderer.get(ns + "stopWithTask") == "true"
    assert not list(renderer)
    code = read("IsolatedDocumentRenderer.kt")
    assert "!Process.isIsolated()" in code and "Process.isIsolated())Process.killProcess" in code
    assert "PdfRenderer(owned)" in code and "BitmapFactory.decodeFileDescriptor" in code
    assert "Policy.input" in code and "Policy.page" in code and "Policy.rawBytes" in code
    assert "output?.close()" in code and "input?.close()" in code and "bitmap.recycle()" in code
    for token in ("contentResolver", "java.io.File", "openFileOutput", "http://", "https://"):
        assert token not in code


def test_preview_host_decodes_raw_pixels_only_and_cleans_up():
    memory = read("LocalPreviewMemory.kt")
    assert 'Os.memfd_create("court-preview",OsConstants.MFD_CLOEXEC)' in memory
    assert "Policy.rawBytes(w,h)" in memory and "fd.statSize!=expected.toLong()" in memory
    assert "Bitmap.createBitmap(colors,w,h" in memory and "BitmapFactory" not in memory
    assert "colors.fill(0);raw.fill(0)" in memory
    assert "createTempFile" not in memory and "FileOutputStream" not in memory
    client = read("LocalPreviewClient.kt")
    assert "context.bindService(Intent(context,IsolatedDocumentRenderer::class.java)" in client
    assert "main.postDelayed(timeout,45_000)" in client and "context.unbindService(this)" in client
    assert "input.close()" in client and "result?.close()" in client
    assert "Policy.rawBytes(w,h)" in client and "fd.statSize" in client
    flow = read("LocalDocumentFlow.kt")
    assert 'addButton(body,"Просмотреть")' in flow
    assert "controller.preview<PreviewInput>(id,item.id,true" in flow
    assert "Build.VERSION.SDK_INT<30" in flow and "LocalPreviewMemory.create(bytes)" in flow
    assert "previewClient?.cancel()" in flow and "previewPage?.close()" in flow
    assert "controller.hide();dismissDialog();clearRender()" in flow and "FLAG_SECURE" in flow
    assert "ACTION_VIEW" not in flow and "ACTION_SEND" not in flow
    controller = (CORE / "LocalDocumentController.kt").read_text(encoding="utf-8")
    preview = controller.split("fun <T:AutoCloseable> preview(", 1)[1].split("fun hide()", 1)[0]
    assert "if(!confirmed)return false" in preview
    assert "v.readOriginal(caseId,id)" in preview and "finally{data.fill(0)}" in preview
    assert "prepared?.close()" in preview and "else discard()" in preview
