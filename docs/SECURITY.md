# Security model

The Shoggoth UI can change settings, start engines, and run commands in a folder. For this reason, Shoggoth authenticates its listeners and binds them to loopback by default.

## Listeners

| Listener | Default | Purpose | Authentication |
| --- | --- | --- | --- |
| UI server | `127.0.0.1:13306` | Browser UI and `/ui/*`, `/api/*` routes | Session cookie, or bearer token |
| Gateway | `127.0.0.1:13308` | OpenAI-compatible endpoints for other applications | API key, always required |
| Gateway, LAN side | `0.0.0.0:13308` when sharing is on | The same endpoints for other Shoggoths on the network | HTTPS only, plus the pairing key of that Shoggoth |
| Built-in llama.cpp router | Private port | Inference | Random API key known only to Shoggoth |

## UI authentication

- Shoggoth stores a secret in `~/.config/shoggoth/ui-token` (mode `600`).
- The window that Shoggoth opens contains a one-time code. The code is valid for 2 minutes and for one use. The server exchanges the code for an `HttpOnly`, `SameSite=Strict` cookie. The cookie contains a random session ID, not the secret. Shoggoth keeps sessions in `~/.config/shoggoth/ui-sessions` (mode `600`). Shoggoth keeps at most 20 sessions. Each session is valid for 1 year. When a page loads with an older cookie that contains the secret, Shoggoth replaces it with a session cookie.
- Shoggoth rejects any other request with `401`. A browser without a session receives a page that tells the user to restart Shoggoth.
- A script can send the secret as `Authorization: Bearer <secret>`.
- The agent web search uses a separate key. Shoggoth creates this key at each start and keeps it only in memory. Shoggoth accepts this key only for search and page-reading routes: `GET /ui/search`, `GET /ui/read`, and Lightpanda status and install routes. The Pi extension removes this key from the environment. This prevents commands run by the agent from reading the key. Shoggoth never gives the UI secret to the agent.
- A second Shoggoth launch asks the running instance for a new one-time code.
- The CLI (`shoggoth status`, `shoggoth job ...`, `shoggoth/cli.py`) acts as a script. It reads `ui-token` and does not create it. It connects only to `127.0.0.1`. It identifies its own Shoggoth by the profile ID in `GET /ui/ping`. It sends the secret as a bearer token. A process that can read `ui-token` can do the same actions as the UI. When the CLI runs inside a Shoggoth agent and the Pi environment variables from `agent._env` are present, the CLI refuses commands that answer a question, start work, change work, or load a model. This check is a policy control, not a boundary. The approval gate is the boundary. Outside **Do everything**, the gate asks before the agent runs a command, including `shoggoth`, unless you selected **Always allow** for that command. The gate prevents file tools from reading the settings folder, except in modes that permit that access as described in the runtime documentation.
- `SHOGGOTH_AUTH=off` turns off UI authentication. Use this setting only on a single-user machine.

## Network exposure

- The UI server rejects requests when the `Host` header does not name the local machine. This check mitigates Domain Name System (DNS) rebinding.
- Use `--host 0.0.0.0` only on a trusted network. The UI uses authentication, but the traffic is not encrypted.
- You can open the gateway to other Shoggoths on the local network from the Server page. The network side uses HTTPS only. A holder of the API key, or a paired Shoggoth, can use loaded models over that encrypted connection. **Make a new key** invalidates the previous key immediately.
- The gateway cannot download, delete, or install anything. The gateway cannot change settings.

## Sharing with other Shoggoths

- The network side of the gateway uses HTTPS only, with Transport Layer Security (TLS) 1.2 or later. Shoggoth creates a self-signed certificate once, at the first share, and keeps it in the configuration folder.
- Shoggoth does not serve plain HTTP to another device. Shoggoth answers that connection with a short message that tells the person to use `https://` and to trust the certificate shown on the Server page.
- Pairing uses a 6-digit code. The server shows the code, and the client enters the code. The exchange runs over the TLS connection that the client has already pinned to the certificate fingerprint from the beacon.
- Each paired client receives its own key. The server keeps only a hash of each key. The settings file does not contain the paired client keys in readable form.
- **Remove** revokes a key immediately.
- The beacon is a UDP packet sent every 2 seconds on port `13309`. The beacon does not contain model names, chats, folders, or keys. [PRIVACY.md](PRIVACY.md#network-behavior) lists the beacon contents.
- Shoggoth stores keys for connected servers in the settings file with mode `600`.

## Agent approval gate

Pi does not ask for permission before it acts. The `shoggoth/pi/shoggoth-gate.js` extension hooks `tool_call`. The extension enforces the approval mode (`ask`, `edits`, `auto`, `plan`). Reads inside allowed folders pass. Writes, edits, commands, and some reads outside allowed folders ask for approval, according to the mode. See [AGENT-RUNTIME.md](AGENT-RUNTIME.md#approval-gate) for the full behavior.

The gate is a policy prompt, not a sandbox. A command that you approve runs with your user privileges. When the model or its input is not trusted, run the agent against recoverable folders or inside a container.

These controls are related.

- Pi runs with project trust declined (`--no-approve`, `defaultProjectTrust: never`). A folder cannot load its own Pi extensions.
- Pi skill discovery is off. The model sees only skills enabled on the Skills page.
- Pi starts offline. Pi telemetry and update checks are off.

## Web search and page reading

`web_search` and `read_page` are gated like tools that can change external state. Each search and each page read asks for approval in every mode except `auto`. **Allow for this session** applies to that tool only. Before the browser starts, a page read refuses an address on this computer or on its local network. Shoggoth also refuses such an address again on redirects that Shoggoth follows itself for type checks and PDF downloads. Lightpanda can follow its own redirects and requests while it renders a page. Shoggoth does not check those Lightpanda requests one by one. A public page that redirects to, or loads from, a local address is a known gap. If `robots.txt` refuses automatic readers, Shoggoth reports that result and does not fetch the page another way. Before use, Shoggoth checks the Lightpanda download against the SHA256 value published by GitHub. Shoggoth sets `LIGHTPANDA_DISABLE_TELEMETRY=true` for every Lightpanda run.

## Supply chain

- Before use, Shoggoth verifies downloaded components against pinned or published checksums. These components include llama.cpp, Pi, Pocket TTS for speech mode, Lightpanda, and AppImage build inputs. `speechmode.py` keeps the speech mode checksums. Pocket TTS fetches its own voice models at revisions pinned in the Pocket TTS build. The Pocket TTS server listens on `127.0.0.1` only and has no token. Another local program can ask Pocket TTS to speak. Pocket TTS reads and writes only its own cache. Shoggoth verifies the Pi npm tarball against the registry SHA512 integrity value.
- Shoggoth downloads skills from links as plain files from `codeload.github.com` (40 MB limit, 3,000 files, no path escapes). Shoggoth does not execute downloaded skill files at install time. A model can run skill scripts only through gated tool actions that require approval in `ask` mode.
- User-added engines require one approval. The approval uses a fingerprint of the engine files. Any change asks for approval again. Shoggoth trusts engines bundled with Shoggoth. An engine file without a `run:` section (`engines.d/*.yaml`) is data. It can name an engine and describe how to recognize it, but it cannot contain a command. In such a file, `run`, `install`, `update`, `models`, `memory`, `capabilities`, and command keys are refused. A shipped `run:` section other than llama.cpp is a recipe. Shoggoth does not run that recipe as shipped. A built-in hosted service cannot be pointed at another address.

## Pi packages

A Pi package is npm code that runs inside Pi with user permissions. The user installs a package at their own risk. Shoggoth does not review package code. Before each install, Shoggoth asks the user to accept that risk. Shoggoth verifies each download against the npm SHA512 value. Shoggoth takes dependencies only from the npm registry. Shoggoth refuses a package that is not a Pi package. Shoggoth never runs an install script. Extension code runs inside Pi. The approval gate covers tool calls, not extension code. [AGENT-RUNTIME.md](AGENT-RUNTIME.md#pi-packages) gives the full behavior. A package switched off on **Advanced › Pi tools**, one at a time or all at once, is not given to Pi.

After install and after you turn the package on, package code runs in the Pi process with user permissions. The approval gate covers Pi tools, not extension code. For this reason, a package can do what any program on the computer can do. Shoggoth shows **Runs code on your computer** next to the package.

## Attachments

When you attach a file in a chat, Shoggoth writes the file as received and does not execute it. Shoggoth cleans the file name. Shoggoth refuses folder parts, control characters, and direction-changing characters in the name. One attached file is limited to 50 MB. Shoggoth reads a PDF with `pdftotext` or renders it with `pdftoppm` only when Poppler is installed. These tools do not use a shell. Shoggoth applies a 90-second limit to text reading and to each batch of 20 rendered pages. Shoggoth unzips a `.docx`, `.odt`, `.xlsx`, or `.ods` file in memory and reads its XML with Python `expat`. Python `expat` does not resolve external entities. Shoggoth refuses a part that unpacks past 64 MB. Shoggoth limits kept text to 2 MB. Shoggoth reads an old `.doc` or `.xls` file in memory with pure Python, using vendored `xlrd` and the Shoggoth `.doc` reader. Shoggoth does not run file content. Shoggoth does not pass file content to a shell.
