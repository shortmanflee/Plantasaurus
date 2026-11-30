# Plantasaurus

Track the plants in your house and garden: what you have, where each one lives, how it has been moved and cared for, and how well it did, so you know what to buy again and where to put it.

## Concepts

| Term | Meaning |
| --- | --- |
| **Plant** | A "master" entry for a species or cultivar (e.g. *Monstera deliciosa*). Can be imported from [Open Plantbook](https://open.plantbook.io), including care ranges and an image. |
| **Instance** ("My plants") | One physical plant, or a group of identical ones, that you own. It belongs to a Plant and has a full history. |
| **Area → Spot → Position** | The location hierarchy, e.g. *Back Garden → Flowerbed → 3* or *Living Room → Windowsill → 1*. Areas are indoor, outdoor, greenhouse or covered. Spots record traits: aspect, sun exposure, near a window, heat source or draught, humidity, container, and soil. Positions are optional. |
| **Placement** | A period of time an instance spent in a spot or position. Placements are created and closed automatically when you move, transplant, retire or revive a plant. |
| **Event** | An append-only timeline entry. **Lifecycle** events (planted, moved, transplanted, repotted, died, removed, given away, revived, propagated) come from the instance actions and can't be deleted. **Care and observation** events (watered, fed, pruned, pest/disease, treated, flowered, fruited, harvested, note, photo) can be logged and removed freely. |
| **Assessment** | Ratings out of 5 (overall, health, vigour, flowering), plus "would you buy again?" and "is this a good location?". Each one is tied to the placement the plant was in at the time. |
| **Insights** | Per-plant survival rate, average lifespan, ratings and a buy-again verdict, broken down by spot, environment, aspect and sun exposure. Per-spot history shows what has grown there and how it did. |
| **Custom fields** | Admin-defined extra fields on plants, instances, areas and spots (text, number, yes/no, date, choice). |

## Running with Docker

```bash
cp .env.example .env        # optional; integrations can also be set up in the UI
docker compose up -d --build
```

Open http://localhost:8000 and create the first admin account. Data (the SQLite database and images) lives in the `plantasaurus-data` volume, mounted at `/data`.

### Open Plantbook

1. Sign up at https://open.plantbook.io.
2. Create API credentials (a client ID and secret).
3. In Plantasaurus, go to **Settings → Integrations → Open Plantbook** (admins only), enter them and click **Test & save**. The credentials are checked with Open Plantbook before they are saved.

You can set them in `.env` instead. Credentials saved in the UI take precedence:

```
PLANTASAURUS_OPB_CLIENT_ID=...
PLANTASAURUS_OPB_CLIENT_SECRET=...
```

Without credentials you can still add plants manually.

### Home Assistant devices

Spots can be linked to one **irrigation zone** and one **plant monitor** from Home Assistant, and areas to one **humidity monitor**. Every spot in an area shares the area's humidity monitor. Plantasaurus finds these devices by label:

1. In Home Assistant, add the label `Irrigation Zone` to each irrigation zone device, `plant` to each plant monitor device and `humidity` to each humidity sensor. You can change these names in Plantasaurus.
2. In Plantasaurus, go to **Settings → Integrations → Home Assistant**. Enter your HA URL and a long-lived access token (HA profile → Security). The token must belong to an administrator, because devices are read through HA's template API.
3. Edit a spot and pick its devices. The irrigation zone picker appears for non-indoor spots. A zone can water several spots, but each plant monitor can only belong to one spot. Edit an area to pick its humidity monitor. One sensor can cover several areas.

Plantasaurus re-checks HA every 15 minutes, and whenever you open a device picker or click **Check devices now**. If an assigned device has been deleted from HA, or has lost its label, the spot or area is flagged. The flag shows on the dashboard, on the Locations page (with a count in the menu) and on the spot itself, and Plantasaurus raises a Home Assistant notification too (you can turn this off). If HA can't be reached, nothing is flagged; the error is shown in Settings instead.

#### Tolerable conditions

Each spot's page shows the **tolerable conditions** for the plants living there: the temperature, soil moisture, soil EC and air humidity ranges that suit every one of them. Plantasaurus takes each plant's Open Plantbook care range and keeps the part where they all overlap: from the highest minimum to the lowest maximum. It shows which plants set each limit, and warns when the ranges don't overlap at all. Next to each range it shows the device that measures it: the spot's plant monitor for temperature, soil moisture and EC, and the area's humidity monitor for air humidity.

#### Home Assistant integration

The `plantasaurus` custom integration for Home Assistant (a separate project) polls Plantasaurus with an API token and creates devices for the server, your plants and each spot. Two endpoints serve it:

- `GET /api/v1/homeassistant/snapshot` returns everything it shows in one call: every area, every spot (with its occupants, linked devices, tolerable ranges and `last_events`: when each care event type was last logged on the plants now in it, since 0.3.0), every plant (with its care ranges, how many you have and where), and the current device issues. Archived spots are left out unless you add `include_archived=true`. `api_version` changes only when the payload changes in a breaking way.
- `POST /api/v1/spots/{id}/events` logs one care event (for example `watered`) for every active plant in a spot, such as from a "Log watered" button or when an irrigation zone finishes. A spot with no plants returns an empty list, so automations don't fail.

The snapshot includes a **server id** that stays the same for the life of the server. The integration uses it so the same server can't be added twice, and to build its device and entity ids. It is generated into `DATA_DIR/.server_id` on first start. It is not part of backups, and a restore doesn't change it. To move a server to a new data directory without HA seeing a new server, copy that file or set `PLANTASAURUS_SERVER_ID`. If you copy a data directory to set up a second server (for example, staging), delete `.server_id` from the copy first, or both servers will report the same id and Home Assistant will treat them as one. If the data directory isn't kept between restarts (for example, the database lives elsewhere), set `PLANTASAURUS_SERVER_ID`, or every restart will look like a new server.

### Configuration

All settings are environment variables with the `PLANTASAURUS_` prefix:

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATA_DIR` | `/data` (container) / `./data` | Database and media location |
| `SECRET_KEY` | generated into `DATA_DIR/.secret_key` | Signs session cookies |
| `SERVER_ID` | generated into `DATA_DIR/.server_id` | Stable id the Home Assistant integration identifies this server by |
| `OPB_CLIENT_ID`, `OPB_CLIENT_SECRET` | unset | Open Plantbook credentials (credentials saved in the UI take precedence) |
| `COOKIE_SECURE` | `false` | Set to `true` when served over HTTPS |
| `SESSION_MAX_AGE_DAYS` | `30` | Login session length |
| `INGRESS_MODE` | `false` | Trust Home Assistant ingress user headers (see below) |
| `HA_URL`, `HA_TOKEN` | unset | Home Assistant connection (settings saved in the UI take precedence) |
| `HA_SYNC_INTERVAL_SECONDS` | `900` | How often to check that assigned HA devices still exist (`0` disables) |
| `MCP_ENABLED` | `true` | Serve the MCP endpoint at `/mcp`. `false` removes it and locks the switch in Settings |

## Backup and restore

Admins can back up and restore everything under **Settings → Backups**.

- **Create backup** builds a zip with every plant, instance, location, placement, event, assessment, custom field and photo. The job runs in the background, and the backup appears in the table when it's ready. Download it from there. Zips are kept in `DATA_DIR/backups` until you delete them.
- **Restore** (from a backup in the table, or from an uploaded zip) **replaces** all plant data and photos with the backup's contents. Your current data is backed up automatically first, with the note "Automatic, before restore", so you can undo a restore.
- Users, API tokens and integration settings (including the Home Assistant token and Open Plantbook secret) are never put in a backup, and a restore doesn't change them. Events, assessments and photos are linked back to their users by username. If a username doesn't exist on the server you restore to, the link is cleared.
- You can restore a backup made by the same or an older version of Plantasaurus. Backups from a newer version are refused.

From a script, use an admin's API token:

```bash
H="Authorization: Bearer $TOKEN"
# Build a backup and wait for it (without wait=true it runs in the background; poll GET /backups/{id})
curl -X POST -H "$H" "http://localhost:8000/api/v1/backups?wait=true"
curl -H "$H" -OJ http://localhost:8000/api/v1/backups/1/download          # save the zip
curl -X POST -H "$H" http://localhost:8000/api/v1/backups/1/restore        # restore a backup on the server
curl -X POST -H "$H" -F file=@plantasaurus-backup.zip http://localhost:8000/api/v1/backups/restore  # restore an uploaded zip
```

Through the [MCP server](#mcp-server), an admin's assistant can use `create_backup`, `list_backups`, `get_backup`, `restore_backup` and `delete_backup`. `create_backup` waits until the zip is ready. Restores work by backup id, so nothing needs uploading. Downloading a zip, or restoring from a zip you have, is done in the UI or over the API.

## API

Everything the UI does goes through a REST API under `/api/v1`. It is documented at `/api/docs` (Swagger UI) and `/api/openapi.json`.

**Authentication** works in either of two ways:
- A session cookie, from `POST /api/v1/auth/login`.
- An API token: create one under **Settings → API tokens** and send `Authorization: Bearer pts_…`. Use this for Home Assistant, MCP, and scripts.

**Main resources:** `plants`, `areas`, `spots`, `positions`, `instances`, `events`, `assessments`, `media`, `custom-fields`, `users`, `tokens`. Each supports list, get, create, PATCH and delete.

**Instance actions** keep the placement history consistent:

```
POST /api/v1/instances                      # create (optionally placed)
POST /api/v1/instances/{id}/move
POST /api/v1/instances/{id}/transplant
POST /api/v1/instances/{id}/repot
POST /api/v1/instances/{id}/assess
POST /api/v1/instances/{id}/retire          # dead | removed | given_away (+ optional final assessment)
POST /api/v1/instances/{id}/revive
POST /api/v1/instances/{id}/propagate       # creates a child instance
GET  /api/v1/instances/{id}/timeline
GET  /api/v1/locations/tree
POST /api/v1/spots/{id}/events              # log a care event for every active plant in a spot
GET  /api/v1/plants/{id}/insights
GET  /api/v1/spots/{id}/insights
GET  /api/v1/insights/summary
POST /api/v1/backups                         # admin; starts a background job
GET  /api/v1/backups/{id}/download
POST /api/v1/backups/{id}/restore
POST /api/v1/backups/restore                 # multipart upload of a backup zip
GET  /api/v1/openplantbook/search?q=…
GET  /api/v1/homeassistant/status
PUT  /api/v1/homeassistant/config           # admin; tested before saving
POST /api/v1/homeassistant/sync
GET  /api/v1/homeassistant/devices?role=irrigation_zone|plant_monitor|humidity_monitor
GET  /api/v1/homeassistant/issues            # spots and areas whose assigned device is gone
GET  /api/v1/homeassistant/snapshot          # everything the HA integration shows, in one call
GET  /api/v1/mcp/status
PUT  /api/v1/mcp/config                     # admin; turn the MCP server on/off
POST /api/v1/plants/import-opb
```

Example:

```bash
curl -H "Authorization: Bearer $TOKEN" http://localhost:8000/api/v1/instances?status=active
```

## MCP server

Plantasaurus includes an [MCP](https://modelcontextprotocol.io) server (built with [FastMCP](https://gofastmcp.com)), so AI assistants can read and change your plant data. It has tools for every resource above (list, get, create, update, delete), the instance actions, timelines, insights, Open Plantbook import, photos (upload, and view so the assistant can see the image), backups (create, list, restore, delete; admins only), logging a care event for a whole spot, and Home Assistant device status and snapshot. The tools call the REST API, so the same validation and permissions apply: lifecycle events can't be deleted, and admin-only actions need an admin's token.

Create a token under **Settings → API tokens** first. Then connect in one of two ways.

**HTTP (built in).** The server runs at `/mcp` and accepts `Authorization: Bearer pts_…`:

```bash
claude mcp add --transport http plantasaurus http://localhost:8000/mcp \
  --header "Authorization: Bearer pts_…"
```

Admins can turn the server on and off under **Settings → Integrations → MCP server**. The change takes effect immediately, and connected assistants lose access straight away. The same panel shows the endpoint URL and a ready-made `claude mcp add` command. To remove the endpoint completely, whatever the setting says, set `PLANTASAURUS_MCP_ENABLED=false` and restart.

**stdio**, for clients that launch a local process. It connects to a running Plantasaurus over HTTP:

```json
{
  "mcpServers": {
    "plantasaurus": {
      "command": "uv",
      "args": ["--directory", "/path/to/Plantasaurus/backend", "run", "python", "-m", "app.mcp_server"],
      "env": { "PLANTASAURUS_URL": "http://localhost:8000", "PLANTASAURUS_TOKEN": "pts_…" }
    }
  }
}
```

Integration credentials (Open Plantbook, Home Assistant) can only be set in the UI. They are not exposed as tools, so secrets never pass through an assistant.

## Home Assistant ingress readiness

Some groundwork for the future Home Assistant add-on is already in place:
- The SPA is built with relative asset paths.
- The server injects `<base href>` and `window.__BASE_PATH__` from the `X-Ingress-Path` header, so the app works under `/api/hassio_ingress/<token>/`.
- With `PLANTASAURUS_INGRESS_MODE=true`, requests from the supervisor (172.30.32.2) carrying `X-Remote-User-Id` are signed in automatically, and users are created on first sight.

## Development

```
backend/    FastAPI + SQLAlchemy 2 + Alembic (Python 3.12, managed with uv)
frontend/   React 18 + Vite + TypeScript + Mantine + TanStack Query
```

### Dev container

The repo includes a [dev container](.devcontainer/) with Python 3.12, uv and Node 22, matching the production image. Open the folder in VS Code and choose **Reopen in Container** (or run `devcontainer up --workspace-folder .`). Backend and frontend dependencies install on creation, so you can go straight to:

```bash
cd backend && uv run pytest
cd frontend && npm run typecheck
```

`node_modules` and `.venv` are kept in Docker volumes, separate from any copies on the host. The database goes in `backend/data`. Ports 8000 (backend) and 5173 (Vite) are forwarded. Inside the container, add `--host 0.0.0.0` to the uvicorn command and `-- --host` to `npm run dev` from the sections below.

You can also use VS Code's **Run and Debug** view ([.vscode/launch.json](.vscode/launch.json)). Choose **Full stack** to start uvicorn (with reload), Vite and VS Code's integrated browser at http://localhost:5173. Press F5 to debug, with breakpoints in both the Python and the TypeScript code, or Ctrl+F5 to run without the debugger. If the browser opens before Vite is ready, reload the page. **Backend: pytest** and **Backend: pytest (current file)** run the tests under the debugger.

### Backend

```bash
cd backend
uv sync
uv run pytest
PLANTASAURUS_DATA_DIR=./data uv run uvicorn app.asgi:app --reload
```

Migrations run automatically on startup. After changing models, create a new migration:

```bash
uv run alembic revision --autogenerate -m "describe change"
```

### Frontend

```bash
cd frontend
npm install
npm run dev          # http://localhost:5173, proxies /api to :8000
```

The frontend's API types are generated from the backend's OpenAPI spec. After changing API schemas, regenerate them:

```bash
cd backend && uv run python scripts/export_openapi.py ../frontend/openapi.json
cd ../frontend && npm run gen:api
```
