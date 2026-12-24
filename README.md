<div align="center">

# David AI
### Intelligent Personal AI Agent

**A Windows desktop assistant that listens, reads your documents, remembers what you ask it to, and gets things done, but only after you approve.**

[![Python](https://img.shields.io/badge/Python-3.10%20to%203.13-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![PyQt5](https://img.shields.io/badge/PyQt5-Desktop%20UI-41CD52?style=for-the-badge&logo=qt&logoColor=white)](https://www.riverbankcomputing.com/software/pyqt/)
[![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?style=for-the-badge)](https://www.microsoft.com/windows)
[![SQLite](https://img.shields.io/badge/SQLite-Local%20data-003B57?style=for-the-badge&logo=sqlite&logoColor=white)](https://www.sqlite.org/)

[![Groq](https://img.shields.io/badge/Groq-Primary%20LLM-F55036)](https://groq.com/)
[![Gemini](https://img.shields.io/badge/Google%20Gemini-Fallback%20LLM-8E75B2)](https://ai.google.dev/)
[![RAG](https://img.shields.io/badge/RAG-Local%20index%20with%20citations-6FE3D8)](#document-analysis-and-rag)
[![Tests](https://img.shields.io/badge/tests-290%20offline-86D9A6)](#tests)

<img src="docs/screenshots/01-home.png" alt="David AI home screen: a small half-lit planet above a glowing horizon and the message box" width="100%">

[Features](#features) · [Gallery](#gallery) · [Architecture](#architecture) · [Quick start](#quick-start) · [Demo mode](#demo-mode) · [Usage](#usage-guide) · [Privacy](#privacy-and-security)

</div>

---

## Overview

David AI is a personal agent that runs as one native desktop application. Ask by voice or text, and David picks a language model, searches your documents, recalls saved preferences, or plans a task with several steps.

Three ideas shape the project:

| | |
| --- | --- |
| **You stay in control** | Messages, calls, overwriting, deleting and opening programs always wait for your approval, with the exact recipient, text or path on screen. There is no countdown and no shell access. |
| **Your data stays local** | Chats, memories, documents and the search index are stored on your computer. Document text goes to an AI provider only after you allow it. |
| **Honest by design** | Answers cite the passages they used, simulated replies are labelled, and unmeasured values are shown as "not measured". |

> **Try it without any API key:** `python Backend/Main.py --demo` runs the whole interface with sample data.

## Features

### Voice assistant and conversation
- Hands-free listening that calibrates to the room, or push-to-talk with **F8**. The microphone is always off at startup.
- Natural speech with Microsoft Edge neural voices, adjustable voice and speed. **Esc** interrupts at any time.
- Speech in other languages is translated to English before it is processed.
- Streaming answers, follow-up questions with bounded context, regenerate, searchable history and private chats.

### Intelligent model routing and fallback
- Groq answers first, Google Gemini takes over when it fails. Quick models handle chat, stronger models handle questions and documents.
- Messages that look sensitive are not passed to a second provider without your permission.
- An action never runs twice because of a provider retry.
- Current questions can be supported by web results through SerpApi.

### Document analysis and RAG
- PDF, DOCX, PPTX, TXT, CSV, PNG and JPG. Text in images and scans is read locally with EasyOCR.
- Extraction, embeddings and search run on your computer, with keyword search (TF-IDF) as the fallback.
- Ask, summarize, compare, list key points, create study notes or practice questions.
- Every source can be opened. References that do not match a passage are removed.

### Configurable memory
- David saves only what you ask it to, and you can view, edit, search or delete all of it.
- Text that looks like a password, contact detail or document content is refused.
- Set how long memories and history are kept, or switch memory off.

### Permission-controlled task automation
- Tasks with several steps: write, save, search the web, analyse documents, create images, open approved apps, WhatsApp messages and calls.
- One approval covers one action. If the details change, David asks again.
- Set each action to **Allow**, **Ask** or **Off**. Actions that affect other people, programs or existing files can never skip the question.

### A distinctive desktop experience
- **The horizon** is the lit edge of a dark world. It follows the time of day, sinks while you read, and shows sound as rays of light.
- **The orb** is a small planet whose light shows the state: half lit when ready, cyan while listening, violet while thinking, sunrise orange while speaking or acting.
- Command palette, compact window, guided tour, keyboard shortcuts, two themes and reduced motion.

## Gallery

All screenshots come from demo mode, so every reply and action in them is simulated.

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/11-voice.png" alt="Voice mode"><br><b>Voice</b>: sound becomes light on the horizon</td>
    <td width="50%"><img src="docs/screenshots/02-chat.png" alt="Chat"><br><b>Chat</b>: Markdown, tables and code</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/03-approval.png" alt="Approval panel"><br><b>Approval</b>: exact recipient and text before anything happens</td>
    <td><img src="docs/screenshots/05-task-steps.png" alt="Task steps"><br><b>Tasks</b>: every step and its state</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/07-knowledge.png" alt="Knowledge base"><br><b>Knowledge</b>: document answers with sources</td>
    <td><img src="docs/screenshots/09-memory.png" alt="Memory"><br><b>Memory</b>: see, edit and delete what is saved</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/08-images.png" alt="Image studio"><br><b>Images</b>: styles and saved results</td>
    <td><img src="docs/screenshots/10-performance.png" alt="Performance"><br><b>Performance</b>: real measurements, apart from the benchmark</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/14-palette.png" alt="Command palette"><br><b>Command palette</b>: everything from Ctrl+K</td>
    <td><img src="docs/screenshots/13-settings-permissions.png" alt="Permissions"><br><b>Permissions</b>: one setting per action</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/00-welcome.png" alt="Welcome screen"><br><b>Welcome</b>: a short introduction</td>
    <td><img src="docs/screenshots/13-settings-look.png" alt="Appearance settings"><br><b>Appearance</b>: theme, horizon and motion</td>
  </tr>
</table>

More states and the 1366x768 set are in [docs/screenshots](docs/screenshots).

---

## 🎨 Image Generation Showcase
David AI can generate high-fidelity, creative artwork using the `FLUX.1-schnell` model. Here are some examples of images generated by the assistant:

| Human Image | Cat Image | Iron Man (Tony Stark) |
| :---: | :---: | :---: |
| ![Human](Generated_Images/a_human.png) | ![Cat](Generated_Images/a_cat.png) | ![Iron Man](Generated_Images/tony_stark.png) |

---

## Architecture

Interface, listener, worker and local server run as threads of one process and talk through an event bus, so the window never waits for a model or a download.

```mermaid
flowchart TD
    User([You]) -->|voice, text, files| UI["PyQt5 desktop interface"]
    UI <-->|requests and events| Bus["Event bus"]
    Bus --> Core["Assistant: intent and routing"]

    Core --> Chat["Conversation and context"]
    Core --> Docs["Documents and RAG"]
    Core --> Agent["Task planner and engine"]
    Core --> Memory["Memory commands"]

    Memory --> DB[("Local SQLite")]
    DB -->|a few relevant memories| Chat
    Docs --> Index[("Local index: embeddings or TF-IDF")]
    Index --> Consent{"You allow sending passages?"}
    Consent -->|yes| Router
    Consent -->|no| Stop["Nothing is sent"]
    Chat --> Router["Model router"]
    Router -->|first| Groq["Groq"]
    Router -->|fallback| Gemini["Google Gemini"]

    Agent --> Gate{"Permission check"}
    Gate -->|approved| Tools["Registered tools: files, apps, images, WhatsApp"]
    Gate -->|rejected| Stop

    Groq --> Answer["Answer, sources and speech"]
    Gemini --> Answer
    Tools --> Answer
    Answer --> Bus
```

<details>
<summary><b>Project layout</b></summary>

```text
David-AI/
├── Backend/
│   ├── Main.py                  # Entry point
│   ├── Assistant.py             # Intent routing, worker and listener threads
│   ├── ModelRouter.py           # Provider choice, retries and fallback
│   ├── Providers.py             # Groq and Gemini adapters
│   ├── Agent/                   # Tool registry, planner, engine, history
│   ├── Documents/               # Extraction, index, retrieval, cited answers
│   ├── Memory.py                # Saved memories
│   ├── Privacy.py / Safety.py   # Sensitive content check, approval enforcement
│   ├── SpeechToText.py / TextToSpeech.py
│   └── ...
├── Frontend/
│   ├── shell.py                 # Main window, sidebar, shortcuts
│   ├── horizon.py / orb.py      # The light and the planet, computed with NumPy
│   ├── overlays.py              # Approval panel, command palette, tour
│   ├── theme.py / widgets.py    # Design tokens and shared components
│   └── pages/                   # One file per page
├── tests/                       # Offline tests and the retrieval benchmark
├── docs/screenshots/
└── frontend-tauri/              # Experimental Tauri and React interface
```

</details>

### Technology

| Area | Used |
| --- | --- |
| Interface | PyQt5, QPainter, NumPy, native Windows window frame |
| Language models | Groq (`gpt-oss-20b`, `gpt-oss-120b`), Google Gemini |
| Documents | FastEmbed on ONNX, TF-IDF, pypdf, python-docx, python-pptx, EasyOCR |
| Voice | SpeechRecognition, PyAudio, edge-tts, pygame, mtranslate |
| Automation | pywhatkit, PyAutoGUI, OpenCV |
| Images and web | Pollinations, SerpApi |
| Data and tests | SQLite, JSON, local WebSocket, pytest |

## Benchmark results

How often the right passage is among the first results, measured on a **synthetic** set of 25 invented passages and 27 labelled questions:

| Method | Recall@1 | Recall@3 | Recall@5 |
| --- | :---: | :---: | :---: |
| Embeddings with keyword bonus (default) | **93%** | **100%** | **100%** |
| Keyword search, TF-IDF (fallback) | 52% | 63% | 70% |

Repeat it with `python tests/retrieval_eval.py`. The texts are short and clean, so real documents will score differently. This measures retrieval only, not the quality of written answers.

### Known limitations
- Windows only.
- Automated tests replace AI providers, the microphone and WhatsApp with stand-ins. Those live connections depend on your keys, hardware and accounts, and are not covered by the tests.
- WhatsApp calls find buttons by image matching, so another theme or scaling may need new templates. Message delivery cannot be confirmed.
- Checks for sensitive text and sources use patterns and word overlap. They can miss things and do not prove that a claim is true.
- The voice animation used about 34% of one CPU core on the development computer.

## Quick start

**1. Clone**
```powershell
git clone https://github.com/PrathamRajendraPednekar/David-AI.git
cd David-AI
```

**2. Install** (Python 3.10 to 3.13)
```powershell
py -3.13 -m venv .venv
.venv\Scripts\activate
pip install -r Requirement.txt
pip install -r requirements-optional.txt   # optional: image text and WhatsApp
```

**3. Configure**
```powershell
copy .env.example .env
```

| Setting | Purpose |
| --- | --- |
| `GROQ_API_KEY` | Primary AI provider |
| `GEMINI_API_KEY` | Fallback AI provider |
| `SERP_API_KEY` | Optional web results |
| `AI_PROVIDERS` | Which providers may be used, in order |
| `CONTACTS` | Names and numbers for WhatsApp, matched locally |
| `ALLOWED_APPS` | Extra programs David may start |

Every value is optional, and [.env.example](.env.example) explains the rest. Keys can also be entered under **Settings > Providers**. A key set as a Windows environment variable takes priority.

**4. Run**
```powershell
python Backend/Main.py
```

## Demo mode

```powershell
python Backend/Main.py --demo
```

No API key, microphone or external service is used. Replies and actions are simulated and labelled, while document search really runs on the sample files. Demo data lives in `Data/demo`, apart from yours; delete that folder to start again.

## Usage guide

| Goal | Say or type |
| --- | --- |
| Ask | *What is the weather in Lisbon?* |
| Write and save | *Write an email to my manager about a day off* |
| Work with documents | *Summarize this document and save it*, *compare both documents* |
| Study | *Make study notes and save them as biology.txt* |
| Remember | *Remember that I prefer short answers*, *what do you remember about me* |
| Find a past chat | *Search my conversations for Lisbon* |
| Send a message | *Draft a message to Alex about dinner* |
| Create an image | *Generate an image of hills at dusk* |
| Start a program | *Open notepad* |
| Decide | *approve*, *reject*, *cancel task*, *change the message to ...* |

**Documents:** add files on the Knowledge page, with the paperclip or by dropping them, then tick the ones to use. Before any passage is sent, reply **allow** for one request or **allow for this session**.

<details>
<summary><b>Keyboard shortcuts</b></summary>

| Shortcut | Action |
| --- | --- |
| Ctrl+K | Command palette |
| Ctrl+N | New chat |
| Ctrl+1 to Ctrl+7 | Open a page |
| Ctrl+, | Settings |
| Ctrl+B | Show or hide the sidebar |
| Ctrl+Shift+P | Private chat |
| Ctrl+Shift+Space | Compact window |
| F8 (hold) | Talk |
| Esc | Stop |
| F1 | Help |

</details>

<details>
<summary><b>Troubleshooting</b></summary>

- **No voice input:** check the Windows default input device and that PyAudio is installed.
- **WhatsApp calls:** install and sign in to WhatsApp Desktop. If buttons are not found, replace the templates in `Backend/Whatsup_calling/`.
- **First document question is slow:** the embedding model (about 90 MB) is downloaded once. Set `EMBEDDINGS=false` to use keyword search only.
- **Scanned PDFs:** need EasyOCR from `requirements-optional.txt`.

</details>

## Privacy and security

- **Approval is enforced in the backend.** The interface cannot skip it. Approvals work once, and are void if the details or the file change.
- **Content cannot give orders.** Documents, websites, memories and model output can never choose or approve an action.
- **Files are limited** to David's own output folders for opening and deleting. Only listed programs can start.
- **What stays local:** chats, memories, document files, the index and task history. Git ignores all of it, together with `.env`.
- **What leaves your computer:** questions go to your AI providers with a few relevant memories, speech recognition uses Google, spoken replies use Microsoft, image prompts go to Pollinations, and web searches go to SerpApi. Google may use free-tier Gemini data to improve its products, so avoid sharing confidential information.
- **Private chat** keeps messages, memories and task history off the disk. AI providers still receive what you ask.
- API keys are stored as plain text in `.env` on your computer and are removed from logs.

## Tests

```powershell
pip install -r requirements-dev.txt
python -m pytest
```

290 tests cover routing, privacy, documents, memory, approvals, voice and the interface. They run offline and never use real accounts, the microphone or desktop actions.

---

<div align="center">

Built by [Pratham Rajendra Pednekar](https://github.com/PrathamRajendraPednekar)

</div>
