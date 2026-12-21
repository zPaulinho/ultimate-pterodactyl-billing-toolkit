# Pterodactyl API Technical Research (v1 vs v2)

- **Primary Sources:**
  - https://dashflo.net/docs/api/pterodactyl/v1/
  - https://docs.pterodactyl.io/

## 1. Authentication & Headers
- **Application API (`/api/application`):**
  - Token prefix: `ptla_...` (Administrator-scoped Application API Key)
  - Headers:
    - `Authorization: Bearer ptla_...`
    - `Content-Type: application/json`
    - `Accept: Application/vnd.pterodactyl.v1+json` (v1) / `Accept: application/json` (v2)
- **Client API (`/api/client`):**
  - Token prefix: `ptlc_...` (User-scoped Client API Key)

## 2. Core Infrastructure Endpoints (Application API)
| Resource | Method | Endpoint | Notes |
| :--- | :--- | :--- | :--- |
| Locations | `GET` / `POST` | `/api/application/locations` | Required before creating a Node |
| Nodes | `GET` / `POST` | `/api/application/nodes` | Create/list Nodes |
| Node Detail | `GET` / `PATCH` / `DELETE` | `/api/application/nodes/{id}` | Manage Node specs |
| Node Config | `GET` | `/api/application/nodes/{id}/configuration` | Retrieves Wings `config.yml` payload |
| Allocations | `GET` / `POST` / `DELETE` | `/api/application/nodes/{id}/allocations` | Assign IP + ports/ranges |
| Database Hosts | `GET` / `POST` / `PATCH` / `DELETE` | `/api/application/database-hosts` | Manage customer DB servers |
| Users | `GET` / `POST` | `/api/application/users` | User lookup/provisioning |
| Servers | `GET` / `POST` | `/api/application/servers` | Server provisioning |

## 3. Critical Breaking Differences: v1 vs v2
- **Nests Removed / Deprecated in v2.0:**
  - **v1:** Eggs belong to Nests (`/api/application/nests`, `/api/application/nests/{nest}/eggs`).
  - **v2:** `/api/application/nests` returns `404 Not Found`. Eggs are queried directly via `GET /api/application/eggs` (permission `eggs: read`) and grouped using **Tags** (`tags: read`).
- **Implication for HostingDeployer & Paymenter:**
  - `pterodactyl/api.py` MUST inspect Panel version (or probe capability) and route through `V1ApiAdapter` or `V2ApiAdapter`.
  - Paymenter < `v1.6.0` breaks on Pterodactyl v2 because it calls `/api/application/nests`.
