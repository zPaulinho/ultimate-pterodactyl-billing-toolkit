"""Configuration templates for Pterodactyl Panel v2.0 (Nginx, systemd, Docker Compose)."""

from __future__ import annotations

from jinja2 import Template

from pterodactyl.v2.models import PterodactylV2InstallConfig

_NGINX_V2_HTTP_TEMPLATE = Template("""server {
    listen 80;
    listen [::]:80;
    server_name {{ domain }};

    root {{ install_dir }}/public;
    index index.php;

    access_log /var/log/nginx/pterodactyl.app-access.log;
    error_log  /var/log/nginx/pterodactyl.app-error.log error;

    client_max_body_size 100m;
    client_body_timeout 120s;
    sendfile off;

    location / {
        try_files $uri $uri/ /index.php?$query_string;
    }

    location ~ \\.php$ {
        fastcgi_pass unix:{{ fpm_socket }};
        fastcgi_index index.php;
        include fastcgi_params;
        fastcgi_param SCRIPT_FILENAME $document_root$fastcgi_script_name;
        fastcgi_param PHP_VALUE "upload_max_filesize = 100M \\n post_max_size=100M";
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

_NGINX_V2_HTTPS_TEMPLATE = Template("""server {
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

    access_log /var/log/nginx/pterodactyl.app-access.log;
    error_log  /var/log/nginx/pterodactyl.app-error.log error;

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
        fastcgi_pass unix:{{ fpm_socket }};
        fastcgi_index index.php;
        include fastcgi_params;
        fastcgi_param SCRIPT_FILENAME $document_root$fastcgi_script_name;
        fastcgi_param PHP_VALUE "upload_max_filesize = 100M \\n post_max_size=100M";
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

_PTEROQ_V2_TEMPLATE = Template("""[Unit]
Description=Pterodactyl v2 Queue Worker
After=redis-server.service

[Service]
User={{ web_user }}
Group={{ web_user }}
Restart=always
ExecStart=/usr/bin/php {{ install_dir }}/artisan queue:work --queue=high,standard,low --sleep=3 --tries=3
StartLimitInterval=180
StartLimitBurst=30
RestartSec=5s

[Install]
WantedBy=multi-user.target
""")

_DOCKER_COMPOSE_V2_TEMPLATE = Template("""networks:
  pterodactyl_v2_network:
    driver: bridge

services:
  database:
    image: mariadb:10.11
    container_name: pterodactyl_v2_database
    restart: unless-stopped
    networks:
      - pterodactyl_v2_network
    environment:
      MYSQL_ROOT_PASSWORD: "{{ root_password }}"
      MYSQL_DATABASE: "{{ db_name }}"
      MYSQL_USER: "{{ db_user }}"
      MYSQL_PASSWORD: "{{ db_password }}"
    volumes:
      - v2_database_data:/var/lib/mysql

  cache:
    image: redis:alpine
    container_name: pterodactyl_v2_redis
    restart: unless-stopped
    networks:
      - pterodactyl_v2_network
    volumes:
      - v2_cache_data:/data

  panel:
    image: ghcr.io/pterodactyl/panel:{{ image_tag }}
    container_name: pterodactyl_v2_panel
    restart: unless-stopped
    networks:
      - pterodactyl_v2_network
    ports:
      - "80:80"
      - "443:443"
    depends_on:
      - database
      - cache
    environment:
      APP_ENV: "production"
      APP_DEBUG: "false"
      APP_TIMEZONE: "{{ timezone }}"
      APP_URL: "{{ app_url }}"
      DB_CONNECTION: "mysql"
      DB_HOST: "database"
      DB_PORT: "3306"
      DB_DATABASE: "{{ db_name }}"
      DB_USERNAME: "{{ db_user }}"
      DB_PASSWORD: "{{ db_password }}"
      REDIS_HOST: "cache"
      REDIS_PORT: "6379"
      CACHE_DRIVER: "redis"
      SESSION_DRIVER: "redis"
      QUEUE_DRIVER: "redis"
    volumes:
      - v2_panel_var:/app/var/
      - v2_panel_logs:/app/storage/logs
      - v2_panel_certs:/etc/letsencrypt/

volumes:
  v2_database_data:
  v2_cache_data:
  v2_panel_var:
  v2_panel_logs:
  v2_panel_certs:
""")


def render_nginx_v2_config(
    *,
    domain: str,
    install_dir: str,
    fpm_socket: str,
    ssl_enabled: bool,
) -> str:
    """Render Nginx server block for Pterodactyl Panel v2.0."""
    tpl = _NGINX_V2_HTTPS_TEMPLATE if ssl_enabled else _NGINX_V2_HTTP_TEMPLATE
    return tpl.render(domain=domain, install_dir=install_dir, fpm_socket=fpm_socket)


def render_pteroq_v2_service(*, install_dir: str, web_user: str) -> str:
    """Render pteroq.service systemd unit for Pterodactyl v2."""
    return _PTEROQ_V2_TEMPLATE.render(install_dir=install_dir, web_user=web_user)


def render_docker_compose_v2(config: PterodactylV2InstallConfig, *, root_password: str) -> str:
    """Render Docker Compose YAML for Pterodactyl Panel v2.0 (bundles Nginx/queue/cron)."""
    return _DOCKER_COMPOSE_V2_TEMPLATE.render(
        root_password=root_password,
        db_name=config.database.name,
        db_user=config.database.username,
        db_password=config.database.password.get_secret_value(),
        image_tag=config.version,
        timezone=config.timezone,
        app_url=config.app_url,
    )
