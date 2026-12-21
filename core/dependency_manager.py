"""OS-aware dependency installation for PHP, Composer, and base utilities."""

from __future__ import annotations

from core.exceptions import ExecutionError
from core.scanner import SystemScanReport
from deployment.base import CommandExecutor


class DependencyManager:
    """Installs verified PHP, Composer, and system utilities per distribution."""

    def __init__(self, executor: CommandExecutor) -> None:
        self.executor = executor

    def ensure_base_tools(self, report: SystemScanReport) -> None:
        os_id = report.os_id.lower()
        packages = ["curl", "tar", "unzip", "git", "ca-certificates"]
        if os_id in ("ubuntu", "debian"):
            self.executor.run(["apt-get", "update", "-y"], sudo=True, timeout=180)
            self.executor.run(["apt-get", "install", "-y", *packages], sudo=True, timeout=180)
        elif os_id in ("rhel", "rocky", "almalinux", "centos", "fedora"):
            self.executor.run(["dnf", "install", "-y", *packages], sudo=True, timeout=180)
        else:
            raise ExecutionError(f"Unsupported OS for package management: {report.os_pretty}")

    def ensure_php(
        self,
        report: SystemScanReport,
        *,
        php_version: str = "8.3",
        extensions: list[str] | None = None,
    ) -> str:
        """Install PHP and required extensions and return the PHP-FPM socket path."""
        exts = extensions or [
            "common",
            "cli",
            "gd",
            "mysql",
            "mbstring",
            "bcmath",
            "xml",
            "fpm",
            "curl",
            "zip",
        ]
        os_id = report.os_id.lower()

        if os_id == "ubuntu":
            self._install_ubuntu_php(report.os_version, php_version, exts)
            return f"/run/php/php{php_version}-fpm.sock"
        if os_id == "debian":
            self._install_debian_php(php_version, exts)
            return f"/run/php/php{php_version}-fpm.sock"
        if os_id in ("rhel", "rocky", "almalinux", "centos"):
            self._install_rhel_php(report.os_version, php_version, exts)
            return "/run/php-fpm/www.sock"

        raise ExecutionError(f"Unsupported OS for native PHP {php_version}: {report.os_pretty}")

    def _install_ubuntu_php(self, os_version: str, php_version: str, exts: list[str]) -> None:
        # Ubuntu 22.04 requires ppa:ondrej/php for PHP 8.2/8.3+; 24.04 ships 8.3 natively
        if os_version.startswith("22.04") or php_version != "8.3":
            self.executor.run(
                ["apt-get", "install", "-y", "software-properties-common", "apt-transport-https"],
                sudo=True,
                timeout=180,
            )
            self.executor.run(
                ["add-apt-repository", "-y", "ppa:ondrej/php"],
                sudo=True,
                timeout=180,
            )
        self.executor.run(["apt-get", "update", "-y"], sudo=True, timeout=180)
        pkgs = [f"php{php_version}", *(f"php{php_version}-{e}" for e in exts)]
        self.executor.run(["apt-get", "install", "-y", *pkgs], sudo=True, timeout=300)
        self.executor.run(["systemctl", "enable", "--now", f"php{php_version}-fpm"], sudo=True)

    def _install_debian_php(self, php_version: str, exts: list[str]) -> None:
        script = (
            "set -e; "
            "apt-get update -y; "
            "apt-get install -y lsb-release ca-certificates curl gnupg; "
            "curl -sSLo /tmp/debsuryorg-archive-keyring.deb https://packages.sury.org/debsuryorg-archive-keyring.deb; "
            "dpkg -i /tmp/debsuryorg-archive-keyring.deb; "
            'echo "deb [signed-by=/usr/share/keyrings/deb.sury.org-php.gpg] https://packages.sury.org/php/ $(lsb_release -sc) main" '
            "> /etc/apt/sources.list.d/php.list; "
            "apt-get update -y"
        )
        self.executor.run(["sh", "-c", script], sudo=True, timeout=240)
        pkgs = [f"php{php_version}", *(f"php{php_version}-{e}" for e in exts)]
        self.executor.run(["apt-get", "install", "-y", *pkgs], sudo=True, timeout=300)
        self.executor.run(["systemctl", "enable", "--now", f"php{php_version}-fpm"], sudo=True)

    def _install_rhel_php(self, os_version: str, php_version: str, exts: list[str]) -> None:
        major = os_version.split(".")[0] or "9"
        remi_ver = php_version.replace(".", "")
        script = (
            "set -e; "
            f"dnf install -y https://dl.fedoraproject.org/pub/epel/epel-release-latest-{major}.noarch.rpm; "
            f"dnf install -y https://rpms.remirepo.net/enterprise/remi-release-{major}.rpm; "
            "dnf module reset php -y; "
            f"dnf module enable php:remi-{php_version} -y"
        )
        self.executor.run(["sh", "-c", script], sudo=True, timeout=240)
        mapped = ["mysqlnd" if e == "mysql" else e for e in exts]
        pkgs = ["php", *(f"php-{e}" for e in mapped if e not in ("cli",))]
        self.executor.run(["dnf", "install", "-y", *pkgs], sudo=True, timeout=300)
        self.executor.run(["systemctl", "enable", "--now", "php-fpm"], sudo=True)
        _ = remi_ver

    def ensure_composer(self) -> None:
        """Install Composer v2 globally if missing."""
        check = self.executor.run(["which", "composer"], read_only=True, check=False)
        if check.ok:
            return
        script = (
            "set -e; "
            "curl -sS https://getcomposer.org/installer -o /tmp/composer-setup.php; "
            "php /tmp/composer-setup.php --install-dir=/usr/local/bin --filename=composer; "
            "rm -f /tmp/composer-setup.php"
        )
        self.executor.run(["sh", "-c", script], sudo=True, timeout=180)
