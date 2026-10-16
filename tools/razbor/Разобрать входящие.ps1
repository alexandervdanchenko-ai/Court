<#
.SYNOPSIS
  Разбор папки «_ВХОДЯЩИЕ» папок дел по разделам (00 Документы доверителя … 10 Расходы).

.DESCRIPTION
  Тот же разбор, что выполняет программа «Мониторинг судебных дел», но без программы: по правилам из файла
  «pravila_razbora.json», который лежит рядом со сценарием (это копия правил программы).

  - Уверенно распознанный файл (уверенность не ниже порога) переносится в раздел папки дела.
  - Точная копия уже имеющегося в папке дела файла переносится во «_ВХОДЯЩИЕ\_Дубликаты (можно удалить)».
  - Остальное остаётся во «_ВХОДЯЩИХ»; предложения записываются в «_ОПИСЬ\Предложения по входящим.txt».
  - Ничего не удаляется и не перезаписывается. Каждый разбор пишет журнал и сценарий отката в «_ОПИСЬ».
  - Если ту же папку в это время разбирает другой компьютер (файл «_ОПИСЬ\_идёт разбор.lock»), папка пропускается.

  Пути судебных актов в программе и реестр «Анализ дела.md» программа обновит сама при следующей проверке дел.

.PARAMETER Folder
  Папка дела (или несколько). Без параметра разбираются все папки дел, где есть «_ВХОДЯЩИЕ», внутри папки «Root».

.PARAMETER Root
  Где искать папки дел, если Folder не указан. По умолчанию — папка на два уровня выше сценария
  (сценарий лежит в «001 ДЕЛА\_Служебное\Разбор входящих»).

.PARAMETER Threshold
  high — переносить только уверенно распознанные; medium (по умолчанию) — и вероятно распознанные; low — всё, для чего
  есть предложение раздела.

.PARAMETER Plan
  Только показать, что будет перенесено, ничего не меняя.

.PARAMETER Representative
  Фамилия представителя доверителя: «отзыв» или «возражения» с его подписью (в тексте .docx) — наш документ.

.EXAMPLE
  .\Разобрать входящие.ps1 -Plan
  .\Разобрать входящие.ps1 -Folder "C:\Users\alexa\OneDrive\001 ДЕЛА\Саликов трудовые\ИП Власов"
#>
param(
    [string[]]$Folder,
    [string]$Root,
    [ValidateSet('high', 'medium', 'low')][string]$Threshold = 'medium',
    [switch]$Plan,
    [string]$Representative = 'Данченко',
    [switch]$NoPause
)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
$Utf8Bom = New-Object System.Text.UTF8Encoding($true)
$Utf8 = New-Object System.Text.UTF8Encoding($false)
$RxOpt = [System.Text.RegularExpressions.RegexOptions]::IgnoreCase -bor [System.Text.RegularExpressions.RegexOptions]::CultureInvariant
$Level = @{ 'low' = 0; 'medium' = 1; 'high' = 2 }
$LockName = '_идёт разбор.lock'
$LockTtlSeconds = 900

# ---------------------------------------------------------------- правила
$here = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
$rulesPath = Join-Path $here 'pravila_razbora.json'
if (-not (Test-Path -LiteralPath $rulesPath)) { throw "Не найден файл правил: $rulesPath" }
$Cfg = [System.IO.File]::ReadAllText($rulesPath, $Utf8) | ConvertFrom-Json
$InboxName = $Cfg.inbox
$ServiceName = $Cfg.service
$DupName = $Cfg.duplicates
$Prefix = New-Object System.Text.RegularExpressions.Regex($Cfg.prefix, $RxOpt)
$DateRx = @($Cfg.dates | ForEach-Object { New-Object System.Text.RegularExpressions.Regex($_, $RxOpt) })
$Rules = @()
foreach ($r in $Cfg.rules) {
    $o = [ordered]@{ name = $r.name; section = [string]$r.section; confidence = $r.confidence; why = $r.why
                     dated = [bool]$r.dated; ours_to = [string]$r.ours_to; start = $null; pattern = $null; ext = @() }
    if ($r.start) { $o.start = New-Object System.Text.RegularExpressions.Regex($r.start, $RxOpt) }
    if ($r.pattern) { $o.pattern = New-Object System.Text.RegularExpressions.Regex($r.pattern, $RxOpt) }
    if ($r.ext) { $o.ext = @($r.ext | ForEach-Object { $_.ToLowerInvariant() }) }
    $Rules += [pscustomobject]$o
}
$ActText = New-Object System.Text.RegularExpressions.Regex(
    'р\s?е\s?ш\s?е\s?н\s?и\s?е|о\s?п\s?р\s?е\s?д\s?е\s?л\s?е\s?н\s?и\s?е|п\s?о\s?с\s?т\s?а\s?н\s?о\s?в\s?л\s?е\s?н\s?и\s?е|п\s?р\s?о\s?т\s?о\s?к\s?о\s?л', $RxOpt)

function Get-SectionName([string]$code) {
    if (-not $code) { return '' }
    return [string]$Cfg.sections.$code
}

function Format-Name([string]$s) {
    $s = $s.ToLowerInvariant().Replace('ё', 'е').Replace('_', ' ')
    return ([regex]::Replace($s, '\s+', ' ')).Trim()
}

function Get-DocDate([string]$name) {
    foreach ($rx in $DateRx) {
        foreach ($m in $rx.Matches($name)) {
            $y = if ($m.Groups['y'].Success) { $m.Groups['y'].Value } else { '20' + $m.Groups['yy'].Value }
            try {
                $d = New-Object DateTime ([int]$y), ([int]$m.Groups['m'].Value), ([int]$m.Groups['d'].Value)
                return $d.ToString('yyyy-MM-dd')
            } catch { }
        }
    }
    return $null
}

function Get-HeadText([System.IO.FileInfo]$f) {
    # начало текста: .docx — из document.xml, .txt/.md/.html — как есть (PDF без программы не читается)
    $ext = $f.Extension.ToLowerInvariant()
    try {
        if ($f.Length -gt 30MB) { return '' }
        if ($ext -eq '.docx') {
            Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction SilentlyContinue
            $zip = [System.IO.Compression.ZipFile]::OpenRead($f.FullName)
            try {
                $entry = $zip.GetEntry('word/document.xml')
                if (-not $entry) { return '' }
                $sr = New-Object System.IO.StreamReader($entry.Open(), $Utf8)
                try { $xml = $sr.ReadToEnd() } finally { $sr.Dispose() }
            } finally { $zip.Dispose() }
            $t = [regex]::Replace([regex]::Replace($xml, '</w:p>', "`n"), '<[^>]+>', '')
            return $t.Substring(0, [Math]::Min(3000, $t.Length))
        }
        if ($ext -in @('.txt', '.md', '.html', '.htm')) {
            $t = [System.IO.File]::ReadAllText($f.FullName)
            if ($ext -ne '.txt' -and $ext -ne '.md') { $t = [regex]::Replace($t, '<[^>]+>', ' ') }
            return $t.Substring(0, [Math]::Min(3000, $t.Length))
        }
    } catch { }
    return ''
}

function Get-Classification([System.IO.FileInfo]$f) {
    $ext = $f.Extension.ToLowerInvariant()
    $stem = Format-Name ([System.IO.Path]::GetFileNameWithoutExtension($f.Name))
    $stripped = $Prefix.Replace($stem, '').Trim(' ', '.', '-')
    $found = $null
    foreach ($r in $Rules) {
        if ($r.ext.Count -gt 0 -and ($r.ext -notcontains $ext)) { continue }
        if ($r.start) { $sm = $r.start.Match($stripped); if (-not $sm.Success -or $sm.Index -ne 0) { continue } }
        if ($r.pattern -and -not $r.pattern.IsMatch($stem)) { continue }
        if ($r.ext.Count -eq 0 -and -not $r.start -and -not $r.pattern) { continue }
        $found = $r; break
    }
    $needText = (-not $found) -or $found.ours_to
    $head = if ($needText) { Format-Name (Get-HeadText $f) } else { '' }
    if ($head.Length -gt 1500) { $head = $head.Substring(0, 1500) }
    $section = ''; $conf = 'low'; $why = 'вид документа не распознан'; $rule = ''; $dated = $false
    if ($found) {
        $section = $found.section; $conf = $found.confidence; $why = $found.why; $rule = $found.name; $dated = $found.dated
        if ($found.ours_to -and $Representative -and $head.Contains((Format-Name $Representative))) {
            $section = $found.ours_to; $why = ($why -split ' \(')[0] + ' — подписаны нашим представителем'
        }
    } elseif ($head) {
        $top = $head.Substring(0, [Math]::Min(400, $head.Length))
        if ($ActText.IsMatch($top) -and [regex]::IsMatch($head, 'именем\s+российской|суд\w*\s')) {
            $section = '03'; $conf = 'medium'; $why = 'по тексту — судебный акт'; $rule = 'судебный акт (по тексту)'
        }
    }
    return [pscustomobject]@{ section = $section; folder = (Get-SectionName $section); confidence = $conf; why = $why
                             rule = $rule; dated = $dated; date = (Get-DocDate $f.Name) }
}

# ---------------------------------------------------------------- файлы
function Get-CaseFiles([string]$dir, [switch]$WithoutInbox) {
    $skip = @($ServiceName.ToLowerInvariant())
    if ($WithoutInbox) { $skip += $InboxName.ToLowerInvariant() }
    Get-ChildItem -LiteralPath $dir -File -Recurse -Force -ErrorAction SilentlyContinue | Where-Object {
        $rel = $_.FullName.Substring($dir.TrimEnd('\', '/').Length).TrimStart('\', '/')
        $first = ($rel -split '[\\/]')[0].ToLowerInvariant()
        ($rel -split '[\\/]').Count -eq 1 -or ($skip -notcontains $first)
    } | Where-Object { $_.Name -notmatch '^(~\$|\.|desktop\.ini$|thumbs\.db$)' }
}

function Get-UniquePath([string]$path, $taken) {
    $dir = [System.IO.Path]::GetDirectoryName($path)
    $stem = [System.IO.Path]::GetFileNameWithoutExtension($path)
    $ext = [System.IO.Path]::GetExtension($path)
    $cand = $path; $n = 2
    while ((Test-Path -LiteralPath $cand) -or ($taken -and $taken.ContainsKey($cand.ToLowerInvariant()))) {
        $cand = [System.IO.Path]::Combine($dir, "$stem ($n)$ext"); $n++
    }
    return $cand
}

function Get-Sha([string]$p) { return (Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash }

function Write-Bom([string]$path, [string[]]$lines) {
    [System.IO.File]::WriteAllText($path, (($lines -join "`r`n") + "`r`n"), $Utf8Bom)
}

function Q([string]$s) { return "'" + $s.Replace("'", "''") + "'" }

# ---------------------------------------------------------------- разбор одной папки
function Invoke-CaseFolder([string]$dir) {
    $dir = (Resolve-Path -LiteralPath $dir).ProviderPath.TrimEnd('\', '/')
    $inbox = [System.IO.Path]::Combine($dir, $InboxName)
    $res = [ordered]@{ folder = $dir; moved = 0; duplicates = 0; stay = 0; errors = @(); busy = $false }
    if (-not (Test-Path -LiteralPath $inbox)) { return [pscustomobject]$res }
    $dupDir = [System.IO.Path]::Combine($inbox, $DupName)
    $incoming = @(Get-ChildItem -LiteralPath $inbox -File -Recurse -Force -ErrorAction SilentlyContinue | Where-Object {
            -not $_.FullName.StartsWith($dupDir + [System.IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase) -and
            $_.Name -notmatch '^(~\$|\.|desktop\.ini$|thumbs\.db$)' })
    if ($incoming.Count -eq 0) { return [pscustomobject]$res }

    # размеры имеющихся файлов (для поиска точных копий)
    $sizes = @{}
    foreach ($f in (Get-CaseFiles $dir -WithoutInbox)) {
        $k = [string]$f.Length
        if (-not $sizes.ContainsKey($k)) { $sizes[$k] = New-Object System.Collections.ArrayList }
        [void]$sizes[$k].Add($f.FullName)
    }
    $hashes = @{}
    $moves = New-Object System.Collections.ArrayList
    $stay = New-Object System.Collections.ArrayList
    $taken = @{}
    foreach ($f in ($incoming | Sort-Object FullName)) {
        $rel = $f.FullName.Substring($inbox.Length).TrimStart('\', '/')
        $twin = $null
        $k = [string]$f.Length
        if ($sizes.ContainsKey($k)) {
            $h = Get-Sha $f.FullName
            foreach ($q in $sizes[$k]) {
                if (-not $hashes.ContainsKey($q)) { try { $hashes[$q] = Get-Sha $q } catch { $hashes[$q] = '' } }
                if ($hashes[$q] -eq $h) { $twin = $q; break }
            }
        }
        if ($twin) {
            $dst = Get-UniquePath ([System.IO.Path]::Combine($dupDir, $f.Name)) $taken
            $taken[$dst.ToLowerInvariant()] = 1
            [void]$moves.Add([pscustomobject]@{ src = $f.FullName; dst = $dst; rule = 'дубликат: ' + $twin.Substring($dir.Length + 1); conf = ''; dup = $true })
            continue
        }
        $c = Get-Classification $f
        if (-not $c.section -or $Level[$c.confidence] -lt $Level[$Threshold]) {
            [void]$stay.Add([pscustomobject]@{ rel = $rel; suggest = $c.folder; why = $c.why; conf = $c.confidence })
            continue
        }
        $target = [System.IO.Path]::Combine($dir, $c.folder)
        if ($c.dated) {
            $d = if ($c.date) { $c.date } else { $f.LastWriteTime.ToString('yyyy-MM-dd') }
            $target = [System.IO.Path]::Combine($target, $d)
        }
        $sub = [System.IO.Path]::GetDirectoryName($rel)
        if ($sub) { $target = [System.IO.Path]::Combine($target, $sub) }
        $dst = Get-UniquePath ([System.IO.Path]::Combine($target, $f.Name)) $taken
        $taken[$dst.ToLowerInvariant()] = 1
        [void]$moves.Add([pscustomobject]@{ src = $f.FullName; dst = $dst; rule = $c.rule; conf = $c.confidence; dup = $false })
    }
    $res.stay = $stay.Count
    $service = [System.IO.Path]::Combine($dir, $ServiceName)

    Write-Host ''
    Write-Host ('=== ' + $dir) -ForegroundColor Cyan
    foreach ($m in $moves) {
        $label = if ($m.dup) { 'ДУБЛИКАТ ' } else { '' }
        Write-Host ("  {0}{1}  ->  {2}   [{3}{4}]" -f $label, $m.src.Substring($dir.Length + 1), $m.dst.Substring($dir.Length + 1),
                    $m.rule, $(if ($m.conf) { '; ' + $m.conf } else { '' }))
    }
    foreach ($s in $stay) {
        Write-Host ("  остаётся: {0}   ({1}{2})" -f $s.rel, $(if ($s.suggest) { 'предлагается: ' + $s.suggest + '; ' } else { '' }), $s.why) -ForegroundColor DarkYellow
    }
    if ($Plan) { $res.moved = @($moves | Where-Object { -not $_.dup }).Count; $res.duplicates = @($moves | Where-Object { $_.dup }).Count; return [pscustomobject]$res }

    # предложения по оставшимся файлам — только при изменении перечня
    $propPath = [System.IO.Path]::Combine($service, 'Предложения по входящим.txt')
    if ($stay.Count -gt 0) {
        $body = @($stay | ForEach-Object {
                "• " + $_.rel + "`r`n    " + $(if ($_.suggest) { 'предлагается: ' + $_.suggest + '; ' } else { '' }) +
                'основание: ' + $_.why + $(if ($_.suggest) { ' (уверенность: ' + $_.conf + ')' } else { '' }) }) -join "`r`n"
        $old = if (Test-Path -LiteralPath $propPath) { ([System.IO.File]::ReadAllText($propPath) -split "`r?`n", 3)[-1].TrimEnd() } else { '' }
        if ($old.Replace("`r`n", "`n") -ne $body.Replace("`r`n", "`n").TrimEnd()) {
            New-Item -ItemType Directory -Force -Path $service | Out-Null
            Write-Bom $propPath @(("Файлы, оставленные во «$InboxName» (" + (Get-Date -Format 'dd.MM.yyyy HH:mm') +
                                    "). Перенесите их вручную или уточните правила разбора."), '', $body)
        }
    } elseif (Test-Path -LiteralPath $propPath) { Remove-Item -LiteralPath $propPath }
    if ($moves.Count -eq 0) { return [pscustomobject]$res }

    # блокировка: ту же папку не разбирают два компьютера одновременно
    New-Item -ItemType Directory -Force -Path $service | Out-Null
    $lock = [System.IO.Path]::Combine($service, $LockName)
    if (Test-Path -LiteralPath $lock) {
        $owner = ([System.IO.File]::ReadAllText($lock)).Trim()
        $age = ((Get-Date) - (Get-Item -LiteralPath $lock).LastWriteTime).TotalSeconds
        if ($owner -and $owner -ne $env:COMPUTERNAME -and $age -lt $LockTtlSeconds) {
            Write-Host "  папку сейчас разбирает компьютер $owner — пропущена" -ForegroundColor Yellow
            $res.busy = $true; return [pscustomobject]$res
        }
    }
    [System.IO.File]::WriteAllText($lock, $env:COMPUTERNAME, $Utf8)
    $stamp = Get-Date -Format 'yyyy-MM-dd HH.mm.ss'
    $done = New-Object System.Collections.ArrayList
    $journal = New-Object System.Collections.ArrayList
    [void]$journal.Add("Разбор «$InboxName» папки $dir (сценарий «Разобрать входящие.ps1», компьютер $env:COMPUTERNAME)")
    [void]$journal.Add('Время: ' + $stamp.Replace('.', ':')); [void]$journal.Add('')
    try {
        foreach ($m in $moves) {
            try {
                New-Item -ItemType Directory -Force -Path ([System.IO.Path]::GetDirectoryName($m.dst)) | Out-Null
                $dst = Get-UniquePath $m.dst $null
                Move-Item -LiteralPath $m.src -Destination $dst
                [void]$done.Add([pscustomobject]@{ src = $m.src; dst = $dst })
                [void]$journal.Add(("{0}  →  {1}   [{2}{3}]" -f $m.src.Substring($dir.Length + 1), $dst.Substring($dir.Length + 1), $m.rule,
                                    $(if ($m.conf) { '; ' + $m.conf } else { '' })))
                if ($m.dup) { $res.duplicates++ } else { $res.moved++ }
            } catch {
                $res.errors += ($m.src + ': ' + $_.Exception.Message)
            }
        }
        if ($res.errors.Count) { [void]$journal.Add(''); [void]$journal.Add('Ошибки:'); foreach ($e in $res.errors) { [void]$journal.Add($e) } }
        if ($done.Count -gt 0) {
            Write-Bom ([System.IO.Path]::Combine($service, "Журнал разбора $stamp.txt")) $journal
            $rb = New-Object System.Collections.ArrayList
            [void]$rb.Add("# Откат разбора «_ВХОДЯЩИХ» от $stamp"); [void]$rb.Add('# Запуск: правая кнопка мыши → «Выполнить с помощью PowerShell».')
            [void]$rb.Add("`$ErrorActionPreference = 'Continue'")
            for ($i = $done.Count - 1; $i -ge 0; $i--) {
                $d = $done[$i]
                [void]$rb.Add("if (Test-Path -LiteralPath $(Q $d.dst)) { New-Item -ItemType Directory -Force -Path (Split-Path -LiteralPath $(Q $d.src)) | Out-Null; Move-Item -LiteralPath $(Q $d.dst) -Destination $(Q $d.src) }")
            }
            [void]$rb.Add("Write-Host 'Готово: файлы возвращены во «_ВХОДЯЩИЕ».'")
            Write-Bom ([System.IO.Path]::Combine($service, "_Откатить разбор $stamp.ps1")) $rb
        }
    } finally {
        Remove-Item -LiteralPath $lock -ErrorAction SilentlyContinue
    }
    return [pscustomobject]$res
}

# ---------------------------------------------------------------- запуск
$targets = @()
if ($Folder) {
    $targets = $Folder
} else {
    if (-not $Root) { $Root = [System.IO.Path]::GetFullPath([System.IO.Path]::Combine($here, '..', '..')) }
    Write-Host "Поиск папок «$InboxName» в $Root …"
    $targets = @(Get-ChildItem -LiteralPath $Root -Directory -Recurse -Depth 6 -Force -ErrorAction SilentlyContinue |
                 Where-Object { $_.Name -eq $InboxName } | ForEach-Object { $_.Parent.FullName } | Sort-Object -Unique)
}
if (-not $targets -or $targets.Count -eq 0) {
    Write-Host "Папок «$InboxName» не найдено."
} else {
    $all = @()
    foreach ($t in $targets) {
        try { $all += Invoke-CaseFolder $t } catch { Write-Host "Ошибка ($t): $($_.Exception.Message)" -ForegroundColor Red }
    }
    $mv = ($all | Measure-Object -Property moved -Sum).Sum
    $dp = ($all | Measure-Object -Property duplicates -Sum).Sum
    $st = ($all | Measure-Object -Property stay -Sum).Sum
    Write-Host ''
    $verb = if ($Plan) { 'Будет перенесено' } else { 'Перенесено' }
    Write-Host ("Папок: {0}. {1} файлов: {2}; дубликатов: {3}; осталось во «Входящих»: {4}." -f $all.Count, $verb, $mv, $dp, $st) -ForegroundColor Green
    if (-not $Plan -and ($mv + $dp) -gt 0) { Write-Host 'Журналы и сценарии отката — в папке «_ОПИСЬ» каждой папки дела.' }
}
if (-not $NoPause -and $Host.Name -eq 'ConsoleHost') { [void](Read-Host 'Нажмите Enter, чтобы закрыть окно') }
