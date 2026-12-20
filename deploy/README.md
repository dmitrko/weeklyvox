# Деплой weeklyvox на общий сервер (шаги)

Выполнять ТОЛЬКО после подтверждения владельца. Не трогать чужие vhost-ы (gen-new, antichthonews).
Секреты и адреса — в .gitignor/.secrets, сюда ничего не вписывать.

1. Пакеты: `apt install python3-venv` (нужен для venv). Остальное уже есть (nginx, PG16, Python 3.12).
2. Пользователь: `adduser --system --group --home /srv/weeklyvox weeklyvox`; `mkdir -p /var/log/weeklyvox && chown weeklyvox /var/log/weeklyvox`.
3. PostgreSQL: роль и БД `weeklyvox` (пароль из .secrets), `CREATE EXTENSION pg_trgm, unaccent` (суперпользователем).
4. Код: `git clone https://github.com/dmitrko/weeklyvox /srv/weeklyvox/app`, `python3 -m venv .venv`, `pip install -r requirements.txt`.
5. `/etc/weeklyvox.env` (chmod 600, владелец root): DATABASE_URL, SECRET_KEY, HMAC_SECRET (длинные случайные), TRUST_PROXY=true, OWNER_*.
6. `alembic upgrade head`; перенести каталог: `var/photos/`, `var/catalog/gkg_map.json` и загрузить персонажей (`tools/catalog`), первый админ: `python -m app.admin create <login>`.
7. `cp deploy/weeklyvox.service /etc/systemd/system/`, `systemctl enable --now weeklyvox`.
8. nginx: положить deploy/nginx-weeklyvox.conf в sites-available, включить, `nginx -t`, reload. Открыть порт в ufw (временно, до домена).
9. `cp deploy/weeklyvox.cron /etc/cron.d/weeklyvox`.
10. Проверка: `/healthz`, голосование, закрытие суток вручную (`python -m app.jobs close`).
11. После покупки домена: server_name, `certbot --nginx`, флаг Secure для cookie, обновить юридические страницы.
