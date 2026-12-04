## What Shoggoth is

Shoggoth is an application for local AI on Linux. You can chat with a model, work in a folder, and run background jobs.

A model can answer questions, read files, write files, and run commands in a folder. Before a gated action runs, Shoggoth asks for approval. The approval mode controls when Shoggoth asks.

**Models**, **Skills**, and **Advanced** contain settings for this work.

<a id="the-components"></a>
## Parts of Shoggoth

This diagram shows the main parts of Shoggoth.

```mermaid
flowchart LR
    you["You"] --> app["Shoggoth: the window that you use"]
    app --> pi["Pi: the agent runtime that reads files and runs steps"]
    pi --> eng["An engine: software that runs the model"]
    app --> eng
    eng --> model[("The model: the AI itself")]
```

| Part | Function |
| --- | --- |
| **Shoggoth** | The window that you use. It shows the conversation, asks for approval, and manages models, jobs, and settings. |
| **Pi** | The agent runtime. With Pi, a model can read files, edit files, run commands, and use skills. Shoggoth includes Pi. |
| **An engine** | Software that loads a model into memory and serves inference. Shoggoth can run llama.cpp. Shoggoth can also connect to engines that already run on this computer, such as Ollama or LM Studio. You can connect an engine under **Advanced > Engines**. |
| **The model** | The AI model. A model is a large file that you download and keep. Most models are several gigabytes. |

A model can also run on another computer, such as another Shoggoth on your local network.

<a id="your-first-minutes"></a>
## First start

At first start, Shoggoth prepares the basic setup.

- You select where Shoggoth stores downloaded models.
- Shoggoth detects the hardware of your computer. It downloads the correct engine build. It configures the engine for your graphics card when possible.
- If you already have models or a local setup, Shoggoth detects them. If not, you select a first model and select **Start chatting**.

Model downloads can take time. The download time depends on your network connection. To show the first-run screen again, open **Help** and select **Run the welcome steps again**.

If you close the Shoggoth window, what Shoggoth does next depends on the window mode and the active work. In app or browser-tab mode, Shoggoth can exit after the last tab closes. If a job works, or a question waits for your answer, Shoggoth stays open.

## Permissions and data boundaries

Before you work in a folder, set the approval mode.

- **Ask first** is the default for a new chat. Shoggoth asks before it edits a file, writes a file, runs a command, or reads outside the allowed folders.
- **Edit freely** permits edits inside the allowed folders. Shoggoth asks before commands and before actions outside the allowed folders.
- **Do everything** does not show approval prompts from the approval gate. Use this mode only in a folder that you can recover.
- **Look only** prevents changes. Shoggoth can read files and propose changes.

These modes are policy controls. They are not a sandbox. An approved command runs with your user permissions.

A job can edit files in its working folder without an edit prompt for each file. A command that is not on the **Always allow** list of the folder still waits for your approval. If you use **Work on a copy**, the original folder stays unchanged until you apply the changes that you select.

For network behavior and storage locations, see [Privacy](#privacy).

<a id="chatting"></a>
## Chat

Open **Chat** and type a message. The bar under the title shows the model in memory. You can select a model to load it now, or you can send a message. Shoggoth then loads the model.

Models load into graphics memory and, when necessary, into system memory (RAM).

The first answer can take more time because the model must load. Later answers are normally faster. Select **Unload** in the same bar to free graphics memory.

- The left side lists conversations. Jobs that you start in a chat appear under that chat. Select a conversation to continue it. To delete a conversation, move the pointer over it and select the cross.
- The pill at the top shows the model speed in tokens per second. A token is a unit of text that a model uses.
- Some models produce thinking text before the answer. The *How it thought* fold shows that text when it is available.
- If an answer takes time, you can type another message. Shoggoth sends it when the model is ready. Select **Stop** to cancel the current action.
- The side panel has three tabs. **Jobs** shows background jobs. **Changes** shows the files that a job changed. **Details** shows the folder, the approval mode, the selected model, the context use, and the active skills.

A new chat works in your **home folder** if you do not select another folder. Its approval mode starts at **Ask first**. For project work, select the project folder with the folder button under the message box.

### Web search in chat

When a question needs recent information, the model can use **web search**. Before each search, Shoggoth asks for approval and shows the exact search words. Select **Allow for this session** to stop the search prompts in that chat. Search results contain titles, links, and short pieces of text.

The search sources include OpenAlex, arXiv, Crossref, PubMed, Wikipedia, Open Library, and the Internet Archive. DuckDuckGo HTML results are a best-effort web source.

Shoggoth can narrow a search to papers, background reading, books, or the open web. To turn web search off for a chat, use **Web search** in the **Details** panel. In that panel, you can also give an email address for OpenAlex.

Lightpanda reads web pages. Lightpanda is a browser component. Shoggoth downloads it from GitHub the first time a chat needs it, and only after you approve. Lightpanda obeys the `robots.txt` file of each site.

Shoggoth limits long pages to 40,000 characters. When `pdftotext` is installed, Shoggoth can read the text of a PDF.

<a id="working-in-a-folder"></a>
## Work in a folder

Select a folder with the folder button under the message box, or change the folder from the chip at the top of the chat. In that folder, Shoggoth can do three kinds of work.

- It can read files and search in files.
- It can write new files and edit files that exist. You can inspect each change.
- It can run commands, such as a test or a list of files.

Examples:

- *"Look through this folder and tell me what it is for."*
- *"Write a README for this project."*
- *"Find where the settings are saved and explain it."*

Each step appears as a card in the conversation. A card shows what the model read, what it changed, or what it ran, and what the tool returned. Select a card to open it. Edit cards show the removed lines and the added lines.

You can give a folder to Shoggoth at any time. You can also change the folder from the **Details** tab. To add another folder, select **+ Folder** at the top.

A new additional folder starts as **look only**. The model can read the folder, but the model cannot change it. Select the permissions label to permit changes in that folder.

If you delete a conversation, the files that the conversation changed stay unchanged.

<a id="projects-and-finding-old-chats"></a>
## Projects and search

A **project** groups chats and jobs that belong together. The sidebar lists projects first, and then the recent chats.

To **create a project**, select **+ New** next to **Projects** in the sidebar, or select **New project** on the **All chats** page. Give the project a name and a color. You can also set a **home folder**. New chats and jobs in that project start in that home folder.

To **move a chat to a project**, drag the chat onto the project in the sidebar. Alternatively, use **Move to a project…** in the **⋯** menu of the chat. When you move a chat, its jobs move with it.

When four or more chats work in the same folder, Shoggoth can offer to group them into a project.

**See all projects** and **See all chats** open the **All chats** page. On that page, projects appear as folders. Chats appear as documents. Jobs appear as documents with a round arrow. Select a folder to open it. Inside a project, you can start a new chat or job, and you can change the project home folder. You can also write **standing instructions**. Every chat and job in the project reads those instructions.

Select several chats to move them or delete them together, or drag them onto a folder. **Grid** and **List** change the view.

The search boxes at the top of the sidebar and on the **All chats** page search chat names, job goals, and message text.

To **delete a chat**, open the chat and select **Delete this chat…** in its **⋯** menu. Alternatively, move the pointer over the chat in the sidebar and select **✕**. To delete many chats, open **All chats**, select the chats, and select **Delete them**. When you delete a chat, Shoggoth removes its history and its jobs. The files in your folders stay unchanged.

If you remove a project, Shoggoth does not delete its chats, jobs, or folder. The chats and jobs return to **Not in a project**.

<a id="pictures-and-files"></a>
## Pictures and files

Some models can process pictures. Their model card shows **Understands pictures**. If you use such a model, select **Add a picture…** next to the message box. You can also paste or drag up to four pictures.

Shoggoth makes large pictures smaller before it sends them to the model. This reduces the use of the context window. The picture button does not appear for models that cannot process pictures.

The paperclip button, **Attach a file**, adds a file to the next message. You can also drop a file onto the message box. Shoggoth saves the file in the `attachments/` folder of the chat.

Shoggoth reads text and code files directly. Shoggoth can also read PDF, Word, OpenDocument, and spreadsheet files (`.xlsx`, `.xls`, `.ods`). Shoggoth converts these files to text or CSV.

If a PDF contains no text, such as a scan, Shoggoth can make its pages into pictures with `pdftoppm` for a model that understands pictures.

<a id="speech"></a>
## Speech

Speech mode reads the answers of Shoggoth aloud. Speech mode can set itself up at first start. When the page detects that auto setup has not run, the page can start the one-time setup. You can also enable speech mode on the Speech page with **Enable Speech Mode**. Setup downloads Pocket TTS and the voice model for the selected language. The download size is about 230 MB for the first language.

Shoggoth does not listen. Shoggoth has no voice input.

Speech mode supports English, French, German, Italian, Spanish, and Dutch.

- **Select voice and language** sets the answer language and the voice. Every voice can speak all six languages. Each voice sounds most natural in its original language. Select ▶ to hear a sample, then select **Use this voice**. If you select another answer language, Shoggoth can download files on first use.
- With **Read every answer aloud** on, Shoggoth reads the answers as they arrive. **Skip** moves to the next sentence. **Stop** ends the playback. Each answer also has a **Read aloud** button. Shoggoth skips code and tables, and it reports that they are present.
- In a chat, the speaker button beside the message box turns the spoken answers on or off. If you turn them off, Shoggoth also stops the current playback. The chip beside the button shows the language and the voice, for example `EN · Alba`. Select the chip, or right-click the speaker button, to change them.

Speech runs on the processor. **Turn off** stops the speech playback, but it keeps the downloaded files.

<a id="jobs"></a>
## Jobs

A **job** is background work. You give Shoggoth a goal and a completion check. Shoggoth runs the job in rounds until the check passes or the job reaches a limit.

Open **Jobs** from the menu. The Jobs page groups jobs as **Needs you**, **Working**, **In line**, **Paused**, and **Finished**.

<a id="starting-a-job"></a>
### Start a job

Select **Start a job** on the Jobs page. You can also ask for a job in a chat. A chat can fill the job form, but the chat does not start the job automatically. Check these fields.

- **What should it get done?** Describe the goal in plain words.
- **Where does it work?** A job works in a project folder. **Work on a copy** is the safer choice. The original folder stays unchanged until you apply the changes that you select. Select **the folder itself** only when you can recover the folder.
- **How will it know it is done?** Use a command that succeeds, such as `python3 -m pytest -q`, or a text description. Shoggoth runs the command after each round. **Try the check now** runs the check one time before the job starts.
- **Limits** set the maximum number of rounds and the maximum time.
- **When should it check in with you?** Select **Only when it is stuck**, **after every round**, or **never**.

A job edits files in its working folder without a prompt for each edit. A command that is not on the **Always allow** list of the folder still waits for your approval.

<a id="one-donkey-at-a-time"></a>
### Job queue

Only one job runs at a time. The other jobs wait **in line**. Select **Move up** to move a job in line to the front.

<a id="watching-a-job"></a>
### Watch a job

Each job has its own screen. The screen shows the goal, the round, the elapsed time, and the check status. **Rounds** shows what changed in each round and what the check returned. **Right now** shows the current action. **Full transcript** shows the complete record.

You can select **Pause**, **Stop**, or leave a **note for the next round**.

If two rounds in a row do not move the check closer, the job pauses and shows a message that says the job is stuck. The message shows the error and the attempts. **Start fresh** clears the model memory of the job and adds a short note about the previous attempts. The files keep the changes that the job made so far. **Keep going** continues with the same history. **Stop** ends the job.

<a id="when-it-finishes"></a>
### Finish a job

When a job on a copy finishes, open its **Changes** tab. Select a file to inspect the diff. Select the files that you want. Select **Apply** to copy those changes into your folder.

**Throw away the copy** deletes the copy. For a job that worked in the folder itself, **Changes** shows what changed, but the changes are already in the folder. **Chat about this job** opens a chat in the same folder, with the job context.

If you close Shoggoth while a job works, the job returns as **Interrupted**. Select **Continue** to resume the job. Shoggoth stays open while a job works, or while a question waits for your answer.

**Note:** Use folders that you can recover for model work. Keep a backup of important folders.

<a id="staying-in-control"></a>
## Stay in control

In the **Details** panel, under **How careful**, select the approval mode.

| Setting | Behavior |
| --- | --- |
| **Ask first** | Reads inside the allowed folders can proceed. Before every edit, write, or command, Shoggoth shows **Allow**, **Allow for this session**, or **Don't allow**. For a command, Shoggoth can also show **Always allow**. |
| **Edit freely** | Edits inside the allowed folders proceed. Commands and actions outside the folders still ask. |
| **Do everything** | The approval gate does not show prompts. Use only in a folder that you can recover. |
| **Look only** | The model can read and propose, but it cannot change files or run commands. Reads outside the allowed folders can still ask. |

You can change the setting while a task runs. If the model asks for permission outside the selected folder, the card states that fact.

**Always allow** remembers a command for that folder, such as `python3 -m pytest`. It applies when the full command line contains only allowed commands. Shoggoth never offers it for commands that can do anything, such as `rm`, `curl`, or `sh`. Shoggoth also does not offer it for inline code commands, such as `python3 -c …` or `node -e …`. To remove an allowed command, select the folder name at the top, then select **Remove**.

An approved command runs with your user permissions. Read the card before you select **Allow**.

<a id="skills"></a>
## Skills

A **skill** is a file of instructions that the agent can read for a specific task. Skills can help the agent make plans, find and correct errors, draw diagrams, write documents, and do other tasks.

Shoggoth includes bundled skills. Open **Skills** to turn a skill on or off.

- **Shoggoth basics** includes skills for safe code changes, code review, exact calculations, diagrams, Markdown text, job creation, and skill writing.
- **Superpowers** includes methods for brainstorming, planning, test-driven development, debugging, and verification.
- **Taste** includes web-design rules and checks.

**To add skills from GitHub, paste a link.** On the Skills page, paste a GitHub address that contains skills, for example `https://github.com/owner/repository`. Then select **Add skills**. You can also paste a link to a folder inside a repository. Shoggoth finds every folder that contains a `SKILL.md` file.

**Skills that you made** go in `~/.local/share/shoggoth/skills/mine` (or `$XDG_DATA_HOME/shoggoth/skills/mine` when set). Put a folder that contains a `SKILL.md` file in that location. The skills appear on the Skills page as **My skills**.

**Skills that your models write** start as proposals. When a model proposes a skill, Shoggoth shows the full skill and any extra files. You can select **Save**, **Save and turn on**, or **Don't save**. This approval appears in every mode, also in **Do everything**. Saved skills appear under **Written by your models**. You can edit them or delete them. In a chat menu, **Make a skill from this chat** asks the model to distil what worked.

**Pi tools** are under **Advanced › Pi tools**. You can install them, update them, and remove them at your own risk. Pi packages run third-party code on your computer.

- Install skills only from people that you trust. A skill contains instructions that the model follows. Some skills include scripts.
- Fewer skills are better for small models. Each enabled skill adds instructions to the model context.
- In a folder chat, type `/` to select a skill by name.
- Skills work in every chat.
- The changes apply from your next message.

<a id="diagrams-and-documents"></a>
## Diagrams and documents

Ask for a diagram. Describe what you want the diagram to show. Shoggoth can render a Mermaid diagram in the chat. The diagram card includes **Copy code** and **Save as image**.

If a diagram fails to render, Shoggoth shows the error and an **Ask the model to fix it** button.

Replies can also contain tables, lists, links, quotes, and code blocks. In a folder chat, you can ask the model to write a document to a file.

<a id="choosing-and-managing-models"></a>
## Models

Open **Models**. The page lists the models on your computer and the models from connected sources. The page groups the models by size. **Small** models use less than 10 GB of graphics memory. **Medium** models use 10 to 24 GB. **Large** models need more memory and can take more time to start.

A line at the top shows the model sources: llama.cpp on this computer, connected servers, online services, and other Shoggoths. If a source is not available, the page reports that condition. **Manage in Engines** opens **Advanced > Engines**.

- **Installed** shows the models that you have. **Recommended for this computer** shows the models that Shoggoth recommends for this system.
- **Get it** downloads a model in the background.
- **Add models from other sources** adds a model from a Hugging Face link or a local folder. It can also detect models in locations that other tools use.
- **Chat with it** starts a chat with the model. **Settings** changes the model options. If you select a model in chat, Shoggoth loads it and can unload another model.
- Shoggoth stores models in the folder that you selected. It keeps one subfolder for each engine.

The model card shows fit information: **Runs well**, **Tight**, or **Too big for this computer**. This estimate compares the needs of the model with the free graphics memory.

For folder work, select a model with good tool-calling behavior. Shoggoth selects the recommended models for that purpose.

The **Memory** menu in the chat model bar sets the context window. Shoggoth uses 128k by default. The **Details** panel shows the context use and gives **Make room** when necessary.

You can change devices, backend options, and other model options in **Settings for one model**. Chat loads the model with the context size that you select in the model bar.

<a id="connecting-a-server-of-your-own"></a>
## Connected servers

Shoggoth runs llama.cpp. You can also connect servers that you run yourself.

1. Open **Advanced > Engines** and find **Connect an engine you run**.
2. Select Ollama, LM Studio, llama.cpp, Strata, Maya, Unsloth, or **Another server** for an OpenAI-compatible server.
3. Enter the server address. If the server needs a key, add an API key.
4. Select **Connect**.

The models of the server appear in the model picker as `<server name>/<model>`.

Shoggoth does not start, stop, update, install, or free memory for a connected server. Start the server yourself. If the server shares a graphics card with Shoggoth llama.cpp, manage the memory yourself. **Remove** removes the connection record from Shoggoth.

<a id="models-online"></a>
## Models online

Shoggoth does not include built-in paid cloud services. If you want to use a model on another computer or service, connect it as a server.

- In **Advanced > Engines**, **Connect an engine you run** accepts an address and a key. Select **Another server** for an OpenAI-compatible server.
- A file in `~/.local/share/shoggoth/engines.d/` can describe a service by name or API format. You do not need to rebuild Shoggoth. See [docs/ENGINES.md](../docs/ENGINES.md).
- Shoggoth stores keys in its settings file. After you save a key, the UI shows only the last four characters of the key.
- A chat on a remote model shows a label that says the data leaves your computer. The messages that you send to that model go to that server.

<a id="other-computers-on-your-network"></a>
## Other computers on your network

A computer that runs Shoggoth can use the models on this computer. This computer can also use the models on that computer. Both computers must approve the pairing.

- On the **Server** page, turn on **Share my models** and set a computer name.
- The other computer finds this computer under **Other Shoggoths**. Start the pairing. This computer shows a six-digit code and the name of the other computer. Enter the code on the other computer.
- After the pairing, compare the fingerprint that **Check this matches on the other computer** shows. Each paired computer gets its own key.
- Paired computers use HTTPS. **Remove** revokes a key immediately.
- The requests from the other computer appear on the Server page.

If you pair during Getting ready before you download a local model, Shoggoth can use the paired computer as the model source. Select **Also run models on this computer** to run models locally.

The sharing is for Shoggoth instances. For other programs, use the address and the key on the **Server** page.

<a id="tuning"></a>
## Tuning

**Advanced > Tuning** can test llama.cpp settings to make a model faster on your computer. It tries changes one at a time, and it keeps the changes that give a clear improvement.

- For models on llama.cpp, Shoggoth can tune batch sizes, flash attention, threads, the backend, and the graphics card selection.
- A model can be tuned, already optimal with the standard settings, out of date, or not tuned. **Test speed** measures the performance without changes to the settings.
- Tuning needs graphics cards for the measurement. Shoggoth shows the plan and waits for your approval.

<a id="using-your-models-in-other-apps"></a>
## Use your models in other apps

**Advanced > Server** gives an address and a key for OpenAI-compatible tools. The Server page also shows the live request activity.

<a id="using-shoggoth-from-the-command-line"></a>
## Use Shoggoth from the command line

You can control Shoggoth from a terminal while Shoggoth runs. Scripts and other AI tools can use this interface.

| Command | Function |
| --- | --- |
| `shoggoth status` | Shows whether Shoggoth runs, which model is loaded, and the job status. |
| `shoggoth models` | Lists the available models. |
| `shoggoth endpoint` | Shows the address and the key of the local model endpoint. |
| `shoggoth tasks` | Lists the chats and their jobs. |
| `shoggoth chat "Explain this folder" --folder .` | Starts or continues chat work in a folder. |
| `shoggoth job start "Make the tests pass" --folder . --check "python3 -m pytest -q"` | Starts a job. |
| `shoggoth job watch ID` | Watches a job until it finishes or needs input. |
| `shoggoth job pause`, `resume`, `fresh`, `stop` | Controls a job. |
| `shoggoth job changes ID`, `shoggoth job apply ID` | Shows and applies the job changes. |
| `shoggoth pending` | Lists the pending approval questions. |
| `shoggoth answer QUESTION allow` | Answers an approval question. |

You can shorten an ID to a unique prefix. Add `--json` for machine-readable output. `shoggoth help` lists the commands.

Shoggoth still asks before gated actions. The CLI works only on this computer.

<a id="advanced-pages"></a>
## Advanced pages

**Advanced** contains optional pages.

- **Hardware** shows the graphics cards that Shoggoth detects, the telemetry, and the device selection.
- **Engines** shows managed engines, connected servers, discovered servers, and updates. The llama.cpp card includes the engine status and restart actions. The **Restart the helper** action in **Help** restarts the llama.cpp engine that Shoggoth manages.
- **Engine settings** shows the engine configuration options.
- **Themes** changes the appearance of the UI.
- **The agent helper** on the Skills page shows the Pi version and the update controls.

<a id="privacy"></a>
## Privacy

Shoggoth stores chats, jobs, skills, and settings on your computer. For the full storage locations and the network behavior, see [Privacy and data](../docs/PRIVACY.md).

Summary:

- Local inference stays local. If you select a model on a connected remote server, the chat content goes to that server.
- Web search and page reading send data only after you approve the action.
- Downloads, update checks, skill installs, Pi package installs, and sharing can contact the network services that [Privacy and data](../docs/PRIVACY.md) describes.
- To reset the local Shoggoth data, delete `~/.config/shoggoth` and `~/.local/share/shoggoth`.

<a id="when-something-goes-wrong"></a>
## Troubleshooting

**The answer does not start, or it is slow.** The model can still load. The model can also be too large for the available graphics memory. Close heavy programs, or select a smaller model.

**The model has a small context window.** Check the model bar. If available, select a larger **Memory** value, such as 128k. Shoggoth loads the model again.

**The model printed tool text and did not do the task.** Ask again with a simpler instruction, or select a model with stronger tool-calling behavior.

**Shoggoth asks for permission again and again.** That is expected in **Ask first**. Use **Allow for this session**. Use **Always allow** for a safe command that you use more than once. Use **Edit freely** in a folder that you trust.

**A diagram did not render.** Select **Ask the model to fix it**. If it fails again, ask for a simpler diagram.

**The answers are not read aloud.** Check the Speech page and the speaker button. Enable speech mode if it is off. If the setup failed, read the error and select **Try again**.

**Shoggoth does not read an attached PDF.** To read the text of a PDF, Shoggoth needs `pdftotext` from Poppler (`poppler-utils`). A scanned PDF needs page pictures and a model that can process pictures.

**Shoggoth cannot install a Pi tool.** Shoggoth installs Pi packages from the npm registry only. It refuses packages that are not Pi packages, and it refuses packages with dependency sources that it does not support.

**Another computer does not appear under Other Shoggoths.** Both computers must be on the same network. Sharing must be on. The network must allow UDP port `13309`. The pairing needs the six-digit code.

**"The Pi agent is not installed."** This message appears when you run from source and Pi is not available.

**The app does not open.** Shoggoth needs Linux x86_64 with glibc 2.34 or newer, OpenSSL 3, zstd, and libdrm. If AppImage FUSE fails, run with `--appimage-extract-and-run`.

**Something else is wrong.** Open **Advanced > Server** for the activity log. Use **Help > Restart the helper** to start the managed llama.cpp engine again.

<a id="terms-used"></a>
## Terms

- **Model**: an AI model file or a service model.
- **Source**: the place that a model comes from, such as local llama.cpp, a connected server, or another Shoggoth.
- **Engine**: software that loads a model and serves inference.
- **Connected server**: a server that you run or control, and that you connect by address.
- **Approval mode**: the setting that controls how careful Shoggoth is about gated actions.
- **Skill**: a file of instructions for the agent.
- **Pi package**: an npm package that adds extensions, skills, prompts, or themes to Pi.
- **Token**: a unit of text that a model uses.
- **Context window**: the number of tokens that a model can keep in its active context.
- **Backend**: the part of an engine that runs on the hardware, such as CUDA, Vulkan, ROCm, or CPU.
- **Job**: background work that runs in rounds until a check passes or the job reaches a limit.
