# Synthetic Qt layout integration only. Run on a disposable native host, never
# with CourtMonitor product modules or credentials. All metadata is fixture data.
a = Analysis(
    ['qt_packaging_smoke.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=["__future__"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='QtPackagingSmoke',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch='arm64',
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='QtPackagingSmoke',
)
app = BUNDLE(
    coll,
    name='QtPackagingSmoke.app',
    icon=None,
    bundle_identifier='org.synthetic.qtpackagingsmoke',
    version='1.0.0',
    info_plist={'CFBundleVersion':'1','LSMinimumSystemVersion':'12.0'},
)
