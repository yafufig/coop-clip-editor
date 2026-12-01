"use strict";

const data = globalThis.DEMO_DATA || { windows: [], methods: [], selection: "" };
const byId = (id) => document.getElementById(id);
const reviewer = new URLSearchParams(location.search).get("r") || "local";
const storageKey = "clip-editor-blind-reviews-v2-" + reviewer;
const ratings = [
  ["ready", "Ready as cut"],
  ["recut", "Needs a recut"],
  ["reject", "Skip clip"],
];
const blindSession = data.anonymous === true || new URLSearchParams(location.search).has("blind");
let blind = blindSession;
let reviewSeed = String(Math.random());
try {
  const key = storageKey + "-order";
  reviewSeed = sessionStorage.getItem(key) || reviewSeed;
  sessionStorage.setItem(key, reviewSeed);
} catch { /* Offline browser storage is optional. */ }
const orderedWindows = blindSession
  ? [...data.windows].sort((a,b) => hash(reviewSeed + a.id) - hash(reviewSeed + b.id))
  : data.windows;
let current = orderedWindows[0];
let sourceVideo;

function node(tag, name, text) {
  const element = document.createElement(tag);
  if (name) element.className = name;
  if (text !== undefined) element.textContent = text;
  return element;
}

function time(ms) {
  const seconds = Math.floor(ms / 1000);
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  const tail = String(seconds % 60).padStart(2, "0");
  return hours ? `${hours}:${String(minutes).padStart(2, "0")}:${tail}` : `${minutes}:${tail}`;
}

function methodName(method) {
  const names = { "base-vlm": "GPT-6.1 Terra", loudness: "Loudness peak", qwen: "Qwen3.5-4B" };
  return names[method] || method.replaceAll("-", " ").replaceAll("_", " ");
}

function player(url, description, captions = []) {
  const video = node("video");
  video.src = url;
  video.controls = true;
  video.preload = "metadata";
  video.playsInline = true;
  video.setAttribute("aria-label", description);
  for (const [lang, label] of [["en","English"], ["ru","Русский"]]) {
    const lines = captions.filter(line => line[lang]);
    if (lines.length === 0) continue;
    const track = video.addTextTrack("captions", label, lang);
    for (const line of lines) track.addCue(new VTTCue(line.start/1000, line.end/1000, line[lang]));
    track.mode = lang === "en" ? "showing" : "disabled";
  }
  video.addEventListener("error", () => {
    const message = node("p", "placeholder", "This video could not be played.");
    video.replaceWith(message);
  }, { once: true });
  return video;
}

function scoreLabel(entry) {
  return Number.isFinite(entry.score) ? `Score ${entry.score}` : "";
}

function seek(video, ms) {
  if (!video || !Number.isFinite(ms) || ms < 0) return;
  const position = ms / 1000;
  if (video.readyState >= 1) {
    video.currentTime = Math.min(position, video.duration);
  } else {
    video.addEventListener("loadedmetadata", () => {
      video.currentTime = Math.min(position, video.duration);
    }, { once: true });
  }
}

function reviewKey(window, entry) {
  return JSON.stringify([window.source_id, entry.start_ms, entry.end_ms]);
}

function hash(value) {
  let number = 2166136261;
  for (const char of value) number = Math.imul(number ^ char.codePointAt(0), 16777619);
  return number >>> 0;
}

function blindChoices(window) {
  const groups = new Map();
  for (const entry of window.entries) {
    if (!entry.nominated || entry.verdict !== "ready" || !entry.clip) continue;
    const key = reviewKey(window, entry);
    if (!groups.has(key)) groups.set(key, { key, entry, methods: [] });
    groups.get(key).methods.push(entry);
  }
  return [...groups.values()]
    .sort((left, right) => hash(reviewSeed + window.id + left.key) - hash(reviewSeed + window.id + right.key))
    .map((group, index) => ({ ...group, label: `Clip ${String.fromCharCode(65 + index)}` }));
}

function choices(window) {
  return blind ? blindChoices(window) : window.entries.map((entry) => ({
    label: methodName(entry.method), entry,
  }));
}

const currentKeys = new Set(data.windows.flatMap((window) => blindChoices(window).map((group) => group.key)));
let saved = {};
try {
  const storage = JSON.parse(localStorage.getItem(storageKey) || "{}");
  if (storage && typeof storage === "object") saved = storage;
} catch {
  // The review remains usable when file URLs do not get persistent storage.
}

function updateRatings() {
  const count = [...currentKeys].filter((key) => saved[key]?.rating).length;
  byId("review-count").textContent = count ? `${count} rated` : "";
  byId("export").disabled = count === 0;
  document.querySelectorAll("button[data-key]").forEach((button) => {
    button.setAttribute("aria-pressed", String(saved[button.dataset.key]?.rating === button.dataset.rating));
  });
}

function rate(group, rating) {
  saved[group.key] = { rating, ratedAt: new Date().toISOString() };
  try {
    localStorage.setItem(storageKey, JSON.stringify(saved));
  } catch {
    // Keep the vote in memory until the CSV is exported.
  }
  updateRatings();
}

function quoteCsv(raw) {
  // IDs or strings in a loaded run are data rather than spreadsheet formulas.
  let value = String(raw ?? "");
  if (typeof raw === "string" && /^[=+\-@\t\r]/.test(value)) value = "'" + value;
  return '"' + value.replaceAll('"', '""') + '"';
}

function exportRatings() {
  const fields = ["source_id", "window_id", "blind_label", "rating", "start_ms", "end_ms", "rated_at"];
  const rows = [fields];
  const seen = new Set();
  for (const window of data.windows) {
    for (const group of blindChoices(window)) {
      const vote = saved[group.key];
      if (!vote || seen.has(group.key)) continue;
      seen.add(group.key);
      rows.push([window.source_id, window.id, group.label, vote.rating,
        group.entry.start_ms, group.entry.end_ms, vote.ratedAt]);
    }
  }
  const blob = new Blob([rows.map((row) => row.map(quoteCsv).join(",")).join("\r\n") + "\r\n"], {
    type: "text/csv;charset=utf-8",
  });
  const url = URL.createObjectURL(blob);
  const link = node("a");
  link.href = url;
  link.download = "clip-editor-ratings.csv";
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function renderSource(window) {
  byId("source-time").textContent = `${time(window.start_ms)}–${time(window.end_ms)}`;
  const area = byId("source-media");
  sourceVideo = undefined;

  if (window.context) {
    sourceVideo = player(window.context, "Original source window", window.captions);
    if (window.board) sourceVideo.poster = window.board;
    area.replaceChildren(sourceVideo);
  } else if (window.board) {
    const storyboard = node("img");
    storyboard.src = window.board;
    storyboard.alt = "Frames sampled from the source window";
    area.replaceChildren(storyboard);
  } else {
    area.replaceChildren(node("p", "placeholder", "Source video unavailable in this bundle."));
  }

  const lines = window.transcript.map((line) => {
    const paragraph = node("p", "line");
    if (sourceVideo && Number.isFinite(line.start_ms)) {
      const jump = node("button", "jump", time(line.start_ms));
      jump.type = "button";
      jump.setAttribute("aria-label", `Seek source to ${time(line.start_ms)}`);
      jump.addEventListener("click", () => seek(sourceVideo, line.start_ms - window.start_ms));
      paragraph.append(jump);
    }
    paragraph.append(node("span", "", line.text));
    return paragraph;
  });
  byId("transcript").replaceChildren(...(lines.length ? lines : [
    node("p", "timeline-note", "No text transcript for this window."),
  ]));
}

function renderTimeline(window, groups) {
  const length = window.end_ms - window.start_ms;
  const percentage = (absolute) => (absolute - window.start_ms) / length * 100;
  const rows = groups.filter(({ entry }) => entry.verdict === "ready").map(({ label, entry }) => {
    const row = node(sourceVideo ? "button" : "div", "track-line");
    const track = node("span", "track-ui");
    const strip = node("span", "strip");
    strip.style.left = `${percentage(entry.start_ms)}%`;
    strip.style.width = `${percentage(entry.end_ms) - percentage(entry.start_ms)}%`;
    track.append(strip);
    if (Number.isFinite(entry.payoff_ms)) {
      const payoff = node("span", "pin");
      payoff.style.left = `${percentage(entry.payoff_ms)}%`;
      track.append(payoff);
    }
    row.title = `${label} · ${time(entry.start_ms)}–${time(entry.end_ms)}`;
    if (sourceVideo) {
      row.type = "button";
      row.setAttribute("aria-label", `Seek source to the start of ${label}`);
      row.addEventListener("click", () => seek(sourceVideo, entry.start_ms - window.start_ms));
    }
    row.append(node("span", "track-name", label), track);
    return row;
  });
  if (rows.length === 0) rows.push(node("p", "timeline-note", "No selected cuts in this window."));
  byId("timeline").replaceChildren(...rows);
}

function renderCut(group) {
  const { entry, label } = group;
  const cut = node("article", "cut");
  const header = node("div", "cut-header");
  header.append(node("h3", "", label));
  if (!blind) header.append(node("span", "muted", scoreLabel(entry)));
  cut.append(header);

  if (entry.verdict === "ready") {
    if (!blind) cut.append(node("p", "clip-time", `${time(entry.start_ms)}–${time(entry.end_ms)} in source`));
    if (entry.clip) {
      cut.append(player(entry.clip, `${label} video`, entry.captions));
    } else {
      cut.append(node("p", "placeholder", "Clip video unavailable in this bundle."));
    }
  } else {
    const states = { reject: "No cut suggested", missing: "No recorded result", invalid: "Invalid output range" };
    cut.append(node("p", "placeholder", states[entry.verdict] || "No playable cut"));
  }

  if (!blind && entry.nominated) cut.append(node("p", "nominated", "Top 3 pick"));
  if (blind) {
    const votes = node("div", "votes");
    for (const [rating, text] of ratings) {
      const button = node("button", "vote", text);
      button.type = "button";
      button.dataset.key = group.key;
      button.dataset.rating = rating;
      button.setAttribute("aria-pressed", "false");
      button.addEventListener("click", () => rate(group, rating));
      votes.append(button);
    }
    cut.append(votes);
  } else if (entry.reason) {
    cut.append(node("p", "reason", entry.reason));
  }
  return cut;
}

function renderComparison(window) {
  const groups = choices(window);
  byId("compare-title").textContent = blind ? "Anonymous cuts" : "Suggested cuts";
  byId("compare-count").textContent = `${groups.length} ${blind ? "clips" : "methods"}`;
  byId("blind-help").hidden = !blind;
  const elements = groups.map(renderCut);
  if (!elements.length) elements.push(node("p", "placeholder", "No playable cuts for this window."));
  byId("alternatives").replaceChildren(...elements);
  if (blind) byId("timeline").replaceChildren();
  else renderTimeline(window, groups);
  document.querySelector(".source").hidden = blind;
  updateRatings();
}

function initialize() {
  if (!current) {
    byId("empty").hidden = false;
    byId("review-toggle").disabled = true;
    return;
  }

  byId("workspace").hidden = false;
  byId("review-toggle").hidden = blindSession;
  if (blindSession) {
    document.querySelector(".intro h1").textContent = "Review the cuts.";
    document.querySelector(".intro p").textContent = "Watch each anonymous clip and decide whether its start and end are ready to publish.";
  }
  const picker = byId("window-picker");
  for (const [index, window] of orderedWindows.entries()) {
    const title = blindSession ? `Moment ${index + 1} of ${orderedWindows.length}` :
      `${window.source_id} · ${time(window.start_ms)}–${time(window.end_ms)}`;
    const option = node("option", "", title);
    option.value = window.id;
    picker.append(option);
  }
  if (blindSession) {
    document.querySelectorAll(".scope a, .wordmark").forEach((link) => { link.removeAttribute("href"); });
    document.querySelectorAll(".scope a").forEach((link) => { link.hidden = true; });
  }
  byId("scope").textContent = `${data.selection} from scripted Russian co-op sessions. Each method nominates up to three clips per source.`;
  if (!blindSession && data.walkthrough) {
    const link = node("a", "", "Watch the comparison video");
    link.href = data.walkthrough;
    byId("scope").append(document.createTextNode(" "), link);
  }
  picker.addEventListener("change", () => {
    current = data.windows.find((window) => window.id === picker.value);
    renderSource(current);
    renderComparison(current);
  });
  byId("review-toggle").addEventListener("click", () => {
    blind = !blind;
    byId("review-toggle").setAttribute("aria-pressed", String(blind));
    byId("review-toggle").textContent = blind ? "Exit blind review" : "Blind review";
    renderComparison(current);
  });
  byId("export").addEventListener("click", exportRatings);

  document.addEventListener("play", (event) => {
    if (event.target.tagName !== "VIDEO") return;
    document.querySelectorAll("video").forEach((video) => {
      if (video !== event.target) video.pause();
    });
  }, true);

  renderSource(current);
  renderComparison(current);
}

initialize();
