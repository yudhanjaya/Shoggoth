<h1 align="center"><img src="docs/banner.png" alt="Shoggoth 5.0: Mom, I'm a real app! Run AI models on your own computer, and put them to work" width="100%"></h1>

<p align="center"><b>Version 5.0</b></p>

[![Release](https://img.shields.io/github/v/release/yudhanjaya/Shoggoth)](https://github.com/yudhanjaya/Shoggoth/releases)
[![Downloads](https://img.shields.io/github/downloads/yudhanjaya/Shoggoth/total.svg)](https://github.com/yudhanjaya/Shoggoth/releases)
[![License: MIT](https://img.shields.io/github/license/yudhanjaya/Shoggoth)](LICENSE)
![Platform](https://img.shields.io/badge/platform-Linux%20x86__64-blue)
[![Stars](https://img.shields.io/github/stars/yudhanjaya/Shoggoth?style=social)](https://github.com/yudhanjaya/Shoggoth)

# Run local AI on Linux

Created by: @yudhanjaya, Claude Sonnet 5.5, Claude Opus 5.5, Deepseek 4.1

Shoggoth is a Linux application for local AI models. Local AI can require many tools, configuration choices, and technical terms. Shoggoth provides a single interface for models, chat, jobs, skills, and monitoring. 

With Shoggoth, you can:

- Chat with a local or connected model.
- Let a model read files, edit files, and run commands in a folder.
- Run long tasks as jobs.
- Share models with other Shoggoth instances on a local network.
- Use an OpenAI-compatible server or the `shoggoth` CLI from other apps and agents.

Shoggoth includes llama.cpp, the Pi agent runtime, the Lightpanda browser for page reading, and a set of bundled skills. The application is a single-process Python service with one HTML user interface. 

Shoggoth uses a default 128k context window. You can change model and context settings when needed. For long local-model work, Shoggoth uses jobs instead of subagents.

Model recommendations are based on personal testing, community feedback, and benchmark data.

**[⬇ Download for Linux](../../releases/latest)** · [Install](#install) · [Read the docs](shoggoth/docs.md)

![Shoggoth working in a folder: the model found the bug, fixed it with a one-line edit and ran the tests, with the model in its beaker on the right](docs/screenshots/chat.png)

## Install

1. **Download** `Shoggoth-<version>-x86_64.AppImage` from the [latest release](../../releases/latest).

2. **Install it as an application, or run it directly.**

   To install with Gear Lever, add the AppImage in Gear Lever.

   To run the AppImage directly, use these commands:

   ```bash
   chmod +x Shoggoth-*-x86_64.AppImage
   ./Shoggoth-*-x86_64.AppImage
   ```

3. **Check the system requirements.**

   You need Linux x86_64 with glibc 2.34 or newer. Examples are Ubuntu 22.04, Debian 12, Fedora 35, and Linux Mint 21, or later versions. You also need OpenSSL 3, zstd, and libdrm. For GPU acceleration, install your graphics driver. The first setup can download required components.

   If FUSE is not available, run the AppImage with `--appimage-extract-and-run`.

After setup, Shoggoth opens a new chat in your home folder.

![A new chat in the home folder, with the model ready on the right](docs/screenshots/welcome.png)

## Work with control

Shoggoth includes tools for chat, folder work, and background jobs.

- Each chat has four approval modes: **Ask first**, **Edit freely**, **Do everything**, and **Look only**.
- Tool cards show each step. Edit cards show a diff.
- Approved commands run with your user permissions. Approval controls are not a sandbox.

![Shoggoth asking before it runs a command](docs/screenshots/work-approve.png)

For long-running work, use **jobs**. Give a goal and a completion check. Shoggoth runs one job at a time and keeps other jobs in a queue.

| | |
| --- | --- |
| ![Jobs: one needs you, one working, one in line, and finished jobs with changes to review](docs/screenshots/jobs.png) | ![A stuck job: the error, what it tried, and Start fresh, Keep going or Stop](docs/screenshots/job-stuck.png) |

You can organize chats and jobs in projects, and you can search message text.

![All chats: projects as folders, chats as documents, two selected to move](docs/screenshots/all-chats.png)

## Privacy and network use

Shoggoth stores chats, jobs, skills, and settings on your computer in `~/.local/share/shoggoth/` and `~/.config/shoggoth/`.

Shoggoth can use the network when you request or approve a network action. Network actions include model downloads, update checks, skill downloads from a pasted link, Pi package installs, web search, page reading, and communication with connected servers. When you use a model on a connected remote server, chat content for that chat goes to that server. LAN sharing sends a small UDP beacon on your local network and accepts paired HTTPS connections.

For full details, see [Privacy and data](docs/PRIVACY.md) and [Security model](docs/SECURITY.md).

## Built-in skills

Shoggoth includes bundled skills. You can turn them off on the Skills page and add more from a GitHub link.

![Skills: add skills from a GitHub link, and the ones that come with Shoggoth, each with a switch](docs/screenshots/skills.png)

| Skill | Function |
| --- | --- |
| `good-code` | Guides small, safe, and checked code changes. Based on [Ponytail](https://github.com/DietrichGebert/ponytail). |
| `review-code` | Reviews changes or audits a repository and reports findings without changing code. Based on Ponytail. |
| `web-design-taste` | Provides web design rules, palettes, and font guidance. Based on [Taste](https://github.com/Leonxlnx/taste-skill) by Leonxlnx. |
| `check-with-code` | Uses code to calculate exact answers for math, dates, percentages, and file totals. |
| `diagrams` | Creates Mermaid diagrams that render in chat. |
| `markdown-writing` | Writes clear Markdown for replies and files. |
| `start-a-job` | Converts a large request into a background job. |
| `writing-skills` | Helps write a reusable skill. |

Shoggoth also includes selected skills from **[Superpowers](https://github.com/obra/superpowers)** by Jesse Vincent.

| Skill | Function |
| --- | --- |
| `using-superpowers` | Checks for a relevant skill before answering. |
| `brainstorming` | Explores requirements before building. |
| `writing-plans` | Writes a step-by-step plan before code changes. |
| `test-driven-development` | Uses tests before implementation. |
| `systematic-debugging` | Finds the cause before a fix. |
| `verification-before-completion` | Verifies work before completion claims. |

## Speech

Enable Speech mode to read answers aloud. Shoggoth downloads about 230 MB on first setup. Speech runs on your computer with Kyutai [Pocket TTS](https://github.com/kyutai-labs/pocket-tts). It supports English, French, German, Italian, Spanish, and Dutch. The 27 Pocket TTS voices can speak each supported language. 

## Themes

Shoggoth includes fifteen themes.

| | |
| --- | --- |
| ![Braun T3](docs/screenshots/theme-braun-t3.png) | ![Teenage Engineering](docs/screenshots/theme-teenage-engineering.png) |
| **Braun T3** | **Teenage Engineering** |
| ![Monokai Pro](docs/screenshots/theme-monokai-pro.png) | ![GitHub Light](docs/screenshots/theme-github-light.png) |
| **Monokai Pro** | **GitHub Light** |

## Why the name?

 [Shoggoth on Wikipedia](https://en.wikipedia.org/wiki/Shoggoth). Also:

<img width="1357" height="758" alt="image" src="https://github.com/user-attachments/assets/9d30246f-b926-4e1a-a035-3e43bfb1b242" />
<sub>Source: [Know Your Meme](https://knowyourmeme.com/sensitive/memes/shoggoth-with-smiley-face-artificial-intelligence)</sub>

Shoggoth draws each model as a creature in a glass tube. Larger models are drawn larger and with more visual detail.

![One family at three sizes: Qwen3.6 at 9B, 35B and 100B. The bigger the model, the bigger the creature, with more camera eyes and more hands holding pens, papers and keyboards](docs/readme/ladder.png)

The **Server** page shows live model requests.

![Server: the loaded model in its jar, a flask for Hermes's request as it writes, and the last minute of requests from each app](docs/screenshots/server.png)

## Documentation

- The [user guide](shoggoth/docs.md) is the guide inside the app.
- [How Shoggoth works](docs/ARCHITECTURE.md) describes the architecture and request flow.
- [The command line, for agents](docs/CLI-FOR-AGENTS.md) describes CLI control for scripts and agents.
- [All the documentation](docs/README.md) includes architecture, runtime, engines, security, privacy, and testing.

![Help: quick answers, then the full guide](docs/screenshots/help.png)

## Tested systems

- **Dikkenek**: Intel Xeon CPU E5-2697 v2, 128 GB DDR3 RAM, two AMD Radeon VII GPUs (32 GB VRAM).
- **Leviathan**: AMD Ryzen 5800X3D, 64 GB DDR4 RAM, Nvidia RTX 4080 Super and RTX 3080 (26 GB VRAM total).
- **Minarchist**: 6th generation Intel i5, 24 GB DDR4 RAM, GTX 1080 (10 GB VRAM).

![Advanced > Hardware: two graphics cards as machines at the back of a lab bench](docs/screenshots/hardware.png)

## License

Shoggoth is [MIT](LICENSE) licensed.
