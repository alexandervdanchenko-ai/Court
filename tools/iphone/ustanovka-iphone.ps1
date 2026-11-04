# Установка приложения «Мониторинг дел» на iPhone через xtool (Windows 10/11, без Mac, без Sideloadly).
# Запускается кнопкой «Установить на iPhone» в программе (Настройки - «Совместная работа») или вручную:
#   powershell -ExecutionPolicy Bypass -File ustanovka-iphone.ps1 [-Ipa путь\CourtMobile.ipa] [-UpdateXtool]
# Что делает: WSL с Ubuntu, usbipd-win (передача iPhone по USB в WSL), xtool в WSL, сопряжение с iPhone,
# вход Apple ID (один раз), подпись и установка .ipa. Бесплатная подпись Apple действует 7 дней - затем
# установку повторяют (данные приложения сохраняются).
param(
    [string]$Ipa = "",
    [switch]$UpdateXtool
)

$ErrorActionPreference = "Continue"
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}
$env:WSL_UTF8 = "1"
$Host.UI.RawUI.WindowTitle = "Установка «Мониторинг дел» на iPhone"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Log = Join-Path $Here "ustanovka-iphone.log"

function Say([string]$t) { Write-Host ""; Write-Host $t -ForegroundColor Cyan }
function Done([int]$code) {
    try { Stop-Transcript | Out-Null } catch {}
    Write-Host ""
    Read-Host "Нажмите Enter, чтобы закрыть окно" | Out-Null
    exit $code
}
function Fail([string]$t) {
    Write-Host ""
    Write-Host "ОШИБКА: $t" -ForegroundColor Red
    Write-Host "Журнал установки: $Log"
    Done 1
}

# --- права администратора (нужны usbipd для передачи iPhone в WSL) ---
$id = [Security.Principal.WindowsIdentity]::GetCurrent()
$admin = ([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) {
    $a = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"")
    if ($Ipa) { $a += @("-Ipa", "`"$Ipa`"") }
    if ($UpdateXtool) { $a += "-UpdateXtool" }
    Start-Process powershell.exe -Verb RunAs -ArgumentList $a
    exit 0
}

try { Start-Transcript -Path $Log -Force | Out-Null } catch {}

# --- файл приложения ---
if (-not $Ipa) {
    $dirs = @($Here, (Join-Path $env:USERPROFILE "Downloads"))
    $f = Get-ChildItem -Path $dirs -Filter "CourtMobile*.ipa" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($f) { $Ipa = $f.FullName }
}
if (-not $Ipa -or -not (Test-Path -LiteralPath $Ipa)) {
    Fail "не найден файл CourtMobile.ipa. Скачайте его из последнего выпуска ios-buildN (Releases репозитория) в «Загрузки» или установите кнопкой в программе."
}
Write-Host "Приложение: $Ipa"

# --- 1. WSL и Ubuntu ---
Say "1/5. Подсистема Linux для Windows (WSL) и Ubuntu"
function Get-Distro {
    if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) { return "" }
    $list = (& wsl.exe -l -q 2>$null) -join "`n"
    $list = $list -replace "`0", ""
    foreach ($l in ($list -split "`r?`n")) {
        $n = $l.Trim()
        if ($n -match "^Ubuntu") { return $n }
    }
    return ""
}
$Distro = Get-Distro
if (-not $Distro) {
    Write-Host "Ubuntu в WSL не установлена - устанавливаю (нужен интернет, 5-15 минут)..."
    & wsl.exe --install -d Ubuntu
    Write-Host ""
    Write-Host "Дальше:" -ForegroundColor Yellow
    Write-Host " 1) если Windows попросит - перезагрузите компьютер;"
    Write-Host " 2) откройте «Ubuntu» из меню Пуск, придумайте имя пользователя и пароль Linux (любые);"
    Write-Host " 3) снова нажмите в программе «Установить на iPhone»."
    Done 0
}
$verLine = ((& wsl.exe -l -v 2>$null) -join "`n" -replace "`0", "") -split "`r?`n" |
    Where-Object { $_ -match [regex]::Escape($Distro) } | Select-Object -First 1
if ($verLine -and ($verLine.Trim() -split "\s+")[-1] -eq "1") {
    Write-Host "Перевожу $Distro на WSL 2 (нужно для передачи USB)..."
    & wsl.exe --set-version $Distro 2
}
Write-Host "Используется: $Distro"

# --- 2. usbipd-win ---
Say "2/5. usbipd-win (передача iPhone по USB в WSL)"
function Get-Usbipd {
    $c = Get-Command usbipd.exe -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    $p = Join-Path $env:ProgramFiles "usbipd-win\usbipd.exe"
    if (Test-Path $p) { return $p }
    return ""
}
$Usbipd = Get-Usbipd
if (-not $Usbipd) {
    if (Get-Command winget.exe -ErrorAction SilentlyContinue) {
        & winget.exe install --exact --id dorssel.usbipd-win --silent --accept-source-agreements --accept-package-agreements
    }
    $Usbipd = Get-Usbipd
    if (-not $Usbipd) {
        Fail "не удалось установить usbipd-win. Установите его вручную (файл .msi): https://github.com/dorssel/usbipd-win/releases - и запустите установку ещё раз."
    }
}
Write-Host "usbipd: $Usbipd"

# --- 3. xtool в WSL ---
Say "3/5. xtool в Ubuntu"
$Sh = Join-Path $Here "wsl-xtool.sh"
if (-not (Test-Path $Sh)) { Fail "рядом со скриптом нет файла wsl-xtool.sh" }
function To-Wsl([string]$p) {
    $r = (& wsl.exe -d $Distro -u root -- wslpath -a ($p -replace "\\", "/")) -join ""
    return ($r -replace "`0", "").Trim()
}
$ShWsl = To-Wsl $Sh
$IpaWsl = To-Wsl $Ipa
if (-not $ShWsl -or -not $IpaWsl) { Fail "WSL не отвечает. Откройте «Ubuntu» из меню Пуск один раз и повторите." }
$prep = @("-d", $Distro, "-u", "root", "--", "bash", $ShWsl, "prepare")
if ($UpdateXtool) { $prep += "update" }
& wsl.exe @prep
if ($LASTEXITCODE -ne 0) { Fail "не удалось подготовить xtool в Ubuntu (подробности выше)." }

# WSL должна работать, пока iPhone передаётся в неё по USB.
$keep = Start-Process wsl.exe -ArgumentList @("-d", $Distro, "-u", "root", "--", "sleep", "1800") -WindowStyle Hidden -PassThru

# --- 4. iPhone по USB ---
Say "4/5. Подключите iPhone кабелем к компьютеру и разблокируйте экран"
$busid = ""
for ($i = 0; $i -lt 60 -and -not $busid; $i++) {
    $line = (& $Usbipd list 2>$null) | Where-Object { $_ -match "05ac:" -or $_ -match "Apple Mobile Device" } |
        Select-Object -First 1
    if ($line) { $busid = ($line.Trim() -split "\s+")[0] } else { Start-Sleep -Seconds 2 }
}
if (-not $busid) {
    if ($keep) { try { $keep | Stop-Process -Force } catch {} }
    Fail "iPhone не найден среди USB-устройств. Проверьте кабель (лучше оригинальный) и что экран разблокирован."
}
Write-Host "iPhone на USB: $busid"
# Уже переданное в WSL устройство (прошлая попытка, ручная передача) сначала возвращается Windows:
# иначе attach отвечает «already attached to a client», а связь с телефоном может остаться зависшей.
& $Usbipd detach --busid $busid 2>$null | Out-Null
# «already shared» при повторном bind - не ошибка: вывод не показывается.
& $Usbipd bind --busid $busid *>$null
$attached = $false
for ($i = 0; $i -lt 6 -and -not $attached; $i++) {
    & $Usbipd attach --wsl --busid $busid
    if ($LASTEXITCODE -eq 0) { $attached = $true; break }
    # «Device busy»: устройство удерживает Windows (iTunes) - принудительная передача и повтор.
    & $Usbipd bind --force --busid $busid 2>$null | Out-Null
    Start-Sleep -Seconds 3
}
if (-not $attached) {
    if ($keep) { try { $keep | Stop-Process -Force } catch {} }
    Fail "не удалось передать iPhone в WSL. Переподключите кабель и повторите; при повторной ошибке закройте iTunes и «Устройства Apple»."
}

# --- 5. сопряжение, вход Apple ID, установка ---
Say "5/5. Установка приложения"
& wsl.exe -d $Distro -u root -- bash $ShWsl install $IpaWsl
$rc = $LASTEXITCODE

# iPhone возвращается Windows (зарядка, «Фото», iTunes).
& $Usbipd detach --busid $busid 2>$null | Out-Null
if ($keep) { try { $keep | Stop-Process -Force } catch {} }

if ($rc -ne 0) { Fail "приложение не установлено (подробности выше)." }

Write-Host ""
Write-Host "Готово: приложение «Мониторинг дел» установлено на iPhone." -ForegroundColor Green
Write-Host ""
Write-Host "Если это первая установка, на iPhone:"
Write-Host " - «Настройки» - «Конфиденциальность и безопасность» - «Режим разработчика» - включить (iOS 16+), перезагрузить;"
Write-Host " - «Настройки» - «Основные» - «VPN и управление устройством» - выбрать свой Apple ID - «Доверять»."
Write-Host "Затем в программе на компьютере: Настройки - «Совместная работа» - «Подключить iPhone» (QR-код)."
Write-Host ""
Write-Host "Бесплатная подпись Apple действует 7 дней: раз в неделю подключайте iPhone и нажимайте"
Write-Host "«Установить на iPhone» ещё раз - дела и настройки в приложении сохраняются."
Done 0
