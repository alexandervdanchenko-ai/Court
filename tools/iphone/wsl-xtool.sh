#!/usr/bin/env bash
# Linux-часть установки приложения «Мониторинг дел» на iPhone через xtool (выполняется в WSL от root).
# Вызывается из ustanovka-iphone.ps1:
#   wsl-xtool.sh prepare [update]   - пакеты usbmuxd/libimobiledevice и сам xtool (/usr/local/bin/xtool)
#   wsl-xtool.sh install <файл.ipa> - сопряжение с iPhone, вход Apple ID (один раз), подпись и установка
# Для установки готового .ipa не нужны ни Swift, ни Xcode.xip: xtool только подписывает и устанавливает.
set -uo pipefail
export DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8

mode="${1:-}"
arg="${2:-}"
XT_DIR=/opt/xtool

say() { printf '\n\033[36m%s\033[0m\n' "$*"; }
die() { printf '\n\033[31mОШИБКА: %s\033[0m\n' "$*"; exit 1; }

prepare() {
    local missing=0
    for c in usbmuxd idevice_id idevicepair curl unzip zip; do
        command -v "$c" >/dev/null 2>&1 || missing=1
    done
    if [ "$missing" = 1 ]; then
        say "Устанавливаю пакеты Linux (usbmuxd, libimobiledevice) - один раз, несколько минут..."
        apt-get update -y || die "не удалось обновить список пакетов Ubuntu (нет интернета в WSL?)"
        apt-get install -y usbmuxd libimobiledevice-utils curl ca-certificates unzip zip \
            || die "не удалось установить пакеты usbmuxd, libimobiledevice-utils, unzip и zip"
    fi
    if [ ! -x /usr/local/bin/xtool ] || [ "$arg" = "update" ]; then
        say "Загружаю xtool (последний выпуск с github.com/xtool-org/xtool)..."
        local arch tmp
        arch="$(uname -m)"
        tmp="$(mktemp -d)"
        curl -fL --retry 3 \
            "https://github.com/xtool-org/xtool/releases/latest/download/xtool-${arch}.AppImage" \
            -o "$tmp/xtool.AppImage" || die "не удалось загрузить xtool"
        chmod +x "$tmp/xtool.AppImage"
        # Распаковка вместо запуска AppImage: в WSL часто нет FUSE.
        (cd "$tmp" && ./xtool.AppImage --appimage-extract >/dev/null) || die "не удалось распаковать xtool"
        rm -rf "$XT_DIR"
        mv "$tmp/squashfs-root" "$XT_DIR"
        ln -sf "$XT_DIR/AppRun" /usr/local/bin/xtool
        rm -rf "$tmp"
    fi
    xtool --help >/dev/null 2>&1 || die "xtool не запускается"
    echo "xtool готов."
}

install_ipa() {
    local ipa="$arg" udid="" i
    [ -f "$ipa" ] || die "не найден файл приложения: $ipa"

    pgrep -x usbmuxd >/dev/null 2>&1 || usbmuxd -U usbmux 2>/dev/null || usbmuxd -U root \
        || die "не запускается usbmuxd"

    say "Жду iPhone (кабель подключён, экран разблокирован)..."
    for i in $(seq 1 30); do
        udid="$(idevice_id -l 2>/dev/null | head -n1)"
        [ -n "$udid" ] && break
        sleep 2
    done
    [ -n "$udid" ] || die "iPhone не виден в WSL. Переподключите кабель и запустите установку ещё раз."

    say "Сопряжение с iPhone..."
    for i in $(seq 1 40); do
        idevicepair -u "$udid" validate >/dev/null 2>&1 && break
        idevicepair -u "$udid" pair >/dev/null 2>&1 && continue
        [ "$i" = 1 ] && echo "На экране iPhone нажмите «Доверять» и введите код-пароль телефона."
        sleep 3
    done
    idevicepair -u "$udid" validate >/dev/null 2>&1 \
        || die "iPhone не подтвердил доверие этому компьютеру (нажмите «Доверять» на телефоне)."
    echo "Сопряжение выполнено."

    if ! xtool auth status 2>/dev/null | grep -q "Logged in"; then
        say "Вход Apple ID (один раз; данные отправляются только в Apple)."
        echo "На вопрос «Select login mode» введите 1 (Password), затем адрес Apple ID, пароль"
        echo "и код подтверждения, который придёт на ваши устройства Apple."
        xtool auth login || die "вход Apple ID не выполнен"
    fi

    say "Подписываю и устанавливаю приложение на iPhone..."
    xtool install --udid "$udid" --usb "$ipa" || die "xtool не смог установить приложение (подробности выше)"
}

case "$mode" in
    prepare) prepare ;;
    install) install_ipa ;;
    *) die "неизвестный режим: $mode (prepare | install <файл.ipa>)" ;;
esac
