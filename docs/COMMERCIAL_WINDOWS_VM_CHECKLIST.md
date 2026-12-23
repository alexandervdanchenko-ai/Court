# CourtMonitor — локальный Windows VM и test-only артефакт

Проверочная база: `c097536c71981a80d027d22bce63e1376580c732`, PR #95.
Команды ниже предназначены **только для отдельной одноразовой Windows VM**.
Фактический результат Windows пока не получен. Не запускать на рабочем ПК,
не переносить реальные данные, не подменять переменные GitHub Actions.

## 1. Подготовка (не требует GitHub Actions)

Чистый snapshot Windows x64, отдельная локальная учётная запись, без общих
папок, OneDrive, реальных кабинетов, ключей и предыдущих установок CourtMonitor.
Только новая пустая БД и синтетические документы. Не копировать рабочую БД:
в ней могут остаться абсолютные пути к делам и актам. Будущий импорт — отдельный
согласованный этап перепривязки/валидации путей; алиасы, junction, symlink,
hardlink и пересекающиеся корни отклоняются перед миграцией.
Установить Git, Python 3.12 x64, Chrome/Chromium, Node, MSVC 2022 с Windows SDK
и Inno Setup 6. Загрузить точный проверяемый исходный commit закрытого репозитория
в VM; после установки зависимостей физически отключить внешнюю сеть/сетевой
адаптер VM, оставив loopback. Никаких push/release.

Из корня отдельной копии в PowerShell 7 (ошибка любой команды — **стоп**):

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
git rev-parse HEAD
py -3.12 -m venv .venv
$env:PATH = "$(Join-Path $PWD '.venv\Scripts');$env:PATH"
python --version
python tools/packaging/check_secrets.py
python -c "from pathlib import Path; import shutil; from courtmon.browser import find; c=find('chrome') or shutil.which('chromium') or shutil.which('google-chrome'); n=shutil.which('node'); assert c and Path(c).is_file() and n"
python -m pip install --upgrade pip
python -m pip install -r requirements.txt -r server/requirements.txt pyinstaller==6.11.1 pytest==9.1.1 pytest-timeout==2.4.0 pip-audit==2.10.1
pip-audit -r requirements.txt -r server/requirements.txt --progress-spinner off
```

Далее отключить внешнюю сеть VM. Проверить отсутствие ранее созданных данных,
домашних override и указателей, затем создать явный маркер только в такой VM:

```powershell
Set-Content -Encoding ascii vm-marker.txt "COURTMON DISPOSABLE WINDOWS VM"
$env:QT_QPA_PLATFORM = 'offscreen'
$env:COURTMON_ACCEPTANCE_OFFLINE = '1'
$env:COURTMON_ACCEPTANCE_FULL = '1'
$env:NO_PROXY = 'localhost,127.0.0.1,::1'
python -c 'from PySide6.QtWidgets import QApplication; app=QApplication([]); import pytest; raise SystemExit(pytest.main(["-q","tests","server/tests","--timeout=300","--timeout-method=thread","-p","no:cacheprovider","-p","tools.packaging.acceptance_network_guard","-p","tools.packaging.windows_acceptance_report","--junitxml=windows-acceptance.xml"]))'
python tools/packaging/windows_acceptance_report.py windows-acceptance.xml --output windows-acceptance.json
```

Обязательные узлы должны присутствовать, ни одного failed/skipped. При сбое
не собирать. Локальный реальный Chrome fixture — не реальные сайты судов.

## 2. Локальные синтетические пакеты (не требует Actions)

В той же VM, после успешного исходного гейта. Открытые ключи в корне копии,
единственный закрытый ключ обновлений во временной папке VM (не в git/артефакте).
У синтетического лицензионного ключа закрытая часть не сохраняется.
Не использовать рабочие ключи/хосты. Пример номеров двух тестовых сборок:

```powershell
$b=1001
$n=$b+1
$private=Join-Path $env:TEMP ("courtmonitor-synthetic-"+[guid]::NewGuid()+".pem")
python -c "from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey; from cryptography.hazmat.primitives import serialization as s; from pathlib import Path; import sys; k=Ed25519PrivateKey.generate(); Path('synthetic-public.pem').write_bytes(Ed25519PrivateKey.generate().public_key().public_bytes(s.Encoding.PEM,s.PublicFormat.SubjectPublicKeyInfo)); Path('synthetic-update-public.pem').write_bytes(k.public_key().public_bytes(s.Encoding.PEM,s.PublicFormat.SubjectPublicKeyInfo)); Path(sys.argv[1]).write_bytes(k.private_bytes(s.Encoding.PEM,s.PrivateFormat.PKCS8,s.NoEncryption()))" $private
python tools/packaging/generate_build_config.py --commercial --public-key synthetic-public.pem --server https://license.example.invalid --build $b --update-public-key synthetic-update-public.pem --update-manifest https://updates.example.invalid/latest.json
python tools/packaging/check_secrets.py
python -m courtmon.author $b
$ver=python -c "import courtmon; print(courtmon.__version__)"
$vid=python -c "from courtmon import layout; print(layout.vid_for('$ver', $b))"
```

Один раз отдельно из **x64 Native Tools Command Prompt for VS 2022**, в корне
этого же checkout. Проверить exit code каждой команды, не продолжать при ошибке:

```cmd
mkdir dist\launcher
cd launcher
rc /nologo /d CM_COMMERCIAL /fo ..\dist\launcher\launcher.res launcher.rc
cl /nologo /O1 /GS- /W4 /WX /DCM_COMMERCIAL /Fe:..\dist\launcher\CourtMonitor.exe /Fo:..\dist\launcher\ launcher.c ..\dist\launcher\launcher.res /link /SUBSYSTEM:WINDOWS /ENTRY:entry /NODEFAULTLIB kernel32.lib
cl /nologo /O1 /GS- /Fe:..\dist\launcher\probe.exe /Fo:..\dist\launcher\ probe.c /link /SUBSYSTEM:CONSOLE /ENTRY:entry /NODEFAULTLIB kernel32.lib
cd ..
dumpbin /dependents dist\launcher\CourtMonitor.exe
```

Допустимая DLL launcher — только KERNEL32.dll. Возврат в PowerShell 7 с прежними
переменными. Первое и второе приложение действительно собираются отдельно.

```powershell
function Build-TestPackage($BuildNo,$VersionId,$DistDir,$WorkDir,$PackageDir) {
  pyinstaller --noconfirm --onedir --windowed --distpath $DistDir --workpath $WorkDir --collect-data docx --collect-all tzdata --collect-data grpc_tools --collect-binaries grpc_tools --hidden-import grpc_tools.protoc --icon assets/app_commercial.ico --add-data "assets/app_commercial.ico;assets" --version-file version_info.txt --add-data "assets/fonts;assets/fonts" --add-data "courtmon/inbox_rules.json;courtmon" --add-data "tools/iphone;tools/iphone" --hidden-import PySide6.QtSvg --name "CourtMonitor-$VersionId" main.py
  python tools/packaging/check_tzdata.py "$DistDir/CourtMonitor-$VersionId"
  if ($LASTEXITCODE -ne 0) { throw "IANA timezone data missing or invalid" }
  python tools/packaging/check_secrets.py --artifact "$DistDir/CourtMonitor-$VersionId"
  python tools/packaging/make_package.py --onedir "$DistDir/CourtMonitor-$VersionId" --launcher dist/launcher/CourtMonitor.exe --version $ver --build $BuildNo --out $PackageDir
  python tools/packaging/sign_update_manifest.py --private-key $private --license-public-key synthetic-public.pem --manifest-url https://updates.example.invalid/latest.json --exe "$DistDir/CourtMonitor-$VersionId/CourtMonitor-$VersionId.exe" --exe-url https://updates.example.invalid/app.exe --package "$PackageDir/CourtMonitor-win64.zip" --package-url https://updates.example.invalid/app.zip --version $ver --build $BuildNo --output "$PackageDir/synthetic-manifest.json"
}
try {
  Build-TestPackage $b $vid 'dist/onedir' 'build/onedir' 'dist/package'
  & "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" /DCommercialBuild=1 "/DMyAppVersion=$ver" "/DMyAppVid=$vid" "/DMyAppVersionDir=..\dist\package\$vid" "/DMyTrustedPackage=..\dist\package\CourtMonitor-win64.zip" "/DMyTrustedManifest=..\dist\package\synthetic-manifest.json" installer\CourtMonitor.iss
  python tools/packaging/generate_build_config.py --commercial --public-key synthetic-public.pem --server https://license.example.invalid --build $n --update-public-key synthetic-update-public.pem --update-manifest https://updates.example.invalid/latest.json
  python -m courtmon.author $n
  $nextvid=python -c "from courtmon import layout; print(layout.vid_for('$ver', $n))"
  Build-TestPackage $n $nextvid 'dist/next' 'build/next' 'dist/next-package'
} finally {
  if (Test-Path -LiteralPath $private) { Remove-Item -LiteralPath $private }
}
```

Перезапустить PowerShell при необходимости, сохранив venv PATH и переменные
`$vid/$nextvid`. Не задавать GITHUB_ACTIONS/GITHUB_REF. Оба пакета должны
существовать, никакого ранее установленного CourtMonitor (даже тестового).
Скрипт сам создаёт тестовый personal sentinel и отдельную временную БД,
ставит первый пакет, меряет три заблокированных MCP, активирует второй,
откатывает первый, проверяет копии БД, запрет fallback и uninstall.

```powershell
$env:COURTMON_NONINTERACTIVE='1'
python tools/packaging/commercial_ci_check.py $vid --next-vid $nextvid --vm-marker .\vm-marker.txt
```

Результат — `locked-resource.json` + exit 0. Принципиально: это только
заблокированные MCP/синтетическое окно, не активный графический сеанс
и не 24-часовая работа. Маркер сам по себе не доказывает изоляцию.

## 3. Actions artifact (зависит от квоты, не от Windows VM)

После отдельного разрешения и наличия минут: один push именно
`test/audit-commercial-windows-v4` точного принятого commit запускает одну
Windows job (90 минут timeout). Не запускать преждевременно. Взять только
успешный `CourtMonitor-COMMERCIAL-LOCK-TEST-ONLY-<build>` и logs соответствующего run.
Сопоставить TEST-BUILD.txt (source SHA, run, build), статусы windows-acceptance.json,
locked-resource.json, журналы аудита и smoke. Проверить отсутствие GitHub Release.
Артефакт хранится 7 дней. В нём installer, signed manifest и ровно два
синтетических открытых PEM; закрытого ключа нет.

Для повторного **только locked** замера этого артефакта на другой чистой VM
копировать установщик и два PEM, исходники точного SHA. Восстановить
generated config по номеру Build из TEST-BUILD.txt (не production).
Использовать маркер и отключённую внешнюю сеть, установить только в чистую VM.

```powershell
# Подставить числовой Build из TEST-BUILD.txt, не из номера стабильного релиза.
$b=1001
python tools/packaging/generate_build_config.py --commercial --public-key synthetic-public.pem --server https://license.example.invalid --build $b --update-public-key synthetic-update-public.pem --update-manifest https://updates.example.invalid/latest.json
$install=Start-Process -Wait -PassThru -FilePath '.\CourtMonitorCommercialSetup.exe' -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART'  # файл из artifact
if ($install.ExitCode -ne 0) { throw "Synthetic setup failed" }
python tools/packaging/locked_resource_probe.py "$env:LOCALAPPDATA\CourtMonitor-commercial\CourtMonitor.exe" --vm-marker .\vm-marker.txt --out locked-resource.json --idle-seconds 600
```

Вторая сборка и закрытый ключ намеренно не входят в artifact; полный локальный
update/rollback выполняется парой локально созданных synthetic пакетов (раздел 2).
Стабильный updater не видит artifact; commercial synthetic manifest не может
пройти проверку чужим ключом/другим origin.

## 4. Отдельно до выпуска (не сжигать Actions)

- Реальный GUI Windows под обычным пользователем: startup, второй экземпляр,
  100/150/200% DPI, 19 тем, длинные формы, tray, нормальный выход при текущей
  задаче и ручное восстановление. Не принимать --smoke-exit за эту проверку.
- Активный синтетический workload 60/150/500 фиктивных дел с локальным fixture,
  10 минут idle + 24 часа работы, закрытие браузера после сбоев и отсутствие
  запуска векторного компонента без запроса. Для исходного baseline только
  отдельная чистая dev-копия: `python tools/perf/lab.py --out lab.json`.
  Это измеряет исходники и пустую БД, не активный коммерческий EXE.
  Сопоставимые Windows Private Bytes/Private Working Set, USS, CPU, число процессов,
  handles/GDI, утечки, время старта и 6 безопасных MCP-вызовов. Реальный native
  vector build/рабочий профиль/ego — отдельная приёмка, не засчитывать fixture.
- Два чистых синтетических ПК, лицензия, вытеснение, просрочка, возврат, поддержка,
  восстановление резервной копии. Реальные платежи/сервер/Authenticator/
  Authenticode/мобильные приложения только в отдельной согласованной защищённой среде.

**Выпуск BLOCKED**, пока не подтверждены фактический Windows run, активные
ресурсы и профиль, безопасность/платежи/сервер и обязательные ручные проверки.
