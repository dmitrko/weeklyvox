#!/bin/sh
# Ежедневный дамп БД, хранение 14 суток. Права на каталог бэкапов — только weeklyvox.
set -eu
D=/var/backups/weeklyvox
mkdir -p "$D"
pg_dump -U weeklyvox -h localhost weeklyvox | gzip > "$D/weeklyvox-$(date +%F).sql.gz"
find "$D" -name 'weeklyvox-*.sql.gz' -mtime +14 -delete
