# Synthetic PE resource verification only; never on the owner's PC or for promotion.
$ErrorActionPreference = 'Stop'
# Use a fresh process: pwsh -NoProfile -NonInteractive -File <absolute-script-path>
# Materialize all three reviewed files as LF (no checkout conversion).
$argv = [Environment]::GetCommandLineArgs()
if ($PSVersionTable.PSVersion.Major -ne 7 -or -not $IsWindows -or
    [IO.Path]::GetFileName((Get-Process -Id $PID).Path) -ine 'pwsh.exe' -or
    $argv.Length -ne 5 -or $argv[1] -ine '-NoProfile' -or
    $argv[2] -ine '-NonInteractive' -or $argv[3] -ine '-File' -or
    $argv[4] -ine $PSCommandPath) {
    throw 'Use a dedicated pwsh 7 process with the exact arguments above.'
}
if ($env:GITHUB_ACTIONS -cne 'true' -or
    $env:RUNNER_ENVIRONMENT -cne 'github-hosted' -or
    $env:RUNNER_OS -cne 'Windows' -or
    $env:RUNNER_ARCH -cne 'X64' -or
    [string]::IsNullOrWhiteSpace($env:RUNNER_TEMP)) {
    throw 'Only an isolated GitHub-hosted Windows x64 fixture runner is supported.'
}
function Invoke-Checked {
    param([string]$Command, [string[]]$Arguments)
    & $Command -I -B @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Fixture command failed: $Command ($LASTEXITCODE)" }
}
$helper = Join-Path $PSScriptRoot 'render_windows_version_info.py'
$lock = Join-Path $PSScriptRoot 'windows_version_fixture.lock'
if (-not (Test-Path -LiteralPath $helper -PathType Leaf) -or
    -not (Test-Path -LiteralPath $lock -PathType Leaf)) { throw 'Fixture inputs missing.' }
foreach ($inputPath in @($PSCommandPath, $helper, $lock)) {
    $bytes = [IO.File]::ReadAllBytes($inputPath)
    if ($bytes -contains 13 -or $bytes[-1] -ne 10) { throw 'Expected LF-only fixture files.' }
}
if ((Get-FileHash -LiteralPath $helper -Algorithm SHA256).Hash -ine 'cd901e2a0cfea6f0717960154dcf7912dddabeb6947b1209653b13e02668b9e5' -or
    (Get-FileHash -LiteralPath $lock -Algorithm SHA256).Hash -ine '0127e3056f9a438800510db3fb7b05c988226b9ca25c21f9786094c3afe7584f') {
    throw 'Reviewed helper R2 or wheel lock bytes differ.'
}
$root = Join-Path $env:RUNNER_TEMP ('courtmonitor-synthetic-version-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $root | Out-Null
$wheelhouse = Join-Path $root 'wheels'
New-Item -ItemType Directory -Path $wheelhouse | Out-Null
$basePython = (Get-Command python.exe -CommandType Application | Select-Object -First 1).Source
Push-Location $root
try {
$env:PYINSTALLER_CONFIG_DIR = Join-Path $root 'pyinstaller-cache'
$env:PYTHONPATH = $null
$env:PYTHONHOME = $null
Invoke-Checked $basePython @('-c', 'import platform,sys; sys.exit(0 if sys.flags.isolated and sys.implementation.name==''cpython'' and sys.maxsize>2**32 and sys.version_info[:3]==(3,14,11) and platform.machine().upper()==''AMD64'' else 1)')
Invoke-Checked $basePython @('-m', 'venv', (Join-Path $root 'venv'))
$python = Join-Path $root 'venv\Scripts\python.exe'
Invoke-Checked $python @('-m','pip','--isolated','download','--index-url','https://pypi.org/simple','--only-binary=:all:','--require-hashes','--dest',$wheelhouse,'-r',$lock)
Invoke-Checked $python @('-m','pip','--isolated','install','--no-index','--find-links',$wheelhouse,'--only-binary=:all:','--require-hashes','-r',$lock)
Invoke-Checked $python @('-m','pip','--isolated','check')
$make = Join-Path $root 'make_fixture.py'
@'
import pathlib, runpy, sys
root = pathlib.Path(sys.argv[1])
render = runpy.run_path(sys.argv[2])["render_windows_version_info"]
text = render(version="1.2.3", build=42, release_id="1.2.3-b42",
    company_name="Synthetic Company", product_name="Synthetic Product",
    file_description="Synthetic description", original_filename="Synthetic-1.2.3-b42.exe")
(root/"version_info.txt").write_bytes(text.encode("utf-8"))
(root/"synthetic_entry.py").write_text("raise SystemExit(0)\n", encoding="utf-8", newline="\n")
'@ | Set-Content -LiteralPath $make -Encoding utf8NoBOM
Invoke-Checked $python @($make,$root,$helper)
$versionFile = Join-Path $root 'version_info.txt'
if ((Get-FileHash -LiteralPath $versionFile -Algorithm SHA256).Hash -ine '1a5b7bf9bf9fb53bfc5ed1b8de7492e9485824e44c345ac064640a6d6d9d70f6') {
    throw 'Unexpected synthetic version text.'
}
$dist = Join-Path $root 'dist'
$work = Join-Path $root 'work'
$spec = Join-Path $root 'spec'
    Invoke-Checked $python @('-m','PyInstaller','--noconfirm','--clean','--noupx','--onedir','--console',
        '--name','Synthetic-1.2.3-b42','--version-file',$versionFile,'--distpath',$dist,'--workpath',$work,'--specpath',$spec,
        (Join-Path $root 'synthetic_entry.py'))
    $exe = Join-Path $dist 'Synthetic-1.2.3-b42\Synthetic-1.2.3-b42.exe'
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw 'Synthetic PE missing.' }
    $verify = Join-Path $root 'verify_resource.py'
@'
import hashlib
import sys
import pefile

def require(ok, label):
    if not ok:
        raise ValueError("Synthetic PE mismatch: " + label)

def verify(pe):
    require(pe.FILE_HEADER.Machine == 0x8664 and pe.OPTIONAL_HEADER.Magic == 0x20b, "AMD64 PE32+")
    versions = [e for e in pe.DIRECTORY_ENTRY_RESOURCE.entries
                if e.id == pefile.RESOURCE_TYPE["RT_VERSION"]]
    require(len(versions) == 1, "unique RT_VERSION")
    names = versions[0].directory.entries
    require(len(names) == 1 and names[0].id == 1, "version resource ID")
    langs = names[0].directory.entries
    require(len(langs) == 1 and langs[0].id is not None, "one version language")
    entry = langs[0].data.struct
    raw = pe.get_data(entry.OffsetToData, entry.Size)
    require(len(raw) == entry.Size == 636, "resource length")
    fixed, = pe.VS_FIXEDFILEINFO
    expected = dict(Signature=0xFEEF04BD, StrucVersion=0x10000,
                    FileVersionMS=0x10002, FileVersionLS=0x3002A,
                    ProductVersionMS=0x10002, ProductVersionLS=0x3002A,
                    FileFlagsMask=0x3F, FileFlags=0, FileOS=0x40004,
                    FileType=1, FileSubtype=0, FileDateMS=0, FileDateLS=0)
    for key, value in expected.items():
        require(getattr(fixed, key) == value, key)
    (strings, variables), = pe.FileInfo
    require(strings.Key == b"StringFileInfo" and variables.Key == b"VarFileInfo", "groups")
    table, = strings.StringTable
    require(table.LangID == b"040904B0", "language/code page")
    require(table.entries == {
        b"CompanyName": b"Synthetic Company", b"ProductName": b"Synthetic Product",
        b"FileDescription": b"Synthetic description",
        b"OriginalFilename": b"Synthetic-1.2.3-b42.exe",
        b"FileVersion": b"1.2.3-b42", b"ProductVersion": b"1.2.3-b42",
    }, "strings")
    var, = variables.Var
    require(var.ValueLength == 4 and var.entry == {b"Translation": "0x0409 0x04b0"}, "Translation")
    # Exact synthetic R2 bytes, including lengths and alignment padding.
    require(hashlib.sha256(raw).hexdigest() == "ed8cea45d11a39565149bd3d430a46f32443b5badf6fc7c6d9bbca8107f6b8a9", "RT_VERSION bytes")

if __name__ == "__main__":
    with pefile.PE(sys.argv[1], fast_load=True) as pe:
        pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
        verify(pe)
'@ | Set-Content -LiteralPath $verify -Encoding utf8NoBOM
    Invoke-Checked $python @($verify,$exe)
    $v = [System.Diagnostics.FileVersionInfo]::GetVersionInfo($exe)
    if ($v.FileMajorPart -ne 1 -or $v.FileMinorPart -ne 2 -or $v.FileBuildPart -ne 3 -or $v.FilePrivatePart -ne 42 -or
        $v.ProductMajorPart -ne 1 -or $v.ProductMinorPart -ne 2 -or $v.ProductBuildPart -ne 3 -or $v.ProductPrivatePart -ne 42 -or
        $v.FileVersion -cne '1.2.3-b42' -or $v.ProductVersion -cne '1.2.3-b42' -or
        $v.CompanyName -cne 'Synthetic Company' -or $v.ProductName -cne 'Synthetic Product' -or
        $v.FileDescription -cne 'Synthetic description' -or $v.OriginalFilename -cne 'Synthetic-1.2.3-b42.exe') {
        throw 'Synthetic PE version resource mismatch.'
    }
    Get-FileHash -LiteralPath $versionFile -Algorithm SHA256
    Get-FileHash -LiteralPath $exe -Algorithm SHA256
    Write-Output 'SYNTHETIC PE VERSIONINFO PASS - no commercial release claim.'
} finally {
    Pop-Location
}
# No executable launch, signing, upload, publish or promotion. Runner temp is ephemeral.
