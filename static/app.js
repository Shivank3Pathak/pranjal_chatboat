const cowList = document.querySelector("#cowList");
const cowSelect = document.querySelector("#cowSelect");
const newCowInput = document.querySelector("#newCowInput");
const newCowTagInput = document.querySelector("#newCowTagInput");
const newCowLabelInput = document.querySelector("#newCowLabelInput");
const saveCowButton = document.querySelector("#saveCowButton");
const addCowButton = document.querySelector("#addCowButton");
const recordButton = document.querySelector("#recordButton");
const recordIcon = document.querySelector("#recordIcon");
const sendButton = document.querySelector("#sendButton");
const playButton = document.querySelector("#playButton");
const audioFileInput = document.querySelector("#audioFileInput");
const responseAudio = document.querySelector("#responseAudio");
const apiStatus = document.querySelector("#apiStatus");
const serverStatus = document.querySelector("#serverStatus");
const decisionBadge = document.querySelector("#decisionBadge");
const savedBadge = document.querySelector("#savedBadge");
const transcriptValue = document.querySelector("#transcriptValue");
const languageValue = document.querySelector("#languageValue");
const cowValue = document.querySelector("#cowValue");
const quantityValue = document.querySelector("#quantityValue");
const rawJson = document.querySelector("#rawJson");
const quantityInput = document.querySelector("#quantityInput");
const shiftInput = document.querySelector("#shiftInput");
const dateInput = document.querySelector("#dateInput");
const workerInput = document.querySelector("#workerInput");
const confirmSaveButton = document.querySelector("#confirmSaveButton");
const confirmDialog = document.querySelector("#confirmDialog");
const confirmText = document.querySelector("#confirmText");
const saveDialogButton = document.querySelector("#saveDialogButton");
const refreshButton = document.querySelector("#refreshButton");
const entriesBody = document.querySelector("#entriesBody");
const cowCount = document.querySelector("#cowCount");
const entryCount = document.querySelector("#entryCount");
const todayMilk = document.querySelector("#todayMilk");

const userId = localStorage.getItem("gausatv-user-id") || crypto.randomUUID();
localStorage.setItem("gausatv-user-id", userId);

let cows = [];
let entries = [];
let mediaRecorder = null;
let audioChunks = [];
let recordedBlob = null;
let parsedEntry = null;

const languageNames = {
  en: "English",
  hi: "Hindi",
  gu: "Gujarati",
  mr: "Marathi",
  pa: "Punjabi",
  bn: "Bengali",
  ta: "Tamil",
  te: "Telugu",
  kn: "Kannada",
  ml: "Malayalam",
  ur: "Urdu",
  ne: "Nepali",
};

init();

saveCowButton.addEventListener("click", addCow);
addCowButton.addEventListener("click", () => newCowInput.focus());
newCowInput.addEventListener("keydown", addCowOnEnter);
newCowTagInput.addEventListener("keydown", addCowOnEnter);
newCowLabelInput.addEventListener("keydown", addCowOnEnter);
recordButton.addEventListener("click", toggleRecording);
sendButton.addEventListener("click", sendRecording);
playButton.addEventListener("click", () => responseAudio.play());
confirmSaveButton.addEventListener("click", openConfirmDialog);
saveDialogButton.addEventListener("click", saveCurrentEntry);
refreshButton.addEventListener("click", loadEntries);
audioFileInput.addEventListener("change", () => {
  const file = audioFileInput.files[0];
  if (!file) return;
  recordedBlob = file;
  sendButton.disabled = false;
  setStatus("Audio file ready");
});

async function init() {
  dateInput.value = new Date().toISOString().slice(0, 10);
  shiftInput.value = new Date().getHours() < 14 ? "morning" : "evening";
  workerInput.value = localStorage.getItem("gausatv-worker-name") || "";
  workerInput.addEventListener("change", () => localStorage.setItem("gausatv-worker-name", workerInput.value.trim()));
  await checkHealth();
  await Promise.all([loadCows(), loadEntries()]);
}

async function apiFetch(url, options = {}) {
  const response = await fetch(url, options);
  const contentType = response.headers.get("content-type") || "";
  const payload = contentType.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) {
    const message = payload?.detail || payload?.error || `Request failed: ${response.status}`;
    throw new Error(message);
  }
  return payload;
}

async function checkHealth() {
  try {
    const data = await apiFetch("/health");
    apiStatus.textContent = `API online · ${data.whisper_model}`;
  } catch (error) {
    apiStatus.textContent = "API offline";
    showRaw({ error: error.message });
  }
}

async function loadCows() {
  try {
    const data = await apiFetch("/cows");
    cows = data.cows || [];
    renderCows();
    renderCowOptions();
    updateStats();
  } catch (error) {
    setStatus("Cows failed");
    showRaw({ error: error.message });
  }
}

async function loadEntries() {
  try {
    const data = await apiFetch("/entries");
    entries = data.entries || [];
    renderEntries();
    updateStats();
  } catch (error) {
    setStatus("Entries failed");
    showRaw({ error: error.message });
  }
}

function renderCows() {
  cowList.innerHTML = "";
  cows.forEach((cow) => {
    const item = document.createElement("div");
    item.className = "cow-item";

    const name = document.createElement("span");
    name.textContent = cow.label;
    name.title = cow.id;

    const meta = document.createElement("small");
    meta.textContent = `${cow.name} · ${cow.tag || "-"}`;

    const text = document.createElement("div");
    text.append(name, meta);

    const remove = document.createElement("button");
    remove.type = "button";
    remove.textContent = "×";
    remove.title = `Remove ${cow.label}`;
    remove.addEventListener("click", () => removeCow(cow.id));

    item.append(text, remove);
    cowList.append(item);
  });
}

function renderCowOptions(candidates = null) {
  const source = candidates || cows;
  cowSelect.innerHTML = "";
  source.forEach((cow) => {
    const option = document.createElement("option");
    option.value = cow.id;
    option.textContent = cow.label;
    cowSelect.append(option);
  });
}

function renderEntries() {
  entriesBody.innerHTML = "";
  entries.slice(0, 30).forEach((entry) => {
    const row = document.createElement("tr");
    row.innerHTML = `
      <td>${formatTime(entry.saved_at)}</td>
      <td>${escapeHtml(entry.cow_name || "-")} · ${escapeHtml(entry.cow_tag || "-")}</td>
      <td>${escapeHtml(entry.shift || "-")}</td>
      <td>${entry.quantity ?? "-"}</td>
      <td>${escapeHtml(entry.worker_name || "-")}</td>
      <td>${escapeHtml(entry.transcript || "-")}</td>
    `;
    entriesBody.append(row);
  });
}

function updateStats() {
  cowCount.textContent = cows.length;
  entryCount.textContent = entries.length;
  const today = new Date().toDateString();
  const milk = entries
    .filter((entry) => entry.saved_at && new Date(entry.saved_at).toDateString() === today)
    .reduce((total, entry) => total + Number(entry.quantity || 0), 0);
  todayMilk.textContent = `${milk.toFixed(milk % 1 ? 1 : 0)} L`;
}

function addCowOnEnter(event) {
  if (event.key === "Enter") addCow();
}

async function addCow() {
  const name = newCowInput.value.trim();
  const tag = newCowTagInput.value.trim();
  const label = newCowLabelInput.value.trim();
  if (!name) return;

  setStatus("Adding cow");
  try {
    await apiFetch("/cows", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, tag: tag || null, label: label || null }),
    });
    newCowInput.value = "";
    newCowTagInput.value = "";
    newCowLabelInput.value = "";
    await loadCows();
    setStatus("Cow added");
  } catch (error) {
    setStatus("Add failed");
    showRaw({ error: error.message });
  }
}

async function removeCow(cowId) {
  setStatus("Removing cow");
  try {
    await apiFetch(`/cows/${encodeURIComponent(cowId)}`, { method: "DELETE" });
    await loadCows();
    setStatus("Cow removed");
  } catch (error) {
    setStatus("Remove failed");
    showRaw({ error: error.message });
  }
}

async function toggleRecording() {
  if (mediaRecorder && mediaRecorder.state === "recording") {
    mediaRecorder.stop();
    return;
  }

  if (!navigator.mediaDevices?.getUserMedia) {
    setStatus("Mic not available");
    showRaw({
      error: "Microphone is not available in this browser.",
      next_step: "Use audio file fallback, or connect/select a microphone and allow permission.",
    });
    return;
  }

  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    audioChunks = [];
    recordedBlob = null;
    mediaRecorder = new MediaRecorder(stream);

    mediaRecorder.addEventListener("dataavailable", (event) => {
      if (event.data.size > 0) audioChunks.push(event.data);
    });

    mediaRecorder.addEventListener("stop", () => {
      recordedBlob = new Blob(audioChunks, { type: mediaRecorder.mimeType || "audio/webm" });
      stream.getTracks().forEach((track) => track.stop());
      recordButton.classList.remove("recording");
      recordIcon.textContent = "✓";
      sendButton.disabled = false;
      setStatus("Voice ready");
    });

    mediaRecorder.start();
    recordButton.classList.add("recording");
    recordIcon.textContent = "■";
    sendButton.disabled = true;
    setStatus("Recording");
  } catch (error) {
    setStatus("Mic not found");
    showRaw({
      error: error.message,
      next_step: "Use audio file fallback, or connect/select a microphone and allow permission.",
    });
  }
}

async function sendRecording() {
  if (!recordedBlob) return;

  const formData = new FormData();
  formData.append("user_id", userId);
  formData.append("file", recordedBlob, recordedBlob.name || "recording.webm");
  formData.append("cows", JSON.stringify(cows));

  setStatus("Parsing");
  sendButton.disabled = true;
  savedBadge.textContent = "Not saved";
  savedBadge.className = "badge";

  try {
    const data = await apiFetch("/voice-entry", { method: "POST", body: formData });
    renderResponse(data);
    setStatus("Parsed");
  } catch (error) {
    renderResponse({ decision: "error", error: error.message });
    setStatus("Parse failed");
  } finally {
    recordedBlob = null;
    recordIcon.textContent = "●";
    audioFileInput.value = "";
  }
}

function renderResponse(data) {
  decisionBadge.textContent = data.decision || "unknown";
  decisionBadge.className = `badge ${data.decision || "unknown"}`;
  transcriptValue.textContent = data.normalized_transcript || data.data?.normalized_transcript || data.transcript || "-";
  languageValue.textContent = formatLanguage(data.detected_language);
  showRaw(data);

  if (data.decision === "ambiguous" && Array.isArray(data.candidates)) {
    renderCowOptions(data.candidates);
    parsedEntry = data.data || {};
    confirmSaveButton.disabled = false;
    setStatus("Select correct cow");
  } else if (data.data) {
    renderCowOptions();
    parsedEntry = data.data;
    populateEntryForm(data.data);
    confirmSaveButton.disabled = false;
  } else {
    confirmSaveButton.disabled = true;
  }

  cowValue.textContent = selectedCowLabel() || data.data?.cow_name || "-";
  quantityValue.textContent = data.data?.quantity ?? "-";
  playAudio(data.audio);
}

function populateEntryForm(entry) {
  quantityInput.value = entry.quantity ?? "";
  if (entry.shift) shiftInput.value = entry.shift;
  if (entry.cow_id) cowSelect.value = entry.cow_id;
}

function currentEntryFromForm() {
  const cow = cows.find((item) => item.id === cowSelect.value)
    || { id: cowSelect.value, name: selectedCowLabel(), label: selectedCowLabel() };
  return {
    ...(parsedEntry || {}),
    cow_id: cow.id,
    cow_name: cow.name,
    cow_tag: cow.tag || cow.label || cow.id,
    quantity: quantityInput.value === "" ? null : Number(quantityInput.value),
    shift: shiftInput.value,
    date: dateInput.value,
    worker_name: workerInput.value.trim() || "Unknown",
    source: "ui_voice",
    transcript: transcriptValue.textContent === "-" ? null : transcriptValue.textContent,
  };
}

function openConfirmDialog() {
  const entry = currentEntryFromForm();
  confirmText.textContent = `${entry.cow_name} (${entry.cow_tag}) ke ${entry.shift} shift mein ${entry.quantity} liter save karna hai?`;
  confirmDialog.showModal();
}

async function saveCurrentEntry(event) {
  event.preventDefault();
  confirmDialog.close();
  const entry = currentEntryFromForm();
  setStatus("Saving");

  try {
    const data = await apiFetch("/save-entry", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(entry),
    });
    showRaw(data);
    savedBadge.textContent = "Saved";
    savedBadge.className = "badge yes";
    setStatus("Saved");
    playAudio(data.audio);
    await loadEntries();
  } catch (error) {
    savedBadge.textContent = "Not saved";
    savedBadge.className = "badge unknown";
    setStatus("Save failed");
    showRaw({ decision: "error", error: error.message });
  }
}

function playAudio(audio) {
  if (!audio) {
    responseAudio.removeAttribute("src");
    playButton.disabled = true;
    return;
  }
  responseAudio.src = `data:audio/mpeg;base64,${audio}`;
  playButton.disabled = false;
  responseAudio.play().catch(() => {});
}

function selectedCowLabel() {
  return cowSelect.options[cowSelect.selectedIndex]?.textContent || "";
}

function showRaw(data) {
  rawJson.textContent = JSON.stringify(data, null, 2);
}

function formatLanguage(code) {
  if (!code) return "-";
  const normalized = String(code).toLowerCase();
  const name = languageNames[normalized] || normalized.toUpperCase();
  return `${name} (${normalized})`;
}

function setStatus(text) {
  serverStatus.textContent = text;
}

function formatTime(value) {
  if (!value) return "-";
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(value));
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}
