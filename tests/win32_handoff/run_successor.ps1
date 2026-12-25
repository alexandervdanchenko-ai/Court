# From an x64 Developer PowerShell (MSVC C11, recent Windows SDK).
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT' -or $env:VSCMD_ARG_TGT_ARCH -ne 'x64') {
    throw 'Use an x64 Developer PowerShell on Windows.'
}
$compiler = (Get-Command cl.exe -CommandType Application).Source
$work = Join-Path ([IO.Path]::GetTempPath()) ('cm-successor-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work | Out-Null
Push-Location -LiteralPath $work
try {
    foreach ($file in 'identity.h','mapped.h','fixture_signature.h','succession_policy.h','succession_test.c','successor.c') {
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination $work
    }
    foreach ($source in 'succession_test','successor') {
        & $compiler /nologo /TC /std:c11 /W4 /MT /O2 "/Fe${source}.exe" "$source.c"
        if ($LASTEXITCODE -ne 0) { throw "Build failed for $source" }
    }
    & .\succession_test.exe
    if ($LASTEXITCODE -ne 0) { throw 'Protocol matrix failed' }
    & .\successor.exe --succession-test
    if ($LASTEXITCODE -ne 0) { throw 'Win32 succession refused or a test failed' }
} finally {
    Pop-Location
    Remove-Item -LiteralPath $work -Recurse -Force
}
