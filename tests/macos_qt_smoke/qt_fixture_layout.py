"""Read-only synthetic Qt layout integration; never an app admission gate."""
import hashlib
import importlib.util
import pathlib
import sys


EXPECTED_VALIDATOR_SHA256 = "1196abe07f1af9c5e7b6dc30a40177d273c454adf151216854b6466c16f180bf"
BUNDLE_NAME = "QtPackagingSmoke.app"
BUNDLE_IDENTIFIER = "org.synthetic.qtpackagingsmoke"
EXECUTABLE = "QtPackagingSmoke"
SHORT_VERSION = "1.0.0"
BUILD_VERSION = "1"
MINIMUM_OS = "12.0"
REQUIRED_RESOURCES = (
    "Contents/Resources/icon-windowed.icns",
    "Contents/Frameworks/PySide6/Qt/plugins/platforms/libqcocoa.dylib",
    "Contents/Frameworks/PySide6/Qt/plugins/platforms/libqoffscreen.dylib",
    "Contents/Frameworks/PySide6/Qt/lib/QtCore.framework/QtCore",
    "Contents/Frameworks/PySide6/Qt/lib/QtGui.framework/QtGui",
    "Contents/Frameworks/PySide6/Qt/lib/QtWidgets.framework/QtWidgets",
)
EXTRA_PLIST = (
    ("CFBundleDisplayName", "QtPackagingSmoke"),
    ("CFBundleName", "QtPackagingSmoke"),
    ("CFBundleInfoDictionaryVersion", "6.0"),
    ("CFBundleIconFile", "icon-windowed.icns"),
    ("NSHighResolutionCapable", True),
)


def metadata(layout):
    return layout.BundleMetadata(BUNDLE_NAME, BUNDLE_IDENTIFIER, EXECUTABLE,
                                 SHORT_VERSION, BUILD_VERSION, MINIMUM_OS,
                                 REQUIRED_RESOURCES, EXTRA_PLIST)


def evidence(layout, scratch):
    """Only the disposable synthetic scratch/dist/QtPackagingSmoke.app."""
    root = pathlib.Path(scratch)
    if (not root.is_absolute() or not root.name.startswith("cm-qt-packaging-")
            or root.is_symlink() or root.resolve(strict=True) != root):
        raise ValueError("synthetic packaging scratch required")
    result = layout.validate_fixture_bundle(root/"dist"/BUNDLE_NAME, metadata(layout))
    if result != {"layout":"fixture-only","architecture":"arm64-header-only",
                  "metadata":"exact","resource_count":len(REQUIRED_RESOURCES),
                  "startup_admitted":False}:
        raise ValueError("unexpected fixture evidence")
    return result


def main():
    if len(sys.argv)!=2:
        return 2
    # The reviewed R2 validator is staged next to this file, in the same
    # isolated scratch. No ambient imports or discovery of other code.
    path = pathlib.Path(__file__).resolve(strict=True).with_name("macos_bundle_layout.py")
    if (not path.is_file() or path.is_symlink() or
            hashlib.sha256(path.read_bytes()).hexdigest()!=EXPECTED_VALIDATOR_SHA256):
        raise SystemExit("HOLD: exact reviewed layout validator absent")
    spec = importlib.util.spec_from_file_location("fixture_layout_r2",path)
    if spec is None or spec.loader is None:
        raise SystemExit("HOLD: layout validator import unavailable")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    try:
        evidence(mod, pathlib.Path(sys.argv[1]))
    except (OSError,ValueError):
        raise SystemExit("HOLD: synthetic Qt bundle layout mismatch") from None
    print("SYNTHETIC_QT_LAYOUT_METADATA_AND_RESOURCES_VERIFIED; STARTUP_NOT_ADMITTED")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
