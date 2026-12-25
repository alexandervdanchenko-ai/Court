# Test only. No signing, certificate import, installation, or release.
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT' -or $env:VSCMD_ARG_TGT_ARCH -ne 'x64') {
    throw 'Use an x64 Developer PowerShell on Windows.'
}
$compiler = (Get-Command cl.exe -CommandType Application).Source
$work = Join-Path ([IO.Path]::GetTempPath()) ('cm-publisher-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work | Out-Null
Push-Location -LiteralPath $work
try {
    foreach ($file in 'identity.h','publisher_der.h','publisher_chain.h','publisher_policy.h','publisher_policy_test.c','publisher.c') {
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination $work
    }
    foreach ($source in 'publisher_policy_test','publisher') {
        & $compiler /nologo /TC /std:c11 /W4 /MT /O2 "/Fe${source}.exe" "$source.c"
        if ($LASTEXITCODE -ne 0) { throw "Build failed for $source" }
    }
    & .\publisher_policy_test.exe
    if ($LASTEXITCODE -ne 0) { throw 'Policy matrix failed' }
    $probe = Join-Path $work 'publisher.exe'
    $pinned = [IO.File]::Open($probe, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
    try {
        $sha = [Security.Cryptography.SHA256]::Create()
        try {
            $hash = [BitConverter]::ToString($sha.ComputeHash($pinned)).Replace('-', '')
        } finally {
            $sha.Dispose()
        }
        Copy-Item -LiteralPath $probe -Destination (Join-Path $work 'twin.bin')
        # The diagnostic itself is the only subject. No untrusted input target.
        & $probe --negative-only $hash
        if ($LASTEXITCODE -ne 0) { throw "Unexpected publisher result $LASTEXITCODE" }
    } finally {
        $pinned.Dispose()
    }
} finally {
    Pop-Location
    Remove-Item -LiteralPath $work -Recurse -Force
}
