# Route-to-API Capability Matrix

This matrix is the Release 1 authorization contract. A feature is considered
complete only when its sidebar item, React route, API permission, object
visibility, and regression tests enforce the same access rule.

Status meanings:

- **Parity** — frontend and backend capability checks match.
- **Partial** — some endpoints or actions remain role-only.
- **Planned** — capability split is defined by the master plan but not implemented yet.

## Administrator workspace

| Feature | React route | Primary APIs | Capability | Status |
| --- | --- | --- | --- | --- |
| Operations dashboard | `/admin/dashboard` | dashboard and SLA summaries; `/api/dashboard/changes/?role=admin` change token polled every 5 seconds (full reload only when it changes or once a minute) | `supervisor.dashboard.view` | Parity; unrelated admin capabilities cannot retrieve the full dashboard and login redirects select the first authorized workspace |
| Service tickets | `/admin/service-tickets` | service requests, tickets, service locations, inspections, and administrator progress updates | `supervisor.tickets.view`, `services.requests.review`, `services.tickets.manage` | Parity for core request review and ticket mutations, including legacy location/inspection/progress endpoints; document/report actions are tracked separately. `POST /api/services/service-tickets/{id}/decline_reschedule/` (`services.tickets.manage`, reason required) answers an open client reschedule request with "keep the current date". The office's **Pause job** (`On Hold`) and **Confirm arrival** (`Arrived on Site`) use the existing `update_status` (`services.tickets.manage`, reason required) |
| Dispatch board/calendar | `/admin/dispatch-board`, `/admin/calendar`; `GET/POST /api/admin/calendar/closures/` | ticket assignment, calendar, auto-dispatch, authoritative per-day/per-slot occupancy, configurable per-slot appointment capacity, and reversible Limited/Closed date or date-range overrides | `supervisor.dispatch.view` | Parity; routes, calendar reads, dispatch lists/actions, capacities, and availability overrides share the capability boundary. The closure read returns server-derived booked/capacity/remaining/status values for Configuration Mode. Limited/Closed changes require a reason and affect new scheduling rather than cancelling existing appointments |
| Technician tracking | `/admin/technician-tracking` | tracking, technician locations, legacy GIS dashboard | `supervisor.tracking.view` | Parity. The technician-only `POST /api/services/technician/location/` accepts optional `reading_age_ms` and returns `accepted` (with `reason` `stale_reading` or `rough_reading` when a reading is ignored and not stored); rules in `services/location_quality.py`. An accepted reading from a technician with a Navigating ticket reroutes that ticket from the technician to the job site when it has no route or the technician is off it (over 200 m, or 1.5x GPS accuracy), at most once a minute per ticket (`services/route_tracking.py`); `routeGeometry` in `/api/tracking/` ticket markers may then carry `computed_at` and `reason` (`off_route`, `no_route`) beside the GeoJSON fields. `/api/tracking/` technician markers and crew members carry `profileImageUrl` (the same URL as the user's profile, `''` without a photo; `users/profile_images.py`). |
| Coverage and job history | `/admin/coverage-heatmap`, `/admin/job-history` | coverage and history reports | `supervisor.tracking.view` for coverage; `admin.job_history.view` for completed-job evidence | Parity; action-specific API permissions prevent either capability from unlocking the other dataset. Coverage `service_density` returns the original approximately 1 km `heatmap_data` plus filtered `geographic_levels` summaries for barangay (parsed from saved address text), city/municipality, and province; these are centroid markers, not official boundary polygons. It also returns `geographic_levels.municipality` (each job placed by coordinates inside an official CALABARZON city/municipality outline, with a 10-digit `psgc`) and `jobs_outside_boundaries`; each `heatmap_data` hotspot (grouped on the ~1 km grid, positioned at the average of its jobs) carries `area_psgc` (the outline where most of its jobs are, or null), plus `barangay_psgc`; `geographic_levels.barangay_boundary` places each job in a barangay outline inside its town (rows carry `psgc` and `municipality_psgc`), and municipality rows add `unplaced_barangay_jobs`; the outlines themselves are a static frontend data file, not an API payload. |
| User directory | `/admin/user-management` | users and capability grants | `users.directory.view`, `users.directory.manage` | Parity. The page offers only what the server allows: create, client edit and deactivate/reactivate for superadmin; admins edit technicians (profile with `users.directory.manage`, skills with technician-skills manage) |
| Landing page | `/admin/landing-page` | settings and landing assets | `public_site.view`, `public_site.publish`, `public_site.assets.upload`, `public_site.assets.delete`; legacy `public_site.manage` umbrella | Parity; publish, upload, and delete actions are independently enforced, while existing manage grants retain all three authorities |
| After-sales cases | `/admin/after-sales-cases` | follow-up cases | `after_sales.cases.view`, `after_sales.cases.manage` | Parity; mutations require manage authority and deletion remains disabled to preserve the audit trail |
| Maintenance and warranties | `/admin/maintenance` (`?view=warranties` for the warranty list) | maintenance schedules; `GET /api/services/maintenance-schedules/warranties/` | `after_sales.cases.view` (any after-sales view capability) to read; `after_sales.cases.manage` for `dismiss`, `resume`, `reschedule`, `complete` | Parity. The warranty list is read-only: every job with a warranty period and end date, filter `warranty_status` = `active` (default), `ending_soon` (30 days or less), `expired`, `void`, `all`, plus `search`; rows carry client contact, service, address, period, start and end dates, computed status and `days_left`. `complete` takes optional `performed_on` and starts the next cycle. `POST /api/services/maintenance-schedules/{id}/book-visit/` (`preferred_date` required; optional `service_type`, `preferred_time_slot`, `notes`) is allowed to `after_sales.cases.manage` or to the plan's own client (403 for anyone else); it creates a Pending service request at the plan's saved site, linked by the read-only `ServiceRequest.maintenance_plan`, through the normal request validation, one open visit per plan. `GET /api/services/maintenance-schedules/mine/` is client-only (403 for staff) and returns the client's own plans without risk or reminder-history fields. Plan rows carry `booked_visit` (request, ticket, status and dates) |
| Inventory | `/admin/inventory` | items, categories, transactions, reservations, requirements | `inventory.view`, `inventory.manage` | Parity |
| Service catalog | `/admin/services` | service types, procedures, requirements | `services.catalog.view`, `services.catalog.manage` | Parity for catalog; inventory-template actions additionally require inventory access. Each service may set `maintenance_service` (an active service; the default service for its maintenance visits), editable with `services.catalog.manage` |
| Documents and commercial records | `/admin/documents`, `/admin/sales-records` | generated documents, quotations, contracts, commissioning, turnover, connected sales records | `documents.view`, `documents.manage` | Parity; Sales Record mutations require manage authority, technicians receive no Sales Record rows, and clients retain owned confirmed-record reads (with paid, still-due and payment-status totals; the individual payment entries and the payments list are office-only). Quotations: create, change, delete (drafts only), record and void deposits, and `POST /api/services/quotations/{id}/settle-deposit/` (Refunded or Kept after a cancelled job) need `documents.manage`; clients and technicians see deposit totals and each payment's date, method and amount only, never staff names, references, notes or void reasons. Progress billing (2026-11-19): `GET quotations/{id}/billing-plan/` for the office (`documents.view`), the quotation's client and the job's technicians; `PUT` of it, `POST quotations/{id}/progress-payments/` and `GET quotations/billing-overdue/` need `documents.manage` |
| Analytics | `/admin/analytics` | analytics, forecasts, trends, supporting dashboard metrics; analytics assistant `GET /api/admin/analytics/ai-summary/` | `analytics.view` | Parity. The floating analytics assistant is shown only to admins/superadmins holding `analytics.view`; client and technician get 403 from `ai-summary`. The technician Job Helper and client assistant read only the user's own records (`/api/technician/jobs/`, client requests and support cases) and call no AI service. |
| Reports | `/admin/reports` | operational, ticket-progress, and exported reports | `reports.view`, `reports.export` | Parity; exports are hidden without export authority. The duplicate `/admin/operations-report` page was removed on 2026-11-06 (unknown paths redirect to `/`) |
| Staff messages | `/admin/messages` | staff conversations and WebSockets | `communications.staff.view` | Parity; REST routes, participants, sidebar/route guards, and WebSocket staff messaging use the same capability. Participants carry `profile_image_url`; messages carry `sender_profile_image_url` and `receiver_profile_image_url` (read-only, `''` without a photo). |
| Client support | `/admin/client-support` | support cases/messages | `communications.support.view`, `communications.support.manage` | Parity; view/manage are split across REST mutations, notifications, navigation, and ticket WebSockets |
| Activity logs | `/admin/activity-logs` | audit/activity records | `audit.view` | Parity |
| System settings | `/admin/settings` | operational settings | `system.settings.view`, `system.settings.manage` | Parity; view/manage are split, while public-site-only administrators receive only landing-page fields |
| Profile | `/admin/profile` | authenticated self-profile | object ownership | Existing self-service rule |

## Technician workspace

| Feature | React route | Capability | Object scope | Status |
| --- | --- | --- | --- | --- |
| Dashboard | `/technician/dashboard` | `technician.dashboard.view` | Signed-in technician; `/api/dashboard/changes/?role=technician` uses the same workspace check | Parity |
| Jobs | `/technician/my-jobs` | `technician.jobs.view` | Lead or crew assignment | Parity |
| Schedule | `/technician/schedule` | `technician.schedule.view` | Own schedule | Parity. `GET /api/technician/schedule/` returns `{jobs, day_notes}` (was a bare list): each job carries `work_days` (`[{date, day, of}]` inside the range, so a long job appears on every work day) and the client's `{id, full_name, phone}`; `day_notes` lists holidays, days off and active closures per date; ranges over 120 days are refused |
| Navigation | `/technician/map-navigation` | `technician.navigation.view` | Assigned jobs | Parity |
| Checklists | `/technician/checklist`, `/technician/inspection-checklist` | `technician.checklist.view` | Assigned jobs | Parity |
| Ticket progress | API used by assigned job workflows | Technician role | Lead or crew assignment; append-only | Parity and directly tested |
| Messages | `/technician/messages` | `technician.messages.view` | Conversation membership | Parity; REST and WebSocket access both require the capability and valid ticket participation |
| History | `/technician/job-history` | `technician.history.view` | Own completed jobs | Parity |
| Profile | `/technician/profile` | `technician.profile.view` | Own profile | Parity |
| Inventory lookup | API used during field work | `technician.inventory.view` | Catalog read-only; own transactions/reservations; dashboard stock alerts require the same capability | Parity and directly tested |

## Client workspace

Client features use ownership rather than assignable staff capabilities. Every
queryset must restrict records to `request.user`, including requests, estimates,
messages, notifications, documents, support cases, and history.

| Feature | Route | Ownership status |
| --- | --- | --- |
| Solar estimates | `/client/solar-estimates` | Enforced and tested |
| Requests and request detail | `/client/requests`, `/client/requests/:id` | Enforced; transition audit remains |
| Request appointment availability | `/client/service-requests`; aggregate `GET /api/services/service-requests/appointment-availability/` | Authentication required; returns privacy-reduced Available/Limited/Full/Closed date and slot states computed from configured capacity plus active overrides. It exposes no counts, override reasons, client, ticket, request, service, location, or technician identity. Full/Closed choices are disabled and rejected again at request creation, approval, and ticket scheduling/rescheduling boundaries; Limited remains requestable |
| Ticket progress | Used by request detail/timeline consumers | Owned tickets are read-only; create, edit, and delete are blocked |
| Service history | `/client/service-history` | Enforced |
| Purchase records | `/client/purchase-records` | Confirmed records restricted to the owning client; mutations blocked and directly tested |
| Support | `/client/support` | Enforced; image size, signature, declared type, ownership, and spoofed-content rejection are directly validated. `GET /api/messages/support-cases/contact/` (same `CanAccessClientSupport`) returns the Support Email setting for the signed-in page; the public landing endpoint still does not expose it |
| Notifications | `/client/notifications` | Enforced |
| Profile | `/client/profile` | Self-service only |

## Document design actions added 2026-11-05 (`/api/services/document-template-versions/<id>/...`)

| Action | Method | Capability (server) | Notes |
| --- | --- | --- | --- |
| `revalidate` | POST | `documents.templates.manage` | Checks a **draft** DOCX design again against the current approved and registered fields. The stored file is not changed. Active and retired versions are refused (409). |
| `accept-fields` | POST | `documents.definitions.manage` | Registers plain names found in a draft design of a **custom** document as text fields, then checks the design again. Names must be in the design's own `possible_fields` list. Core documents are refused (409). |
| `use-design` | POST | `documents.templates.publish` | Checks a draft again, then activates it, makes its design the default, and switches a custom document on. The same activation rules apply (valid design, all required core components). Enabling a custom document additionally needs `documents.definitions.manage`; without it the design is activated and the response reports `definition_enabled: false`. |

Read-only addition: every version response now carries a plain-language `checklist` (status `ok`, `problem`, or `note`).

## Implementation order for remaining gaps

1. Staging concurrency validation against PostgreSQL, Redis, and durable media
2. Authenticated penetration testing and deployed network/IAM review

## Starter download added 2026-11-05 (`/api/services/document-definitions/<id>/starter/`)

| Action | Method | Capability (server) | Notes |
| --- | --- | --- | --- |
| `starter` | GET | `documents.view` (same access as listing the definition) | Downloads a blank Word design listing the document's fields in plain `[Field Name]` form. Custom documents only; the six core documents return 409 because their required tables make a blank file invalid. Writes an activity-log entry (`starter_download`). The UI shows the button only in the template manager. |

## Fill blanks added 2026-11-05 (`/api/services/document-template-versions/<id>/fill-blanks/`)

| Action | Method | Capability (server) | Notes |
| --- | --- | --- | --- |
| `fill-blanks` | POST | `documents.templates.upload` (creates a version) | Draft **Word** designs only. Body `{names: [...]}` must be labels offered in the version's `placeholder_manifest.blank_suggestions` (lines like `Client Name: ______` whose label is an approved field). The uploaded file is never edited: the result is saved as a new draft version through the normal upload validation, with a change note. Definition access capabilities are enforced. |

## PDF field placement and document-type delete added 2026-11-05

| Route | Method | Capability (server) | Notes |
| --- | --- | --- | --- |
| `/api/services/document-template-versions/<id>/place-fields/` | POST | `documents.templates.manage` | Draft **PDF** designs only. Body `{names: [...]}` must be labels in the version's `placeholder_manifest.field_suggestions` (found by `services/pdf_suggestions.py` at upload from real PDF text). Creates AFN-filled (`system`) `DocumentTemplateField` rows with estimated placements; does not activate. Scanned PDFs have no suggestions. Logged `template_fields_placed`. |
| `/api/services/document-definitions/<id>/` | DELETE | `documents.definitions.manage` | **Custom** documents only, and only if no output and no prepared instance ever existed. Removes its designs, versions, stored files and fields. Core documents and used types return 409 (disable instead). Logged `custom_definition_delete`. |

## Built-in design download added 2026-11-06

| Route | Method | Capability (server) | Notes |
| --- | --- | --- | --- |
| `/api/services/document-definitions/<id>/built-in-design/` | GET | `documents.view` | The six core documents only: returns AFN's own Word design with its field markers (`backend/document_templates/<file>.docx`, not the unmarked copies in `document_templates/originals/`). Custom documents return 409. Logged `built_in_design_download`. Shown in the template manager as **Download the original design** when no version is in use. |

## Policy consent at registration added 2026-11-06

| Route | Method | Capability (server) | Notes |
| --- | --- | --- | --- |
| `/api/users/register/` | POST | public (unchanged) | New write-only field `accept_policies`. A **self-registering client** (no signed-in user) must send `true`, or the request is refused with 400 `{accept_policies: ...}` and no account is created. When accepted, the user's `policy_accepted_at` (time) and `policy_version` (`users/policies.py` `POLICY_VERSION`) are stored. Accounts created by a signed-in superadmin are not asked. |
| `/privacy`, `/terms` | GET (SPA) | public | Privacy Policy and Terms of Service pages; linked from the landing footer and the register form. |

## Calendar availability: separate days and whole-day reopen, added 2026-11-06

| Route | Method | Capability (server) | Notes |
| --- | --- | --- | --- |
| `/api/services/service-tickets/{id}/timeline/` | GET | ticket access (`CanAccessServiceTickets`: the job's client, its lead/crew technicians, office roles with a ticket, documents, after-sales, dispatch or tracking capability); a ticket the caller cannot see is 404; an inventory-only admin gets 403 (2026-12-02) | One job's full timeline, newest first (`services/ticket_timeline.py`): request, every status change (no 10-row page limit), progress reports, inspection report, reschedule request, handover. Money (quotations, deposit/schedule payments, purchase record, fully paid): the client and office roles with `documents.view`/`documents.manage`; technicians never. Clients see only quotations the office sent (no drafts), deposit/schedule payments as date, method and amount, and the confirmed purchase record plus "fully paid" (no individual sale payments). Staff names, references, notes and void reasons, and voided entries, never reach clients or technicians. Equipment (reservations, issues, returns, return requests): technicians and office roles with an inventory capability. Refused arrival attempts: office roles, and technicians for their own attempts. After-sales cases: office roles with an after-sales capability; maintenance plan: those and the client. A failing source is logged and skipped. |
| `/api/progress/ticket-progress/` | GET, POST | read: admins, the job's lead and crew, the job's client; create: admins (`services.tickets.manage`) and the assigned lead or crew (`technician.jobs.view`); clients never create (unchanged) | Progress reports on long jobs. GET accepts `?ticket=<id>`. POST (multipart) takes `ticket`, optional `percent_complete` (0–100), `comment` (a note or a percent is required), optional `work_date` and up to 10 `photo_files` (JPG/PNG/WebP, 10 MB each, stored like other job proof photos). Ticket access is checked before validation. Technicians can report only while the job is Arrived on Site, In Progress or On Hold; admins can add a note at any time. Each report notifies the client. Records stay append-only (no edit or delete). |
| `/api/admin/calendar/` | GET | supervisor dispatch capabilities (unchanged) | Each ticket event now has `work_days` (`[{date, day, of}]` inside the range; weekends, days off and holidays skipped), and jobs that started before the range but are still running in it are included. `date` stays the start date. |
| `/api/admin/calendar/closures/` | POST | supervisor dispatch capabilities (unchanged) | New optional `dates` list (1 to 93 `YYYY-MM-DD` dates, any spacing) instead of `start_date`/`end_date`; all dates are changed in one transaction. Same rules: no past dates, a reason of at least 3 characters to close or limit, at most 255 characters. New `time_slot: "any"`, allowed only with `action: "reopen"`, reopens every closed or limited part of the chosen dates. Used by the calendar's **Quick change** card and **Select days** mode. |

## Excel import and export, added 2026-11-23 (`/api/data-exchange/<dataset>/...`)

Datasets: `inventory`, `services`, `clients` (old service records follow). Every route is admin-workspace only (admin, superadmin); technicians and clients get 403. Rules live in `backend/api/data_exchange/` (`engine.py`, `workbook.py`, one module per dataset). UI: **Export to Excel** / **Import from Excel** on `/admin/inventory` (`frontend/src/components/shared/ExcelImportExport.jsx`, client `frontend/src/api/dataExchange.js`); `frontend/src/rbac.js` gating reuses the existing inventory capability lists.

| Route | Method | Capability (server) | Notes |
| --- | --- | --- | --- |
| `/api/data-exchange/inventory/export/` | GET | `inventory.view` or `inventory.manage` | `.xlsx` download: a "Data" sheet (one row per item, grey reference columns, a `Row version` per row) and a "Read me" sheet. Text cells are stored as text, never formulas. |
| `/api/data-exchange/inventory/preview/` | POST (multipart `file`) | `inventory.manage` | Dry run, writes nothing. Returns `counts` (create/update/unchanged/conflict/error), `rows` (changes, errors, warnings), `file_hash`, `needs_reason`, `can_apply`. Refused with 400: non-`.xlsx`, over 5 MB, macros, over 60 MB uncompressed or 200 zip entries, no "Data" sheet, missing required columns, over 5,000 rows. Formula cells are row errors. |
| `/api/data-exchange/inventory/apply/` | POST (multipart `file`, `file_hash`, `reason`) | `inventory.manage` | Saves only the exact previewed file (`file_hash` must match), only when the preview has no errors or conflicts, in one transaction (all rows or none); 409 with `preview` otherwise. Item details go through `InventoryItemSerializer`; a changed "Quantity on hand" becomes an `adjustment` ledger movement with notes `Excel import: <reason>` and reference `XLSX-<hash>` (reason required); new items get the usual opening balance; an unknown category name creates the category. Never deletes; unknown IDs are errors; an existing SKU on a new row is an error; a record changed since export is a conflict. Writes one Activity Log entry (category `inventory`). |
| `/api/data-exchange/<unknown>/...` | any | admin workspace | 404 |
| `/api/data-exchange/services/export/` | GET | `services.catalog.view` or `services.catalog.manage` | Service catalog `.xlsx`. Checklist steps, tools and inspection checks are reference-only columns. UI: `/admin/services`. |
| `/api/data-exchange/services/{preview,apply}/` | POST | `services.catalog.manage` | Same preview/apply rules. Rows are checked and saved by `ServiceTypeSerializer` (unique name, duration > 0, cost/deposit rules, active maintenance-visit service looked up by name). Activity Log category `settings`. |
| `/api/data-exchange/clients/export/` | GET | `users.directory.view` (or superadmin) | Client accounts `.xlsx` (no passwords, roles or balances). UI: `/admin/user-management`. |
| `/api/data-exchange/clients/{preview,apply}/` | POST | **superadmin only** (the same as creating or editing a client) | A new client gets role `client`, status active, `email_verified=True`, an unusable password and no email; the client sets a password with **Forgot password**. Email is unique across all accounts (including pending emails) and cannot be changed for an existing client by import. Mobile number must be 09 plus 9 digits; names and an existing mobile number cannot be blanked. Activity Log category `users`. |
