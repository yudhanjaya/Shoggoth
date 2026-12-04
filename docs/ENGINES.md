# Engines

An **engine** is software that loads a model and serves inference. Examples are Shoggoth llama.cpp, llama-server, Ollama, LM Studio, TabbyAPI, and an online service. Every engine that Shoggoth knows is one file in an `engines.d` folder. All engine files use one format. The engine ownership model determines what Shoggoth does.

- **You run it.** You start the engine, or Shoggoth finds it running. You can also connect it by address. The file describes the engine, how to recognize it, and how to talk to it. Shoggoth does not start, stop, update, tune, or free memory for it.
- **Shoggoth runs it.** The file also contains a `run:` section. The `run:` section tells Shoggoth how to start the engine, how to detect that it is ready, and which models it can run. Shoggoth starts the engine on a free port, frees graphics memory before start when needed, and stops engines that it started. Shoggoth llama.cpp is a managed engine. Your engine can run as a managed engine after you allow it.

| | You run it | Shoggoth runs it |
| --- | --- | --- |
| The file | `engines.d/<id>.yaml` | `engines.d/<id>.yaml` with a `run:` section, and optionally `<id>.py` beside it |
| Can contain commands | No. The schema refuses command keys. | Yes. Commands are lists of words, not shell strings. |
| Starts and stops it | You | Shoggoth. Shoggoth never stops a copy that you started. |
| Graphics memory | You manage it. | The router shares and frees it for managed engines. |
| In use | After you connect it. A **connection** is an address, a key, and an engine file that describes the engine. | Shoggoth llama.cpp is always available. A user-managed engine runs after you allow it. |

Engine files are in two locations. Shipped engine files are in `shoggoth/engines.d/`. Your engine files are in `~/.local/share/shoggoth/engines.d/`. If your file has the same `id` as a shipped file, your file replaces the shipped file. `enabled: false` hides an engine. Shoggoth reads the folder again when a file changes. Shoggoth does not load files whose names start with `_`.

One command set covers engine files. In a source checkout, use `python3 shoggoth/server.py` instead of the AppImage.

```bash
./Shoggoth-*-x86_64.AppImage engines check ~/.local/share/shoggoth/engines.d/my-engine.yaml
```

`engines new <id>` creates a starting file. `engines list` shows loaded engines. `engines doctor` checks running engines. `engines migrate` migrates 5.0 beta files. Shoggoth also performs that migration at first start.

## The engine file

Every section is optional. This example shows Ollama, an engine that you run.

```yaml
id: ollama
name: Ollama
category: local
summary: Runs models on your computer and loads each one the first time it is asked for.
docs: https://github.com/ollama/ollama
detect:
  ports: [11434]
  match: [ollama]
  identify:
    - {path: /api/version, json: "$.version"}
endpoint:
  url: http://127.0.0.1:11434
  apis:
    - {api: openai-completions}
  loads: ollama
  key: none
  hint: "Ollama's usual address. Start Ollama first, then pull a model with ollama pull."
```

### Engine identity

| Setting | Meaning |
| --- | --- |
| `id`, `name`, `summary` | `id` is a short identifier (2 to 48 lowercase letters, digits, `-`, or `_`, and it starts with a letter). `name` is the friendly name. `summary` is one line. An enabled engine needs `id` and `name`. `llamacpp` is reserved for the engine that Shoggoth runs. |
| `category` | `local`, `specialized` (built for very large models), or `hosted` (an online service). |
| `tier` | `small-medium` (default) or `large` (needs more RAM and starts slowly). A `large` engine can receive Large-tier models when it can run them. |
| `docs` | A web address for project documentation. |
| `enabled` | `false` hides the engine. |

### `detect`: recognize a running engine

The scan (`scan.py`) reads `/proc/net/tcp`, sends `GET /v1/models` to each listening candidate port, and uses detection rules to identify the response. The scan reads and sends GET requests only. The scan does not start engines, stop engines, or inspect another computer.

| Setting | Meaning |
| --- | --- |
| `ports` | Usual listen ports, for example `[11434]` or `8090-8099`. If `endpoint.url` contains a loopback port and `ports` is missing, Shoggoth uses that port. |
| `match` | Process names to look for in `/proc`: program name or command-line words. Matching is case-insensitive. |
| `cwd` | Folder names to look for in the process working directory. Use this for engines that appear as `python main.py`. |
| `identify` | Response signatures, checked in order. `path` is a GET path with no query. Use `json` with `equals`, or `equals`/`contains` on a plain-text body (first 64 KB), or `header` with `equals`/`contains`. |
| `binaries`, `health` | Used only for engines that Shoggoth runs. See the run settings below. |

### `endpoint`: communicate with the engine

**Connect an engine you run** also uses this section to show the correct form.

| Setting | Meaning |
| --- | --- |
| `url` | Usual base address. Use `http://` or `https://`. Do not include a user name or password in the URL. |
| `apis` | API formats that the engine supports. `api` can be `openai-completions`, `openai-responses`, `anthropic-messages`, or `google-generative-ai`. `match` is optional and is tested against the model name. |
| `context` | `{path, json}`: where to read a model context size, for example `{path: /props, json: "$.default_generation_settings.n_ctx"}`. |
| `loads` | `router` (loads and unloads models on request), `ollama` (loads on first use), or `fixed` (model selected at start). |
| `key`, `key_url` | `none`, `optional`, or `required`, and where to get a key. |
| `hint` | One line shown under the address field. |
| `base_url`, `models` | Used only for engines that Shoggoth runs. See below. |

### File restrictions

**A file without a `run:` section cannot contain a command.** In such a file, Shoggoth refuses `run`, `install`, `update`, `models`, `memory`, `capabilities`, `options`, `detect.binaries`, `detect.health`, `endpoint.base_url`, and `endpoint.models`. Shoggoth also refuses any key outside the schema, a `url` that is not `http` or `https`, and a probe path that is not a plain GET path.

If a file has mistakes, Shoggoth can still load valid engines from that file. Shoggoth skips each bad engine and lists it on the Engines page under **Servers you use** with the line to fix. For a misspelled key, Shoggoth can suggest a similar key.

**Shoggoth does not ship online service files.** Prices and terms change frequently. To name an online service, put a `category: hosted` file in your own `engines.d` folder.

## Connect your own engines

In **Advanced > Engines**, **Connect an engine you run** accepts the address of a server that you run. Select the engine to fill its usual address. Add an API key if required. Then select **Connect**.

**Probe and connect** asks each engine usual address on this computer for its model list (`/v1/models` only). It connects servers that answer. It skips servers that require a key and servers that are already connected. If several engines share an address, Shoggoth connects it as "Server at 127.0.0.1:<port>".

- A connection is `{id, engine, name, url, key}` stored in the `connections` setting (`connections.py`). `engine` is the engine file ID that describes the server. The registry turns that record into an engine object that is only an address. Its models are named `<connection id>/<model>`.
- Shoggoth never installs, starts, stops, updates, tunes, or frees memory for a connected server. If it shares a graphics card with Shoggoth llama.cpp, you manage that memory.
- The address must start with `http://` or `https://` and must not contain a user name or password. Shoggoth removes a trailing `/v1`. `localhost` and `127.0.0.1` are treated as the same address.
- Shoggoth stores the key in the settings file. The UI does not show the full key. The UI shows only the last four characters.
- **Hook up something else** under **Advanced › Engines › Servers you use** adds a server that has no engine file. If you select **Recognise this next time**, Shoggoth also writes a data-only engine file in your `engines.d` folder.
- Shoggoth does not ship setup for Strata or Maya. Their shipped files contain names and default addresses.

## Managed engines

Shoggoth has a generic schema for running engines. If a file has a `run:` section, Shoggoth can start that engine. For any engine that Shoggoth runs, Shoggoth does these actions:

- It finds the program (`detect.binaries`) and any copy already running (`detect.ports` and `run.port_range`, checked by `detect.health`).
- It starts the engine on a free port in `run.port_range` when a model needs it, and waits until the engine is ready.
- It frees graphics memory for the engine before start when needed. It stops engines that it started when you switch models, when the engine becomes idle, and when Shoggoth quits.
- It never stops a copy that you started.

**Shoggoth runs exactly one shipped engine: llama.cpp** (`shoggoth/engines.d/llamacpp.yaml` and `llamacpp.py`). Other shipped `run:` sections are recipes. Shoggoth reads them for detection and connection information, but Shoggoth does not run them as shipped. To run one, copy it into your own `engines.d` with `engines new <id> --from <engine>`.

By default, Shoggoth tries to keep 800 MB of graphics memory headroom free.

### Example: run llama-server in 10 minutes

This example runs `llama-server` from [llama.cpp](https://github.com/ggml-org/llama.cpp) as a user-managed engine. You need `llama-server` on your computer and one `.gguf` model.

**1. Create the file.**

```bash
./Shoggoth-*-x86_64.AppImage engines new llama-server --from llama-server
```

This command copies the shipped recipe into your engines folder (`~/.local/share/shoggoth/engines.d/llama-server.yaml`).

**2. Set the program location if needed.** The recipe looks for `llama-server` on your `PATH`, then in `~/.local/bin` and `~/llama.cpp/build/bin`. If your program is elsewhere, set this variable.

```bash
export SHOGGOTH_LLAMA_SERVER=/opt/llama.cpp/llama-b11273/llama-server
```

**3. Check the file.** This command does not start anything.

```bash
./Shoggoth-*-x86_64.AppImage engines check ~/.local/share/shoggoth/engines.d/llama-server.yaml
```

```text
Checking /home/you/.local/share/shoggoth/engines.d/llama-server.yaml
  ✓ It reads, and every setting has the right shape (id llama-server, "llama.cpp server").
  · Found its program at /opt/llama.cpp/llama-b11273/llama-server.
  · Before it runs, Shoggoth will ask the person to allow it to: start a program on your computer (llama-server).
  ·   run.start: /opt/llama.cpp/llama-b11273/llama-server --model {model_file} --alias {model} --host {host} --port {port} …
Shoggoth will load this engine.
```

A `✗` marks a problem that prevents Shoggoth from loading the engine. A `!` marks a possible issue. A `·` gives information. The exit code is 1 when there is a `✗`. `--json` prints machine-readable output.

**4. Reload the engines.**

1. Open **Advanced > Engines**.
2. Select **Reload engines**.
3. Examine the command shown on the engine card.
4. Select **Allow it** to permit Shoggoth to run the command.

Shoggoth asks for approval once for each approved version of the engine files. If a file changes, Shoggoth asks for approval again.

**5. Use a model.** A user-managed engine is added after Shoggoth llama.cpp. llama.cpp receives models that both engines can run unless you configure preference rules. To send one architecture to your engine, set `prefer_architectures`. Select the model in the chat model picker. Shoggoth starts `llama-server` on a free port, waits for `/health`, and uses it for chat. Shoggoth stops it when you select a model that another engine runs, or after 20 idle minutes.

### Run settings

A managed engine needs a start command, a ready check, and an address. You can set `api_version: 1`.

| Setting | Meaning |
| --- | --- |
| `detect.binaries` | Program names to look for: on `PATH`, or full paths. `~` and `$ENV_VARS` are supported. An unset variable is skipped. |
| `detect.health` | Path that returns `200` when the engine is ready. Add `expect: {key: value}` to check the response. A running copy found on `detect.ports` that matches this health check is user-owned. Shoggoth uses it and never stops it. |
| `run.mode` | `managed` (Shoggoth starts it), `service` (already running, Shoggoth only talks to it), or `external` (address on another computer, address is `endpoint.base_url`). |
| `run.start`, `run.stop` | Command to start the engine, and optional command to stop it. Shoggoth also ends the process that it started. |
| `run.ready` | `{path: /health, timeout: 120}`: how Shoggoth detects readiness. |
| `run.port_range` | Ports that Shoggoth can use to start the engine, for example `8090-8099`. |
| `endpoint.base_url` | OpenAI-style base URL, for example `http://127.0.0.1:{port}/v1`. |
| `endpoint.models` | `{path, id, context}`: model list path and JSON paths for model IDs and optional context size. |
| `models.formats`, `architectures`, `excluded_architectures` | Model formats and architectures that the engine can run. If `architectures` is missing, the engine can run any supported architecture. |
| `models.prefer_architectures` | Send models of these architectures to this engine before other engines that can also run them. |
| `models.serve` | `file`: Shoggoth gives the engine a library model file as `{model_file}`. Without it, `{model}` is a name that the engine already knows. |
| `models.data_dir` | `{library}/my-engine`: subfolder of the Models folder for models kept by this engine. |
| `memory.group`, `memory.exclusive` | Engines in the same group do not hold memory together when either side is `exclusive`. Use `gpu` for engines that fill a graphics card. |
| `memory.idle_stop_minutes` | Stop a Shoggoth-started engine after this idle time to free memory. |
| `memory.start_estimate` | `{seconds: 30}`: expected start time shown to the user. |
| `capabilities.activity` | `{path: /slots, busy: "$[*].is_processing"}`: how Shoggoth detects active work. **Without it, Shoggoth does not stop the engine by idle time.** |

**Commands are lists of words.** Commands are not shell strings. Do not use `|`, `&&`, redirection, or `$VAR` in command lists. Allowed placeholders in commands and addresses are `{bin}`, `{host}`, `{port}`, `{context}`, `{model}`, `{model_file}`, `{library}`, `{data}`, and for engines that need them `{preset}`, `{family}`, `{name}`, `{profile}`, and `{key}`. Any other placeholder is an error. `engines check` reports the placeholder.

`{context}` is the context window that Shoggoth requests, in tokens (128k by default). Shoggoth starts a model with that context size. To change it, reload the model from the chat bar.

### Managed engine rules

- **One model at a time.** Shoggoth loads one model at a time unless `capabilities.multi_model: true`. Starting a second model on your engine stops the first model on that engine.
- **Memory.** Before a model starts, Shoggoth can free memory. Shoggoth stops engines that it started in another engine of the same `memory.group` when either engine is `exclusive`. If that other engine is answering now, Shoggoth waits and tells you. Shoggoth never stops an engine that you started yourself. If a user-started engine holds memory that a managed engine needs, the managed engine fails with a clear reason. For a YAML-only engine, Shoggoth does not measure free memory before start. A model that is too large for the device can fail when the engine starts.
- **Ownership.** Shoggoth never stops or updates an engine that it did not start.
- **Trust.** llama.cpp ships with Shoggoth and is trusted. A user-managed engine must be allowed once. Shoggoth remembers approved files by fingerprint. A change asks for approval again. The fingerprint covers the engine file, `<id>.py`, files in the `<id>/` folder, and the program that it runs. The approval box shows resolved commands. An engine that only points at an already running address does not need run approval.

### YAML-only engine limits

Some settings appear in engine files but require an `<id>.py` implementation. These include `install`, `update.apply`, `models.download`, `models.setup`, and `capabilities.tuning`. A YAML-only engine can be found, started, stopped, listed, checked for updates, and used for chat when its commands support that behavior. A YAML-only engine cannot install itself through Shoggoth and cannot use Shoggoth tuning. Shoggoth can download GGUF files itself.

### Python extensions: `<id>.py`

Add `<id>.py` next to `<id>.yaml`. Define `class Engine(enginebase.GenericEngine)`, or `enginebase.Base` for a full custom implementation. Override only the methods that YAML cannot express. Put related files in an `<id>/` folder beside the engine file. `shoggoth/enginebase.py` documents each method. `shoggoth/engines.d/llamacpp.py` is a short real example.

- `detect()` and `status()` report presence and card status.
- `models()`, `chat_models()`, `endpoint()`, `ensure(model_id, progress, opts)`, and `stop()` serve models.
- `model_id(entry)`, `can_run(entry)`, `need_gb(entry)`, `fit(entry, machine)`, `library_models()`, and `model_folders()` map library models to the engine.
- `install(progress)`, `update_check()`, `update(progress)`, and `update_status()` manage installation and updates.
- `activity()`, `owned_instance()`, and `idle_minutes()` support idle stop. Shoggoth stops only engines that it started.
- `make_way()` frees memory for another engine. It defaults to `stop()`. It returns `(False, why)` when Shoggoth cannot free the memory.
- `tune_plan()` and `tune_run()` support **Advanced > Tuning**.

If an engine cannot perform a step, raise `NotImplementedError`. Shoggoth shows that step as unavailable. An `<id>.py` file runs inside Shoggoth with your permissions. Shoggoth shows that fact in the approval box.

### Test an engine

`engines check` validates the file. For behavior tests, follow the approach in `tests/test_registry.py`. That test uses a YAML-only fake engine with `tests/fixtures/openai_server.py`, then calls `registry.approve(id)`, `ensure`, `models`, and `stop`. Run all tests with `python3 -m unittest discover tests`.

`engines list` shows every loaded engine and every file that failed to load. `engines doctor` checks installed and running engines against the questions that Shoggoth asks. A Python engine can define `selftest()` for `engines doctor`.

Lightpanda has a card on the Engines page, but it is not a model engine. See [ARCHITECTURE.md](ARCHITECTURE.md#web-search-and-page-reading).
