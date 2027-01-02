# Workspace Core

Run a local desk for an organization or a personal web desk with outbound workers. The two deployments share code. Keep their data, sign-ins, machines and network access separate. The web deployment is for one owner.

## Local on macOS

Use Python 3.11+ with SQLite FTS5. Run `sh install.sh local` from this directory. If an employer manages Python, use its approved environment or offline wheel mirror.

- Open `Bàn làm việc.command` for personal work. Default data lives in `~/.local/share/workspace-core`. A private launcher can set absolute `WORKSPACE_DATA` and `WORKSPACE_RUNS` paths. Markdown profiles and notes stay under the data root.
- Run `./"Công việc.command" example` to create a disabled company profile. Replace example with a separate lowercase slug per organization. Configure `~/.config/workspace-hub/example/settings.json`, select only approved Kiro or Claude models, and supply `network_check`, an approved HTTPS URL resolving to a private IP and returning 2xx without credentials. Use the profile's `cli/` as HOME for sign-in. Confirm the account and set `enabled` to true, then reopen. Projects map slugs to local Git checkouts in the profile's `projects.json`.
- The company desk binds to loopback. The network probe checks reachability before CLI use. It cannot enforce the provider's network egress or distinguish shared keychains. Use OS accounts and network policy for isolation. No automatic fallback to external providers, personal drafts, phone proxy or web queue.
- Local verified tickets use [Agent Fleet](https://github.com/Agent-Fundamental/agent-fleet), [LoopKit](https://github.com/Agent-Fundamental/loopkit) 1.5.0 and [AI Delivery Bible](https://github.com/Agent-Fundamental/ai-delivery-bible) checks. Install those in the selected Python environment with the approved CLIs. Run `fleet doctor --strict`. Personal tickets use Codex and agy. Select `pro` or `plus` under the personal profile for per-ticket budgets. Reviewed changes require explicit approval. [chist](https://github.com/Agent-Fundamental/chist) handles personal handoffs.

## Personal Web

1. Run `sh install.sh keys` on a trusted personal machine. Store the three private keys in a password manager. Upload only the variables from the new `hashes.env` to the service. Omit an unused worker hash to disable that destination. Keep the owner key in the browser login flow only.
2. Deploy this repository's Dockerfile to one Railway service with one replica, a generated HTTPS domain and a persistent volume at `/data`. Use `WORKSPACE_ORIGIN=https://desk.example.org` for a custom hostname, without a trailing slash. Railway's generated public domain is the default. A VPS can run the same image with a private persistent volume and a TLS proxy that sets Host and overwrites X-Forwarded-Proto with https. Expose only the proxy.
3. Check `/health` and log in. Sessions expire after 12 hours or restart. The volume holds jobs, output, approved notes, drafts and images. Back up the stopped volume before upgrades. Keep sensitive data out of the queue. There is no automatic sync from Local.
4. On a personal Linux PC or WSL2, install and sign in to Codex or agy as a dedicated unprivileged user. On a dedicated Linux VM, use Claude CLI. From this checkout, run `sh install.sh pc` or `sh install.sh hub` and enter the origin and matching worker key. The installer polls once and can execute the first queued job. Keep `python3 worker.py pc` or `python3 worker.py hub` running while available. Each worker requires Python 3.11+ and its CLI. No inbound port or VPN required.
5. Start with a short scratch task. PC project mappings under `~/.config/workspace-worker/pc.json` may point at trusted personal checkouts. Edit the models mapping by agent id (codex, gemini, claude) and restart the worker. Never point at employer data. Worker copies remain on that machine in `~/.local/share/workspace-worker`. Review them there. No branch push, merge or deployment is triggered by a job.

Workers poll over HTTPS. Jobs may be scheduled up to 30 days ahead. Each claim reserves the configured duration against `WORKSPACE_DAILY_MINUTES` (default 120, UTC). This is a runtime budget. Usage and dollar amounts are shown only when reported. A missing heartbeat for 90 seconds marks a job lost. Check the machine before retrying. A stop request needs worker acknowledgement. Only selected approved notes are copied at enqueue time. Revoking a note does not retract a queued copy.

For the experimental CC Hub API bridge, run `sh install.sh hub-api-start` on a trusted host only after confirming API compatibility, a private VM and permission to use a separate API token. The bridge opens a session at cc.khoindq.com and sends the prompt there. Its API token stays on the bridge host. Use one worker per destination. To revoke, remove its hash and restart Web. To rotate, generate fresh keys and replace only the affected hash and its private worker configuration.

### Conversations in Work

Start by typing a question. Enter sends and Shift+Enter adds a line. Open the route below the message to change the device, project, agent or time limit for a new conversation.

| Message | Result |
| --- | --- |
| `break ra task` or `/break` | Ask the agent for numbered ideas. Select one to edit it. In a new chat add the topic after `/break`. |
| `/task 2`, `/task <description>` or `triển luôn` | Prepare an editable task. With several suggestions, pick one first. Review the wording and choose **Run task** to send it. |
| `review kết quả` or `/review` | Open details of the latest completed task with output, including a GitHub PR link if present. |
| `lưu insight này lại` or `/note` | Open the last answer as an editable Inventory proposal. Submit and approve separately. |
| `viết thành bài blog theo giọng tao` or `/write <topic>` | Ask for a Markdown article. Stay in this chat to open the result as an unsaved draft in Writing. |
| `/draft` | Open the last answer directly in Writing without another run. Save edits and review the manuscript before creating a blog PR. |

Questions, plans, article generation and confirmed tasks each queue a separate run on the same device, agent and project. Each run reserves minutes on claim. Discussion, planning and writing instruct the agent to avoid actions. Worker permissions are unchanged. Recent completed exchanges fit into the remaining 4,000-character prompt budget. Turns with attached Inventory notes are skipped. Project copies start fresh. The worker does not continue edits in a previous copy.

On a PC route, **Profile** opts into excerpts from the synced personal Library. The tab remembers this choice for that Library revision. A keyword match selects profile text and up to two related notes, at most 1,100 characters total. Web stores these excerpts with the job and sends them to the PC agent. Turning Profile off or changing revisions excludes prior personalized turns from subsequent prompts. Existing jobs and output remain. This setting does not grant Dot access or send Library excerpts to CC Hub.

Work shows up to 50 recent turns with active work first. An open conversation also keeps its latest turn and the last completed exchange eligible for planning. Reviewing means a completed task has output to check. Completion does not establish that a PR merged.

### Optional Google sign-in for Personal Web

Create a dedicated Web application client in Google Auth Platform. Register the exact public HTTPS origin followed by `/auth/google/callback` as its redirect URI. Set these variables on the Web service only.

- `WORKSPACE_GOOGLE_CLIENT_ID` - the new web client ID
- `WORKSPACE_GOOGLE_CLIENT_SECRET` - its private secret
- `WORKSPACE_GOOGLE_OWNER_EMAIL` - one exact Gmail address allowed to sign in

Google sign-in requests only `openid email`. The server checks the signed Google identity, verified address and one-time browser challenge. A login attempt expires after five minutes. Both login methods start the same 12-hour owner session. Keep the owner key for recovery. Remove all three variables to disable Google sign-in. Changing these variables and restarting Web ends owner sessions and leaves persistent Dot pairing intact.

### Railway configuration

The [Railway IaC file](.railway/railway.ts) manages the `workspace-web` service and its 5 GB volume in Singapore. Set secrets and the HTTPS domain in Railway. Before adopting this file for an existing deployment, match the project, service, volume name, size and region to that deployment. Back up the volume first.

From the repository root, install the authoring SDK with `npm install --no-save --no-package-lock --ignore-scripts railway@3.26.0`. Use the Railway CLI to link the intended project and environment.

1. Before deploying a revision that removes `railway.toml`, run `railway config migrate status` in each affected environment. If it lists `workspace-web` as reading Config as Code, including an auto-detected file, run [cutover](https://docs.railway.com/infrastructure-as-code#cutover) with `railway config migrate cutover --service workspace-web`. Check status again and proceed only when the service no longer reads Config as Code. Keep the local snapshot for `railway config migrate undo`. For an auto-detected file, restoring the old configuration also requires setting the file path in the dashboard.
2. Run `railway config plan` and inspect the changes before `railway config apply`. Stop if the plan would detach, replace or shrink the volume.
3. Deploy the Dockerfile separately and check `/health`. Confirm the service still mounts the original volume at `/data`.

## Pair a Dot with Personal Web

1. Ask Dot to open your Web origin followed by `/dot` in a separate cloud browser and return the code. Never share owner or worker keys. A code lasts five minutes.
2. In your own browser, open Work > New chat > Settings. Choose a project and optionally select up to three approved notes for a short pairing. Open Connect Dot, enter the code and confirm the scope. Start with scratch and no notes. Only pair a browser you trust.
3. Ask Dot to refresh. It can use the page or the [WebMCP tools](https://developers.openai.com/blog/webmcp-with-dots) where supported. `list_jobs` shows project activity, worker availability and the account's daily minutes. Other jobs' prompts and outputs stay private. `read_context` returns selected notes for a short pairing or the file names shared with a persistent one. Pass a listed name as `file` to read that file. There is no automatic history or profile sync.
4. The default is read-only for 30 minutes. Select **Review each job** for `propose_job`. Review the exact prompt, target and minutes in Work. Only one proposal may wait at a time and it expires after 30 minutes. Short access allows eight proposals and ends on restart or retirement of a selected note.
5. For a trusted browser, select **30 days**. The same browser cookie keeps access across restarts until the fixed expiry. No notes are shared at pairing time. Work asks you to confirm requests without a daily count limit. Jobs still use the shared daily minutes budget. **Auto-approve** enables `run_job` for the chosen PC agent, project and minutes cap (1-10). Any prompt in that scope can run without further review. Use a disposable project. Dot can read its latest eight jobs including output and usage. If the connection drops, check Jobs before sending again.
6. Use **Revoke access** in Work to disconnect. One browser can be paired at a time. If its cookies are cleared, revoke before pairing again. Changing the Web origin or configured key hashes invalidates persistent access. Approved jobs remain in the queue. Stop them separately in Work. Revocation cannot recall data already read. PC jobs can wait offline. Claude requires an online Hub worker and individual approval.

Use **Work > Connect Dot > Library for Dot** to share the current synced profile and notes with one persistent pairing. Check the file names before confirming. The recipient can fetch each file on demand and may include text in a job. Web never appends the files to Dot jobs. Repeat after a sync to share a new snapshot. **Stop sharing** blocks future reads while keeping the pairing. Previously read copies may remain with the recipient. Reload an already open Dot browser tab once after upgrading to get the new tools. The Refresh button only polls for status.

Existing 30-day pairings keep their eight requests per UTC day until the owner selects **Work > Connect Dot > Remove request limit**. Reload any Dot page opened before the upgrade once to enable submissions. The cookie, expiry, job history and approved scope stay the same. `list_jobs` returns `remaining: null` when the count limit is off. Pairing clients must explicitly pass `uncapped: true` to request this mode.

Unconfirmed submissions keep a retry ID and a digest of the request in browser storage. A retry with a saved ID only checks whether the job was accepted. With storage disabled or full, IDs may only survive in the same tab until reload. Check Jobs before resending an uncertain request. Replaying an older ID confirms submission without disclosing results outside the latest eight jobs.

## Update a paired PC

Stop the previous worker when idle. Keep the new checkout in a stable location in your WSL home. Run `sh install.sh pc-update` with Python 3.11+, Git and Windows interop available. It reuses the existing PC key and model choices, registers the public Workspace Core project, enables a minimized shortcut for this Windows user at sign-in and starts the worker in the current terminal. The shortcut needs the same WSL distribution and CLI paths. It does not start before sign-in or keep a sleeping PC awake. Stop with Ctrl+C. Disable future launches with `python3 setup_pc.py --startup off`.

With Codex installed, look for `Codex file check: PASS` during the update. This reads a temporary file under the worker's permissions without calling a model. If it fails, check the Linux CLI installation in WSL before sending project jobs. Keep the sandbox enabled.

For manual startup, run `python3 setup_pc.py --add workspace`, then `python3 worker.py pc`. Add any of `fleet loopkit bible chist` after `--add` as needed. For your own trusted personal checkout, fetch origin/main once and use `python3 setup_pc.py --project example=/absolute/path`. Restart after changing project or model settings.

Before each project job, the PC worker fetches the configured branch from origin into a worker-specific ref. Managed Workspace Core installations using the old bootstrap branch now follow main. Custom checkouts keep their existing remote-tracking refs. The worker copies the fetched revision and leaves the working tree and local commits alone. Successful results end with `Snapshot` and the short commit ID. Scratch and Hub jobs skip Git.

Fetch runs inside the job time limit. For private projects, use a noninteractive Git credential helper or SSH agent on the PC. The worker disables askpass prompts, clears repository path overrides like `GIT_DIR` and preserves transport restrictions. Use a checkout with all required files. Snapshot reads cannot download missing objects from partial clones. A failed refresh stops the job before model use and the reserved minutes still count. Review project contents before granting automatic access to future revisions. File filters cannot detect every secret.

Updating a project does not upgrade the worker program. To upgrade an already configured WSL worker, stop it while idle and run `python3 setup_pc.py --startup on && python3 worker.py pc` from the new worker checkout.

PC Codex jobs use the installed [worker instructions](pc-worker.md) in place of the interactive CLI instructions. Keep this file beside `runner.py`. The worker passes its settings directly, including medium reasoning, disabled hooks, apps, plugins and delegation, and compaction at 150,000 tokens. It keeps the project guidance, restricted filesystem and network policy. The PC model comes from `pc.json` or the CLI default. No personal profile copy is required. The local desk retains its own profile selection.

For a dedicated CC Hub VM, sign in to Claude there and run `sh install.sh hub-start` inside a terminal or tmux session. Enter only the HTTPS origin and the separate Hub worker key when prompted. Leave it running. Verify the Hub target shows Claude online and try a scratch job. VM mode is text only. Do not run the API bridge at the same time.

Update Web and workers independently. New workers report input, output and cache details on completion when supported by both ends. Cached tokens are part of input. Older jobs retain their original totals. CLI usage is not a billing estimate.

## Personal Library

An owner can update Profile and Notes together on Web. Use the same signed-in session and headers as the Web app. POST `{"action":"snapshot"}` to `/api/library` to compare the current `revision` and exact Markdown files with LF line endings. Review the files locally and submit the full selection of one profile and one to seven notes to the same endpoint.

```json
{"action":"sync","revision":0,"files":{"profile.md":"# Profile\nPreferences","knowledge/writing.md":"# Writing\nStyle"}}
```

Send only reviewed personal Markdown with a heading and body, up to 4,000 characters per file. The first sync sets the names listed in `filenames`. Updates require the same names and the last confirmed revision. A 409 means stop and compare before retrying. File-based Web libraries take precedence. They reject both snapshot and sync with 409. View them through Library or POST `{}`, then manage the originals on disk. Reload the page to see changes. Sync leaves Inventory, drafts, Dot permissions and job context alone.

## Blog and verification

From Inventory, import a personal Markdown file (UTF-8, up to 64 KB). Review and trim it locally before submitting up to 2,000 characters. A profile.md, fleet.md or SKILL.md preselects the corresponding category. Review the scope and approve separately. A finished job can also propose a note. Use Start draft on a current approved item to copy it into a personal draft, or download Markdown. No folder sync or automatic publishing. Keep company material and credentials out of Web.

Writing and local drafts work without GitHub. The optional editorial integration expects a private repository on main with the supported content/posts Markdown layout. Set `WORKSPACE_BLOG_REPO` to owner/repository and optionally `WORKSPACE_BLOG_URL` to an HTTPS origin. Use GitHub CLI authentication locally or a repository-scoped GH_TOKEN on Web. Review the exact manuscript before submitting a draft PR. Preview builds may be public.

Run `python -m pip install -r requirements.txt pytest httpx`, `python -m pytest ci -q`, `python ci/check_contracts.py` and, with WORKSPACE_ORIGIN set, `python ci/check_runtime.py`. Tests use a temporary store, fake keys and simulated provider replies. No cloud account required.

MIT. See [LICENSE](LICENSE).

Office preview is available from Library in personal Web and personal Local. Company Local is excluded. It opens a separate,
sandboxed tab for local DOCX, XLSX and PPTX files up to 25 MB. Files never upload;
the preview cannot access the authenticated app or make network requests. Rendering
fidelity depends on the document. This is a limited compatibility trial for common,
unencrypted, non-ZIP64 packages with conventional part paths: `[Content_Types].xml`
and `word/document.xml`, `xl/workbook.xml`, or `ppt/presentation.xml` matching the
filename extension. Packages using custom main-part paths, ZIP64 or encryption
are rejected. The trial does not provide full OOXML compatibility.
Docker installs the checksum-pinned @p10node/office-engine 0.24.0 bundle at build
time. For Local, run `python install_office.py` once, then restart Workspace before opening the preview.
Rerun the installer after updating preview sources.
An offline install accepts the verified package archive as its first argument.
The bundle and its license notices are stored under `web/office/`; the large
bundle is excluded from Git. No editing or document persistence is provided.
