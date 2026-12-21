# Operating Systems Technical Research (Controller vs Target)

- **Primary Sources:**
  - https://ubuntu.com/server/docs
  - https://www.debian.org/doc/
  - https://docs.fedoraproject.org/
  - https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_overview
  - https://developer.apple.com/documentation/

## 1. Controller Environments (Where HostingDeployer Runs)
| OS | Architectures | Key Detection & Tooling | Notes |
| :--- | :--- | :--- | :--- |
| **Windows 10 / 11** | `x86_64` (AMD64), `ARM64` | PowerShell, Windows Terminal, `OpenSSH.Client`, WSL2 detection, Docker Desktop detection | Must NOT assume Bash; use Python `pathlib`, Paramiko SSH, `.ps1` launcher + native binary (`PyInstaller`/`Nuitka`). |
| **macOS** | `arm64` (Apple Silicon), `x86_64` (Intel) | `sw_vers`, Homebrew (`brew`), Docker Desktop (`Hypervisor.framework`), BSD/OpenSSH | Remote Linux deployment via SSH; local config/testing only. |
| **Linux** | `x86_64`, `aarch64` | `/etc/os-release`, `systemd`, `apt`/`dnf`, Docker Engine, `systemd-detect-virt` | Can act as both Controller and Target (local or remote SSH). |

## 2. Target Server Environments (Where Hosting Runs)
| Distribution | Releases | Pterodactyl v1 | Pterodactyl v2 | Wings (`v1.13.6`) | Paymenter (`v1.6.0`) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Ubuntu** | 22.04 LTS, 24.04 LTS | Supported | Supported (also 26.04) | Supported (also 26.04) | Supported |
| **Debian** | 11, 12, 13 | Supported | 12, 13 Supported | 11, 12, 13 Supported | Supported |
| **RHEL / Rocky / Alma** | 8, 9 | Supported (native + Docker) | Docker (`[UNVERIFIED]` native) | Supported | CentOS 8, 9 Supported |
| **Fedora** | Modern releases | Docker only (not in native OS matrix) | Docker only | Docker/unlisted (`[UNVERIFIED]` native) | Docker only |
| **Windows / macOS** | Any | Unsupported | Unsupported | Unsupported | Unsupported |
