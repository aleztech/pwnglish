import { face, speak } from "./faces.js";

const $ = (id) => document.getElementById(id);
const el = (tag, props = {}, ...children) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
};
const button = (textContent, className, onclick) => el("button", { type: "button", textContent, className, onclick });

const VIEWS = ["home", "talk", "report", "practice", "progress"];
const IDLE = matchMedia("(hover: none)").matches
  ? "Tap to talk. Take as long as you like."
  : "Press the button or the space bar and take as long as you like.";
const NO_NOTES = "Everything a native speaker would notice in your English is logged here after each answer. The conversation doesn't wait for it.";
let options;
let session = null; // { id, voice, speed }
let busy = false;

// ---------- Helpers ----------

function notice(message) {
  // The words stay while it leaves, so it doesn't go out blank
  if (message) $("notice").replaceChildren(el("span", { textContent: message }), button("OK", "ghost", () => notice("")));
  $("notice").hidden = !message;
}

// ---------- Movement ----------

const calm = matchMedia("(prefers-reduced-motion: reduce)");
const SPRING = getComputedStyle(document.documentElement).getPropertyValue("--spring").trim();
const EASING = CSS.supports("transition-timing-function", SPRING) ? SPRING : "ease-out";

// Brings something in from where it was; with reduced motion it only fades
function arrive(node, from) {
  node.animate([{ opacity: 0, ...(calm.matches ? {} : from) }, {}], { duration: calm.matches ? 200 : 450, easing: EASING });
}

async function api(path, init) {
  let response;
  try {
    response = await fetch(path, init);
  } catch {
    throw new Error("The app's server isn't responding. Check that it's still running.");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Something went wrong. Try again.");
  }
  return response;
}

const getJSON = async (path) => (await api(path)).json();
const postJSON = (path, body, signal) =>
  api(path, { signal, method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) });

function show(view) {
  const before = VIEWS.indexOf(document.body.dataset.view), now = VIEWS.indexOf(view);
  for (const id of VIEWS) $(id).hidden = id !== view;
  document.body.dataset.view = view;
  for (const link of document.querySelectorAll("nav a")) {
    if (link.hash === `#/${view}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  scrollTo(0, 0);
  // Sections sit side by side, as in the bar above, so they come from their own side
  if (now !== before) arrive($(view), view === "talk" ? { scale: 0.97 } : { translate: `${now > before ? 28 : -28}px 0` });
}

function setCoach(voice) {
  document.body.dataset.coach = voice;
  // Read from a probe: the body is still on its way from the previous colour
  const probe = el("i");
  probe.dataset.coach = voice;
  document.documentElement.append(probe);
  document.querySelector("meta[name=theme-color]").content = getComputedStyle(probe).getPropertyValue("--room").trim();
  probe.remove();
}

function setDue(count) {
  $("due").textContent = count;
  $("due").hidden = !count;
}

function setBusy(value, status = IDLE) {
  busy = value;
  $("mic").disabled = $("finish").disabled = $("stuck").disabled = $("send").disabled = value;
  $("talk").classList.toggle("busy", value);
  $("status").textContent = status;
  mood(value ? "thinking" : "");
}

// thinking, listening or nothing: shows on the coach's face
function mood(name) { $("talk-face").dataset.mood = name; }

function showFace(place, voice, live = true) {
  const portrait = face(voice, live ? options.voices[voice].label : "");
  portrait.classList.toggle("live", live);
  place.replaceChildren(portrait);
}

const favourite = (name, table, fallback = Object.keys(table)[0]) => (localStorage.getItem(name) in table ? localStorage.getItem(name) : fallback);
const myVoice = () => session?.voice ?? favourite("voice", options.voices);
const mySpeed = () => session?.speed ?? options.levels[favourite("level", options.levels)].speed;
const plural = (n, one, many = one + "s") => `${n.toLocaleString("en-GB")} ${n === 1 ? one : many}`;

// ---------- Sound: one audio graph feeds both the voices and the line you see ----------

const SILENCE = "data:audio/wav;base64,UklGRiYAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQIAAAAAAA==";
const sound = { context: null, analyser: null };

// Browsers only start audio after a click or key press
function unlock() {
  if (!sound.context) {
    sound.context = new AudioContext();
    sound.analyser = sound.context.createAnalyser();
    const source = sound.context.createMediaElementSource(player.audio);
    source.connect(sound.analyser);
    sound.analyser.connect(sound.context.destination);
  }
  if (sound.context.state !== "running") sound.context.resume().catch(() => {});
  // Phones only let a player speak later if it has already played during a tap
  if (!player.audio.src) {
    player.audio.src = SILENCE;
    player.audio.play().catch(() => {});
  }
}
addEventListener("pointerup", unlock, true);
addEventListener("keydown", unlock, true);

const player = {
  audio: new Audio(),
  generation: 0,
  chain: Promise.resolve(),
  queued: 0, // sentences still to be heard
  abandon: new AbortController(), // calls off the sentences nobody will hear

  count(change) {
    this.queued = Math.max(0, this.queued + change);
    document.body.classList.toggle("speaking", this.queued > 0);
  },

  stop() {
    this.generation += 1;
    this.count(-this.queued);
    this.abandon.abort();
    this.abandon = new AbortController();
    this.audio.pause();
    this.release?.();
    this.chain = Promise.resolve();
  },

  say(text, voice, speed) {
    const generation = this.generation;
    const clip = postJSON("/api/speak", { text, voice, speed }, this.abandon.signal).then((r) => r.blob());
    clip.catch(() => {}); // reported below, when its turn comes
    this.count(1);
    this.chain = this.chain.then(async () => {
      if (generation !== this.generation) return;
      try {
        const blob = await clip;
        if (generation === this.generation) await this.play(blob);
      } catch (error) {
        if (generation === this.generation) notice(error.message);
      }
      if (generation === this.generation) this.count(-1);
    });
  },

  play(blob) {
    if (sound.context && sound.context.state !== "running") sound.context.resume().catch(() => {});
    const url = URL.createObjectURL(blob);
    return new Promise((resolve, reject) => {
      const done = () => { URL.revokeObjectURL(url); this.release = null; resolve(); };
      this.release = done;
      this.audio.onended = done;
      this.audio.src = url;
      wave.follow(() => (this.release === done ? sound.analyser : null), true);
      mood("");
      this.audio.play().catch((error) => {
        if (error.name === "AbortError") return done();
        done();
        reject(new Error("The browser blocked the sound. Press “Hear it again” under the coach's line."));
      });
    });
  },
};

function say(text, slower = false, voice = myVoice()) {
  player.stop();
  const speed = slower ? Math.max(0.6, mySpeed() - 0.3) : mySpeed();
  for (const part of splitSentences(text, true).ready) player.say(part, voice, speed);
}

// Cuts finished sentences off the front of streamed text. Very short ones are
// joined to the next so the voice keeps a natural rhythm.
function splitSentences(text, final = false) {
  const ready = [];
  let start = 0;
  for (const match of text.matchAll(/[.!?…]+["'”’)]*\s+/g)) {
    const end = match.index + match[0].length;
    if (end - start < 25) continue;
    ready.push(text.slice(start, end).trim());
    start = end;
  }
  let rest = text.slice(start);
  if (final && rest.trim()) {
    ready.push(rest.trim());
    rest = "";
  }
  return { ready, rest };
}

// ---------- The line: whoever is speaking moves it ----------

const wave = {
  source: () => null,
  running: false,
  height: 0,
  coach: false, // whether it is the coach we hear, so their mouth should move

  follow(source, coach = false) {
    this.source = source;
    this.coach = coach;
    if (!this.running) { this.running = true; requestAnimationFrame(() => this.draw()); }
  },

  draw() {
    const canvas = $("wave");
    const analyser = this.source();
    const width = canvas.clientWidth, tall = canvas.clientHeight, scale = devicePixelRatio;
    const samples = new Float32Array(1024);
    analyser?.getFloatTimeDomainData(samples);
    const rms = Math.sqrt(samples.reduce((sum, x) => sum + x * x, 0) / samples.length);
    this.height += (Math.min(1, Math.sqrt(rms) * 2.2) - this.height) * 0.25;
    speak(this.coach && analyser ? this.height : 0);
    if (width) {
      canvas.width = width * scale;
      canvas.height = tall * scale;
      const pen = canvas.getContext("2d");
      pen.scale(scale, scale);
      pen.strokeStyle = getComputedStyle(canvas).color;
      pen.lineJoin = pen.lineCap = "round";
      // The voice and two echoes of it, drawn as curves
      const points = 44;
      for (const [size, alpha, line] of [[0.45, 0.25, 1.5], [0.72, 0.45, 1.5], [1, 1, 2.25]]) {
        const at = (i) => {
          const swell = Math.sin((Math.PI * i) / points) ** 2; // still at the edges, alive in the middle
          const sample = samples[Math.floor((i / points) * (samples.length - 1))] / (rms * 2.2 || 1);
          return [(i / points) * width, tall / 2 + Math.max(-1, Math.min(1, sample)) * this.height * swell * size * (tall / 2 - 3)];
        };
        pen.globalAlpha = alpha;
        pen.lineWidth = line;
        pen.beginPath();
        pen.moveTo(0, tall / 2);
        for (let i = 1; i < points; i++) {
          const [x, y] = at(i), [nextX, nextY] = at(i + 1);
          pen.quadraticCurveTo(x, y, (x + nextX) / 2, (y + nextY) / 2);
        }
        pen.lineTo(width, tall / 2);
        pen.stroke();
      }
    }
    if (analyser || this.height > 0.01) requestAnimationFrame(() => this.draw());
    else { this.running = false; this.height = 0; speak(0); }
  },
};
addEventListener("resize", () => wave.follow(wave.source, wave.coach));

// ---------- Microphone, shared by the conversation and practice ----------

const mic = {
  recorder: null,
  starting: false,

  // onAudio receives the recording; it isn't called if the recording is dropped
  async start(target, onAudio) {
    if (this.recorder || this.starting) return false;
    notice("");
    player.stop();
    if (!navigator.mediaDevices?.getUserMedia) {
      notice("The microphone only works over HTTPS or at http://localhost. You can still type.");
      return false;
    }
    this.starting = true;
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    } catch (error) {
      notice(error.name === "NotFoundError"
        ? "No microphone found. Connect one, or type your answer."
        : "The browser can't use the microphone. Allow it in the address bar, or type your answer.");
      return false;
    } finally {
      this.starting = false;
    }
    const release = () => stream.getTracks().forEach((t) => t.stop());
    if (!target.isConnected || !target.offsetParent) { release(); return false; } // left the page meanwhile
    unlock();
    const analyser = sound.context.createAnalyser();
    const input = sound.context.createMediaStreamSource(stream);
    input.connect(analyser);
    const chunks = [];
    const recorder = new MediaRecorder(stream);
    this.recorder = recorder;
    recorder.ondataavailable = (e) => chunks.push(e.data);
    recorder.onstop = () => {
      release();
      input.disconnect();
      if (!recorder.dropped) onAudio(new Blob(chunks, { type: recorder.mimeType }));
    };
    recorder.start();
    const samples = new Float32Array(analyser.fftSize);
    const meter = () => {
      const live = this.recorder === recorder;
      analyser.getFloatTimeDomainData(samples);
      const rms = Math.sqrt(samples.reduce((sum, x) => sum + x * x, 0) / samples.length);
      target.style.setProperty("--level", live ? Math.min(1, rms * 8).toFixed(2) : 0);
      if (live) requestAnimationFrame(meter);
    };
    meter();
    wave.follow(() => (this.recorder === recorder ? analyser : null));
    target.setAttribute("aria-pressed", "true");
    target.setAttribute("aria-label", "I've finished");
    this.target = target;
    this.showDiscard(true);
    return true;
  },

  stop(drop = false) {
    if (!this.recorder) return;
    this.recorder.dropped = drop;
    this.recorder.stop();
    this.recorder = null;
    this.target.setAttribute("aria-pressed", "false");
    this.target.setAttribute("aria-label", "Speak");
    this.showDiscard(false);
  },

  // While recording, the way out takes the place of the help
  showDiscard(on) {
    $("discard").hidden = !on;
    $("stuck").hidden = on;
    if ($("practice-skip")) $("practice-skip").textContent = on ? "Discard" : "Show me";
  },
};

async function transcribe(blob) {
  const form = new FormData();
  form.append("audio", blob, "answer");
  return (await (await api("/api/transcribe", { method: "POST", body: form })).json()).text;
}

// ---------- Conversation ----------

function addLine(who, text = "") {
  const body = el("p", { textContent: text });
  const line = el("div", { className: `line ${who}` }, el("span", { className: "sr", textContent: who === "you" ? "You: " : `${options.voices[session.voice].label}: ` }), body);
  if (who === "coach") {
    document.querySelector(".line.now")?.classList.remove("now");
    line.classList.add("now");
    const reveal = button("Show the words", "reveal", () => { body.classList.add("shown"); reveal.remove(); });
    line.append(el("div", { className: "tools" },
      button("Hear it again", "again", () => say(body.textContent)),
      button("Stop", "stop", () => player.stop()),
      button("Slower", "", () => say(body.textContent, true)),
      button("Change my answer", "change", takeBack), reveal));
  }
  $("lines").append(line);
  following = true;
  toEnd();
  return { line, body };
}

// Keeps the latest words in view, unless the learner has scrolled up to read.
// A line too long to fit stays put at its beginning.
let following = true;
let scrolledTo = 0;
function toEnd() {
  const box = $("lines"), line = box.querySelector(".now:last-child");
  line?.classList.toggle("long", line.querySelector("p").textContent.length > 150);
  if (!following) return;
  const end = box.scrollHeight - box.clientHeight;
  box.scrollTop = line ? Math.min(end, line.offsetTop - box.offsetTop - 24) : end;
  scrolledTo = box.scrollTop;
}
$("lines").addEventListener("scroll", () => {
  const { scrollTop, scrollHeight, clientHeight } = $("lines");
  if (Math.abs(scrollTop - scrolledTo) > 4) following = scrollHeight - scrollTop - clientHeight < 40;
}, { passive: true });

// The microphone misheard, or you'd like another go: the answer, its reply and its findings go
async function takeBack() {
  if (busy || mic.recorder) return;
  const id = session.id;
  notice("");
  player.stop();
  setBusy(true, "");
  try {
    const { text } = await (await postJSON(`/api/sessions/${id}/undo`)).json();
    if (session?.id !== id) return;
    const mine = [...document.querySelectorAll(".line.you")].at(-1);
    mine.note?.remove();
    mine.nextElementSibling?.remove();
    mine.remove();
    document.querySelector("#lines .line:last-child")?.classList.add("now");
    $("notes-empty").hidden = $("notes-list").childElementCount > 0;
    $("notes-empty").textContent = NO_NOTES;
    countFindings();
    setBusy(false, "Fix the words and press Send, or say it again.");
    showTyping(true);
    $("typed").value = text;
    following = true;
    toEnd();
  } catch (error) {
    if (session?.id !== id) return;
    notice(error.message);
    setBusy(false);
  }
}

async function* readLines(response) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    const lines = buffer.split("\n");
    buffer = lines.pop();
    for (const line of lines) if (line) yield JSON.parse(line);
  }
}

async function exchange(text) {
  notice("");
  player.stop();
  $("hint").hidden = true;
  const generation = player.generation;
  const id = session.id;
  const name = options.voices[session.voice].label;
  const mine = text ? addLine("you", text) : null;
  setBusy(true, text ? `${name} is thinking…` : `${name} is on the way…`);
  let coach = null;
  let pending = "";
  let complete = false;
  const speakReady = (final) => {
    const { ready, rest } = splitSentences(pending, final);
    pending = rest;
    if (generation === player.generation) {
      for (const part of ready) player.say(part, session.voice, session.speed);
    }
  };
  try {
    const response = await postJSON(`/api/sessions/${id}/turns`, { text });
    for await (const event of readLines(response)) {
      if (session?.id !== id) return;
      if (event.type === "delta") {
        coach ??= addLine("coach");
        coach.body.textContent += event.text;
        toEnd();
        pending += event.text;
        speakReady(false);
      } else if (event.type === "reply") {
        complete = true;
        speakReady(true);
        // The learner can answer straight away; corrections arrive on their own
        setBusy(false);
        if (text) {
          $("notes-empty").textContent = "Reading your last answer…";
          $("notes-empty").hidden = false;
        }
      } else if (event.type.startsWith("feedback") && !mine.line.isConnected) {
        // taken back while it was being read
      } else if (event.type === "feedback") {
        $("notes-empty").hidden = true;
        addFeedback(event.feedback, mine.body, true);
      } else if (event.type === "feedback_error") {
        $("notes-empty").textContent = event.message;
      } else if (event.type === "error") {
        throw new Error(event.message);
      }
    }
    if (!complete) throw new Error("The connection dropped before the coach finished. Try again.");
  } catch (error) {
    if (session?.id !== id) return;
    notice(error.message);
    if (complete) return;
    player.stop();
    coach?.line.remove();
    mine?.line.remove();
    setBusy(false, text ? "Your answer is in the box below. Press Send to try again." : "");
    if (text) { showTyping(true); $("typed").value = text; } // nothing the learner said is lost
    else {
      const retry = button("Try again", "ghost", () => { retry.remove(); exchange(null); });
      $("lines").append(retry);
    }
  }
}

function showTyping(on) {
  $("type-form").hidden = !on;
  $("keyboard").setAttribute("aria-expanded", on);
  if (on) $("typed").focus();
}

async function toggleTalk() {
  if (mic.recorder) return mic.stop();
  if (busy || !session) return;
  const id = session.id;
  const started = await mic.start($("mic"), async (blob) => {
    if (session?.id !== id) return;
    setBusy(true, "Writing down what you said…");
    try {
      const text = await transcribe(blob);
      if (session?.id !== id) return;
      if (!text) return setBusy(false, "I didn't catch anything. Check your microphone and try again.");
      await exchange(text);
    } catch (error) {
      notice(error.message);
      setBusy(false);
    }
  });
  if (started) mood("listening");
  if (started) $("status").textContent = "Listening. Pauses are fine. Press again when you've finished.";
}

function discard() {
  if (!mic.recorder) return;
  const practising = mic.target !== $("mic");
  mic.stop(true);
  if (practising) return ($("practice").querySelector("[role=status]").textContent = "Discarded. Say it when you're ready.");
  mood("");
  $("status").textContent = "Discarded. Start again when you're ready.";
  $("mic").focus({ preventScroll: true });
}
$("discard").onclick = discard;
$("mic").onclick = toggleTalk;
$("keyboard").onclick = () => showTyping($("type-form").hidden);
$("type-form").onsubmit = (e) => {
  e.preventDefault();
  const text = $("typed").value.trim();
  if (!text || busy || mic.recorder) return;
  $("typed").value = "";
  exchange(text);
};
$("stuck").onclick = async () => {
  const id = session.id;
  const lines = $("lines").childElementCount;
  $("stuck").disabled = true;
  $("hint").hidden = false;
  $("hint").textContent = "Finding you a way in…";
  try {
    const hint = await (await postJSON(`/api/sessions/${id}/hint`)).json();
    if (session?.id !== id || $("lines").childElementCount !== lines) return; // already moved on
    $("hint").replaceChildren(el("ul", {}, ...hint.openings.map((o) => el("li", { textContent: o }))),
      el("p", {}, "You could use ", el("strong", { textContent: hint.phrase }), `: ${hint.phrase_meaning}`));
    toEnd();
  } catch (error) {
    $("hint").hidden = true;
    notice(error.message);
  } finally {
    $("stuck").disabled = busy;
  }
};
$("finish").onclick = async () => {
  const id = session.id;
  mic.stop(true);
  player.stop();
  notice("");
  setBusy(true, "Writing your report. This can take a minute.");
  try {
    await postJSON(`/api/sessions/${id}/finish`);
    const details = await getJSON(`/api/sessions/${id}`);
    if (session?.id === id) renderReport(details);
  } catch (error) {
    if (session?.id === id) notice(error.message);
  } finally {
    if (session?.id === id) setBusy(false);
  }
};
$("listen-only").onchange = (e) => $("talk").classList.toggle("listen-only", e.target.checked);

// On a narrow screen the findings are a sheet: it follows the finger, keeps its speed
// when let go and can be caught halfway. On a wide one they are always in view.
const narrow = matchMedia("(max-width: 900px)");
const sheet = {
  y: 0, // distance from fully open, in px
  speed: 0, // px per second
  height: 0,
  goal: 0,
  frame: 0,

  place(y) {
    this.y = y;
    $("notes").style.transform = `translateY(${y}px)`;
    $("talk").style.setProperty("--sheet", Math.max(0, Math.min(1, 1 - y / this.height)));
  },

  settle() {
    cancelAnimationFrame(this.frame);
    this.frame = this.speed = 0;
    this.place(this.goal);
    $("talk").classList.toggle("sheet-on", this.goal === 0);
  },

  // Starts from wherever it is and however fast it's going. Only a throw may bounce.
  spring(damping = 1) {
    cancelAnimationFrame(this.frame);
    const stiffness = ((2 * Math.PI) / 0.32) ** 2;
    let last = performance.now();
    const step = (now) => {
      let left = Math.min(0.05, Math.max(0, now - last) / 1000);
      last = now;
      for (; left > 0; left -= 0.004) {
        const dt = Math.min(left, 0.004);
        this.speed += (-stiffness * (this.y - this.goal) - 2 * damping * Math.sqrt(stiffness) * this.speed) * dt;
        this.y += this.speed * dt;
      }
      if (Math.abs(this.y - this.goal) < 0.5 && Math.abs(this.speed) < 20) return this.settle();
      this.place(this.y);
      this.frame = requestAnimationFrame(step);
    };
    this.frame = requestAnimationFrame(step);
  },

  to(open, damping) {
    const shut = !$("talk").classList.contains("sheet-on");
    this.height = $("notes").offsetHeight || innerHeight;
    this.goal = open ? 0 : this.height;
    if (shut) this.place(this.height);
    if (!open && shut) return;
    $("talk").classList.add("sheet-on");
    if (calm.matches) { if (open && shut) arrive($("notes")); return this.settle(); }
    this.spring(damping);
  },
};

function toggleNotes(open = !$("talk").classList.contains("show-notes"), damping) {
  $("talk").classList.toggle("show-notes", open);
  $("notes-toggle").setAttribute("aria-expanded", open);
  const covers = narrow.matches && !$("talk").hidden;
  $("conversation").inert = covers && open;
  if (!covers) {
    cancelAnimationFrame(sheet.frame);
    $("talk").classList.remove("sheet-on");
    $("talk").style.removeProperty("--sheet");
    $("notes").style.transform = "";
    return;
  }
  const inside = $("notes").contains(document.activeElement);
  sheet.to(open, damping);
  if (open) $("notes-close").focus({ preventScroll: true });
  else if (inside) $("notes-toggle").focus({ preventScroll: true });
}
narrow.onchange = () => toggleNotes(false);

{
  const head = document.querySelector(".notes-head");
  let drag = null;
  head.onpointerdown = (e) => {
    if (!narrow.matches || !e.isPrimary || e.button) return;
    cancelAnimationFrame(sheet.frame); // caught, even in mid-flight
    drag = { from: e.clientY, grip: sheet.y - e.clientY, moving: false, trail: [[e.timeStamp, e.clientY]] };
  };
  head.onpointermove = (e) => {
    if (!drag || !e.isPrimary) return;
    if (!drag.moving) {
      if (Math.abs(e.clientY - drag.from) < 8) return;
      drag.moving = true;
      drag.grip += drag.from - e.clientY; // no jump when the drag begins
      head.setPointerCapture(e.pointerId);
    }
    drag.trail = [...drag.trail.filter(([t]) => e.timeStamp - t < 80), [e.timeStamp, e.clientY]];
    const y = drag.grip + e.clientY;
    // Past the top it resists more and more instead of stopping dead
    sheet.place(y < 0 ? (y * sheet.height * 0.55) / (sheet.height - 0.55 * y) : y);
  };
  const release = (e) => {
    if (!drag) return;
    const { moving, trail } = drag;
    drag = null;
    if (!moving) return sheet.spring(); // a tap: carry on to where it was going
    const recent = trail.filter(([t]) => e.timeStamp - t < 80);
    const [t, y] = recent[0] ?? [e.timeStamp, e.clientY];
    sheet.speed = e.timeStamp > t ? ((e.clientY - y) / (e.timeStamp - t)) * 1000 : 0;
    const landing = sheet.y + (sheet.speed / 1000) * (0.998 / (1 - 0.998)); // where the throw would end
    toggleNotes(landing < sheet.height / 2, Math.abs(sheet.speed) > 300 ? 0.8 : 1);
  };
  head.onpointerup = head.onpointercancel = release;
}
$("notes-toggle").onclick = (e) => { e.stopPropagation(); toggleNotes(); };
$("scrim").onclick = () => toggleNotes(false);
$("notes-close").onclick = () => toggleNotes(false);

// ---------- Findings: a mistake is a vulnerability, fixing it is a patch ----------

// Severity follows a plain rule: wrong is high, odd is low, and wrong three times is critical
function severity(category, times = 1) {
  const level = category === "unnatural" ? "low" : times >= 3 ? "critical" : "high";
  return el("span", { className: `severity ${level}`, textContent: level[0].toUpperCase() + level.slice(1) });
}
const LABELS = { incorrect: "Incorrect", unnatural: "Correct, but unnatural" };

function renderCorrection(c) {
  return el("div", { className: `fix ${c.category}` },
    el("p", { className: "tag" }, severity(c.category), LABELS[c.category] + (c.from_spanish ? ", from Spanish" : "")),
    el("del", { textContent: c.original }),
    el("ins", { textContent: c.better }),
    el("p", { textContent: c.explanation }),
    c.alternatives.length ? el("p", { className: "muted", textContent: "Or: " + c.alternatives.join(" / ") }) : null);
}

const renderExpressions = (list) => el("ul", { className: "expressions" }, ...list.map((x) =>
  el("li", {}, el("strong", { textContent: x.expression }), ` ${x.meaning}`, el("em", { textContent: x.example }))));

const plainText = (text) => text.toLowerCase().replaceAll("’", "'");
function find(text, quote) {
  const wanted = plainText(quote).replace(/^[\s"“]+|[\s.,!?"”…]+$/g, "");
  const at = wanted ? plainText(text).indexOf(wanted) : -1;
  return at < 0 ? null : [at, at + wanted.length];
}

// Writes the corrections over the learner's own words
function markUp(body, corrections, cards, fresh) {
  const text = body.textContent;
  const marks = corrections.map((c, i) => ({ c, card: cards[i], range: find(text, c.original) }))
    .filter((m) => m.range).sort((a, b) => a.range[0] - b.range[0]);
  const parts = [];
  let end = 0;
  for (const { c, card, range } of marks) {
    if (range[0] < end) continue;
    parts.push(text.slice(end, range[0]));
    const mark = el("span", { className: `mark ${c.category}${fresh ? " fresh" : ""}`, tabIndex: 0, title: "See why" },
      el("del", { textContent: text.slice(...range) }), el("ins", { textContent: c.better }));
    mark.setAttribute("role", "button");
    mark.onclick = (e) => {
      e.stopPropagation();
      toggleNotes(true);
      document.querySelector(".fix.lit")?.classList.remove("lit");
      card.classList.add("lit");
      card.scrollIntoView({ block: "nearest" });
    };
    mark.onkeydown = (e) => { if (e.key === "Enter") mark.onclick(e); };
    parts.push(mark);
    end = range[1];
  }
  body.replaceChildren(...parts, text.slice(end));
}

function addFeedback(f, body, fresh = false) {
  const cards = f.corrections.map(renderCorrection);
  const note = el("article", { className: "note" });
  const phrase = (title, text) => note.append(el("h3", { textContent: title }),
    el("p", { className: "spoken", textContent: text }), button("Hear it", "link", () => say(text)));
  if (!cards.length) note.append(el("p", { className: "good", textContent: "No findings. That was natural English." }));
  note.append(...cards);
  if (f.native_version) phrase("How a native speaker might say it", f.native_version);
  if (f.natural_bits.length) {
    note.append(el("h3", { textContent: "This sounded fluent" }),
      ...f.natural_bits.map((b) => el("p", { className: "spoken good", textContent: b })));
  }
  if (f.expressions.length) note.append(el("h3", { textContent: "Worth stealing" }), renderExpressions(f.expressions));
  if (f.repeat_phrase && f.repeat_phrase !== f.native_version) phrase("Say this aloud", f.repeat_phrase);
  body.parentElement.note = note;
  $("notes-list").prepend(note);
  $("notes-body").scrollTop = 0;
  const atEnd = $("lines").scrollHeight - $("lines").scrollTop - $("lines").clientHeight < 80;
  markUp(body, f.corrections, cards, fresh);
  if (atEnd) toEnd();
  countFindings();
}

function countFindings() {
  const count = document.querySelectorAll("#notes-list .fix").length;
  $("notes-toggle").textContent = count ? `Findings (${count})` : "Findings";
}

// ---------- Report ----------

const section = (title, ...children) => el("section", {}, el("h2", { textContent: title }), ...children);

const DECISIONS = { won: "You won it", partly: "Halfway there", "not yet": "Not this time" };

// Whether the learner got what they came for, in the other side's words
function renderOutcome(o, voice) {
  return [
    o.landed.length ? section("What moved them", ...o.landed.map((m) => el("div", { className: "moment" },
      el("p", { className: "spoken", textContent: `“${m.quote}”` }), el("p", { textContent: m.why })))) : null,
    o.missed.length ? section("Where you lost ground", ...o.missed.map((m) => el("div", { className: "moment" },
      el("p", { className: "muted", textContent: "They asked:" }), el("p", { className: "spoken", textContent: `“${m.question}”` }), el("p", { textContent: m.why }),
      el("p", { className: "muted", textContent: "You could say:" }), el("p", { className: "spoken better", textContent: m.better }),
      button("Hear it", "link", () => say(m.better, false, voice))))) : null,
  ];
}

function renderComparison(c) {
  const row = (name, key, show = (v) => v) => {
    const [before, now] = [c.before, c.now].map((s) => (s?.[key] ?? null) === null ? "–" : show(s[key]));
    return before === "–" && now === "–" ? null
      : el("tr", {}, el("td", { textContent: name }), el("td", { textContent: before, className: "num" }), el("td", { textContent: now, className: "num" }));
  };
  const list = (title, items, className) => items.length ? el("div", { className }, el("h3", { textContent: title }),
    ...items.map((i) => el("div", { className: `fix ${i.category}` }, el("del", { textContent: i.original }), el("ins", { textContent: i.better })))) : null;
  const attempts = ["Last time", "This time"].map((title, i) => el("div", {}, el("h3", { textContent: title }),
    el("p", { className: "spoken", textContent: c.first_answers[i] ?? "No answer." })));
  const box = section("Against your last attempt",
    el("table", { className: "versus" }, el("thead", {}, el("tr", {}, el("th", {}), el("th", { textContent: "Last time", className: "num" }), el("th", { textContent: "This time", className: "num" }))),
      el("tbody", {}, row("Result", "decision", (d) => DECISIONS[d]), row("Findings per 100 words", "rate"), row("Words", "words"), row("Level", "level"))),
    el("div", { className: "pair" }, list("Patched live", c.patched, "patched-live"), list("Still open", c.repeated, "")),
    el("p", { className: "muted", textContent: "Your answer to the same opening line" }),
    el("div", { className: "pair" }, ...attempts));
  box.classList.add("wide");
  return box;
}

async function tryAgain(id) {
  notice("");
  try {
    const next = (await (await postJSON(`/api/sessions/${id}/retry`)).json()).id;
    history.pushState(null, "", `#/session-${next}`); // doesn't trigger route()
    const details = await openSession(next);
    say(details.turns[0].coach);
  } catch (error) { notice(error.message); }
}

async function remove(id, meeting) {
  if (!confirm(meeting ? "Delete every attempt at this meeting, with your notes and the findings? This can't be undone."
    : "Delete this conversation and its findings? This can't be undone.")) return false;
  try {
    await api(`/api/sessions/${id}`, { method: "DELETE" });
    return true;
  } catch (error) { notice(error.message); return false; }
}

function renderReport({ id, voice, aim, brief, comparison, report: r }) {
  const portrait = face(voice, options.voices[voice].label);
  const o = r.outcome;
  const level = section("How your English sounded", el("p", { className: "level", textContent: r.estimated_level }), el("p", { textContent: r.fluency_assessment }));
  $("report").replaceChildren(
    o ? el("div", { className: "room level-band" },
      el("div", {}, el("h1", { textContent: `You wanted: ${aim}` }), el("p", { className: "big words", textContent: DECISIONS[o.decision] })),
      el("div", {}, el("p", { className: "spoken", textContent: o.verdict }), button("Hear the verdict", "ghost", () => say(o.verdict, false, voice))), portrait)
      : el("div", { className: "room level-band" },
        el("div", {}, el("h1", { textContent: "In this conversation you sounded" }), el("p", { className: "big", textContent: r.estimated_level })),
        el("p", { className: "spoken", textContent: r.fluency_assessment }), portrait),
    el("div", { className: "sheet" },
      el("div", { className: "columns" },
        ...[comparison ? renderComparison(comparison) : null, ...(o ? renderOutcome(o, voice) : []), o ? level : null].filter(Boolean),
        section("Main findings", ...(r.frequent_mistakes.length
          ? r.frequent_mistakes.map((m) => el("div", { className: "fix incorrect" },
              el("del", { textContent: m.you_said }), el("ins", { textContent: m.say_instead }), el("p", { textContent: m.pattern })))
          : [el("p", { textContent: "Nothing worth listing this time." })])),
        section("What to work on next", el("ul", { className: "plain" }, ...r.areas_to_improve.map((a) => el("li", { textContent: a })))),
        section("Expressions to keep", renderExpressions(r.expressions)),
        section("How it went", el("p", { textContent: r.progress }))),
      el("div", { className: "actions" },
        button("Try it again", "primary", () => tryAgain(id)),
        el("a", { className: "ghost", href: "#/practice", textContent: "Patch your findings" }),
        el("a", { className: "ghost", href: "#/home", textContent: "Start another conversation" }),
        button("Delete", "link", async () => { if (await remove(id, brief)) location.hash = "/progress"; }))));
  mic.stop(true);
  player.stop();
  session = null;
  show("report");
}

// ---------- Practice ----------

const empty = (title, text) => el("div", { className: "empty" }, el("h1", { textContent: title }), el("p", { textContent: text }),
  el("a", { className: "primary", href: "#/home", textContent: "Start a conversation" }));

// The sentence the mistake was in, with the mistake underlined
function inContext(said, original) {
  const range = find(said, original);
  if (!range) return [el("mark", { textContent: original })];
  const before = said.slice(0, range[0]);
  const from = Math.max(...[". ", "? ", "! "].map((stop) => before.lastIndexOf(stop) + 1));
  const after = said.slice(range[1]).search(/[.?!](\s|$)/);
  const to = after < 0 ? said.length : range[1] + after + 1;
  return [said.slice(from, range[0]).trimStart(), el("mark", { textContent: said.slice(...range) }), said.slice(range[1], to)];
}

async function openPractice() {
  show("practice");
  $("practice").replaceChildren();
  const deck = await getJSON("/api/practice");
  setDue(deck.due);
  if (deck.cards.length) return practise(deck.cards, 0, deck.intervals);
  $("practice").replaceChildren(deck.total
    ? empty("Nothing to patch today", `${deck.learnt} of ${plural(deck.total, "finding")} patched for good. The rest come back when it's time to retest them.`)
    : empty("No findings yet", "Every mistake from your conversations lands here. You patch it out loud, and it comes back days later for a retest."));
}

function practise(cards, index, intervals) {
  if (index >= cards.length) return openPractice();
  const card = cards[index];
  const c = card.correction;
  const status = el("p", { role: "status", textContent: "Say it the way a native speaker would." });
  const talk = $("mic").cloneNode(true);
  talk.id = "practice-mic";
  talk.disabled = false;
  const typed = el("input", { placeholder: "Or type it and press Enter", autocomplete: "off" });
  typed.setAttribute("aria-label", "Type your answer");
  const reveal = button("Show me", "ghost", () => (mic.recorder ? discard() : finish(null)));
  reveal.id = "practice-skip";
  const act = el("div", { className: "card-act" }, talk, status, typed, reveal);

  const finish = async (heard) => {
    let right = false;
    if (heard !== null) ({ right } = await (await postJSON(`/api/practice/${card.id}/check`, { text: heard })).json());
    act.remove();
    const save = async (result) => {
      try {
        setDue((await (await postJSON(`/api/practice/${card.id}`, { right: result })).json()).due);
        practise(cards, index + 1, intervals);
      } catch (error) { notice(error.message); }
    };
    const wait = intervals[Math.min(card.box, intervals.length - 1)];
    const next = button(index + 1 < cards.length ? "Next" : "Finish", "primary", () => save(right));
    $("practice").append(el("div", { className: "verdict" },
      el("p", { className: right ? "good" : "", textContent: right ? `Patched. Retest in ${plural(wait, "day")}.` : heard ? `Still open. I heard: “${heard}”` : "A native speaker would say:" }),
      el("p", { className: "target", textContent: c.better }),
      el("p", { textContent: c.explanation }),
      c.alternatives.length ? el("p", { className: "muted", textContent: "Or: " + c.alternatives.join(" / ") }) : null,
      el("div", { className: "actions" }, next, button("Hear it", "ghost", () => say(c.better)),
        !right && heard ? button("False positive: mine was fine", "ghost", () => save(true)) : null)));
    next.focus();
    say(c.better);
  };
  const attempt = (heard) => finish(heard).catch((e) => { notice(e.message); status.textContent = "Try that again."; });
  talk.onclick = async () => {
    if (mic.recorder) return mic.stop();
    const started = await mic.start(talk, async (blob) => {
      talk.disabled = true;
      status.textContent = "Listening back…";
      try {
        const heard = await transcribe(blob);
        if (!talk.isConnected) return;
        if (heard) return attempt(heard);
        status.textContent = "I didn't catch anything. Try again.";
      } catch (error) {
        notice(error.message);
      }
      talk.disabled = false;
    });
    if (started) status.textContent = "Listening. Press again when you've finished.";
  };
  typed.onkeydown = (e) => { if (e.key === "Enter" && typed.value.trim()) attempt(typed.value.trim()); };
  $("practice").replaceChildren(el("div", { className: "room" },
    el("div", { className: "card-top" }, el("h1", {}, severity(c.category, card.times), card.box ? "Retest: you once said" : card.times > 1 ? `You've said this ${card.times} times` : "You said"),
      el("span", { textContent: `${index + 1} of ${cards.length}` })),
    el("p", { className: "card-said" }, ...inContext(card.said, card.original)), act));
}

// ---------- Progress ----------

const day = (stamp) => new Date(stamp.replace(" ", "T") + "Z").toLocaleDateString("en-GB", { day: "numeric", month: "short" });

function chart(points) {
  const W = Math.max(300, Math.min(1000, innerWidth - 40)), H = 240, left = 44, right = 60, top = 24, bottom = 34;
  const top_value = Math.max(4, Math.ceil(Math.max(...points.map((p) => p.rate)) / 4) * 4);
  const x = (i) => left + (i * (W - left - right)) / (points.length - 1);
  const y = (v) => top + (1 - v / top_value) * (H - top - bottom);
  const svg = (tag, attrs, text) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Findings per 100 words in each conversation. The table below has the same figures." });
  for (const v of [0, top_value / 2, top_value]) {
    root.append(svg("line", { x1: left, x2: W - right, y1: y(v), y2: y(v), stroke: "var(--line)" }),
      svg("text", { x: left - 12, y: y(v) + 5, "text-anchor": "end" }, v));
  }
  root.append(svg("path", { d: points.map((p, i) => `${i ? "L" : "M"}${x(i)},${y(p.rate)}`).join(""), fill: "none", stroke: "var(--accent)", "stroke-width": 2.5, "stroke-linejoin": "round" }));
  const last = points.length - 1;
  root.append(svg("text", { x: x(0), y: H - 6 }, day(points[0].created_at)), svg("text", { x: x(last), y: H - 6, "text-anchor": "end" }, day(points[last].created_at)),
    svg("circle", { cx: x(last), cy: y(points[last].rate), r: 5, fill: "var(--accent)" }), svg("text", { class: "value", x: x(last) + 12, y: y(points[last].rate) + 5 }, points[last].rate));
  const guide = svg("circle", { r: 6, fill: "var(--accent)", stroke: "var(--paper)", "stroke-width": 2, visibility: "hidden" });
  root.append(guide);
  const tip = el("div", { className: "tip", hidden: true });
  const box = el("div", { className: "chart" }, root, tip);
  box.onpointermove = (e) => {
    const area = root.getBoundingClientRect();
    const i = Math.max(0, Math.min(last, Math.round((((e.clientX - area.left) / area.width) * W - left) / ((W - left - right) / last))));
    guide.setAttribute("cx", x(i)); guide.setAttribute("cy", y(points[i].rate)); guide.setAttribute("visibility", "visible");
    tip.hidden = false;
    tip.textContent = `${day(points[i].created_at)}: ${points[i].rate} per 100 words`;
    tip.style.left = `${Math.max(12, Math.min(88, (x(i) / W) * 100))}%`; tip.style.top = `${(y(points[i].rate) / H) * 100}%`;
  };
  box.onpointerleave = () => { tip.hidden = true; guide.setAttribute("visibility", "hidden"); };
  return box;
}

// Where every finding stands. The words carry the meaning; the bar shows the proportion.
function statusBar({ total, open, learnt }) {
  if (!total) return "";
  const parts = [["open", open, "open"], ["retest", total - open - learnt, "waiting for a retest"], ["patched", learnt, "patched for good"]];
  const bar = el("div", { className: "bar" }, ...parts.filter(([, n]) => n).map(([kind, n]) => {
    const part = el("i", { className: kind });
    part.style.flexGrow = n;
    return part;
  }));
  bar.setAttribute("aria-hidden", "true");
  return el("div", { className: "standing" }, bar,
    el("ul", {}, ...parts.map(([kind, n, words]) => el("li", { className: kind }, el("strong", { textContent: n }), ` ${words}`))));
}

async function openProgress() {
  show("progress");
  $("progress").replaceChildren();
  const p = await getJSON("/api/progress");
  setDue(p.practice.due);
  if (!p.sessions.length) return $("progress").append(empty("No conversations yet", "After your first one you'll see how accurate you are, which mistakes keep coming back and the expressions you've picked up."));
  const words = p.sessions.reduce((sum, s) => sum + s.words, 0);
  const rated = p.sessions.filter((s) => s.rate !== null && s.words >= 30);
  const wide = (node) => { node.classList.add("wide"); return node; };
  const cell = (text, className = "") => el("td", { textContent: text ?? "–", className });
  $("progress").append(el("h1", { className: "headline", textContent: `You've spoken ${plural(words, "word")} in ${plural(p.sessions.length, "conversation")}.` }),
    el("div", { className: "sheet" },
    statusBar(p.practice),
    el("div", { className: "columns" },
      wide(section("Findings per 100 words", rated.length > 1 ? chart(rated)
        : el("p", { className: "muted", textContent: "Finish two conversations of 30 words or more and you'll see whether this is going down." }))),
      section("Open findings", ...(p.habits.length ? p.habits.map((h) => el("div", { className: "habit" },
        el("div", { className: `fix ${h.correction.category}` }, severity(h.correction.category, h.times), el("del", { textContent: h.correction.original }), el("ins", { textContent: h.better })),
        el("small", { textContent: h.times > 1 ? `${h.times} times` : "once" }))) : [el("p", { textContent: "None left. Keep talking." })]),
        p.practice.due ? el("p", { className: "actions", style: "margin-top:1.4rem" }, el("a", { className: "primary", href: "#/practice", style: "text-decoration:none", textContent: `Patch ${plural(p.practice.due, "finding")}` })) : null),
      section("Expressions you've collected", p.expressions.length ? renderExpressions(p.expressions.slice(0, 10)) : el("p", { className: "muted", textContent: "They'll gather here as you talk." })),
      wide(section("Your conversations", el("div", { className: "table-wrap" }, el("table", {},
        el("thead", {}, el("tr", {}, el("th", { textContent: "Conversation" }), el("th", { textContent: "Date" }), el("th", { textContent: "Coach", className: "hide-small" }),
          el("th", { textContent: "Words", className: "num" }), el("th", { textContent: "Per 100", className: "num" }), el("th", { textContent: "Level", className: "num" }), el("th", { textContent: "Result", className: "hide-small" }), el("th", {}, el("span", { className: "sr", textContent: "Delete" })))),
        el("tbody", {}, ...[...p.sessions].reverse().map((s) => el("tr", {},
          el("td", {}, button(s.who ?? options.topics[s.topic]?.label ?? s.topic, "", () => { location.hash = `/session-${s.id}`; })), cell(day(s.created_at)),
          cell(options.voices[s.voice]?.label, "hide-small"), cell(s.words.toLocaleString("en-GB"), "num"), cell(s.rate, "num"), cell(s.level, "num level"), cell(s.level ? DECISIONS[s.decision] : "Not finished", "hide-small"),
          el("td", { className: "num" }, button("Delete", "link", async () => { if (await remove(s.id, s.who)) openProgress(); }))))))))))));
}

// ---------- Home and navigation ----------

const picked = (name) => document.querySelector(`input[name=${name}]:checked`).value;

function pick(name, value, chosen, label, small, picture) {
  return el("label", { className: "pick" }, el("input", { type: "radio", name, value, checked: value === chosen }),
    el("span", {}, picture ?? null, label, small ? el("small", { textContent: small }) : null));
}

function buildHome() {
  const { topics, levels, voices } = options;
  $("voices").replaceChildren(...Object.entries(voices).map(([k, v]) => {
    const tile = pick("voice", k, favourite("voice", voices), v.label, v.accent, face(k));
    tile.dataset.coach = k;
    return tile;
  }));
  $("levels").replaceChildren(...Object.entries(levels).map(([k, v]) => {
    const choice = pick("level", k, favourite("level", levels), v.label);
    choice.title = v.blurb;
    return choice;
  }));
  const topic = favourite("topic", topics, "sceptical_ciso");
  const groups = [...new Set(Object.values(topics).map((t) => t.group))];
  $("groups").replaceChildren(...groups.map((name) => pick("group", name, topics[topic].group, name)));
  $("topics").replaceChildren(...groups.map((name) => {
    const group = el("div", { className: "group" }, el("h3", { className: "sr", textContent: name }),
      el("div", {}, ...Object.entries(topics).filter(([, t]) => t.group === name).map(([k, t]) => pick("topic", k, topic, t.label, t.blurb))),
      "own_meeting" in topics && topics.own_meeting.group === name ? briefForm() : null);
    group.dataset.group = name;
    return group;
  }));
  $("setup-form").onchange = (e) => {
    if (e.target.type !== "radio") return; // what is written in the brief is never stored in the browser
    if (e.target.name === "group") {
      showGroup();
      arrive(document.querySelector(".group:not([hidden])"), { translate: "0 10px" });
      e.target.parentElement.scrollIntoView({ block: "nearest", inline: "center", behavior: calm.matches ? "auto" : "smooth" });
      // The chosen scene must be one you can see
      const first = document.querySelector(".group:not([hidden]) input[name=topic]");
      first.checked = true;
      localStorage.setItem("topic", first.value);
      return showBrief();
    }
    localStorage.setItem(e.target.name, e.target.value);
    if (e.target.name === "voice") {
      player.stop();
      showCoach();
      arrive($("coach-face").firstChild, { translate: "0 14%" });
      arrive(document.querySelector(".coach-intro"));
    }
    if (e.target.name === "topic") showBrief(true);
  };
  showCoach();
  showGroup();
  showBrief();
}

function showGroup() {
  const name = picked("group");
  for (const group of document.querySelectorAll(".group")) group.hidden = group.dataset.group !== name;
}

function briefForm() {
  const field = (id, label, props, tag = "input") => el("label", {}, label, el(tag, { id, autocomplete: "off", ...props }));
  return el("fieldset", { id: "brief" }, el("legend", { className: "sr", textContent: "Your meeting" }),
    field("brief-who", "Who are you meeting?", { required: true, maxLength: 200, placeholder: "The CFO of a retail client, short on time" }),
    field("brief-goal", "What do you want from them?", { required: true, maxLength: 300, placeholder: "Approve the retest before March" }),
    field("brief-notes", "Your notes (optional)", { rows: 5, maxLength: 8000, placeholder: "Paste the finding, the proposal or their email. They will look for the weak points." }, "textarea"),
    el("p", { className: "muted", textContent: "Saved only on the computer running Pwnglish. Deleting the conversation deletes your notes too." }));
}

function showBrief(focus = false) {
  const own = picked("topic") === "own_meeting";
  $("brief").hidden = $("brief").disabled = !own; // disabled fields don't block the form
  if (own && focus) $("brief-who").focus();
}

function showCoach() {
  const voice = picked("voice");
  const { label, bio } = options.voices[voice];
  setCoach(voice);
  showFace($("coach-face"), voice);
  $("coach-name").textContent = label;
  $("coach-bio").textContent = bio;
  $("sample").textContent = `Hear ${label}`;
  $("start").textContent = `Talk to ${label}`;
}

$("sample").onclick = () => {
  notice("");
  say(`Hello, I'm ${options.voices[picked("voice")].label}. Shall we skip the small talk and get straight into it?`);
};

$("setup-form").onsubmit = async (e) => {
  e.preventDefault();
  const choice = { topic: picked("topic"), level: picked("level"), voice: picked("voice") };
  if (choice.topic === "own_meeting") choice.brief = { who: $("brief-who").value, goal: $("brief-goal").value, notes: $("brief-notes").value };
  $("start").disabled = true;
  player.stop();
  try {
    const { id } = await (await postJSON("/api/sessions", choice)).json();
    history.pushState(null, "", `#/session-${id}`); // doesn't trigger route()
    enter({ id, ...choice });
    exchange(null);
  } catch (error) {
    notice(error.message);
  } finally {
    $("start").disabled = false;
  }
};

function enter(details) {
  session = { id: details.id, voice: details.voice, speed: options.levels[details.level].speed };
  setCoach(details.voice);
  showFace($("talk-face"), details.voice);
  mood("");
  $("scene").replaceChildren(el("strong", { textContent: options.voices[details.voice].label }), details.brief?.who ?? options.topics[details.topic]?.label ?? "");
  const aim = details.brief?.goal ?? options.topics[details.topic]?.aim;
  $("lines").replaceChildren(...(aim ? [el("p", { className: "aim" }, "What you want: ", el("strong", { textContent: aim }))] : []));
  $("notes-list").replaceChildren();
  $("notes-toggle").textContent = "Findings";
  $("notes-empty").hidden = false;
  $("notes-empty").textContent = NO_NOTES;
  $("hint").hidden = true;
  toggleNotes(false);
  showTyping(false);
  show("talk");
  wave.follow(() => null);
}

async function openSession(id) {
  const details = await getJSON(`/api/sessions/${id}`);
  if (details.report) { setCoach(details.voice); return renderReport(details); }
  enter(details);
  for (const turn of details.turns) {
    const mine = turn.learner ? addLine("you", turn.learner) : null;
    addLine("coach", turn.coach);
    if (turn.feedback) addFeedback(turn.feedback, mine.body);
  }
  $("notes-empty").hidden = $("notes-list").childElementCount > 0;
  setBusy(false);
  toEnd();
  if (!details.turns.length) exchange(null);
  return details;
}

// A conversation you left halfway is waiting on the front page
async function offerToResume() {
  const { session: left } = await getJSON("/api/unfinished").catch(() => ({ session: null })); // only a convenience
  $("resume").hidden = !left;
  if (!left) return;
  const portrait = face(left.voice, "");
  portrait.dataset.coach = left.voice;
  $("resume").href = `#/session-${left.id}`;
  $("resume").replaceChildren(portrait, el("span", {}, el("strong", { textContent: `You left ${options.voices[left.voice].label} waiting` }),
    el("small", { textContent: left.who ?? options.topics[left.topic]?.label ?? "" })), el("b", { textContent: "Carry on" }));
}

async function route() {
  mic.stop(true);
  player.stop();
  session = null;
  notice("");
  const page = location.hash.replace(/^#\/?/, "");
  try {
    if (page.startsWith("session-")) return await openSession(page.slice(8));
    showCoach();
    if (page === "practice") return await openPractice();
    if (page === "progress") return await openProgress();
    await offerToResume();
    show("home");
    const row = $("groups"), chosen = row.querySelector(":checked").parentElement;
    row.scrollLeft = chosen.offsetLeft - (row.clientWidth - chosen.offsetWidth) / 2;
    if (!options.ready.model) notice("The language model isn't available. Open Ollama and reload this page, or restart Pwnglish to install it.");
    else if (!options.ready.speech) notice("The speech models weren't found. Restart Pwnglish to download them, or type your answers.");
  } catch (error) {
    if (!VIEWS.some((v) => !$(v).hidden)) show("home");
    notice(error.message);
  }
}
addEventListener("hashchange", route);
addEventListener("scroll", () => document.body.classList.toggle("scrolled", scrollY > 4), { passive: true });

addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if ($("conversation").inert) return toggleNotes(false);
    return mic.recorder ? discard() : player.stop();
  }
  if (e.code !== "Space" || e.repeat || e.target.closest("input, textarea, button, a, [role=button]")) return;
  const target = !$("talk").hidden ? $("mic") : $("practice-mic");
  if (!target?.offsetParent || target.disabled) return;
  e.preventDefault();
  target.click();
});

try {
  options = await getJSON("/api/options");
  setDue(options.practice.due);
  buildHome();
  await route();
} catch (error) {
  notice(error.message);
}
