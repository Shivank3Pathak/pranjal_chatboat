from fastapi import FastAPI, UploadFile, File, Form, Body, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
import whisper
import concurrent.futures
import time
import json
import tempfile
import re
import os
import base64
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from gtts import gTTS
from io import BytesIO
from azure.ai.inference import ChatCompletionsClient
from azure.ai.inference.models import SystemMessage, UserMessage
from azure.core.credentials import AzureKeyCredential
import dotenv

dotenv.load_dotenv()

app = FastAPI(title="GauSatv Voice Entry API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("ALLOWED_ORIGINS", "http://127.0.0.1:8000,http://localhost:8000").split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/static", StaticFiles(directory="static"), name="static")

required_env = ["AZURE_ENDPOINT", "AZURE_API_KEY", "MODEL_NAME"]
missing_env = [name for name in required_env if not os.getenv(name)]
if missing_env:
    raise RuntimeError(
        "Missing required environment variables: "
        + ", ".join(missing_env)
        + ". Add them to a .env file in the project root."
    )

# 🔊 Load Whisper
whisper_model = whisper.load_model(os.getenv("WHISPER_MODEL", "medium"))

# 🤖 Configure Llama via Azure
client = ChatCompletionsClient(
    endpoint=os.getenv("AZURE_ENDPOINT"),
    credential=AzureKeyCredential(os.getenv("AZURE_API_KEY")),
)

# 🔢 Hindi number map
HINDI_NUM_MAP = {
    "शून्य": 0,
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4,
    "पांच": 5, "पाँच": 5,
    "छह": 6, "सात": 7, "आठ": 8, "नौ": 9,
    "दस": 10,
    "ग्यारह": 11, "बारह": 12, "तेरह": 13, "चौदह": 14,
    "पंद्रह": 15, "सोलह": 16, "सत्रह": 17, "अठारह": 18,
    "उन्नीस": 19, "बीस": 20
}

# 🧠 Temporary session store
session_store = {}
DATA_DIR = Path("data")
ENTRIES_FILE = DATA_DIR / "entries.json"
COWS_FILE = DATA_DIR / "cows.json"
DAILY_STATUS_FILE = DATA_DIR / "daily_status.json"
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", 10 * 1024 * 1024))
DEFAULT_COWS = [
    {"id": "cow-ganga-1", "name": "Ganga", "tag": "GANGA-1", "label": "Ganga 1", "active": True},
    {"id": "cow-kaveri-1", "name": "Kaveri", "tag": "KAVERI-1", "label": "Kaveri 1", "active": True},
    {"id": "cow-nandini-1", "name": "Nandini", "tag": "NANDINI-1", "label": "Nandini 1", "active": True},
    {"id": "cow-kamdhenu-1", "name": "Kamdhenu", "tag": "KAM-1", "label": "Kamdhenu 1", "active": True},
    {"id": "cow-kamdhenu-2", "name": "Kamdhenu", "tag": "KAM-2", "label": "Kamdhenu 2", "active": True},
]

class CowIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    tag: Optional[str] = Field(default=None, max_length=80)
    label: Optional[str] = Field(default=None, max_length=120)

class EntryIn(BaseModel):
    cow_id: str
    cow_name: str
    cow_tag: str
    quantity: float
    shift: str
    date: str
    worker_name: str
    source: str = "ui_voice"
    transcript: Optional[str] = None

SHIFT_ALIASES = {
    "morning": "morning",
    "subah": "morning",
    "सुबह": "morning",
    "evening": "evening",
    "shaam": "evening",
    "sham": "evening",
    "शाम": "evening",
}

# ✅ YES / NO word lists
YES_WORDS = [
    "haan", "ha", "yes", "haanji", "ho", "theek", "sahi",
    "हाँ", "जी", "ठीक", "सही"
]

NO_WORDS = [
    "naa", "na", "nahi", "no", "mat", "galat",
    "नहीं", "ना", "मत", "गलत"
]

def normalize_text(text):
    text = text.lower().strip()
    text = text.replace("हां", "हाँ")
    return text

def contains_word(text, word):
    return re.search(rf'\b{word}\b', text) is not None

def classify_confirmation(text):
    text = text.lower().strip()
    for word in YES_WORDS:
        if contains_word(text, word):
            return "yes"
    for word in NO_WORDS:
        if contains_word(text, word):
            return "no"
    return "unknown"

def text_to_speech_base64(text):
    mp3_fp = BytesIO()
    tts = gTTS(text=text, lang="hi")
    tts.write_to_fp(mp3_fp)
    mp3_fp.seek(0)
    return base64.b64encode(mp3_fp.read()).decode("utf-8")

def safe_parse(t):
    try:
        match = re.search(r'\{.*\}', t, re.DOTALL)
        return json.loads(match.group()) if match else None
    except:
        return None

def normalize_cows(raw_cows):
    cows = []
    for index, cow in enumerate(raw_cows):
        if isinstance(cow, str):
            name = cow.strip()
            cow_id = f"cow-{index + 1}-{re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')}"
            label = name
            tag = cow_id.upper()
            active = True
        else:
            name = str(cow.get("name", "")).strip()
            cow_id = str(cow.get("id") or f"cow-{index + 1}").strip()
            label = str(cow.get("label") or name).strip()
            tag = str(cow.get("tag") or cow.get("cow_tag") or label or cow_id).strip()
            active = bool(cow.get("active", True))

        if name:
            cows.append({"id": cow_id, "name": name, "tag": tag, "label": label, "active": active})
    return cows

def cow_prompt_lines(cows):
    return "\n".join(
        f'- id: "{cow["id"]}", name: "{cow["name"]}", tag: "{cow["tag"]}", label: "{cow["label"]}"'
        for cow in cows
    )

def resolve_cow(structured, cows):
    cow_id = structured.get("cow_id")
    cow_name = structured.get("cow_name")
    cow_label = structured.get("cow_label")
    cow_tag = structured.get("cow_tag")

    if cow_id:
        match = next((cow for cow in cows if cow["id"] == cow_id), None)
        if match:
            return match, []

    if cow_label:
        label_matches = [
            cow for cow in cows
            if cow["label"].lower() == str(cow_label).strip().lower()
        ]
        if len(label_matches) == 1:
            return label_matches[0], []

    if cow_tag:
        tag_matches = [
            cow for cow in cows
            if cow["tag"].lower() == str(cow_tag).strip().lower()
        ]
        if len(tag_matches) == 1:
            return tag_matches[0], []

    if cow_name:
        name_matches = [
            cow for cow in cows
            if cow["name"].lower() == str(cow_name).strip().lower()
        ]
        if len(name_matches) == 1:
            return name_matches[0], []
        if len(name_matches) > 1:
            return None, name_matches

    return None, []

def read_json_file(path, default):
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return default

def write_json_file(path, data):
    DATA_DIR.mkdir(exist_ok=True)
    temp_path = path.with_suffix(".tmp")
    with temp_path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    temp_path.replace(path)

def read_entries():
    return read_json_file(ENTRIES_FILE, [])

def write_entries(entries):
    write_json_file(ENTRIES_FILE, entries)

def read_daily_status():
    return read_json_file(DAILY_STATUS_FILE, [])

def write_daily_status(statuses):
    write_json_file(DAILY_STATUS_FILE, statuses)

def read_cows(include_inactive=False):
    cows = normalize_cows(read_json_file(COWS_FILE, DEFAULT_COWS))
    if include_inactive:
        return cows
    return [cow for cow in cows if cow.get("active", True)]

def write_cows(cows):
    write_json_file(COWS_FILE, normalize_cows(cows))

def next_cow_label(name, cows):
    count = sum(1 for cow in cows if cow["name"].lower() == name.lower())
    return f"{name} {count + 1}"

def next_cow_tag(name, cows):
    base = re.sub(r'[^A-Z0-9]+', '', name.upper())[:6] or "COW"
    count = sum(1 for cow in cows if cow["name"].lower() == name.lower()) + 1
    return f"{base}-{count}"

def public_entry(entry):
    return {key: value for key, value in entry.items() if key != "audio"}

def save_entry_to_db(entry):
    if hasattr(entry, "model_dump"):
        entry = entry.model_dump()
    saved = {
        "id": str(uuid.uuid4()),
        "saved_at": datetime.now(timezone.utc).isoformat(),
        **entry,
    }
    entries = read_entries()
    entries.append(saved)
    write_entries(entries)
    update_daily_status(saved)
    return saved

def update_daily_status(entry):
    date = entry.get("date")
    cow_id = entry.get("cow_id")
    if not date or not cow_id:
        return

    statuses = read_daily_status()
    status = next((item for item in statuses if item.get("date") == date and item.get("cow_id") == cow_id), None)
    if status is None:
        status = {
            "date": date,
            "cow_id": cow_id,
            "cow_name": entry.get("cow_name"),
            "cow_tag": entry.get("cow_tag"),
            "morning_done": False,
            "morning_count": 0,
            "evening_done": False,
            "evening_count": 0,
        }
        statuses.append(status)

    shift = entry.get("shift")
    quantity = float(entry.get("quantity") or 0)
    if shift == "morning":
        status["morning_done"] = True
        status["morning_count"] = quantity
    elif shift == "evening":
        status["evening_done"] = True
        status["evening_count"] = quantity

    write_daily_status(statuses)

def normalize_shift(value):
    if value is None:
        return None
    return SHIFT_ALIASES.get(str(value).strip().lower())

def normalize_entry_payload(entry):
    if hasattr(entry, "model_dump"):
        entry = entry.model_dump()
    elif hasattr(entry, "dict"):
        entry = entry.dict()
    else:
        entry = dict(entry)

    matched_cow, _ = resolve_cow(entry, read_cows())
    if matched_cow:
        entry["cow_id"] = matched_cow["id"]
        entry["cow_name"] = matched_cow["name"]
        entry["cow_tag"] = matched_cow["tag"]

    entry["shift"] = normalize_shift(entry.get("shift")) or entry.get("shift")
    entry["quantity"] = float(entry.get("quantity") or 0)
    entry["worker_name"] = str(entry.get("worker_name") or "Unknown").strip() or "Unknown"
    if entry.get("transcript"):
        entry["transcript"] = str(entry["transcript"]).strip()
    return entry

def upload_suffix(filename):
    _, ext = os.path.splitext(filename or "")
    return ext if ext else ".webm"

async def save_upload_to_temp(file):
    contents = await file.read()
    if len(contents) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Audio file is too large")
    with tempfile.NamedTemporaryFile(delete=False, suffix=upload_suffix(file.filename)) as temp_audio:
        temp_audio.write(contents)
        return temp_audio.name

@app.get("/")
async def index():
    return FileResponse("static/index.html")

@app.get("/health")
async def health():
    return {
        "status": "ok",
        "model": os.getenv("MODEL_NAME"),
        "whisper_model": os.getenv("WHISPER_MODEL", "medium"),
        "entries": len(read_entries()),
        "cows": len(read_cows()),
    }

@app.get("/cows")
async def cows():
    return {"cows": read_cows()}

@app.post("/cows")
async def create_cow(cow: CowIn):
    cows_data = read_cows(include_inactive=True)
    name = cow.name.strip()
    label = (cow.label or next_cow_label(name, cows_data)).strip()
    tag = (cow.tag or next_cow_tag(name, cows_data)).strip()
    saved = {
        "id": f"cow-{uuid.uuid4()}",
        "name": name,
        "tag": tag,
        "label": label,
        "active": True,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    cows_data.append(saved)
    write_cows(cows_data)
    return {"cow": saved}

@app.delete("/cows/{cow_id}")
async def delete_cow(cow_id: str):
    cows_data = read_cows(include_inactive=True)
    found = False
    for cow in cows_data:
        if cow["id"] == cow_id:
            cow["active"] = False
            found = True
            break
    if not found:
        raise HTTPException(status_code=404, detail="Cow not found")
    write_cows(cows_data)
    return {"decision": "deleted"}

@app.get("/entries")
async def entries():
    entries_data = sorted(read_entries(), key=lambda entry: entry.get("saved_at", ""), reverse=True)
    return {"entries": [public_entry(entry) for entry in entries_data]}

@app.get("/daily-status")
async def daily_status():
    statuses = sorted(read_daily_status(), key=lambda item: item.get("date", ""), reverse=True)
    return {"daily_status": statuses}

@app.post("/save-entry")
async def save_entry(entry: EntryIn = Body(...)):
    normalized = normalize_entry_payload(entry)
    if normalized["shift"] not in {"morning", "evening"}:
        raise HTTPException(status_code=422, detail="Shift must be morning or evening")
    if normalized["quantity"] < 0:
        raise HTTPException(status_code=422, detail="Quantity must be zero or more")

    saved = save_entry_to_db(normalized)
    return {
        "decision": "saved",
        "entry": public_entry(saved),
        "audio": text_to_speech_base64("एंट्री सेव हो गई")
    }

# 🦙 Llama call with retry + timeout
def call_llama(prompt: str) -> str:
    max_retries = int(os.getenv("MAX_RETRIES", 3))
    timeout = int(os.getenv("REQUEST_TIMEOUT_SECONDS", 30))
    last_error = None

    for attempt in range(max_retries):
        try:
            def _call():
                response = client.complete(
                    messages=[{"role": "user", "content": prompt}],
                    model=os.getenv("MODEL_NAME"),
                    max_tokens=int(os.getenv("MAX_OUTPUT_TOKENS", 1000)),
                    temperature=0.3,
                    top_p=1.0,
                )
                text_out = response.choices[0].message.content
                if not text_out or not text_out.strip():
                    raise ValueError("Llama returned empty response")
                return text_out.strip()

            start = time.perf_counter()
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(_call)
                result = future.result(timeout=timeout)
            end = time.perf_counter()

            print(f"✅ Llama Output: {result}")
            print(f"⏱️ Llama Time: {end - start:.3f}s")
            return result

        except concurrent.futures.TimeoutError:
            last_error = TimeoutError(f"Llama timed out after {timeout}s")
        except Exception as e:
            last_error = e

        if attempt < max_retries - 1:
            wait = 2 ** attempt
            print(f"⚠️ Attempt {attempt + 1} failed: {last_error}. Retrying in {wait}s...")
            time.sleep(wait)

    raise last_error


# 🎤 MAIN ENTRY
@app.post("/voice-entry")
async def voice_entry(
    user_id: str = Form(...),
    file: UploadFile = File(...),
    cows: Optional[str] = Form(None)
):
    temp_audio_path = None
    try:
        # Step 1: Save audio
        temp_audio_path = await save_upload_to_temp(file)

        # Step 2: Whisper transcription
        result = whisper_model.transcribe(temp_audio_path)
        text = result["text"].strip()
        detected_language = result.get("language")
        print("RAW:", text)

        # Step 3: Cow list
        cow_list = normalize_cows(json.loads(cows)) if cows else read_cows()
        cow_list_str = cow_prompt_lines(cow_list)

        if not cow_list:
            raise ValueError("No active cows found")

        # Step 4: Prompt
        prompt = f"""
You are a JSON API. You must ONLY return valid JSON. No explanation.

If you add any text outside JSON, the response is INVALID.

---

Available cows. Use cow_id when the spoken name clearly identifies one row:
{cow_list_str}

---

Number in Hindi for reference:
{HINDI_NUM_MAP}

---

Rules:

0. Language:
- The worker may speak in Hindi, Hinglish, English, Gujarati, Marathi, Punjabi, Bengali, Tamil, Telugu, Kannada, Malayalam, or mixed language.
- Understand the meaning from any language, but output only English/Hinglish values.
- Do not output Devanagari or any other script in JSON values.
- normalized_transcript must be a short Hinglish/English sentence in Latin letters, for example: "Kamdhenu ne 5 liter doodh diya".

1. Cow:
- Return cow_id only when the sentence clearly identifies a single cow row.
- If the spoken name matches multiple rows and no label/number is spoken, set cow_id to null and cow_name to the spoken name.
- cow_name, cow_tag, and cow_label must match the available cow row exactly when known.
- If similar, map to closest name.
- Else null.

2. Quantity:
- Convert spoken numbers from any language to a numeric value.
- Examples: five, paanch, panch, પાંચ, पांच, paanch liter, 5 litre -> 5.
- Else null.

3. Shift:
- morning for सुबह / subah / morning
- evening for शाम / shaam / evening.
- Output only "morning", "evening", or null.

---

Sentence:
"{text}"

---

Output format (STRICT JSON ONLY):

{{
  "cow_id": string or null,
  "cow_name": string or null,
  "cow_tag": string or null,
  "cow_label": string or null,
  "quantity": number or null,
  "shift": "morning/evening/null",
  "normalized_transcript": string or null
}}

---

DO NOT explain, add text, add markdown, or add comments. ONLY return JSON.
"""

        # Step 5: Llama call
        llm_response = call_llama(prompt)

        # Step 6: Parse JSON
        structured = safe_parse(llm_response)

        if not structured:
            raise ValueError("Invalid JSON from Llama")

        # Step 7: Validation
        matched_cow, ambiguous_cows = resolve_cow(structured, cow_list)
        if ambiguous_cows:
            return {
                "decision": "ambiguous",
                "transcript": text,
                "detected_language": detected_language,
                "data": structured,
                "candidates": ambiguous_cows,
                "audio": text_to_speech_base64("इस नाम की एक से ज्यादा गाय हैं, कृपया सही गाय चुनिए")
            }

        if matched_cow is None:
            return {
                "decision": "unknown",
                "transcript": text,
                "detected_language": detected_language,
                "audio": text_to_speech_base64("कृपया गाय का नाम सही से बोलिए")
            }

        if structured.get("quantity") is None:
            return {
                "decision": "unknown",
                "transcript": text,
                "detected_language": detected_language,
                "audio": text_to_speech_base64("कृपया दूध की मात्रा बताइए")
            }

        # Step 8: Store session
        normalized_shift = normalize_shift(structured.get("shift"))
        structured["cow_id"] = matched_cow["id"]
        structured["cow_name"] = matched_cow["name"]
        structured["cow_tag"] = matched_cow["tag"]
        structured["cow_label"] = matched_cow["label"]
        structured["shift"] = normalized_shift
        structured["intent"] = "milk_entry"
        session_store[user_id] = {"data": structured}

        # Step 9: Build confirmation message
        name = structured["cow_label"]
        qty = structured.get("quantity")
        msg = f"क्या मैं {name} के लिए {qty} लीटर दूध भर दूँ?"

        return {
            "decision": "confirm",
            "transcript": text,
            "normalized_transcript": structured.get("normalized_transcript") or text,
            "detected_language": detected_language,
            "data": structured,
            "audio": text_to_speech_base64(msg)
        }

    except Exception as e:
        print("ERROR:", e)
        return {
            "decision": "unknown",
            "error": str(e),
            "audio": text_to_speech_base64("मुझे समझ नहीं आया, कृपया फिर से बोलिए")
        }
    finally:
        if temp_audio_path and os.path.exists(temp_audio_path):
            os.remove(temp_audio_path)


# 🔁 CONFIRMATION
@app.post("/confirm-entry")
async def confirm_entry(user_id: str = Form(...), file: UploadFile = File(...)):

    session = session_store.get(user_id)
    if not session:
        return {"decision": "invalid_session"}

    temp_audio_path = None
    try:
        temp_audio_path = await save_upload_to_temp(file)
        result = whisper_model.transcribe(temp_audio_path)
        text = result["text"]
    finally:
        if temp_audio_path and os.path.exists(temp_audio_path):
            os.remove(temp_audio_path)

    decision = classify_confirmation(text)

    if decision == "yes":
        final_data = session["data"]
        saved = save_entry_to_db(final_data)
        session_store.pop(user_id)
        return {
            "decision": "yes",
            "data": saved,
            "audio": text_to_speech_base64("एंट्री सेव हो गई")
        }

    elif decision == "no":
        session_store.pop(user_id)
        return {
            "decision": "no",
            "audio": text_to_speech_base64("ठीक है, दोबारा एंट्री साफ शब्दों में बोलिए")
        }

    else:
        return {
            "decision": "unknown",
            "audio": text_to_speech_base64("सिर्फ हाँ या ना बोलिए")
        }
