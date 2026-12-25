#!/bin/sh
# Install as root-owned executable only after certificate and HTTPS activation.
# Never reload for another certificate lineage or reload an invalid config.
set -eu
[ "${RENEWED_LINEAGE:-}" = "/etc/letsencrypt/live/courtmonitor.ru" ] || exit 0
/usr/sbin/nginx -t
/usr/bin/systemctl reload nginx
