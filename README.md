# Contrack

Operational web app for JP/VN ticket flow, logtime, and pull request management.

## Stack

- Backend: FastAPI
- Frontend: Vue 3 + TypeScript
- DB: PostgreSQL
- Session/cache: Redis
- Deploy: Docker Compose

## Included flows

- First-run admin setup flow
- User settings and system settings
- JP to VN sync workflow
- Managed ticket detail and ticket links, with server pagination and JP ID filtering in All/Following (10 rows by default). A search with no Following results switches to All when matching tickets exist there.
- Logtime grid with per-ticket Hide/Show: hidden groups show a dimmed story row, with child tasks and edit controls collapsed. Visibility is remembered per account in the current browser; entered hours, totals and saving are preserved.
- Pull request creation flow; Verify PR shows an existing PR for the same source/base branches in PR Result, preferring open PRs over the latest closed/merged PR

## Workspace navigation

- **Work:** Ticket Detail, Sync Ticket, Logtime, Notes, Audit Logs
- **Development:** Create PR, Fix EOL, Build Source
- **Documents:** Confluence Preview, Translate Docs
- **ConTrack Rebuild:** direct menu entry for rebuilding environments
- **Daily Report:** direct menu entry for preparing and presenting daily reports

The header keeps the version selector and account controls separate from the tools. On smaller screens, open **Menu** to see the available groups.

Administrators can grant tool access per role in **Settings → Admin Settings**. The menu and route guard use the same permission keys; empty groups are hidden. Tools that require Redmine keys or the local Node server only appear when those prerequisites are met.

## Module architecture

Daily Report is available directly from the **Daily Report** menu for every signed-in role. Readers open `/daily-report/published` to view finalized reports across authors in VI/JP. Admins, **PM**, **PA**, and roles granted **Daily Report (edit)** (`daily_report`) can prepare their own reports at `/daily-report`, import Excel, manage PM follow-ups and finalize snapshots. The backend creates `pm`/`pa` at startup and ensures they retain full Daily Report access while preserving other assigned permissions. Drafts and PM notes remain private to the author. See [Daily Report setup, workflow and verification](docs/daily-report-vi.md), including the optional server-side Codex CLI Docker override.

Mark a date as **Báo cáo tuần / 週次報告** next to the report date to compare progress against the most recent earlier finalized weekly checkpoint. Daily reports between the two weeks are skipped for that comparison; the report table and presentation format stay the same. Existing finalized dates can be marked as checkpoints without changing their frozen data.

Backend:

- `app/modules/auth`
- `app/modules/users`
- `app/modules/settings`
- `app/modules/tickets`
- `app/modules/logtime`
- `app/modules/pull_requests`
- `app/modules/redmine`
- `app/modules/github`

Frontend:

- `src/modules/auth`
- `src/modules/layout`
- `src/modules/settings`
- `src/modules/tickets`
- `src/modules/logtime`
- `src/modules/pull_requests`
- `src/shared`

## Run with Docker

```bash
docker compose up -d

``` Dành cho sửa code build lại
docker compose up -d --build
```

The backend image builds the frontend and local-server release artifacts inside Docker, then copies them into the Python runtime image. A clean Linux server does not need a pre-existing `build_output` directory before running Docker Compose.

Redmine MCP runs alongside CT Tool via the optional `mcp` Compose profile. See [Redmine MCP deployment](redmine-mcp/DEPLOY.md) for configuration and startup.

The **ConTrack Rebuild** menu opens the page that imports a customer environment ZIP produced by a separate collection tool. Select a WAR and database baseline, import the ZIP, switch versions, then preview, build, validate and activate a sample database. Server/Database/Repository collection is outside this tool's workflow. See [customer ZIP and sample database workflow](docs/contrack-customer-zip-samples-vi.md).

For the Linux version-deployment actions, enable deployment once with `deploy/contrack-environments/start-version-switch.sh`. It saves the selected paths and Compose override in the project's git-ignored `.env`, so normal Compose rebuilds retain configuration and history mounts. See [persistent switch deployment](docs/contrack-version-switch.md#giữ-cấu-hình-qua-các-lần-cập-nhật-code). Explicit `-f`/`--env-file` or exported Compose variables can override that selection.

Services:

- Frontend: `http://localhost:8888`
- Backend API: `http://localhost:8009/api`
- OpenXML API: `http://localhost:5000`

## Run locally

Backend:

```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8009
```

Frontend:

```bash
cd frontend
corepack pnpm install
corepack pnpm dev
```

Node processing server for Build Source, Fix EOL, and document translation orchestration:

```bash
corepack pnpm local-server
```

Default local ports:

- PostgreSQL: `5439`
- Frontend: `8888`
- Backend API: `8009`
- OpenXML API: `5000`
- Node processing server: `3219`

## Box authentication in Build Source

Opening Build Source checks Box with `GET /api/box/status`. The backend obtains a valid access token, refreshes it when expired or within two minutes of expiry, and verifies it with Box `/users/me`. Auto upload is checked only after this verification succeeds. Status responses are not cached.

Checking **Auto upload to Box** explicitly calls `POST /api/box/authenticate` to obtain and verify a fresh token. If Box authorization has expired or been revoked, the checkbox stays clear and OAuth opens to reconnect. Closing or failing OAuth leaves it unchecked. Unchecking auto upload does not revoke the Box account connection.

An invalid/missing refresh token or a rejected refreshed access token clears unusable credentials and sets `authorization_required: true`. Temporary network/provider errors leave auto upload unchecked but retain refresh credentials for a later retry. Rotating refresh tokens are protected by a database row lock for concurrent uploads. Upload access also verifies the token before passing it to the local Node server. Box has Ready/Not ready and upload results, with no Pending state.

Deploy the backend and frontend together and update the local Node package to **1.4.5** or later for Box HTTP 401 propagation.

## Document Translation

Translate Docs supports `.txt`, `.md`, `.docx`, `.xlsx`, and `.pptx`. Administrators select the shared **Document extraction method** in **Settings → Admin Settings** (`document_translation_file_processor`). The default is **OpenXML / Local**. Translate Docs displays this setting and applies it to health checks, extraction, and translation; per-user processor selections are no longer used. Other translation preferences remain per user.

- **FileHandler**: `filehandler/` imports and exports all five formats, preserving document structure through its translation tokens.
- **OpenXML / Local** (default): `openxml/` handles Office documents; Node reads and writes TXT/Markdown locally.
- `local-server/` calls the selected processor, prompts Codex CLI, and writes the translated file on the user's machine using the existing translated filename and collision handling. FileHandler receives the same source snapshot for import and export. Processor errors do not trigger a fallback to another processor.

Node endpoints:

- `GET /document-translation/health`
- `POST /document-translation/sheets`
- `POST /document-translation/extract`
- `POST /document-translation/translate`
- `GET /document-translation/jobs/{job_id}`
- `POST /document-translation/jobs/{job_id}/cancel`

Frontend route: `/document-translation` (**Documents → Translate Docs**). The UI translates all visible sheets in `.xlsx` files; there is no sheet selection flow.

Codex CLI must be installed and logged in on the machine running Node. FileHandler defaults to `http://<current-web-host>:5001` in the web UI; override this with `window.CONTRACK_CONFIG.fileHandlerBase` in `config.js`, then `VITE_FILEHANDLER_BASE` at build time. For direct Node requests without a URL, `CONTRACK_FILEHANDLER_BASE_URL` takes precedence over `http://127.0.0.1:5001`. OpenXML keeps port 5000 and its existing `openXmlBase`, `VITE_OPENXML_BASE`, and `CONTRACK_OPENXML_BASE_URL` settings.

Health, discovery, extraction, and translation requests accept `file_processor` (`filehandler` or `openxml`, default `openxml`) and `filehandler_base_url`. The web UI sends the shared admin setting. Camel-case aliases `fileProcessor` and `fileHandlerBaseUrl` are also accepted. Health returns `file_processor`, `processor: { ok, base_url, message }`, `codex`, and `defaults`; overall readiness checks only the selected processor and Codex. Translation results include the processor, its URL, and FileHandler export `metadata` when applicable.

FileHandler routes `.txt`, `.md`, `.docx`, `.xlsx`, and `.pptx` to `/api/plaintext`, `/api/markdown`, `/api/word`, `/api/excel`, and `/api/powerpoint`, respectively. Import reads `{ texts, metadata, errors }`; export sends `file` and a `texts` JSON-array field and parses `multipart/mixed` as bytes, writing only the `<file>` attachment. Node preserves segment order and skipped segments; structured Markdown/Office prompts require preservation of all `ox:r`/`ox:k` tokens and escapes. TXT remains literal text. API error codes, indices, source lines, and partial-processing warnings appear in job logs. Empty imports stop with a no-text message. FileHandler requests use the selected timeout (health checks use 3 seconds), and canceling a job aborts active requests before output is written. Existing explicit output paths are not overwritten in FileHandler mode.

In FileHandler mode, `POST /document-translation/sheets` returns native Excel sheet objects (`sheetId`, `name`, `state`, `canImport`, etc.); `POST /document-translation/slides` returns PowerPoint slide objects (`slideId`, `title`, `hidden`, etc.). They map to `/api/excel/sheets` and `/api/powerpoint/slides`. Extraction and translation accept `sheetIds`/`sheet_ids` or `slideIds`/`slide_ids` as arrays of source ID strings: omit to process visible parts, pass `[]` to select nothing, or include hidden IDs explicitly. The same source snapshot and selection are sent for import and export. Excel imports include sheet-name translation units. OpenXML retains its sheet-name array and `sheets` selection contract. FileHandler extraction also returns `metadata`; passing `debug: true` reads the `units.json` attachment and returns `units` for source mapping. Translation accepts `debug` for import diagnostics and includes informational skips in job logs when enabled.

The translation UI shows FileHandler options per queued file: visible or individual sheets/slides for Excel/PowerPoint, source-location diagnostics, and a text preview for every supported format (including Markdown). Empty selections and failed discovery block starting; options stay locked while the queue runs. FileHandler sends all extracted text containing letters to the translator, including mixed-language text, instead of silently filtering by the selected source language's script. An unchanged model response or an export identical to the source fails without saving a misleading output file. Partial exports display a warning in both the result and completion message.

`docker compose up --build -d` includes FileHandler at port **5001**, with `GET /health` for readiness; OpenXML stays at **5000**. FileHandler uses the published `sdk:10.0-alpine` and `aspnet:10.0-alpine` images. Its `global.json` selects the latest installed stable .NET 10.0 SDK feature band (`latestFeature`), starting from 10.0.100. Debug tracing is disabled by default in Compose; it can be enabled through `DebugTrace__Enabled`. For a standalone development API on the same port, run `dotnet run --project filehandler/src/FileHandler.Api --no-launch-profile --urls http://127.0.0.1:5001` with a compatible .NET 10 SDK.

Deploy the backend and frontend together, then update and restart local Node **1.5.1**. The shared processor setting is initialized automatically and defaults to OpenXML / Local; the legacy per-user database column is retained but no longer read or written. The managed-ticket API now returns `{ items, total, limit, offset }` and accepts `scope`, `limit` (1–100), `offset`, and a JP ID prefix `q`.

Local Node **1.5.1** also fixes cloning directly beneath a Windows drive root (for example `C:\repo`): earlier versions called `mkdirSync('C:\\', { recursive: true })` on the existing parent, which Windows can reject with `EPERM`. Fix EOL and Build Source now reuse existing directories before attempting creation, reject empty/root clone and build paths, and preserve real permission errors.

Build Source waits for saved folders to load and locks Start Build throughout path validation, saving, and job creation. Each click uses a snapshot of its branch, folders, and targets so later form changes cannot alter a validated request. Preparation failures show the failing step and selected folders. These safeguards address reproduced duplicate requests and changing paths; the reported intermittent `EPERM` that disappears after F5 still needs a failing request or build log to confirm its cause.

Verification commands (use `npm.cmd` on Windows if PowerShell blocks `npm.ps1`):

```bash
npm run build
node --test local-server/tests/*.test.cjs frontend/tests/*.test.cjs
dotnet test filehandler/FileHandler.sln
docker compose config --quiet
docker compose build filehandler
```

Set `CT_FILEHANDLER_TEST_URL` to a running FileHandler base URL to include live TXT/Markdown round trips and the full Markdown translation pipeline. Pipeline tests use deterministic model responses and the real FileHandler API; they verify saved translations, formatting preservation, and rejection of unchanged output.

## Build web + local server

```bash
corepack pnpm build
```

This builds the Vite web app to `build_output/web` for the shared web server and writes the Node processing package to `build_output/local-server`.
It also writes an update bundle and manifest to `build_output/releases/local-server`:

- `latest.json`
- `contrack-local-server-{version}.bundle.json.gz`
- `contrack-local-server-{version}.zip`

Deploy `build_output/web` on the shared server, then edit `build_output/web/config.js` only if the Node processing server is not running on the user's local machine at port `3219`.
Run `build_output/local-server/start-local-server.bat` on the Windows machine that performs source builds and Working Tree EOL fixes.
The launcher binds to `127.0.0.1:3219` by default and keeps a visible console open while the Node server is running. Use `Ctrl+C` in that console to stop it.

`config.js` is loaded at runtime, so the shared web build does not need to be rebuilt when the Node processing URL changes:

```js
window.CONTRACK_CONFIG = {
  apiBase: "/api",
  nodeServerBase: "http://127.0.0.1:3219",
  openXmlBase: `http://${window.location.hostname || "127.0.0.1"}:5000`,
  fileHandlerBase: `http://${window.location.hostname || "127.0.0.1"}:5001`,
};
```

If the Node processing server is centralized on another Windows build machine, set `CONTRACK_LOCAL_SERVER_HOST=0.0.0.0`, change `nodeServerBase` to that host, and set `CONTRACK_ALLOWED_ORIGINS` on the Node server, for example `http://contrack-server:8888`.

## Local Node server update flow

The backend acts as the release server for the local Node processing server:

- `GET /api/local-server/releases/latest` returns the latest release manifest for authenticated users.
- `POST /api/local-server/releases/{version}/download-ticket` returns a short-lived signed download URL.
- `GET /api/local-server/releases/{version}/download?token=...` serves the update bundle after token validation.

The frontend compares the backend release with the local Node `/health` version and shows an update action when a newer bundle exists. When clicked, the local Node server downloads the signed bundle from the backend, verifies `sha256`, stages the files under `.updates`, then restarts through an updater script. Bump the root `package.json` `version` before building a new local Node release.
If the local Node server is offline, the header shows a Download action that fetches the latest `contrack-local-server-{version}.zip` package from the backend so the user can install or restart it manually.

Admin shortcut:

On Windows, `create-version.bat` shows the current version and the target version for each choice: `1` (patch), `2` (minor), or `3` (major). You can also enter an explicit version or press Enter to rebuild without changing the version.

```bat
create-version.bat patch
create-version.bat 0.2.0 --deploy
```

Linux/SSH shortcut:

```bash
chmod +x create-version.sh
./create-version.sh patch
./create-version.sh 0.2.0 --deploy
```

## Notes

- Redmine and GitHub integrations now run only through the real HTTP clients in `app/modules/redmine` and `app/modules/github`.
- There is no fallback mock path. Missing host, project, token, or API key now returns explicit errors from the API.
- Local backend config now reads PostgreSQL, Redis, and `MASTER_KEY` from `backend/.env`.
- When the database is empty, the login screen switches to initial admin setup instead of relying on a hard-coded seeded account.
- The settings screen includes integration status and per-service test connection actions so environment issues can be checked before using sync, logtime, or PR flows.
- The schema and docs remain in `docs/` and `sql/`.
- For switching an existing Linux Tomcat between a catalog WAR and a fresh PostgreSQL database from a baseline, see [ConTrack version switching](docs/contrack-version-switch.md). WAR-only deployment remains available as a separate mode.
- The app is organized by feature module so integration code, routers, and UI flows stay isolated by domain.
