"""Configuration templates for Paymenter (Nginx, systemd, .env, Docker Compose)."""

from __future__ import annotations

from jinja2 import Template

from paymenter.models import PaymenterInstallConfig

_NGINX_HTTP_TEMPLATE = Template("""server {
    listen 80;
    listen [::]:80;
    server_name {{ domain }};

    root {{ install_dir }}/public;
    index index.php;

    access_log /var/log/nginx/paymenter.app-access.log;
    error_log  /var/log/nginx/paymenter.app-error.log error;

    client_max_body_size 100m;
    client_body_timeout 120s;
    sendfile off;

    location / {
        try_files $uri $uri/ /index.php?$query_string;
    }

    location ~ \\.php$ {
        fastcgi_split_path_info ^(.+\\.php)(/.+)$;
        fastcgi_pass unix:{{ fpm_socket }};
        fastcgi_index index.php;
        include fastcgi_params;
        fastcgi_param PHP_VALUE "upload_max_filesize = 100M \\n post_max_size=100M";
        fastcgi_param SCRIPT_FILENAME $document_root$fastcgi_script_name;
        fastcgi_intercept_errors off;
        fastcgi_buffer_size 16k;
        fastcgi_buffers 4 16k;
        fastcgi_connect_timeout 300;
        fastcgi_send_timeout 300;
        fastcgi_read_timeout 300;
    }

    location ~ /\\.ht {
        deny all;
    }
}
""")

_NGINX_HTTPS_TEMPLATE = Template("""server {
    listen 80;
    listen [::]:80;
    server_name {{ domain }};
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl http2;
    listen [::]:443 ssl http2;
    server_name {{ domain }};

    root {{ install_dir }}/public;
    index index.php;

    access_log /var/log/nginx/paymenter.app-access.log;
    error_log  /var/log/nginx/paymenter.app-error.log error;

    client_max_body_size 100m;
    client_body_timeout 120s;
    sendfile off;

    ssl_certificate /etc/letsencrypt/live/{{ domain }}/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/{{ domain }}/privkey.pem;
    ssl_session_cache shared:SSL:10m;
    ssl_protocols TLSv1.2 TLSv1.3;

    add_header X-Content-Type-Options nosniff;
    add_header X-Frame-Options DENY;
    add_header Referrer-Policy same-origin;

    location / {
        try_files $uri $uri/ /index.php?$query_string;
    }

    location ~ \\.php$ {
        fastcgi_split_path_info ^(.+\\.php)(/.+)$;
        fastcgi_pass unix:{{ fpm_socket }};
        fastcgi_index index.php;
        include fastcgi_params;
        fastcgi_param PHP_VALUE "upload_max_filesize = 100M \\n post_max_size=100M";
        fastcgi_param SCRIPT_FILENAME $document_root$fastcgi_script_name;
        fastcgi_intercept_errors off;
        fastcgi_buffer_size 16k;
        fastcgi_buffers 4 16k;
        fastcgi_connect_timeout 300;
        fastcgi_send_timeout 300;
        fastcgi_read_timeout 300;
    }

    location ~ /\\.ht {
        deny all;
    }
}
""")

_PAYMENTER_SERVICE_TEMPLATE = Template("""[Unit]
Description=Paymenter Queue Worker

[Service]
User={{ web_user }}
Group={{ web_user }}
Restart=always
ExecStart=/usr/bin/php {{ install_dir }}/artisan queue:work
StartLimitInterval=180
StartLimitBurst=30
RestartSec=5s

[Install]
WantedBy=multi-user.target
""")

_ENV_TEMPLATE = Template("""APP_NAME={{ app_name }}
APP_ENV=production
APP_KEY=
APP_DEBUG=false
APP_URL={{ app_url }}
APP_TIMEZONE={{ timezone }}

APP_LOCALE=en
APP_FALLBACK_LOCALE=en
APP_FAKER_LOCALE=en_US

APP_MAINTENANCE_DRIVER=file
APP_MAINTENANCE_STORE=database

BCRYPT_ROUNDS=12

LOG_CHANNEL=stack
LOG_STACK=daily
LOG_DEPRECATIONS_CHANNEL=null
LOG_LEVEL=info

DB_CONNECTION=mariadb
DB_HOST={{ db_host }}
DB_PORT={{ db_port }}
DB_DATABASE={{ db_name }}
DB_USERNAME={{ db_user }}
DB_PASSWORD={{ db_password }}

BROADCAST_CONNECTION=log
CACHE_STORE=redis
QUEUE_CONNECTION=redis
FILESYSTEM_DISK=local
SESSION_LIFETIME=120

MEMCACHED_HOST=127.0.0.1

REDIS_CLIENT=phpredis
REDIS_HOST={{ redis_host }}
REDIS_PASSWORD=null
REDIS_PORT={{ redis_port }}
{% if smtp_enabled %}
MAIL_MAILER=smtp
MAIL_HOST={{ smtp_host }}
MAIL_PORT={{ smtp_port }}
MAIL_USERNAME={{ smtp_username }}
MAIL_PASSWORD={{ smtp_password }}
MAIL_ENCRYPTION={{ smtp_encryption }}
MAIL_FROM_ADDRESS={{ smtp_from_address }}
MAIL_FROM_NAME={{ smtp_from_name }}
{% endif %}""")

_DOCKER_COMPOSE_TEMPLATE = Template("""x-common:
  database: &db-environment
    # Do not remove the "&db-password" from the end of the line below, it is important
    # for Paymenter functionality.
    MYSQL_PASSWORD: &db-password "{{ db_password }}"
    MYSQL_ROOT_PASSWORD: "{{ root_password }}"

services:
  database:
    image: mariadb:lts
    restart: always
    command: --default-authentication-plugin=mysql_native_password
    volumes:
      - "./database:/var/lib/mysql"
    environment:
      <<: *db-environment
      MYSQL_DATABASE: "{{ db_name }}"
      MYSQL_USER: "{{ db_user }}"
    networks:
      - paymenter_nw
  cache:
    image: redis:alpine
    restart: always
    networks:
      - paymenter_nw
  paymenter:
    image: ghcr.io/paymenter/paymenter:latest
    restart: always
    ports:
      - "80:80"
    volumes:
      - "./:/app/var/"
      - "./storage/logs:/app/storage/logs"
      - "./storage/public:/app/storage/app/public"
      - "./themes:/app/themes"
      - "./extensions:/app/extensions"
      - "app:/app"
    environment:
      DB_PASSWORD: *db-password
      APP_ENV: "production"
      CACHE_STORE: "redis"
      REDIS_HOST: "cache"
      DB_CONNECTION: "mariadb"
      DB_HOST: "database"
      DB_PORT: "3306"
      DB_DATABASE: "{{ db_name }}"
      DB_USERNAME: "{{ db_user }}"
      # Set to "true" to skip renewal of default themes and extensions
      PAYMENTER_SKIP_DEFAULT: "false"
    networks:
      - paymenter_nw
  asset-builder:
    image: node:22-alpine
    profiles: ["build"]
    working_dir: /app
    volumes:
      - "./themes:/app/themes"
      - "./extensions:/app/extensions"
      - "./:/app/var"
      - "app:/app"
    command: >
      sh -c "echo 'Asset Builder ready for npm commands' &&
      echo 'Working directory: /app' &&
      echo 'Usage: docker compose run --rm asset-builder npm install && npm run build' &&
      tail -f /dev/null"
    networks:
      - paymenter_nw
networks:
  paymenter_nw:
    driver: bridge

volumes:
  app:
""")


def _escape_env_quote(value: str) -> str:
    """Quote a value safely for a Laravel phpdotenv file."""
    if "'" not in value:
        return f"'{value}'"
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$")
    return f'"{escaped}"'


def _escape_env_unquoted(value: str) -> str:
    """Escape a scalar env value (no spaces expected); falls back to quoting."""
    if any(ch in value for ch in (' ', '\t', '#', '"', "'")):
        return _escape_env_quote(value)
    return value


def _escape_yaml_double(value: str) -> str:
    """Escape a value inside YAML double quotes, including Docker Compose `$` interpolation."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "$$")


def render_nginx_paymenter_config(
    *,
    domain: str,
    install_dir: str,
    fpm_socket: str,
    ssl_enabled: bool,
) -> str:
    """Render Nginx server block for Paymenter (port 80 or 443 + redirect)."""
    tpl = _NGINX_HTTPS_TEMPLATE if ssl_enabled else _NGINX_HTTP_TEMPLATE
    return tpl.render(domain=domain, install_dir=install_dir.rstrip("/"), fpm_socket=fpm_socket)


def render_paymenter_service(*, install_dir: str, web_user: str) -> str:
    """Render the official `paymenter.service` queue worker systemd unit."""
    return _PAYMENTER_SERVICE_TEMPLATE.render(install_dir=install_dir.rstrip("/"), web_user=web_user)


def render_paymenter_env(config: PaymenterInstallConfig) -> str:
    """Render Paymenter's `.env` using the verified `.env.example` keys plus DB/Redis/SMTP."""
    smtp = config.smtp
    smtp_encryption = {
        "tls": "tls",
        "ssl": "ssl",
        "none": "",  # verified against Laravel's p:environment:mail --encryption handling
    }[smtp.encryption]
    return _ENV_TEMPLATE.render(
        app_name=_escape_env_quote(config.company_name.strip()),
        app_url=_escape_env_quote(config.app_url),
        timezone=_escape_env_quote(config.timezone),
        db_host=_escape_env_unquoted(config.database.host),
        db_port=config.database.port,
        db_name=_escape_env_unquoted(config.database.name),
        db_user=_escape_env_unquoted(config.database.username),
        db_password=_escape_env_quote(config.database.password.get_secret_value()),
        redis_host=_escape_env_unquoted(config.redis_host),
        redis_port=config.redis_port,
        smtp_enabled=smtp.enabled,
        smtp_host=_escape_env_unquoted(smtp.host),
        smtp_port=smtp.port,
        smtp_username=_escape_env_quote(smtp.username),
        smtp_password=_escape_env_quote(
            smtp.password.get_secret_value() if smtp.password is not None else ""
        ),
        smtp_encryption=_escape_env_quote(smtp_encryption) if smtp_encryption else "null",
        smtp_from_address=_escape_env_quote(smtp.from_address),
        smtp_from_name=_escape_env_quote(smtp.from_name),
    )


def render_docker_compose_paymenter(config: PaymenterInstallConfig, *, root_password: str) -> str:
    """Render the official Paymenter Docker Compose stack with fixed persistent volumes."""
    return _DOCKER_COMPOSE_TEMPLATE.render(
        db_password=_escape_yaml_double(config.database.password.get_secret_value()),
        root_password=_escape_yaml_double(root_password),
        db_name=config.database.name,
        db_user=config.database.username,
    )
