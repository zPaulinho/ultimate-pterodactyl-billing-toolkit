# Docker & Container Runtime Technical Research

- **Primary Sources:**
  - https://docs.docker.com/engine/install/
  - https://docs.docker.com/compose/install/
  - https://docs.docker.com/desktop/features/wsl/

## 1. Docker Engine (Linux Target Hosts)
- Native kernel namespaces + cgroups + `overlay2` storage driver with zero VM overhead.
- Official installation uses Docker's signed APT/DNF repositories (Ubuntu, Debian, Fedora, RHEL) and installs `docker-ce`, `docker-ce-cli`, `containerd.io`, `docker-buildx-plugin`, and `docker-compose-plugin` (`docker compose` v2).
- Legacy `docker-compose` (v1 Python binary) is deprecated; all generated Compose configs target Compose Specification (`docker compose`).

## 2. Docker Desktop (Windows & macOS Controllers)
- **Windows:** Runs `dockerd` inside a Microsoft-managed WSL 2 Linux kernel VM.
  - Cross-OS bind mounts (`/mnt/c/...`) incur severe `inotify`/I/O penalties compared to WSL-native filesystems (`\\wsl$\...`).
- **macOS:** Runs `dockerd` inside a Linux VM via Apple `Hypervisor.framework` using VirtioFS/gRPC-FUSE for volume translation, with static CPU/RAM/disk caps.
- **Architectural Rule:** Docker Desktop is detected and supported on Windows/macOS controllers **only** for local development, sandbox testing, or dry-run validation. Production Pterodactyl Panel, Wings, and Paymenter deployments MUST target a Linux host via SSH (or local execution when the controller itself is a supported Linux server).
