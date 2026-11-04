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
    build_usbmuxd
}

# Служба usbmuxd с исправлением для WSL. Передача USB через usbipd теряет пустые пакеты (ZLP),
# которые обязательны после блока длиной, кратной 512 байтам; usbmuxd шлёт блоки по 49152 байта,
# и телефон зависает на первом же файле больше ~48 КБ (установка встаёт на «Connecting 100%»).
# Собирается из исходников libimobiledevice с правкой: такие блоки отправляются двумя частями.
# Ставится в /usr/local, пакеты Ubuntu не трогаются. Собирается один раз (отметка - MARK).
USBMUXD=/usr/local/sbin/usbmuxd
MARK=/usr/local/share/courtmonitor-usbmuxd-nozlp
build_usbmuxd() {
    [ -x "$USBMUXD" ] && [ -f "$MARK" ] && return 0
    say "Собираю службу usbmuxd с исправлением для WSL - один раз, 3-5 минут..."
    apt-get install -y build-essential autoconf automake libtool-bin pkg-config git \
        libusb-1.0-0-dev libssl-dev >/dev/null || die "не удалось установить инструменты сборки"
    local src=/opt/libimobiledevice-src name log
    mkdir -p "$src"
    for name in libplist libimobiledevice-glue usbmuxd; do
        log="/tmp/build-$name.log"
        rm -rf "$src/$name"
        git clone --depth 1 "https://github.com/libimobiledevice/$name" "$src/$name" >"$log" 2>&1 \
            || { tail -20 "$log"; die "не удалось загрузить $name"; }
        if [ "$name" = usbmuxd ]; then
            python3 - "$src/usbmuxd/src/device.c" <<'PY' || die "не удалось внести исправление в usbmuxd"
import sys
p = sys.argv[1]; s = open(p).read()
old = """		res = send_tcp(conn, TH_ACK, conn->ob_buf, size);
		if(res < 0) {
			connection_teardown(conn);
			return;
		}
		conn->tx_seq += size;
	}"""
new = """		/* CourtMonitor: no transfer whose length is a multiple of 512 (needs a ZLP, lost over usbip). */
		int hdrlen = ((conn->dev->version < 2) ? 8 : (int)sizeof(struct mux_header)) + (int)sizeof(struct tcphdr);
		int first = size;
		if (size > 1 && ((hdrlen + size) % 512) == 0)
			first = size - 1;
		res = send_tcp(conn, TH_ACK, conn->ob_buf, first);
		if(res < 0) {
			connection_teardown(conn);
			return;
		}
		conn->tx_seq += first;
		if (first < size) {
			res = send_tcp(conn, TH_ACK, conn->ob_buf + first, size - first);
			if(res < 0) {
				connection_teardown(conn);
				return;
			}
			conn->tx_seq += size - first;
		}
	}"""
if old not in s:
    sys.exit("pattern not found")
open(p, "w").write(s.replace(old, new))
PY
        fi
        local opts=""
        case "$name" in
            libplist) opts="--without-cython" ;;
            usbmuxd) opts="--without-preflight --without-systemd" ;;
        esac
        ( cd "$src/$name" && ./autogen.sh --prefix=/usr/local $opts && make -j"$(nproc)" && make install ) >>"$log" 2>&1 \
            || { tail -30 "$log"; die "не удалось собрать $name"; }
        ldconfig
    done
    [ -x "$USBMUXD" ] || die "после сборки нет $USBMUXD"
    mkdir -p "$(dirname "$MARK")" && touch "$MARK"
    echo "usbmuxd с исправлением готова: $("$USBMUXD" --version)"
}

start_usbmuxd() {
    # Только исправленная служба: стандартная из Ubuntu зависает на передаче приложения.
    if pgrep -x usbmuxd >/dev/null 2>&1; then
        local exe; exe="$(readlink -f /proc/"$(pgrep -x usbmuxd | head -1)"/exe 2>/dev/null)"
        [ "$exe" = "$USBMUXD" ] && return 0
        pkill -x usbmuxd; sleep 2
    fi
    [ -x "$USBMUXD" ] || build_usbmuxd
    "$USBMUXD" -U root || die "не запускается usbmuxd"
    sleep 2
}

install_ipa() {
    local ipa="$arg" udid="" i
    [ -f "$ipa" ] || die "не найден файл приложения: $ipa"

    start_usbmuxd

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
