// Pip call page. Plain JavaScript, no build step.
//
// Talks to the gateway with WebRTC: the microphone goes up, Pip's voice comes
// back, and a data channel carries the call state, the transcript (shown here
// only, never stored) and per-turn timings.

const $ = (id) => document.getElementById(id);

const LABELS = {
  idle: ["Ready when you are", "Tap Call and just talk. Pip hears when you stop."],
  connecting: ["Connecting…", ""],
  listening: ["Listening", "Speak naturally."],
  hearing: ["Hearing you", ""],
  transcribing: ["Got it", ""],
  thinking: ["Pip is thinking…", "You can add something, or wait."],
  working: ["Pip is working on it…", "Talk any time. The answer will be spoken when it's ready."],
  speaking: ["Pip is speaking", "Talk to cut in, or tap Stop talking."],
  muted: ["Muted", "Pip can't hear you. Tap Unmute to carry on."],
};

const call = {
  pc: null,
  channel: null,
  stream: null,
  ping: null,
  clock: null,
  wakeLock: null,
  started: 0,
  muted: false,
  state: "idle",
  turns: new Map(), // turn id -> transcript element for Pip's words
};

function show(state, text, hint) {
  const [label, defaultHint] = LABELS[state] || [text, ""];
  $("orb").dataset.state = state;
  $("status").textContent = text || label;
  $("hint").textContent = hint ?? defaultHint;
}

function setState(state) {
  call.state = state;
  show(call.muted && state === "listening" ? "muted" : state);
}

function fail(message, hint) {
  show("error", message, hint);
  $("orb").dataset.state = "error";
}

// Transcript

function addLine(role, text, turn, extra = {}) {
  const box = $("transcript");
  if (role === "pip" && call.turns.has(turn)) {
    const p = call.turns.get(turn);
    p.querySelector(".words").textContent += " " + text;
  } else {
    const p = document.createElement("p");
    p.className = role;
    const who = document.createElement("span");
    who.className = "who";
    who.textContent = role === "user" ? "You" : role === "pip" ? "Pip" : "";
    const words = document.createElement("span");
    words.className = "words";
    words.textContent = text;
    p.append(who, words);
    if (extra.follow_up) {
      const tag = document.createElement("span");
      tag.className = "follow";
      tag.textContent = "(later answer)";
      p.append(tag);
    }
    box.append(p);
    if (role === "pip") call.turns.set(turn, p);
  }
  box.scrollTop = box.scrollHeight;
}

function markCut(turn) {
  const p = call.turns.get(turn);
  if (!p) return;
  const cut = document.createElement("span");
  cut.className = "cut";
  cut.textContent = " (cut off; the rest is in the chat)";
  p.append(cut);
}

function addTiming(message) {
  const row = document.createElement("tr");
  const n = $("dev").querySelectorAll("tbody tr").length + 1;
  const fmt = (ms) => (ms == null ? "–" : (ms / 1000).toFixed(2) + " s");
  for (const cell of [n, fmt(message.speech_end_to_audio_ms), fmt(message.transcribe_ms),
                      fmt(message.pip_first_text_ms)]) {
    const td = document.createElement("td");
    td.textContent = cell;
    row.append(td);
  }
  $("dev").querySelector("tbody").append(row);
}

function onMessage(event) {
  let message;
  try {
    message = JSON.parse(event.data);
  } catch {
    return;
  }
  if (message.source !== "pip-gateway") return;
  switch (message.type) {
    case "state":
      setState(message.state);
      break;
    case "transcript":
      addLine(message.role, message.text, message.turn, message);
      break;
    case "interrupted":
      markCut(message.turn);
      break;
    case "timing":
      addTiming(message);
      break;
  }
}

// Call lifecycle

async function post(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const error = new Error(await response.text());
    error.status = response.status;
    throw error;
  }
  return response.json();
}

function iceGathered(pc, timeoutMs = 3000) {
  if (pc.iceGatheringState === "complete") return Promise.resolve();
  return new Promise((resolve) => {
    const done = () => {
      if (pc.iceGatheringState === "complete") resolve();
    };
    pc.addEventListener("icegatheringstatechange", done);
    setTimeout(resolve, timeoutMs);
  });
}

async function startCall() {
  $("call").disabled = true;
  setState("connecting");
  try {
    call.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
  } catch (error) {
    $("call").disabled = false;
    fail("No microphone", error.name === "NotAllowedError"
      ? "Allow microphone access for this site in your browser settings, then try again."
      : "Your browser could not open a microphone.");
    return;
  }

  try {
    const config = await (await fetch("api/v1/client-config")).json();
    const { sessionId } = await post("start", {});
    const pc = new RTCPeerConnection({ iceServers: config.iceServers || [] });
    call.pc = pc;

    call.channel = pc.createDataChannel("pip");
    call.channel.onmessage = onMessage;
    call.channel.onopen = () => {
      // SmallWebRTC treats the call as gone if these stop for 3 s.
      call.ping = setInterval(() => call.channel.readyState === "open" && call.channel.send("ping"), 1000);
    };

    for (const track of call.stream.getAudioTracks()) pc.addTrack(track, call.stream);
    pc.ontrack = (event) => {
      $("voice").srcObject = event.streams[0] || new MediaStream([event.track]);
      $("voice").play().catch(() => {});
    };
    pc.onconnectionstatechange = () => {
      if (pc.connectionState === "failed") {
        endCall();
        fail("Call dropped", "The connection to the house was lost. Tap Call to try again.");
      }
    };

    await pc.setLocalDescription(await pc.createOffer());
    await iceGathered(pc);
    const answer = await post(`sessions/${sessionId}/api/offer`, {
      sdp: pc.localDescription.sdp,
      type: pc.localDescription.type,
    });
    await pc.setRemoteDescription(answer);
  } catch (error) {
    endCall();
    if (error.status === 409) fail("Already in a call", "Another call is open. End it there first.");
    else if (error.status === 503) fail("Starting up", "Pip's voice is still loading. Try again in a few seconds.");
    else fail("Couldn't connect", "Check you're on the home network, then try again.");
    return;
  }

  call.started = Date.now();
  call.clock = setInterval(tick, 1000);
  tick();
  $("clock").hidden = false;
  $("call").hidden = true;
  $("controls").hidden = false;
  try {
    call.wakeLock = await navigator.wakeLock?.request("screen");
  } catch {
    // Not supported or refused; the call still works.
  }
}

function endCall() {
  clearInterval(call.ping);
  clearInterval(call.clock);
  call.channel?.close();
  call.pc?.close();
  call.stream?.getTracks().forEach((track) => track.stop());
  call.wakeLock?.release().catch(() => {});
  Object.assign(call, { pc: null, channel: null, stream: null, wakeLock: null, muted: false });
  call.turns.clear();
  $("voice").srcObject = null;
  $("mute").setAttribute("aria-pressed", "false");
  $("mute").textContent = "Mute";
  $("controls").hidden = true;
  $("call").hidden = false;
  $("call").disabled = false;
  $("clock").hidden = true;
  setState("idle");
}

function tick() {
  const seconds = Math.floor((Date.now() - call.started) / 1000);
  $("clock").textContent = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

function toggleMute() {
  call.muted = !call.muted;
  call.stream?.getAudioTracks().forEach((track) => (track.enabled = !call.muted));
  $("mute").setAttribute("aria-pressed", String(call.muted));
  $("mute").textContent = call.muted ? "Unmute" : "Mute";
  setState(call.state);
}

function stopTalking() {
  if (call.channel?.readyState === "open") call.channel.send(JSON.stringify({ type: "stop_speaking" }));
}

// Page setup

$("call").addEventListener("click", startCall);
$("end").addEventListener("click", endCall);
$("mute").addEventListener("click", toggleMute);
$("stop").addEventListener("click", stopTalking);

for (const [box, panel] of [["show-transcript", "transcript"], ["show-dev", "dev"]]) {
  try {
    $(box).checked = localStorage.getItem(box) === "1";
  } catch {}
  $(panel).hidden = !$(box).checked;
  $(box).addEventListener("change", () => {
    $(panel).hidden = !$(box).checked;
    try {
      localStorage.setItem(box, $(box).checked ? "1" : "0");
    } catch {}
  });
}

fetch("api/v1/client-config")
  .then((response) => response.json())
  .then((config) => {
    const badge = $("assistant");
    badge.hidden = false;
    badge.textContent = config.assistant === "pip" ? "Live" : "Test assistant";
    badge.classList.toggle("test", config.assistant !== "pip");
  })
  .catch(() => {});

if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
window.addEventListener("pagehide", () => call.pc && endCall());
