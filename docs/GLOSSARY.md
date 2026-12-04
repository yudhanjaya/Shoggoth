# Glossary

This glossary gives the controlled project terms for the Shoggoth documentation. It supports an ASD-STE100 Issue 9 editorial rewrite. It is not an ASD-STE100 certification.

## How to use this glossary

- Use the term with the part of speech and meaning given in this table.
- Do not replace a term with another term that has a different referent.
- Keep product names, user interface (UI) labels, commands, paths, keys, and quoted output in their original form.

## Terms

| Term | Part of speech | Meaning in Shoggoth | Use notes |
| --- | --- | --- | --- |
| Shoggoth | noun (technical noun) | The application described in this repository. | A product name. Do not change the name. |
| Pi | noun (technical noun) | The agent runtime that Shoggoth starts for chats and jobs. | A product name. Do not change the name. |
| llama.cpp | noun (technical noun) | The engine project that Shoggoth uses to run local models. | A product name. Do not change the name. |
| model | noun (technical noun) | An AI model file or service model that Shoggoth can use. | Do not use model for engine, server, or source. |
| engine | noun (technical noun) | Software that loads a model and serves inference. | An engine can be managed by Shoggoth or run by the user. |
| managed engine | noun (technical noun) | An engine that Shoggoth can start, stop, or configure. | llama.cpp is the shipped managed engine. |
| connected server | noun (technical noun) | A server that the user runs or controls and that Shoggoth connects to by address. | Shoggoth does not start, stop, update, or free memory for a connected server. |
| connection | noun (technical noun) | The saved record that identifies a connected server by address, key, and engine type. | Do not use connection for the engine process. |
| source | noun (technical noun) | The place from which a model comes. | A source can be llama.cpp, a connected server, a found engine, or another Shoggoth. |
| UI server | noun (technical noun) | The local HTTP server that serves the Shoggoth page and `/ui/*` routes. | Do not use UI server for gateway. |
| gateway | noun (technical noun) | The OpenAI-compatible HTTP server that serves `/v1/*` routes for other apps and paired Shoggoths. | The gateway is not the UI server. |
| router | noun (technical noun) | The Shoggoth component that selects and prepares the engine for a model request. | Do not use router for the network device unless a network device is explicitly meant. |
| chat | noun (technical noun) | A conversation in the Shoggoth UI or command line interface (CLI). | A chat can have a folder and an approval mode. |
| task | noun (technical noun) | A unit of agent work that Shoggoth runs. | A chat and a job are tasks. Do not use task for every chat. |
| job | noun (technical noun) | A background task that runs in rounds until a completion check passes or a limit is reached. | A job is a task. It is not the same as a chat. |
| project | noun (technical noun) | A group of chats and jobs in the Shoggoth UI. | A project can have a home folder and standing instructions. |
| folder | noun (technical noun) | A directory in the file system. | Specify the folder type when needed: working folder, additional folder, model folder, scratch folder. |
| working folder | noun (technical noun) | The folder in which a chat or job works. | The working folder is the primary folder for that task. |
| additional folder | noun (technical noun) | A folder that the user adds to a chat in addition to the working folder. | An additional folder can be read-only. |
| work copy | noun (technical noun) | A copy of a folder that a job uses for changes. | Changes in a work copy do not change the original folder until the user applies them. |
| Models folder | noun (technical noun) | The folder where Shoggoth stores or organizes model files. | A UI/product term. Keep its capitalization in prose when it names the UI location. |
| approval gate | noun (technical noun) | The control that asks for approval before a gated tool action runs. | The approval gate is a policy control. It is not a sandbox. |
| approval mode | noun (technical noun) | The setting that controls how careful a chat or job is about gated actions. | The modes are **Ask first**, **Edit freely**, **Do everything**, and **Look only**. |
| Ask first | noun (UI label) | The approval mode that asks before edits, writes, commands, and some reads outside allowed folders. | A UI label. Keep the exact text. |
| Edit freely | noun (UI label) | The approval mode that permits edits in allowed folders and asks for commands and out-of-folder access. | A UI label. Keep the exact text. |
| Do everything | noun (UI label) | The approval mode that does not show approval prompts from the gate. | A UI label. Keep the exact text. It is not a sandbox. |
| Look only | noun (UI label) | The approval mode that prevents changes and permits read-only work. | A UI label. Keep the exact text. |
| skill | noun (technical noun) | A set of instructions that the agent can read for a task. | A skill can include scripts. Install skills only from trusted sources. |
| Pi package | noun (technical noun) | An npm package that adds extensions, skills, prompts, or themes to Pi. | A Pi package runs code on the computer. |
| graphics memory | noun (technical noun) | Memory on a graphics processing unit (GPU) or other accelerator. | Do not use graphics memory for context window. |
| context window | noun (technical noun) | The number of tokens that a model can keep in its active input and output context. | Do not call this memory when RAM or graphics memory is meant. |
| token | noun (technical noun) | A unit of text used by a model for input and output. | A token can be a whole word or part of a word. |
| scan | verb (technical verb) | To look for running engines on the local computer. | Scanning does not start or stop engines. |
| probe | verb (technical verb) | To send a request to a known address to identify a server or engine. | A probe does not change server data. |
| apply | verb (technical verb) | To copy selected job changes from a work copy to the original folder. | Apply is not the same as discard. |
| discard | verb (technical verb) | To remove a job work copy without applying its changes. | Discard does not delete the original folder. |
