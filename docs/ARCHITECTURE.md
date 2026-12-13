# LWMS architecture

The API uses a layered FastAPI design: routers handle transport concerns, SQLAlchemy models own persistence, Pydantic schemas validate requests, and `dependencies.py` provides JWT identity and role checks. API paths are versioned under `/api/v1`.

## Roles

`coordinator` is the Workshops & Labs controller and administers operational accounts, facility resources, and schedules. `store_controller` administers stores, assigns store managers, and reviews stock entries and requests routed to the controller. The Dean can create either controller type, give one account both roles, or remove either role while retaining the other. The Dean also decides project requests. A `lecturer` can publish, update, and delete their own class schedule on the facility calendar. Maintainers progress maintenance work. Teaching schedules use named classes or groups.

Existing coordinators receive the Materials Store role once during the upgrade to preserve their current access. The Dean can remove it from the controller account at any time. New accounts receive the roles selected at creation.

## Materials store

Stores have their own assignments, stock, and request workflow. Accounts are shared across modules, so an account can hold both the facility assistant and store manager roles. Manage the roles under People & Facilities, then assign the account to each store under Materials store.

Once a store manager accepts handover, they can enter new materials and deliveries under Stock. Submissions stay unavailable until a Materials Store controller or system administrator approves them under Approvals. Reviewers cannot approve their own entries. A rejection records the reason in store history, and an approval records a stock receipt.

The Dean uploads a signature and seal under Materials store → Requests. Each consumable request approved by the Dean keeps the image version used at approval. Requesters can track the approved request by reference and print or save the form as a PDF with both images. Requests authorized without the uploaded marks retain spaces for a physical signature and seal.

For a consumable request, the requester can upload a signature when submitting, the assigned chair can upload one when confirming, and the store manager can upload one when issuing materials. These uploads are optional and apply only to that request. The tracking form includes the signatures recorded so far and shows a handwritten signature line for each missing image.

Chairs and store managers can save or replace their personal signature in the Requests area. An image uploaded during confirmation or issuance is also saved for reuse. Staff can uncheck the saved signature for a request. Each signed request stores the image used at that step, so replacing the personal signature has no effect on previous forms.

New request views show staff only their own signature images and, for the Dean, their own seal. In Previous requests, View form opens a read-only preview using the names and marks recorded on that request, as on the printed version. Saved attachments have a separate viewer. The store manager reviews the request and issues materials in one step, with an optional signature and signed form attachment.

Materials Store opens on Report for roles with report access. The live connection uses the signed-in user's role and store assignments to count new requests and stock approvals. Badges appear in the sidebar and on the relevant tabs.

One authenticated workspace WebSocket carries store changes and role-scoped changes for Equipment, Maintenance, and Schedule. Equipment and Maintenance badges count work that needs the signed-in user's attention. Schedules update in place when bookings change or their current scheduling state changes. The client periodically refreshes through HTTP while the socket is unavailable.

Reports separate current balances, movement totals, and transaction history. The material and store filters apply to all three views. Week, month, year, and custom dates filter transactions in Addis Ababa time. Current stock remains a live balance. Views show 25 rows per page, and transaction history is paginated by the API.

## Core API resources

`/auth`, `/users`, `/facilities`, `/equipment`, `/maintenance`, `/projects`, `/schedules`, `/requests`, `/announcements`, and `/dashboard` provide the operational surface. List endpoints return a consistent `data` + `meta` envelope and accept `skip`, `limit`, and where applicable `search`.

## Development

PostgreSQL is the production target. SQLite is deliberately supported for local evaluation. Run migrations with `alembic upgrade head`, seed with `python -m app.seed`, then serve with `uvicorn app.main:app --reload`.
