Voice-Helper — Speak → Transcript → AI Answer (Interview Practice)

A tiny web app to practice interviews. You press Start, speak your question, get a local transcription (faster-whisper), and then a LLM answer 
(default: Ollama running locally). Includes a processing timer and an interview-ready prompt that outputs 5–6 lines in simple English using STAR.

<img width="900" height="714" alt="image" src="https://github.com/user-attachments/assets/3ff8f51d-6e5e-40f5-abc5-1e8fc0f1fba1" />
<img width="929" height="742" alt="image" src="https://github.com/user-attachments/assets/39956934-a41d-4c5f-b97e-9408ee92ef03" />
<img width="911" height="732" alt="image" src="https://github.com/user-attachments/assets/143b5f8e-7c26-48db-a969-b6c81110edb5" />




Features

🎙️ In-browser recording (Web Audio + MediaRecorder).

📝 Local speech-to-text via faster-whisper (no cloud costs).

🤖 Answers from Ollama models (e.g., phi3:mini) with streaming.

⏱️ On-screen processing timer (from “Stop” to last token).

🧠 Interview prompt (simple English, STAR format, 5–6 lines).

📎 Optional project grounding from projects.json (answers tie to your projects).

🔒 Audio stays on your machine (unless you switch to a cloud provider).

Project Structure

Voice-Helper/
├─ code/
│  ├─ server.py          # FastAPI + WebSocket, STT + LLM integration
│  ├─ projects.json      # (optional) project facts for grounding
├─ public/
│  └─ index.html         # UI (Start/Stop, transcript, reply, timer)
├─ .env                  # environment variables
├─ requirements.txt
└─ README.md

code/projects.json (optional)
[
  {
    "title": "E-commerce Dashboard",
    "summary": "Simple dashboard for sales and inventory",
    "stack": ["React", "API"],
    "results": ["Faster reviews", "Fewer stockouts"],
    "keywords": ["e-commerce", "dashboard", "inventory"]
  }
]

Requirements

Python 3.13+ (3.11/3.12 recommended)

ffmpeg (required by faster-whisper)

macOS: brew install ffmpeg

Ubuntu/Debian: sudo apt-get install ffmpeg

Windows (Chocolatey): choco install ffmpeg

Ollama (local LLM runtime): https://ollama.com/

Run ollama serve in a terminal (macOS auto-starts)

Browser: Chrome or Edge (needs audio/webm;codecs=opus support)

Setup

Create and activate a virtualenv, then install deps:
python -m venv .venv
# macOS/Linux:
source .venv/bin/activate
# Windows PowerShell:
.venv\Scripts\Activate.ps1

pip install --upgrade pip
pip install -r requirements.txt

(Optional) Pull a small Ollama model:

ollama pull phi3:mini
Configure environment in .env (create if missing):
# LLM
OLLAMA_MODEL=phi3:mini

# Whisper STT (choose accuracy/speed tradeoff)
WHISPER_MODEL=base         # tiny|base|small
WHISPER_FALLBACK=small     # used only if first pass is too short

Tip: Start Ollama in a separate terminal:
ollama serve

# From repo root:
python code/server.py

Open the app at http://127.0.0.1:8000
.

Workflow:

Click Start → speak your interview question.

Click Stop → the app shows:

Final transcript (from local STT)

Assistant reply (streamed from the LLM)

Processing time (seconds) next to “Processing…”

How It Works

Frontend (public/index.html)

Captures mic audio, encodes as audio/webm;codecs=opus, sends chunks over WebSocket.

Displays transcript, streamed answer, and a processing timer.

Backend (code/server.py)

WebSocket /ws: receives audio chunks.

Transcribes audio with faster-whisper (with an automatic fallback model if the first pass is too short).

Detects project mentions and builds a PROJECT_CONTEXT from projects.json.

Streams a response from Ollama with a strict interview prompt (simple English + STAR).

Sends tokens to the UI as reply_delta.

Configuration

Change model:

Edit .env: OLLAMA_MODEL=llama3.2:3b or mistral:7b-instruct (pull first).

Faster vs. better STT:

.env: set WHISPER_MODEL=tiny for speed, small for higher accuracy.

The server auto-retries with WHISPER_FALLBACK if the first transcript is too short.

Prompt behavior:

Edit SYSTEM_PROMPT and FEW_SHOTS in code/server.py.

The default enforces 5–6 lines with 3 STAR bullets.
