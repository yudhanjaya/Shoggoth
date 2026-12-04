# Privacy and data

This document describes the data that Shoggoth stores and the network destinations that Shoggoth or its components can contact.

## Data storage

Local inference stays on this computer. Shoggoth sends chat content to a remote service only when you select a model on a remote server. Web search, page reading, downloads, update checks, sharing, and user-installed tools have separate network behavior. The [Network behavior](#network-behavior) section gives the details.

## Data locations

| Data | Location |
| --- | --- |
| Shoggoth settings, including keys for connected apps and servers (file mode `600`) | `~/.config/shoggoth/settings.json` |
| Secret for browser access to the Shoggoth page (file mode `600`) | `~/.config/shoggoth/ui-token` |
| Downloaded llama.cpp builds | `~/.local/share/shoggoth/llamacpp/<tag>/<backend>/` |
| llama.cpp state: presets, router state, and the view of the Models folder | `~/.local/share/shoggoth/llamacpp/` and `~/.local/share/shoggoth/views/llamacpp/` |
| Engine log shown in **Advanced > Server** | `~/.local/share/shoggoth/llamacpp/llama-server.log` |
| Links to imported models and engine views of the Models folder | `~/.local/share/shoggoth/` (`imported-models/`, `views/`) |
| Downloaded models | The folder that you selected (a **Models** folder with one subfolder for each engine), or the Hugging Face cache when you keep that location |
| Added skills and their enabled state | `~/.local/share/shoggoth/skills/` (skills written by models are under `sets/own/`) |
| Speech mode files: Pocket TTS, voice models, cached voice samples, and the Pocket TTS log | `~/.local/share/shoggoth/speech/` |
| Installed Pi packages | `~/.local/share/shoggoth/pi-packages/` |
| Files attached to a chat, and text or page pictures read from them (`<file>.txt`, `<file>.pages/`) | `attachments/` in the chat folder, or `~/.local/share/shoggoth/cowork/scratch/<chat>/attachments/` when the chat has no folder |
| LAN sharing files: certificate, private key, and hashes of paired client keys (folder mode `700`, file mode `600`) | `~/.local/share/shoggoth/lan/` |
| Downloaded Pi versions | `~/.local/share/shoggoth/pi/<version>/` |
| Lightpanda, the browser used for web page reading (two newest versions kept) | `~/.local/share/shoggoth/lightpanda/<version>/` |
| Chats, jobs, transcripts, worked folders, per-folder always-allowed commands, work copies awaiting review, and Pi configuration rewritten at each start | `~/.local/share/shoggoth/cowork/` |
| Display preferences | Browser local storage |

Shoggoth uses `XDG_CONFIG_HOME` and `XDG_DATA_HOME` when they are set.

To reset Shoggoth, delete `~/.config/shoggoth` and `~/.local/share/shoggoth`. Downloaded models remain in place unless the selected Models folder is inside those paths.

## Network behavior

Chat content stays on this computer unless you choose another destination. When you use a model on a connected server, Shoggoth sends that chat to that server. Web search and page reading send data only after you approve the action. Speech mode and attachment processing run locally, except for downloads that you request or approve.

- **Web search.** Before a search, Shoggoth asks for approval and shows the exact search words. If you approve the search, Shoggoth sends those search words to the selected search sources listed below. In the chat **Details** panel, you can turn web search off. In the same panel, you can give an email address to OpenAlex only. When you provide that email address, Shoggoth sends it to OpenAlex as part of OpenAlex requests.
- **Page reading.** Before a page read, Shoggoth asks for approval. If you approve the read, Lightpanda fetches the page and the resources that the page loads. Lightpanda obeys `robots.txt`. Shoggoth refuses addresses on this computer and on its local network before it starts the browser. Shoggoth also checks redirects that it follows itself for type checks and PDF downloads. For a PDF, Shoggoth downloads the file and reads it with `pdftotext`.
- **Chats with a folder.** A chat with a folder runs locally unless you use a connected remote model or approve a web action. Pi starts with telemetry and update checks off. Pi talks to your local engine. If you add your own extensions, MCP servers, or web tools to Pi, those components can use the network.
- **Speech and attachments.** Speech and attachment processing stay on this computer. Shoggoth does not use the microphone, and Shoggoth does not provide voice input. **Read aloud** runs Pocket TTS on this computer and keeps the WAV file only until the page plays it. The first time you play a voice sample, Pocket TTS makes that sample on the Speech page. Shoggoth keeps those samples. When you attach a file, Shoggoth writes the file to the chat folder and reads it there. Shoggoth, `pdftotext`, and `pdftoppm` can read attachment content. These components do not contact a remote service, except for downloads that you request.
- **LAN sharing.** LAN sharing starts when **Share my models with other Shoggoths on this network** is on. Shoggoth sends a small UDP beacon to port `13309` every 2 seconds. The beacon contains this computer name, a profile ID, the Shoggoth version, the gateway port, the certificate fingerprint, and the model count. The beacon does not contain model names, chats, folder names, or keys. Other Shoggoths that received the beacon and that are paired with this computer connect over HTTPS only. When you remove a pair, Shoggoth revokes that computer key immediately.
- **Connected servers.** Shoggoth does not include built-in online servers. Shoggoth contacts a server that you connect by address, or that you describe in your own `engines.d` file, only after you connect it. When you send a chat to a model on that server, the chat leaves this computer and goes to that server.
- **Server keys.** Shoggoth stores keys for connected servers in its settings file. The settings file uses mode `600`.

Shoggoth and its bundled components can contact these destinations.

- **Search sources:** `api.openalex.org`, `export.arxiv.org`, `api.crossref.org`, `eutils.ncbi.nlm.nih.gov`, `en.wikipedia.org`, `openlibrary.org`, `archive.org`, and `html.duckduckgo.com`. Shoggoth contacts these sources only when you approve a web search. Shoggoth sends only the search words, and the optional OpenAlex email when you provide it.
- **Web pages:** The site of a page that the model reads. Shoggoth contacts that site only when you approve the page read. Shoggoth fetches that page and the resources that the page loads. For Lightpanda runs, Shoggoth sets `LIGHTPANDA_DISABLE_TELEMETRY=true` and `LIGHTPANDA_DISABLE_CORE_DUMP=1`.
- **Skill links:** `codeload.github.com`. Shoggoth contacts this site only when you paste a skill link and Shoggoth downloads that repository skills.
- **npm registry:** `registry.npmjs.org`. Shoggoth uses this site to look for and download Pi updates, and to download Pi packages and their dependencies. Update checks ask for latest package versions. Automatic update checks cover these checks when they are enabled.
- **GitHub:** `api.github.com`, `github.com`, and `objects.githubusercontent.com`. Shoggoth uses these sites for Shoggoth and llama.cpp updates. You can turn off automatic update checks. Shoggoth also uses GitHub for llama.cpp builds that you install, for Pocket TTS setup when you enable speech mode, and for Lightpanda when you approve page reading. Shoggoth contacts servers that you connect under **Advanced > Engines** only at the address that you provided.
- **Hugging Face:** Hugging Face model repositories. Engines download models that you choose from Hugging Face. During speech mode setup, or when you turn speech mode on, Pocket TTS downloads the voice model for each selected answer language from `kyutai/pocket-tts-without-voice-cloning`, with no account and no token. When you add a model by link, Shoggoth reads the public file list of that repository. Gated models that require a login are not supported.
- **Piper voice samples:** `rhasspy.github.io`. Shoggoth contacts this site only when you play a voice sample on the Speech page. Shoggoth fetches each sample once and keeps it.
- **External links:** Benchmark and community sites linked from **How do I choose a model?**. Your browser opens these sites only when you click them. Shoggoth does not contact these sites by itself.
