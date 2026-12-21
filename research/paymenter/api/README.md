# Paymenter REST API Research

- **Primary Sources:**
  - https://paymenter.org/docs
  - https://github.com/Paymenter/Docs

## 1. Overview
- Introduced / expanded in Paymenter `v1.2.0+`.
- **Base URL:** `https://<domain>/api`
- **Authentication:** Bearer Token (`Authorization: Bearer <token>`)
- **Conventions:** Adheres closely to JSON:API query conventions:
  - Pagination: `per_page`, `page`
  - Sorting: `sort`
  - Relationship inclusion: `include`
  - Filtering: `filter[...]`
- **Core Resources:** Users, Orders, Invoices, Affiliates, Services/Products (exact admin vs client endpoint availability must be checked against the installed Paymenter release's OpenAPI spec).
