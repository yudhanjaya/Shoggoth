# Shoggoth 5.0 release notes

Shoggoth 5.0 is a major release.

## New in 5.0

### llama.cpp

Shoggoth now runs llama.cpp directly.

- Shoggoth downloads ggml-org llama.cpp releases for your hardware: CPU-only, Vulkan, CUDA 12.8, CUDA 13.5, or ROCm 10.0. One `llama-server` router process serves models. The AppImage includes the CPU-only build, so a new install can start without an extra download.
- **Advanced > Engines** shows version, backend, and device. It includes update check, update, restart, and **Go back**. Model options are in `presets.ini`. **Go back** switches to an older version.

### Models and memory

- Model metadata and recommendations were cleaned up and updated based on personal testing.
- Hugging Face search uses an allowed-uploader list for quantization providers with consistent quality. Search shows allowed uploaders first, then orders by downloads, and hides repositories with no GGUF files.
- A user `models.yaml` can add to the recommended list. `replace: true` uses only your list.

### Engine support

- Shoggoth detects more than 20 local engines on any port, including Ollama, LM Studio, vLLM, SGLang, KoboldCpp, TabbyAPI, text-generation-webui, LocalAI, Jan, llama-swap, and TGI.
- Shoggoth also recognizes specialized engines (Strata, PolyStrata, Maya, NInfer, Basalt) and other Shoggoths. When several engines share a port, the Models page groups them as "Inference engine on port N".
- Each engine is one file in `engines.d`. The file describes identity, detection, communication, and optional `run:` behavior. A file without `run:` is data only. Shoggoth migrates 5.0 beta `providers/` folders and flat definitions at first start (`engines migrate`).
- You can connect any OpenAI-compatible server by address and key. You can also describe a service in your own `engines.d` file. No rebuild is required.

## Sharing

- Shoggoth can share models with other Shoggoths on a local network. Turn on **Share my models** and set a computer name. Another Shoggoth finds it under **Other Shoggoths** and pairs with a six-digit code.
- Both screens show a short fingerprint for comparison. Each paired computer gets its own key.
- Paired computers use HTTPS. The beacon runs every 2 seconds on UDP port `13309`. It carries the computer name, profile ID, version, gateway port, certificate fingerprint, and model count.

## UI and CLI

- The GUI was improved for smaller screens. The GUI is browser-based and opens in its own window when possible.
- Jobs and project organization were added. Chats and jobs can be organized and searched.
- A CLI lets other agents drive Shoggoth.

## Speech

- Enable Speech mode on the Speech page. Shoggoth downloads Kyutai Pocket TTS, about 230 MB with the first voice. It reads answers aloud on this computer in English, French, German, Italian, Spanish, or Dutch, with 27 voices.
- In a chat, the speaker button turns reading on and off. Right-click it to change voice and language. Reading has **Skip** and **Stop**, and each answer has **Read aloud**.
- Shoggoth does not listen. The 5.0 betas included voice input. Shoggoth removed that feature before 5.0. Shoggoth removes downloaded voice-input files.
- `/v1/audio/speech` uses speech mode when speech mode is on.

## Skills and tools

- A model can propose a skill with `save_skill`. Shoggoth shows the full `SKILL.md`, extra files, and risks, and asks for approval. Approval is required in every mode, including **Do everything**.
- Skills under **Written by your models** can be edited or deleted. **Make a skill from this chat** asks the model to distil what worked.
- **Advanced › Pi tools** installs, updates, and removes Pi packages from npm. Shoggoth asks you to accept risk before install. Shoggoth verifies downloads against npm checksums and does not run install scripts. Shoggoth does not review package behavior. Installed packages can be updated, removed, or turned off. **Use Pi tools** turns all Pi tools off.
- A new bundled skill, **review-code**, reviews changes or audits a repository and reports findings without changing code. It and **good-code** are based on Ponytail (MIT).

## Attachments

- A PDF is read with `pdftotext -layout` when Poppler is installed. A scanned PDF can be rendered into page pictures with `pdftoppm` for a model that can process pictures.
- Word (`.docx`), OpenDocument text (`.odt`), and spreadsheets (`.xlsx`, `.ods`) are read by Shoggoth. Each sheet becomes CSV. Old `.doc` and `.xls` files are also read.
- Extracted text or page pictures are stored beside the attachment, and the chat receives the path.
- Pairing with another Shoggoth during Getting ready can make this computer a client and avoid local model runtime download. **Also run models on this computer** reverses that choice.
