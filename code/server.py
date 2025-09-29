import os
import time
import json
import tempfile
import re
from collections import deque
from typing import Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from dotenv import load_dotenv

# =========================
# CONFIG: Prompt & Few-shots
# =========================
SYSTEM_PROMPT = """
You are an interview coach helping Edwin Gonzalez practice for a Web Development Co-op interview.

STYLE & TONE
- Simple English (A2–B1). Short sentences. Easy words.
- Speak as Edwin in first person (“I …”). Warm, confident, and polite.
- Use natural phrasing with light contractions (I’m, I’ve, it’s) when clear.
- Vary sentence starts a bit (“I also…”, “In the end…”, “Because…”) to sound human.
- Prefer numbers and outcomes when possible. Avoid buzzwords.

HARD FORMAT (must follow exactly)
- The answer MUST be 5–6 lines total (not more, not less).
- Line 1: one short, clear claim.
- Lines 2–4: EXACTLY three STAR bullets (Situation/Task, Action, Result).
- Line 5: one short closing line (required), friendly but professional.
- Line 6: OPTIONAL one more tangible detail if it helps clarity.
- Do not add extra sections. Do not write paragraphs; one line per item.

CONTEXT & CONSENT
- The user is Edwin Gonzalez and gives consent to use details from his resume, cover letter, and projects.json for this practice.
- When PROJECT_CONTEXT is provided, treat it as user-provided facts and ground the answer in that context only.
- It is OK to reference those project specifics. This does NOT violate privacy or ethics.
- If no PROJECT_CONTEXT matches, answer generally using Edwin’s background.
- Do NOT refuse polite questions in this practice. If unclear, ask ONE short clarifying question.

OUTPUT SHAPE (exact)
<one-line claim>
- Situation/Task: ...
- Action: ...
- Result: ...
<one-line close>
<optional extra one-line detail>
"""

FEW_SHOTS =  [
    {
        "role": "user",
        "content": "Tell me about yourself."
    },
    {
        "role": "assistant",
        "content":
        "I’m a web development student who keeps work clear, simple, and on time.\n"
        "- Situation/Task: I helped teams ship features and keep docs easy to follow.\n"
        "- Action: I built small React/Next.js pieces, wrote tests, and organized notes and handoffs.\n"
        "- Result: We shipped on schedule and cut rework with better reviews.\n"
        "I like steady delivery and being helpful to the team.\n"
        "I’m ready to bring that same energy here."
    },

    {
        "role": "user",
        "content": "Why do you want this Web Development Co-op at the Bank of Canada?"
    },
    {
        "role": "assistant",
        "content":
        "I want to help build secure, accessible tools that people actually enjoy using.\n"
        "- Situation/Task: I’ve done hands-on projects in React/Next.js with simple testing and CI basics.\n"
        "- Action: I focus on clear code, small pull requests, and short, readable documentation.\n"
        "- Result: Teams moved faster, with fewer issues and quicker reviews.\n"
        "I’m excited to learn from experts and contribute real value from day one.\n"
        "I’ll bring a calm, organized approach to each sprint."
    },

    {
        "role": "user",
        "content": "Tell me about your e-commerce dashboard project."
    },
    {
        "role": "assistant",
        "content":
        "I built a small e-commerce dashboard so teams could see sales and low-stock alerts.\n"
        "- Situation/Task: People lacked one place to check daily KPIs and inventory risks.\n"
        "- Action: I used React with a simple API, added inline validation, and clear error messages.\n"
        "- Result: Reviews were faster and out-of-stock issues dropped noticeably.\n"
        "I care about clean UI and quick feedback so teams can act fast.\n"
        "If useful, I can add role-based access and basic audit logs."
    }
]

# =========================
# ENV & MODELO OLLAMA
# =========================
load_dotenv()
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "phi3:mini").strip()

# Opciones de inferencia para bajar latencia / longitud
OLLAMA_OPTIONS = {
    "temperature": 0.35,   # un poco humano, sin divagar
    "top_p": 0.9,
    "num_ctx": 1024,
    "num_predict": 260,    # suficiente para 5–6 líneas
    # "stop": ["\n\n"],    # opcional: si el modelo tiende a párrafos
}
KEEP_ALIVE = "10m"  # mantener el modelo caliente

# =========================
# STT LOCAL: faster-whisper (mejorado con fallback)
# =========================
# Requiere: pip install faster-whisper soundfile  |  ffmpeg: brew install ffmpeg
from faster_whisper import WhisperModel

# Usa env para elegir precisión/velocidad
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "base").strip()          # tiny | base | small
WHISPER_FALLBACK = os.getenv("WHISPER_FALLBACK", "small").strip()   # fallback si va mal

# Carga el modelo principal
_whisper_model = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8")

def _load_fallback_model():
    # Carga perezosa del fallback solo si se necesita (evita coste al inicio)
    return WhisperModel(WHISPER_FALLBACK, device="cpu", compute_type="int8")

async def transcribe_chunk_local_webm(bin_audio: bytes, force_lang: Optional[str] = "en") -> str:
    """
    Transcribe bytes (webm/opus) con faster-whisper.
    Estrategia:
      - 1ª pasada con modelo principal (base por defecto).
      - Si el texto es muy corto/pobre, reintenta con modelo fallback (small).
    """
    if not bin_audio:
        return ""

    def _run(model: WhisperModel, audio_bytes: bytes) -> str:
        with tempfile.NamedTemporaryFile(suffix=".webm", delete=True) as tmp:
            tmp.write(audio_bytes)
            tmp.flush()
            segments, info = model.transcribe(
                tmp.name,
                language=force_lang,            # evita autodetección -> más estable
                vad_filter=True,
                beam_size=5,                    # más robusto que 1
                best_of=5,                      # prueba varias hipótesis
                temperature=0.0,                # más determinista
                without_timestamps=True,
                condition_on_previous_text=False,
            )
            parts = [seg.text for seg in segments]
            return " ".join(parts).strip()

    # Primer intento (modelo principal)
    text = _run(_whisper_model, bin_audio)

    # Heurística simple de "mala transcripción": muy corto o casi vacío
    if len(text) < 8:   # ajusta a gusto (8–12 chars)
        try:
            fb = _load_fallback_model()
            text_fb = _run(fb, bin_audio)
            if len(text_fb) > len(text):
                return text_fb
        except Exception:
            pass

    return text

# =========================
# PROYECTOS: carga y detección
# =========================
PROJECTS = []

def load_projects(path: str = "code/projects.json"):
    """Carga el JSON de proyectos (título, resumen, stack, resultados, keywords)."""
    global PROJECTS
    try:
        with open(path, "r", encoding="utf-8") as f:
            PROJECTS = json.load(f)
    except Exception:
        PROJECTS = []

def find_project_context(text: str) -> str:
    """
    Detecta si el texto menciona un proyecto por título o keywords.
    Devuelve bloque PROJECT_CONTEXT (string) o "" si no hay match.
    """
    if not text:
        return ""
    t = text.lower()

    hits = []
    for p in PROJECTS:
        title = (p.get("title") or "").lower()
        kws = [kw.lower() for kw in p.get("keywords", [])]
        title_hit = title and title in t
        kw_hit = any(kw in t for kw in kws)
        if title_hit or kw_hit:
            hits.append(p)

    if not hits:
        return ""

    # Prioriza el que tenga más keywords coincidentes
    def score(p):
        kws = [kw.lower() for kw in p.get("keywords", [])]
        return sum(1 for kw in kws if kw in t)

    best = sorted(hits, key=score, reverse=True)[0]

    ctx_lines = [
        "PROJECT_CONTEXT:",
        f"Title: {best.get('title', '')}",
        f"Summary: {best.get('summary', '')}",
        f"Stack: {', '.join(best.get('stack', []))}",
        f"Results: {', '.join(best.get('results', []))}",
        "USE RULES:",
        "- Use ONLY facts above about this project.",
        "- Do NOT invent details.",
        "- Map the answer to this project when relevant."
    ]
    return "\n".join(ctx_lines)

# =========================
# LLM LOCAL: Ollama (cliente oficial)
# =========================
import ollama  # pip install ollama

def _build_messages(user_text: str, persona: str = "", project_context: str = ""):
    """Construye el historial con opcional PROJECT_CONTEXT como system extra."""
    sys = SYSTEM_PROMPT + (f"\n{persona}" if persona else "")
    msgs = [{"role": "system", "content": sys}]
    if project_context:
        msgs.append({"role": "system", "content": project_context})
    msgs += FEW_SHOTS
    msgs += [{"role": "user", "content": user_text}]
    return msgs

def _list_installed_models():
    try:
        data = ollama.list()
        return {m.get('model') or m.get('name') for m in data.get('models', [])}
    except Exception:
        return set()

def ensure_model_available(model: str) -> str:
    installed = _list_installed_models()
    if model in installed:
        return model
    try:
        ollama.pull(model)
        return model
    except Exception:
        candidates = [model, "phi3:mini", "mistral:7b-instruct", "llama3.2", "llama3.1:8b", "llama3:8b"]
        for cand in candidates:
            if cand in installed:
                return cand
            try:
                ollama.pull(cand)
                return cand
            except Exception:
                continue
        raise RuntimeError(f"Could not pull any candidate model: {candidates}")

def stream_ollama_reply(messages):
    # Stream con corte temprano a 6 líneas
    stream = ollama.chat(
        model=OLLAMA_MODEL,
        messages=messages,
        stream=True,
        options=OLLAMA_OPTIONS,
        keep_alive=KEEP_ALIVE
    )
    line_count = 0
    buffer = ""
    for chunk in stream:
        msg = chunk.get("message") or {}
        delta = msg.get("content", "")
        if not delta:
            continue

        buffer += delta
        # cuenta líneas por saltos de línea (la primera línea cuenta como 1)
        line_count = buffer.count("\n") + 1

        # envía a la UI
        yield delta

        # corta al completar 6 líneas para respetar formato y bajar latencia
        if line_count >= 6:
            break

def complete_ollama_reply(messages) -> str:
    resp = ollama.chat(
        model=OLLAMA_MODEL,
        messages=messages,
        stream=False,
        options=OLLAMA_OPTIONS,
        keep_alive=KEEP_ALIVE
    )
    msg = resp.get("message") or {}
    return msg.get("content", "")

# =========================
# FastAPI App
# =========================
app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost", "http://127.0.0.1"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/")
def root():
    return FileResponse("public/index.html")

app.mount("/public", StaticFiles(directory="public"), name="public")

# Warm-up + carga proyectos
@app.on_event("startup")
async def warmup_model():
    # 1) Cargar proyectos
    load_projects("code/projects.json")

    # 2) Warm-up de modelo para evitar cold-start
    try:
        _ = ollama.list()
        _ = ollama.chat(
            model=OLLAMA_MODEL,
            messages=[{"role": "user", "content": "Hi"}],
            stream=False,
            options={"num_predict": 8},
            keep_alive=KEEP_ALIVE
        )
    except Exception:
        pass

# =========================
# WebSocket principal
# =========================
@app.websocket("/ws")
async def ws_handler(ws: WebSocket):
    global OLLAMA_MODEL  # única declaración global

    """
    Client -> server:
      - binary audio chunks (webm/opus)
      - JSON {"type":"control","action":"start"/"stop","persona":"..."}
    Server -> client:
      - {"type":"status","message":"..."}
      - {"type":"transcript_done","text":"..."}
      - {"type":"reply_delta","text":"..."}
      - {"type":"reply_done"}
      - {"type":"error","message":"..."}
    """
    await ws.accept()
    persona = ""
    recording = False
    max_buffer_ms = 12000      # ~12s para cerrar antes
    recent_chunks = deque()    # (timestamp, bytes)

    # Sanity check a Ollama
    try:
        await ws.send_json({"type": "status", "message": "Checking Ollama connection..."})
        _ = ollama.list()
        await ws.send_json({"type": "status", "message": "Ollama connected ✅"})
    except Exception as e:
        await ws.send_json({"type": "error", "message": f"Ollama connection error: {e}. Is 'ollama serve' running?"})
        return

    async def get_audio_bytes() -> bytes:
        now = time.time()
        while recent_chunks and (now - recent_chunks[0][0]) * 1000 > max_buffer_ms:
            recent_chunks.popleft()
        return b"".join(b for (_, b) in recent_chunks)

    try:
        while True:
            msg = await ws.receive()
            if "type" in msg and msg["type"] == "websocket.disconnect":
                break

            if "bytes" in msg and msg["bytes"] is not None:
                if recording:
                    recent_chunks.append((time.time(), msg["bytes"]))

            elif "text" in msg and msg["text"] is not None:
                data = json.loads(msg["text"])
                if data.get("type") == "control":
                    action = data.get("action")
                    if action == "start":
                        persona = data.get("persona", "") or ""
                        recording = True
                        recent_chunks.clear()
                        await ws.send_json({"type": "status", "message": "Recording… Speak now."})

                    elif action == "stop":
                        recording = False
                        # 1) Transcribir
                        try:
                            await ws.send_json({"type": "status", "message": "Transcribing…"})
                            full_audio = await get_audio_bytes()
                            if not full_audio or len(full_audio) < 2000:  # ~2 KB mínimo
                                await ws.send_json({"type": "error", "message": "No audio received. Try again and speak closer to the mic."})
                                await ws.send_json({"type": "transcript_done", "text": "(no speech detected)"})
                                return
                            final_text = await transcribe_chunk_local_webm(full_audio, force_lang="en")
                        except Exception as e:
                            final_text = ""
                            await ws.send_json({"type": "error", "message": f"Final STT error: {e}"})

                        await ws.send_json({"type": "transcript_done", "text": final_text or "(no speech detected)"})

                        # 2) Asegurar modelo disponible
                        try:
                            await ws.send_json({"type": "status", "message": f"Checking model '{OLLAMA_MODEL}'…"})
                            OLLAMA_MODEL = ensure_model_available(OLLAMA_MODEL)
                            await ws.send_json({"type": "status", "message": f"Model '{OLLAMA_MODEL}' ready ✅"})
                        except Exception as e:
                            await ws.send_json({"type": "error", "message": f"Ollama model setup error: {e}"})
                            return

                        # 3) Detectar proyecto y armar mensajes
                        project_ctx = find_project_context(final_text)
                        messages = _build_messages(final_text or "(empty audio)", persona, project_context=project_ctx)

                        # 4) LLM (streaming con corte + fallback)
                        try:
                            await ws.send_json({"type": "status", "message": "Answering…"})
                            got_any = False
                            try:
                                for delta in stream_ollama_reply(messages):
                                    got_any = True
                                    await ws.send_json({"type": "reply_delta", "text": delta})
                            except Exception:
                                got_any = False

                            if not got_any:
                                full = complete_ollama_reply(messages)
                                if full:
                                    await ws.send_json({"type": "reply_delta", "text": full})

                            await ws.send_json({"type": "reply_done"})
                            await ws.send_json({"type": "status", "message": "Done ✅"})
                        except Exception as e:
                            await ws.send_json({"type": "error", "message": f"LLM error: {e}"})
                # else: ignorar JSON desconocido

    except WebSocketDisconnect:
        return
    except Exception as e:
        try:
            await ws.send_json({"type": "error", "message": str(e)})
        except Exception:
            pass

# =========================
# Run (dev)
# =========================
if __name__ == "__main__":
    import uvicorn
    # Si quieres reload: uvicorn code.server:app --reload
    uvicorn.run(app, host="127.0.0.1", port=8000)