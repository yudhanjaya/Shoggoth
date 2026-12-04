# Agent runtime

The Chat page is a front end for [Pi](https://pi.dev), a coding-agent runtime. A conversation can be plain question and answer, or an agent that works in a folder. Shoggoth delegates long-running work to jobs.

## Process model

```text
browser (index.html)
   │  POST /ui/cowork/cmd        commands: prompt, steer, abort, compact, set_thinking_level …
   │  POST /ui/cowork/answer     answers to approval questions
   │  GET  /ui/cowork/stream     server-sent events: everything Pi does
   ▼
shoggoth/agent.py ── one `pi --mode rpc` process per task (cwd = the task folder) ── shoggoth/pi/shoggoth-gate.js
   ▼
Shoggoth /api/v1 (proxy, recorded on the Server page) ──► engine ──► model
```

- **Transport.** Shoggoth and Pi communicate with JSON lines on standard input and standard output. Shoggoth forwards an allow-listed set of commands. Shoggoth keeps each task event log in memory so that the page can reconnect. After each run, Shoggoth replaces the log with one `get_messages` snapshot to keep replays short.
- **Persistence.** Pi stores the session file under `~/.local/share/shoggoth/cowork/sessions/<task>/`. The session file contains the transcript. When you reopen a task, Shoggoth starts Pi with `--continue`.
- **Provider configuration.** At each start, Shoggoth writes Pi `models.json` and `settings.json` from chat-capable models and loaded context sizes. These files are in `cowork/agent/`, selected through `PI_CODING_AGENT_DIR`.
- **Model loading.** Shoggoth loads chat models through `/ui/model/load` and passes `ctx_size`. The default is 128k unless you select another size in the model bar. Shoggoth stores that value as `chat.ctx`. If a prompt goes to a model that is not loaded, or loaded with a smaller context window, Shoggoth loads the model first. Shoggoth emits `shoggoth_loading`, `shoggoth_loaded`, or `shoggoth_load_failed` events.
- **Output budget.** `maxTokens` for each answer is one quarter of the context window, capped at 32k. This budget gives reasoning models room to answer.
- **Event size.** Pi `message_update` events can contain the full message on each token. Shoggoth strips that payload before it relays the event. This keeps long reasoning streams small.
- **Chats without a project folder.** These chats still run Pi with its full toolset. A chat with no folder works in the home folder and starts in **Ask first** mode. The system prompt tells the model to make new files in a subfolder. Older tool-less chats become home-folder chats at start.

## Approval gate

`shoggoth-gate.js` hooks the Pi `tool_call` event. Reads inside chat folders proceed. Edits, writes, commands, and reads outside the folders can raise a `select` dialog. The page shows that dialog as an **Allow / Allow for this session / Don't allow** card. The two tools that reach the internet, `web_search` and `read_page`, use the same gate. In every mode except `auto`, these tools ask for approval, including **Look only**. The `what` field contains the search words or the page address. **Allow for this session** applies to that tool only.

| Mode | UI label | Behavior |
| --- | --- | --- |
| `ask` | **Ask first** | Shoggoth asks before every edit, write, and command. Shoggoth also asks before reading outside the folders. |
| `edits` | **Edit freely** | Edits inside allowed folders proceed. Commands and actions outside the folders ask. |
| `auto` | **Do everything** | The gate does not show prompts. |
| `plan` | **Look only** | The task is read-only. Reading outside the folders still asks. |

You can change the mode during a run through the `/shoggoth-mode` command. Writes outside the folder always ask, except in `auto`.

**Reading outside the folders.** In `ask`, `edits`, and `plan`, reads outside the folders raise the same approval card. This applies to `read`, `grep`, `find`, and `ls` on a path outside the working folder and every attached folder. Any access level inside a folder counts as inside. Shoggoth resolves links before the check. **Allow for this session** covers that directory for the rest of the session. A missing `path` means the working folder.

**Private places.** Some locations are refused in every mode except `auto`. Shoggoth refuses them without an approval card, even inside a folder or through a link. These locations include Shoggoth configuration and data folders (including `SHOGGOTH_CONFIG_DIR` and `SHOGGOTH_DATA_DIR`), `~/.ssh`, `~/.gnupg`, `~/.password-store`, GNOME and KDE keyrings, browser profiles for Firefox, Chrome, Chromium, Brave, Edge, and Vivaldi (including snap and flatpak copies), `/proc/*/environ`, and `/proc/*/mem`. The model receives a message that tells it to ask the user to paste needed content. Shell commands that mention these places receive a *reads private files* warning on their card, but the shell itself is not sandboxed.

**Per-folder trust.** `cowork/folders.json`, managed by `folders.py`, stores per-folder trust. It records the default mode for a new chat in that folder and commands marked **Always allow**. The gate receives these commands through `SHOGGOTH_ALLOW`. A command key identifies the program and its subcommand when needed, such as `pytest`, `python3 -m pytest`, or `npm run build`. A runner followed by another option (`-c`, `-e`, or similar) does not receive a key. Programs on the `NEVER` list do not receive a key. The `NEVER` list is kept identical in `shoggoth-gate.js` and `folders.py`, and `tests/test_folders.py` checks it.

- Shoggoth honors a remembered command only when the full command line contains allowed commands joined by `&&`, `||`, `;`, or `|`.
- Substitution, redirection, backticks, backslashes, newlines, and `&` make a line unparseable. An unparseable line asks for approval.
- Interpreters and wrappers that can execute arbitrary input (`sh`, `curl`, `rm`, `ssh`, `docker`, `env`, and similar) are never offered for **Always allow**.
- Tools such as `python`, `npm`, and `git` are remembered with their subcommand (`python3 -m pytest`, `npm run build`), not alone.

**Look-only folders.** An attached folder can be marked **Look only**. The gate enforces look-only in every mode except `auto`. A blocked edit returns a reason that the model can relay.

The approval gate is a policy control, not a sandbox. See [SECURITY.md](SECURITY.md).

## Chats, jobs, and folders

A **chat** is a conversation, optionally bound to a folder and additional folders. A **job** is a goal with a completion check that runs in the background. Each job is its own task, with its own Pi process and transcript. A job can start from a chat, from the Jobs page, or from the CLI. The `source` field records the origin. A chat can be the job `parent`. The job appears in that chat thread, anchored at `after_msgs`. A CLI job has no parent. `spec.folder` names where it works. Every job has its own screen on the **Jobs** page (`#jobs`).

A **project** (`projects.py`, `cowork/projects.json`) groups chats and jobs. Each task `project` field holds its project ID. When a chat moves, its jobs move with it. A project can have a home folder for new chats and jobs. A project can also have standing instructions. Shoggoth appends standing instructions to the system prompt of each chat and job in that project. Removing a project clears the project field only.

**Search** (`searchindex.py`) uses an SQLite FTS5 index in `cowork/search.db`. It covers titles, job goals, round notes, and user and assistant text from Pi transcripts. It does not index thinking or tool output. It refreshes incrementally before each query based on file sizes and modification times. If FTS5 is not available, Shoggoth falls back to a direct scan.

### Job loop

A thread for each job (`_job_loop` in `agent.py`) prompts Pi, waits for `agent_settled`, and then runs the completion check. The model does not decide when the job is finished.

- **The check.** The check is either a command run in the job folder or, for a text criterion, a round that ends with `STATUS: DONE`. For a command, exit code 0 means done. A trailing "N failed" count feeds the progress sparkline.
- **Termination.** A job ends when the check passes, or when the job reaches its round limit or time limit. Only working time counts.
- **Stuck.** A job is stuck when two rounds in a row do not move the check closer. The failure count did not decrease, or, with no count, the output stayed the same. Shoggoth then pauses the job with `wait_reason: stuck`. **Start fresh** (`ctl` action `fresh`) stops Pi and moves its session files to `before-fresh-start-N/`. The next round starts with an empty history, the goal, the latest check output, and notes from tried rounds. **Keep going** resumes as before.
- **Checking in.** `check_in` controls pauses. The default is `stuck`. `round` pauses with `wait_reason: review` after every round. `never` does not pause for stuck.
- **Queue.** One job works at a time because jobs share the model. Other jobs wait in `queued`, ordered by `line_at`. `ctl` action `up` moves a job to the front. A job that works in place also waits for that folder. A paused job gives up its turn and queues again on resume.
- **Pause.** Pause aborts the round in progress. The same round runs again on resume.
- **Interruption.** If Shoggoth stops while a job is working, Shoggoth marks the job as interrupted at next start. **Continue** resumes it from the transcript with elapsed time preserved. The idle watchdog does not exit while a job is working or a question is waiting for you.
- **Plan to job.** In **Look only** mode, a long answer can offer **Run this plan as a job…**. This action opens the job form with the plan as the goal.
- **Completion notice.** When a job ends, Shoggoth sends a completion notice to the parent chat. Shoggoth queues a short note and prepends it, hidden in `<shoggoth-note>` tags, to the next chat message.

### Execution targets

**Work on a copy** (default). `workcopy.py` copies the folder to `cowork/copies/<job>/work`. It excludes `.git` when large, `node_modules`, virtual environments, and build output. It keeps a pristine copy of small files in `base/` and a signature of every file in `manifest.json`.

- **Changes** compares the copy to that record. The user repository stays unchanged.
- **Apply** copies selected files back. Apply refuses to overwrite a file that the user changed in the original folder after the job started.
- Folders larger than 30,000 files or 300 MB are not copied. The job form offers to work in place instead.

**Work in place** runs one such job for a folder at a time. Other in-place jobs for that folder wait in `queued`. Shoggoth records the folder state at start (`workcopy.snapshot`) without copying. **Changes** can list what changed, but it is read-only.

### Live state

`GET /ui/cowork/live` streams the full sidebar state on every change. The tab title shows the number of items that wait for the user.

### Routes

`GET /ui/cowork/live`, `/ui/cowork/job`, `/ui/cowork/job/changes`, `/ui/cowork/job/diff`, `/ui/cowork/folder/info`.

`POST /ui/cowork/job/new`, `/job/ctl` (pause, resume, continue, fresh, up, stop, remove), `/job/apply`, `/job/discard`, `/job/try` (run a check once for the form), `/job/chat` (a chat that knows a job), `/ui/cowork/folders`, `/ui/cowork/seen`, and `/ui/cowork/allow/remove`.

`GET /ui/cowork/search?q=&kind=&project=`. `POST /ui/cowork/project/new`, `/project/update`, `/project/remove`, `/project/decline`, `/ui/cowork/move`, and `/ui/cowork/delete` (one `id`, or many `ids`).

## Skills

`skills.py` manages skills. Bundled sets are in `shoggoth/skills/<set>/`. Each bundled set has a `set.json` file and a `skills/` directory. Sets installed from a link are in `~/.local/share/shoggoth/skills/sets/`. Shoggoth stores enablement in `state.json`.

- **Loading.** At each task start, Shoggoth rebuilds `cowork/skills-live/` as links to enabled skills. Shoggoth starts Pi with `--no-skills --skill <that directory>`. Pi discovery of `~/.agents/skills` and project `.agents/skills` is off. The model sees only skills shown on the Skills page. A folder cannot add skills. When you toggle a skill, idle tasks stop so that they restart with the new list.
- **Installing.** Shoggoth accepts `github.com/owner/repo`, `.../tree/<branch>/<folder>`, `git:github.com/owner/repo`, and `owner/repo`. Shoggoth downloads the repository tarball from `codeload.github.com` with a 40 MB cap, 3,000 files, regular files only, and no path escapes. Shoggoth copies every directory that contains a `SKILL.md` file and records the source. Shoggoth does not execute files at install time.
- **Entry skills.** Entry skills load before the first answer. Superpowers requires the model to read `using-superpowers` before it answers. `shoggoth/pi/shoggoth-skills.js` injects that skill at the start of every conversation and again after compaction. Only bundled sets can use this behavior.
- **Folderless chats.** Older folderless chats had no tools and could not open skill files. Bundled skills marked `inline` in `set.json` (diagrams, markdown-writing, start-a-job) go in the prompt instead. New chats always have the full toolset.
- **Bundled skills.** Every bundled skill ships switched on. `tests/test_pi_wiring.py` fails if a bundled skill is listed under `off` or is a placeholder. A set `set.json` can still name skills under `off`.
- **Diagrams.** Fenced `mermaid` blocks are rendered by Mermaid in the page (`securityLevel: strict`) from `/ui/vendor/mermaid.js`. A parse failure shows the error and an **Ask the model to fix it** action. An `svg` block is displayed as an image. SVG display does not execute scripts.
- **Bundled and changed skills.** The README section [Skills it comes with](../README.md#skills-it-comes-with) lists bundled skills and changes. Larger third-party sets can be added from the Skills page.

### Skills written by your models

Pi has a `save_skill` tool (`shoggoth/pi/shoggoth-skillsmith.js`). It proposes a reusable skill. A proposal has a name, one or two sentences about when to use it, numbered steps, and up to five small extra files. The tool always asks for approval. It asks in every mode, including **Do everything** and **Look only**. The card shows the full `SKILL.md` content and the content of every file. The choices are **Save**, **Save and turn on**, **Don't save**, or **Replace** when the name exists. Nothing is saved without approval.

- Accepted skills go in `~/.local/share/shoggoth/skills/sets/own/skills/<name>/`. Shoggoth writes a `source.json` file that records the chat and model that wrote the skill. These skills appear on the Skills page under **Written by your models**.
- `GET /ui/skills/own` returns each skill with source and full text. `POST /ui/skills/own/save {name, text}` edits an existing skill within `save_skill` limits. Limits are a 40-character slug name, a 300-character description, 8 KB of steps, 16 KB for the whole file, and no control or direction-changing characters. This route edits and does not create. `POST /ui/skills/own/delete {name}` removes the skill and its enablement keys.
- `POST /ui/chat/make-skill {chat}` sends a fixed prompt to that chat Pi session. The prompt asks Pi to distil what worked into a skill and call `save_skill`. The page does not supply skill text. A job is refused.
- Every change calls the same notification used by the Skills page. Idle tasks restart with the new list.

### Pi packages

A Pi package is an npm package that adds an extension, skill, or prompt to Pi. Packages run code on this computer. The user installs, updates, and removes packages at their own risk. Shoggoth does not review package behavior (`pipkgs.py`). Before every install, the page asks the user to accept that risk. The install route refuses an install without `accept_risk: true`.

Shoggoth resolves the requested version or npm `latest`. Shoggoth downloads the tarball. Shoggoth checks the tarball against the SHA512 value published by npm. Shoggoth unpacks the package and its dependencies under `~/.local/share/shoggoth/pi-packages/<name>@<version>/`. Shoggoth refuses a package that is not a Pi package. Shoggoth refuses dependencies from sources other than the npm registry. Shoggoth never runs npm or a lifecycle script. Installing a new version removes the old version.

`shoggoth/recommendations/pi-packages.yaml` contains suggested packages and known problems. Each suggestion pins a version and its SHA512. When the user installs that exact version, Shoggoth checks the download against that checksum too.

The user selects which installed packages load on **Advanced › Pi tools**. In settings, `pi_tools` holds a global `on` value and an `off` list of installed packages that are switched off. `pipkgs.active()` returns packages that are installed, globally on, and not in `off`.

- `GET /ui/packages` lists installed packages with version, latest version, update state, enabled state, and suggestion notes. It also lists suggested packages that are not installed, global `on`, and install progress.
- `POST /ui/packages/install` takes `{spec}` or `{name, version}`, plus `accept_risk: true`. It installs or updates the package in a background thread. `POST /ui/packages/check` asks npm for the latest version of each installed package. `POST /ui/packages/remove {name}` deletes every installed version and forgets its switch. `POST /ui/packages/toggle {name, on}` switches one installed package. `{all: true, on}` controls the global switch.
- After a real change, idle tasks restart (`agent.restart_idle()`). Pi loads package files on the next message. Installed packages are given to Pi as local folders through `packages` in `settings.json`.

### Attachments

The composer paperclip and drag-and-drop post file bytes to `POST /ui/attach?chat=<id>&name=<file>` (`filetypes.py`). Shoggoth saves the file under `attachments/` in the chat folder, or in chat scratch when there is no folder. Shoggoth reads it once there. The reply contains `{path, handler, label, available}` and one of `text`, `pages`, or `note`.

| Handler | Extensions | Behavior |
| --- | --- | --- |
| `text` | text, code, CSV, JSON, Markdown, HTML, no extension | No conversion. The model reads the file itself. |
| `image` | PNG, JPEG, WebP, GIF, and similar | Sent as picture content to a model that can see images. Not sent to a model that cannot see images. |
| `pdf-text` | PDF with `pdftotext` installed | `pdftotext -layout` writes `<file>.txt`. A PDF with almost no text is handled as `pdf-scan` when `pdftoppm` is installed. |
| `pdf-scan` | PDF with only `pdftoppm` | Each page becomes a PNG in `<file>.pages/`, rendered 20 pages at a time. The model opens pages with the Pi read tool. Past 20 pages, the model must inspect pages in smaller groups. |
| `sheet` | `.xlsx`, `.xlsm`, `.ods`, old `.xls` | Each sheet becomes CSV under a `## Sheet: <name>` heading in `<file>.txt`. |
| `docx` | `.docx`, `.odt`, old `.doc` | Paragraphs and table rows become text in `<file>.txt`. |
| `unsupported` | anything else | No conversion. The chip says that Shoggoth cannot open the file yet. |

Old `.xls` files are read with xlrd 2.0.1 in `shoggoth/_vendor`. Old `.doc` files are opened with xlrd compound file support, and Shoggoth reads their text itself. Word 95 and older files, and password-protected files, receive a note.

A file that cannot be read receives a `note`, and the chat receives its path. Name, size, and parsing limits are in [SECURITY.md](SECURITY.md#attachments).

## Updating Pi

`piup.py`, shown as **The agent helper** at the foot of the Skills page, updates Pi.

1. Query the npm registry for the latest release.
2. Download the tarball and the exact `jiti` version required by that release. Verify both against npm SHA512 integrity values.
3. Unpack to `~/.local/share/shoggoth/pi/<version>/` and start the new Pi once in RPC mode with Shoggoth extensions loaded. Only a Pi that passes is offered.

The AppImage copy is not modified. The two newest downloads are kept. **Go back to the version that came with Shoggoth** pins the bundled copy. A new major version is not offered until Shoggoth is validated against it. A release that requires a newer Node.js than the bundled one is not offered. Idle tasks restart with the new Pi on their next message. A working task finishes on the old Pi.

## Packaging

The AppImage includes Node 22 (binary only), the Pi self-contained bundle, and `jiti`, all pinned by checksum. A source checkout uses `SHOGGOTH_PI`, or `pi` on `PATH`.

## Known limitations

- A live (in-place) job changes can be inspected but not reverted from the UI.
- Live jobs in one folder run serially. Copy jobs can run concurrently, but their changes are applied one at a time.
- Prompt templates and MCP servers cannot be configured from Shoggoth. Pi reads its own agent directory. Shoggoth rewrites only `models.json` and `settings.json`.
- Skills can be installed only from GitHub. Other sources (npm, plain URLs, local folders) are unsupported. To update an installed set, add its link again. This action replaces the set.
