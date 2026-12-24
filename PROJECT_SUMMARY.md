# 🤖 David AI — Comprehensive Project Summary & Technical Architecture

**David AI** is an autonomous, voice-centric, multimodal desktop AI assistant designed for Windows. Unlike standard conversational chatbots, David operates as an active **desktop agent** capable of executing physical real-world PC tasks: writing content into auto-opening text documents, extracting text from images via OCR, generating high-quality AI artwork, executing real-time web searches, sending WhatsApp messages, and auto-routing WhatsApp voice and video calls through native computer vision and GUI automation.

---

## 1. Executive Summary & Core Capabilities

| Feature Category | Description & Technical Implementation |
| :--- | :--- |
| **Voice & Speech Interface** | Hands-free continuous microphone listening, dynamic noise calibration, speech recognition with Google Speech API, multi-language translation, and asynchronous neural Text-to-Speech (TTS). |
| **Multi-Tiered LLM Routing** | High-speed primary inference via Groq (`openai/gpt-oss-120b`), automatic failsafe fallback to Google Gemini (`gemini-3.8-flash`), and SerpApi web search fallback. |
| **Real-time Internet Search** | Dynamic web querying via SerpApi with custom text summarization for weather, news, stock quotes, and up-to-date facts. |
| **Image Vision & OCR** | Offline image text extraction using EasyOCR and PIL (`Pillow`), with optional saving to `Content AI/` after approval. |
| **AI Image Generation** | Image generation using the Pollinations API, shown in the chat. |
| **Automated Content Creation** | Generates essays, leave applications, emails, routines, letters, and articles, saving them to `.txt` files in `Content AI/` after approval. |
| **WhatsApp Call & Message Automation** | Deep-link routing via `pywhatkit` and `webbrowser`, followed by computer vision interface clicking using `pyautogui` and `opencv-python` to place WhatsApp voice/video calls. Each one needs explicit approval. |
| **Memory & Tasks** | Explicitly saved memories in SQLite, private chat, and a rule-based task engine with registered tools, exact previews, single-use approvals and local task history. |
| **PyQt5 Desktop Interface** | Frameless native window with chat, voice, knowledge, tasks, images, memory, performance and settings pages, a procedurally drawn orb, a command palette, a compact window and an interactive demo mode. |

---

## 2. Directory Structure & File Breakdown

### 📁 Backend Subsystem
- 📄 [Main.py](Backend/Main.py) — **Master Orchestrator & Logic Controller**. Coordinates background voice listening, vision processing, image generation, content drafting, WhatsApp messaging/calling automation, chat logging to `Data/ChatLog.json`, and launches the PyQt5 frontend GUI.
- 📄 [RealtimeSearchEngine.py](Backend/RealtimeSearchEngine.py) — **AI Inference & Web Search Engine**. Houses system prompts and manages the multi-tier LLM priority chain (Groq $\rightarrow$ Gemini $\rightarrow$ SerpApi + `SummarizeText`).
- 📄 [SpeechToText.py](Backend/SpeechToText.py) — **Audio Capture & STT**. Configures PyAudio microphone input, adjusts ambient noise thresholds, transcribes speech via `SpeechRecognition`, translates non-English speech via `mtranslate`, and listens for voice stop commands ("stop reading", "stop speaking").
- 📄 [TextToSpeech.py](Backend/TextToSpeech.py) — **Neural Audio Synthesizer**. Uses `edge-tts` with voice `en-US-ChristopherNeural` (pitch/rate tuned). Plays audio asynchronously via Pygame mixer without blocking the GUI loop and supports mid-sentence audio stopping (`StopSpeech`).
- 📄 [ImageGeneration.py](Backend/ImageGeneration.py) — **AI Art Generator**. Dispatches prompt requests to the Pollinations API, saves PNG files to `Generated_Images/`.
- 📁 **Whatsup_calling/** — Stores visual reference image templates used by OpenCV for desktop call button recognition:
  - 🖼️ `Call.png` — Main call icon template.
  - 🖼️ `Voice_call.png` — Voice call dropdown button template.
  - 🖼️ `Video_call.png` — Video call dropdown button template.

---

### 📁 Frontend Subsystem
- 📄 [GUI.py](Frontend/GUI.py) — `QtBridge` turns backend events into Qt signals; application startup.
- 📄 [shell.py](Frontend/shell.py) and [frame.py](Frontend/frame.py) — Main window, sidebar, title bar, shortcuts, compact window and native resizing.
- 📄 [theme.py](Frontend/theme.py) — Design tokens, two palettes, stylesheet, vector icons and logo.
- 📄 [horizon.py](Frontend/horizon.py) — The light behind every page.
- 📄 [orb.py](Frontend/orb.py) — The animated orb and its states.
- 📄 [widgets.py](Frontend/widgets.py) and [messages.py](Frontend/messages.py) — Shared components, Markdown, code blocks and sources.
- 📄 [overlays.py](Frontend/overlays.py) — Approval panel, command palette, welcome screen and tour.
- 📁 [pages/](Frontend/pages) — One module per page.
- 📁 **Graphics/** — `David.gif` (optional classic visual), control icons and assets from the earlier interface.

---

### 📁 Workspace Root & Data Storage
- 📁 [Content AI/](Content%20AI) — Output directory for text generation. Holds files such as `essay.txt`, `application.txt`, `leave_application.txt`, `email.txt`, `extracted_text.txt`.
- 📁 [Data/](Data) — Holds chat log database [ChatLog.json](Data/ChatLog.json) and cached audio streams (`speech.mp3`).
- 📁 [Generated_Images/](Generated_Images) — Storage directory for generated images.
- 📄 [GenerateReport.py](GenerateReport.py) — Python script using `python-docx` to generate project architecture documentation (`David_AI_Project_Report_V2.docx`).
- 📄 [search.py](search.py) — Standalone diagnostic script for testing Google Gemini API integration.
- 📄 [Requirement.txt](Requirement.txt) — Comprehensive Python dependency manifest.
- 📄 [.env](.env) — Central configuration file storing environment variables, assistant name, voice preference, username, and API keys.

---

## 3. Libraries & Dependencies Manifest

| Library / Package | Role in Project |
| :--- | :--- |
| **PyQt5** | Renders the custom desktop interface, window layouts, top bar, chat widget, animations, and non-blocking timer loops. |
| **groq** | Official SDK connecting to Groq Cloud for fast LLaMA 3.3 70B model inference. |
| **google-genai** | Official Google GenAI SDK for Gemini 2.5 Flash model access. |
| **requests** | Handles HTTP requests for Pollinations image generation and SerpApi web search. |
| **SpeechRecognition** & **pyaudio** | Captures real-time raw microphone audio streams and performs speech-to-text recognition via Google Speech API. |
| **mtranslate** | Automatic multi-language translation of spoken user input into English. |
| **edge-tts** | Asynchronous speech synthesis using Microsoft Edge Neural voices. |
| **pygame** | Low-latency audio mixer used for non-blocking playback and interruption of generated TTS audio files. |
| **pyautogui** & **opencv-python** | GUI automation and computer vision template matching to physically locate buttons and interact with WhatsApp Desktop. |
| **easyocr** & **Pillow (PIL)** | Offline optical character recognition to extract text from images uploaded by the user. |
| **pywhatkit** | Automates sending instant WhatsApp messages to specified contact numbers. |
| **bs4 (BeautifulSoup4)** & **googlesearch-python** | HTML parsing and fallback web search utilities. |
| **python-docx** | Algorithmic construction of `.docx` Word reports. |
| **python-dotenv** | Loads configuration key-value pairs from `.env`. |
| **AppOpener**, **keyboard**, **cohere**, **webdriver-manager**, **selenium** | Auxiliary automation and extended feature support utilities. |

---

## 4. API & Cloud Service Architecture

1. **Groq Cloud API (`openai/gpt-oss-120b`)**: Primary intelligence layer. Executes natural conversational responses and content generation. Intents and contacts are resolved locally.
2. **Google Gemini API (`gemini-3.8-flash`)**: Secondary intelligence failsafe. Automatically invoked if Groq encounters rate limits or network issues.
3. **SerpApi (Google Search)**: Real-time web scraping API triggerable when queries contain question words (`who`, `what`, `where`, `news`, `weather`, `latest`).
4. **Pollinations Image API**: Generates images from descriptive prompt inputs.

---

## 5. Workflow & Execution Flow

```mermaid
flowchart TD
    A[User Input: Voice Mic / GUI Typing / Image Attachment] --> B{Input Type?}
    
    B -- Voice Mic --> C[SpeechRecognition + mtranslate]
    B -- GUI Text / Image --> D[Main.py Input Parser]
    C --> D
    
    D --> E{Command Type?}
    
    E -- Vision / OCR --> F[EasyOCR Text Extraction]
    F --> F2[Show text, save after approval]
    
    E -- Image Generation --> G0
    G[Pollinations Image API]
    G0[Approve] --> G
    G --> G2[Save to Generated_Images & show in chat]
    
    E -- Content Writing --> H[Groq / Gemini LLM Generator]
    H --> H2[Approve] --> H3[Save to Content AI/*.txt, offer to open]
    
    E -- WhatsApp Call --> I[Extract Contact & Phone Number]
    I --> I1[Approve] --> I2[Launch WhatsApp Desktop URI]
    I2 --> I3[OpenCV Template Match & PyAutoGUI Click]
    
    E -- WhatsApp Message --> J[Extract Number & Text Payload]
    J --> J1[Approve] --> J2[pywhatkit Instant Message Dispatcher]
    
    E -- General Query / Chat --> K[Groq LLM + SerpApi Web Search]
    K --> L[Save Chat to ChatLog.json]
    L --> M[edge-tts Synthesizer + Pygame Playback]
    M --> N[Update PyQt5 GUI Chat Screen]
```

---

## 6. Communication Between Threads

The app is one process. The GUI, the listener and the WebSocket server put commands on a queue in `Backend/EventBus.py`; one worker thread runs them and publishes status, messages, approval requests and errors back. The former `Frontend/Files/*.data` buffers are gone.
