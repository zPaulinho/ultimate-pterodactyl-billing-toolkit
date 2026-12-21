"""Distribution helpers shared by Paymenter deployment and management."""

from __future__ import annotations

_RHEL_OS_IDS = {"rhel", "rocky", "almalinux", "centos", "fedora"}


def web_user_for_os(os_id: str) -> str:
    """Return the web-server user/group used by Paymenter on the target OS."""
    return "nginx" if os_id.lower() in _RHEL_OS_IDS else "www-data"


def fpm_socket_for_os(os_id: str, php_version: str = "8.3") -> str:
    """Return the PHP-FPM socket path for the distribution's PHP package layout."""
    if os_id.lower() in _RHEL_OS_IDS:
        return "/run/php-fpm/www.sock"
    return f"/run/php/php{php_version}-fpm.sock"
