# Architecture

Shoggoth is a single-process Python service. It uses the Python standard library only. The service serves one HTML page, supervises inference engines, and hosts an agent runtime. Shoggoth has no third-party Python dependencies.

The AppImage packages Python, Pi, Node, and a llama.cpp build. The user interface (UI) is one HTML file.

## Components

**The page** is a single-page app. It contains **Chat**, **Jobs**, **Models**, **Skills**, **Speech**, **Help**, and **Advanced**. The page keeps only small preferences, such as themes. The page requests other data from the server. The page receives live updates through a server event stream. Several windows, or the CLI, can operate at the same time and stay synchronized.

**The router** maps a selected model to a running engine. The router knows each engine. An engine can be Shoggoth llama.cpp, a connected engine, or a user-managed engine that Shoggoth runs. Before Shoggoth loads a new model on a managed engine, the router makes graphics memory available. The router stops engines that Shoggoth started.

**Pi** is the agent runtime. Shoggoth starts one Pi process for each chat or job. Shoggoth and Pi communicate through JSON on standard input and standard output. Pi selects actions, such as file reads, file edits, and commands. Shoggoth provides the model, the folder, the skills, and the approval gate. The approval gate is a Pi extension. It stops each gated action and shows an **Allow / Don't allow** card to the user. Each chat has an approval mode: **Ask first**, **Edit freely**, **Do everything**, or **Look only**.

Pi streams each step to the page as the step occurs. Pi saves its transcript on disk. When you reopen a chat, the chat can continue from that transcript.

**Chats, jobs, and projects** are entries in a small index on disk. A chat is a conversation with an agent in a folder. A job is long-running work with a user-defined completion check. Shoggoth runs a job in rounds, runs the check, and continues from the result. Jobs let local models do long work without subagents.

For safety, a job usually works on a copy of the folder. The original folder does not change until the user reviews and applies the changes.

**Search** uses one SQLite full-text index. The index contains titles, job goals, and message text. Shoggoth updates the index before each search. The index is one file on disk. You can delete the index at any time. Shoggoth rebuilds the index at the next search.

**The gateway** is a second listener. Its default port is `13308`. The gateway provides OpenAI-compatible API endpoints. Other applications can use Shoggoth models through the gateway. Other paired Shoggoths on the local network can also use the gateway.

**The command line** (`shoggoth status`, `shoggoth chat`, `shoggoth job start`, and other commands) controls a running Shoggoth instance from a terminal. Another agent, such as Claude Code, can use the CLI to give work to a local model.

**Settings and keys** are in `~/.config/shoggoth/`. Chats, jobs, skills, Pi data, and downloaded Shoggoth components are in `~/.local/share/shoggoth/`. Models are in the folder selected by the user. See [PRIVACY.md](PRIVACY.md).

The engine log is the llama.cpp log: `<data>/llamacpp/llama-server.log`.

## Architecture diagram

![Shoggoth architecture: callers, modules inside one process, started processes, and data on disk](architecture.svg)

Model traffic, the amber path, has one route. The page chat, Pi, and other apps send requests through `/api/v1`. The router sends the request to llama.cpp or to a connected server.

## Component responsibilities

| Component | Responsibility |
| --- | --- |
| `shoggoth/server.py`, `uiauth.py`, `store.py` | HTTP server, routing, lifecycle, idle watchdog, UI access control, and settings file. |
| `shoggoth/downloads.py` | Model list in the UI, model downloads and deletes, and llama.cpp options for one model. |
| `shoggoth/index.html` | The complete front end in one file. Fonts and Mermaid are served from `shoggoth/vendor`. |
| `shoggoth/gateway.py` | Second listener for external clients (default port `13308`), LAN-side listener when sharing is on, and request recording for the Server page. |
| `shoggoth/agent.py` | Runs Pi and the job loop. See [AGENT-RUNTIME.md](AGENT-RUNTIME.md). |
| `shoggoth/projects.py`, `searchindex.py` | Projects (groups of chats and jobs) and SQLite full-text search over chats and jobs. |
| `shoggoth/cli.py` | The `shoggoth` CLI for scripts and other agents. See [CLI-FOR-AGENTS.md](CLI-FOR-AGENTS.md). |
| `shoggoth/appwindow.py`, `webview.py`, `x11icon.py` | Shoggoth window: Chromium-family app window, else GTK WebKit, else a browser tab. |
| `shoggoth/engines.py`, `engines.d/` | Engine files. Each file describes one engine: identity, detection, endpoint, and optional `run:` section. A file without `run:` is data only. |
| `shoggoth/router.py`, `enginebase.py`, `registry.py` | Router, engine base interface, and engine registry. The registry contains managed engines, then connections. See [ENGINES.md](ENGINES.md). |
| `shoggoth/custom.py`, `llamaargs.py`, `enginecheck.py` | Manual engine connection, llama-server command schema, and `engines check/new/list/doctor` commands. |
| `shoggoth/llamacpp.py`, `connections.py`, `scan.py` | Shoggoth llama.cpp (download, start, router), connected server records, and local engine scan. |
| `shoggoth/lan.py` | LAN sharing: beacon, TLS listener, pairing, and revocation. |
| `shoggoth/hardware.py`, `gguf.py`, `modelmeta.py` | Device discovery and telemetry, GGUF header parsing, and memory-fit estimate. |
| `shoggoth/library.py`, `modelscan.py`, `hf.py`, `recs.py` | Unified model library, model import scan, Hugging Face listing/download, and recommendations. |
| `shoggoth/llamatune.py`, `tuning.py` | Tuning for llama.cpp models, measured with `llama-bench`. |
| `shoggoth/skills.py`, `pipkgs.py`, `filetypes.py` | Skills, Pi packages, and attachments. Attachments include handler mapping and text extraction for supported files. |
| `shoggoth/workcopy.py`, `folders.py`, `websearch.py` | Work copies, per-folder trust, and web search. |
| `shoggoth/speechmode.py` | Speech mode settings, setup, voices, and Pocket TTS server. |
| `shoggoth/tts.py` | Text rules for read aloud and OpenAI-shaped speech endpoint. |
| `shoggoth/piup.py`, `updates.py` | Updates for Pi and for Shoggoth. |
| `shoggoth/lightpanda.py` | Lightpanda browser for page reading: find, install, update, and run. |

## Request flow

```mermaid
sequenceDiagram
    participant P as The user
    participant S as Shoggoth
    participant A as Pi (the agent)
    participant M as The model (through the router)
    P->>S: "The tests fail. Fix them."
    S->>M: Load the chat model if it is not in memory
    S->>A: Start or reuse Pi for this chat and pass the message
    A->>M: What should I do?
    M-->>A: Read receipts.py and run the tests
    A->>S: Read inside the folder: allowed, no prompt
    A->>S: Run a command: the gate asks
    S-->>P: Card: "Shoggoth wants to run a command"
    P->>S: Allow
    S->>A: Allowed
    A->>M: Here is the test output
    M-->>A: The answer and an edit
    A-->>S: Stream every step as it happens
    S-->>P: Show live and save to disk
```

All model traffic passes through a forwarding function. The function streams the upstream response without modification. The function classifies each chunk as waiting, thinking (`reasoning_content` or text inside `<think>` tags), or writing. The Server page and reply-speed classification use this information.

- The UI chat and Pi call `/api/v1`. `/api/v1` is an authenticated proxy inside the UI server. These requests are recorded with external requests.
- External clients call the gateway. The gateway exposes only OpenAI-style endpoints: models, chat, completions, embeddings, responses, audio, images, reranking, and model load and unload. The gateway always requires the API key. The gateway listens on loopback unless LAN access is enabled.
- `/api/*` serves only the same OpenAI-style endpoints. It also serves Google-compatible format for Gemini.

## Engine scanning

`scan.py` finds engines that run on this computer. It reads `/proc/net/tcp`, matches listening ports to processes when `/proc` access is available, and sends one `GET /v1/models` request to each candidate port.

`shoggoth/engines.d/*.yaml` files identify the response. Shoggoth checks process name or working folder first (`detect.match`, `detect.cwd`), then a response signature (`detect.identify`), then shared category candidates. When several engines share a port, the port becomes "Inference engine on port N".

The scan reads local process information and sends GET requests. The scan does not start engines, stop engines, or inspect another computer. `scan.sources()` returns connected sources and `found` servers that answered but are not connected. A paired Shoggoth that stops answering keeps its place with `state: "offline"`. The beacon listener can find it again by certificate fingerprint.

## Engine integration

Every engine is one file in `engines.d` and one object to the rest of Shoggoth (`enginebase.Base`). The ownership model differs.

- **Shoggoth runs it.** The file has a `run:` section. llama.cpp has a `run:` section. A user engine can run after the user allows it.
- **You run it.** The engine is a connection made of an address, a key, and an engine file that describes it.

See [ENGINES.md](ENGINES.md).

**llama.cpp** comes from the official Linux llama.cpp build for the detected hardware. Shoggoth downloads the build and checks it against the checksum published by GitHub. Shoggoth runs `llama-server` in router mode. The router starts one process for each loaded model. The AppImage includes a processor-only build so that the first run can work offline.

**Other local inference servers** on the computer, such as Ollama, LM Studio, llama-server, Strata, Maya, Unsloth, or any OpenAI-style server, can be connected by address under **Advanced > Engines**. Each connected server becomes a connection. Shoggoth reads its model list and sends requests to it. Shoggoth does not start, stop, update, or free memory for a connected server.

**Online servers** can be connected by address, or described by a `category: hosted` engine file in your own `engines.d`. Shoggoth does not include built-in online services.

## Speech

Speech mode can set itself up at first start. When the page sees `auto_tried` false, the page posts `{auto: true}` to `/ui/speechmode/enable`. The server marks auto setup as tried and starts setup. The server does not start this setup again by itself. If you turn speech off, it stays off until you select **Enable Speech Mode** on the Speech page.

The Speech page **Enable Speech Mode** action starts the same setup manually. The page starts setup, not the server at startup. This prevents a test server from downloading speech components.

The speech program is Pocket TTS from the Kyutai GitHub release. Shoggoth checks it against the SHA256 value in the release `SHA256SUMS`. Shoggoth stores it in `speechmode.POCKET_ASSETS`.

Pocket TTS speaks English, French, German, Italian, Spanish, and Dutch. Shoggoth offers these languages.

The worker is `pocket-tts serve --language <name>`. It runs on `127.0.0.1` on a free port. It starts at the first request and stops after 5 idle minutes (`speechmode._Worker`). It serves one language at a time and restarts when the answer language changes. `POST /tts` takes text and a built-in voice name and streams WAV. Shoggoth fixes the WAV header before the page receives it.

Settings are `out_lang` (answer language), `voice`, `answers` (`always` or `never`), and `speed`. Settings saved by earlier speech versions are carried over where possible. `answers: talk` becomes `always`.

Routes include `POST /ui/speech/speak`, which returns WAV. The page applies speed as playback rate. `/ui/speechmode/config`, `/voices`, `/sample`, `/remove`, `/cancel`, and `/disable` serve the Speech page and speech menu. `/sample` makes a voice sample once and keeps it. `/remove` removes an answer language model. The gateway `/v1/audio/speech` uses speech mode. `/v1/audio/transcriptions` is not provided by Shoggoth speech mode and is forwarded as another `/v1` path.

In the page, the speaker button beside the message box toggles `answers` between `always` and `never`. Turning it off also stops current playback. Right-click the speaker button, or select the chip beside it, to change voice and language. When answer reading is on, answers can be read sentence by sentence as they stream. Each answer also has a **Read aloud** button.

## Web search and page reading

`websearch.py` searches sources that permit automated use without a key. The configured sources include OpenAlex, arXiv, Crossref, PubMed, Wikipedia, Open Library, and the Internet Archive. DuckDuckGo HTML results are included as a best-effort web source.

`lightpanda.py` finds, installs, updates, and runs Lightpanda. Lightpanda converts a page into Markdown. The module follows the same general update pattern as `piup.py` for Pi. Shoggoth downloads Lightpanda only after the user approves it, from the latest non-prerelease GitHub release.

Every Lightpanda process started by Shoggoth gets `LIGHTPANDA_DISABLE_TELEMETRY=true` and `LIGHTPANDA_DISABLE_CORE_DUMP=1`.

## Sharing with other Shoggoths

`lan.py` runs the UDP beacon on port `13309`. In server mode, Shoggoth serves models over HTTPS with a self-signed certificate created once.

A client pins the certificate fingerprint seen in the beacon. Pairing runs inside that TLS connection. A paired Shoggoth appears in `/ui/sources` as `kind: "shoggoth"`. If you pair during Getting ready before you download a model here, Shoggoth can switch this computer to `mode: "connected"` with `client_only` set. No additional model runtime is downloaded until you select **Also run models on this computer**. See [SECURITY.md](SECURITY.md#sharing-with-other-shoggoths).

## Hardware discovery

- Device lists come from the llama.cpp binary, not from separate enumeration. Devices appear after a backend is installed.
- Live telemetry comes from `nvidia-smi` for NVIDIA and from sysfs for the `amdgpu` driver for AMD. Telemetry can include memory used and total, load, temperature, power, fan, and processes that hold memory.

## Platform support and known limitations

- **Supported OS:** Linux x86_64 with glibc 2.34 or newer. This includes Ubuntu 22.04, Debian 12, Fedora 35, Linux Mint 21, or later.
- **Intel devices:** Intel devices are listed and selectable, but they are not tested.
- **Gated Hugging Face models:** Models that require a Hugging Face login are not supported.
- **Speech mode:** Speech mode has been tested on x86_64. aarch64 downloads are pinned but untested. The Pocket TTS build needs a processor with AVX2.
- **Sharing:** Sharing needs more testing.
