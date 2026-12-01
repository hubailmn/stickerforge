const $ = (id) => document.getElementById(id);

const state = {
  sources: [],
  packs: [],
  packIndex: 0,
  warnings: [],
  packId: null,
  stickers: [],
  order: [],
  cover: null,
  title: "",
  author: "",
};

const FPS_CHOICES = [5, 8, 10, 12, 15, 20, 24, 30];
const MAX_PER_PACK = 30; // WhatsApp: 3 to 30 stickers per pack, never mixed animated/static
const MIN_PER_PACK = 3;

function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on") && typeof value === "function")
      node.addEventListener(key.slice(2).toLowerCase(), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child.nodeType ? child : document.createTextNode(String(child)));
  }
  return node;
}

function fmtBytes(n) {
  if (n < 1024) return n + " B";
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
  return (n / 1024 / 1024).toFixed(2) + " MB";
}

function fmtTime(seconds) {
  const value = Math.max(0, seconds || 0);
  const minutes = Math.floor(value / 60);
  return `${minutes}:${(value % 60).toFixed(1).padStart(4, "0")}`;
}

function truncate(text, n) {
  return text.length > n ? text.slice(0, n - 1) + "\u2026" : text;
}

function setStatus(message, kind) {
  const node = $("status");
  node.textContent = message || "";
  node.className = "status" + (kind ? " " + kind : "");
}

async function addSources() {
  const files = Array.from($("files").files);
  const typed = $("urls").value.trim();
  if (!files.length && !typed) {
    setStatus("Paste a URL or choose a file first.", "error");
    return;
  }
  // The same link twice is one source.
  const requested = [...new Set(typed.split(/[\s,]+/).filter(Boolean))];
  const fresh = requested.filter((url) => !state.sources.some((source) => source.label === url));
  if (!files.length && !fresh.length) {
    setStatus("Those links are already in your sources.", "error");
    return;
  }
  const skipped = requested.length - fresh.length;
  const form = new FormData();
  form.append("urls", fresh.join("\n"));
  for (const file of files) {
    form.append("files", file);
  }

  const button = $("add");
  button.disabled = true;
  setStatus("Reading sources\u2026", "busy");
  try {
    const response = await fetch("/api/analyze", { method: "POST", body: form });
    const data = await response.json();
    if (!response.ok) {
      setStatus([data.error || "Could not read sources.", ...(data.warnings || [])].join(" "), "error");
      return;
    }
    for (const source of data.sources) {
      source._src = source.media_url;
      source.trim_start = 0;
      source.trim_end = source.kind === "video" ? Math.min(source.duration, 10) : 0;
      source.fps = source.kind === "video" ? 12 : null;
      source.keep_animation = true;
      source.audio_mode = source.has_audio ? "original" : "mute";
      source.audio_start = 0;
      source.volume = 1;
      state.sources.push(source);
    }
    $("urls").value = "";
    $("files").value = "";
    renderSources();
    const note = skipped ? ` ${skipped} duplicate link${skipped === 1 ? "" : "s"} skipped.` : "";
    setStatus(
      `Added ${data.sources.length} source${data.sources.length === 1 ? "" : "s"}.${note}`,
      "ok"
    );
    if (data.warnings && data.warnings.length) {
      setStatus(data.warnings.join(" "), "error");
    }
  } catch (error) {
    setStatus("Network error: " + error.message, "error");
  } finally {
    button.disabled = false;
  }
}

function removeSource(index) {
  const [removed] = state.sources.splice(index, 1);
  if (removed && removed._src && removed._src.startsWith("blob:")) URL.revokeObjectURL(removed._src);
  renderSources();
}

function metaLine(source) {
  if (source.kind === "video") {
    return `${source.width}\u00d7${source.height} \u00b7 ${fmtTime(source.duration)} \u00b7 ${source.fps} fps`;
  }
  const bits = [`${source.width}\u00d7${source.height}`];
  if (source.animated) bits.push(`${source.frames} frames`);
  else bits.push("static");
  return bits.join(" \u00b7 ");
}

// Estimate before building: each source is one sticker. The server's build
// response is authoritative for the final packs.
function renderCounter() {
  const node = $("counter");
  node.innerHTML = "";
  const total = state.sources.length;
  if (!total) return;
  let animated = 0;
  let statics = 0;
  for (const source of state.sources) {
    const isAnimated = (source.kind === "video" || source.animated) && source.keep_animation !== false;
    if (isAnimated) animated++;
    else statics++;
  }
  // Same rule as the server: a lone sticker of one kind joins the other kind.
  if (statics > 0 && statics < MIN_PER_PACK && animated > 0) {
    animated += statics;
    statics = 0;
  } else if (animated > 0 && animated < MIN_PER_PACK && statics >= MIN_PER_PACK) {
    statics += animated;
    animated = 0;
  }
  let packs = 0;
  const problems = [];
  for (const [label, count] of [["animated", animated], ["static", statics]]) {
    if (!count) continue;
    packs += Math.ceil(count / MAX_PER_PACK);
    if (count < MIN_PER_PACK) problems.push(`${count} ${label} sticker${count === 1 ? "" : "s"} (WhatsApp needs ${MIN_PER_PACK})`);
  }
  node.append(
    h("strong", {}, `${total} sticker${total === 1 ? "" : "s"}`),
    ` \u00b7 ${packs} pack${packs === 1 ? "" : "s"}`,
    h("span", { class: "counter-sub" }, ` (${animated} animated, ${statics} static)`)
  );
  if (problems.length) {
    node.append(h("div", { class: "counter-warn" }, "Too few for a valid pack: " + problems.join(", ")));
  }
}

function renderSources() {
  renderCounter();
  const list = $("sources");
  list.innerHTML = "";
  if (!state.sources.length) {
    list.append(h("p", { class: "empty" }, "No sources yet. Add URLs or files above."));
    return;
  }
  state.sources.forEach((source, index) => list.append(sourceCard(source, index)));
}

function sourceCard(source, index) {
  const card = h("div", { class: "src-card" + (source.kind === "video" ? " is-video" : "") });
  card.append(
    h(
      "div",
      { class: "src-head" },
      h("img", { class: "src-thumb", src: source.thumb_url, alt: "" }),
      h(
        "div",
        { class: "src-meta" },
        h("div", { class: "src-name", title: source.label }, truncate(source.label, 44)),
        h("div", { class: "src-sub" }, metaLine(source))
      ),
      h(
        "button",
        { class: "mini", type: "button", title: "Remove", onclick: () => removeSource(index) },
        "\u2715"
      )
    )
  );

  if (source.kind === "video") card.append(videoTimeline(source));

  if (source.kind === "video" || source.animated) {
    card.append(
      h(
        "label",
        { class: "check small" },
        h("input", {
          type: "checkbox",
          checked: source.keep_animation !== false,
          onchange: (event) => {
            source.keep_animation = event.target.checked;
            renderCounter();
          },
        }),
        h("span", {}, "Keep animation")
      )
    );
  }
  return card;
}

function videoTimeline(source) {
  const duration = Math.max(source.duration || 0, 0.1);
  const video = h("video", {
    class: "src-video",
    src: source._src || "",
    controls: true,
    preload: "metadata",
    playsinline: true,
  });

  const startOut = h("input", { class: "trim-val", type: "number", min: 0, max: duration, step: 0.05, "aria-label": "Clip start in seconds" });
  const endOut = h("input", { class: "trim-val", type: "number", min: 0.05, max: duration, step: 0.05, "aria-label": "Clip end in seconds" });
  const spanOut = h("span", { class: "trim-span" });
  const framesOut = h("span", { class: "trim-frames" });

  const startRange = h("input", {
    type: "range",
    class: "trim",
    min: 0,
    max: duration,
    step: 0.05,
    value: source.trim_start,
    "aria-label": "Clip start",
  });
  const endRange = h("input", {
    type: "range",
    class: "trim",
    min: 0,
    max: duration,
    step: 0.05,
    value: source.trim_end,
    "aria-label": "Clip end",
  });

  const sync = () => {
    source.trim_start = Math.max(0, Math.min(source.trim_start, duration - 0.05));
    source.trim_end = Math.min(duration, source.trim_start + 10, Math.max(source.trim_end, source.trim_start + 0.05));
    startRange.value = source.trim_start;
    endRange.value = source.trim_end;
    startOut.value = source.trim_start.toFixed(2);
    endOut.value = source.trim_end.toFixed(2);
    const span = source.trim_end - source.trim_start;
    spanOut.textContent = `${span.toFixed(2)}s / 10s max`;
    framesOut.textContent = `~${Math.max(2, Math.round(span * source.fps))} frames`;
    source._invalidateClip?.();
  };

  const setStart = (value) => {
    source.trim_start = Math.max(0, Math.min(Number(value) || 0, duration - 0.05));
    if (source.trim_end <= source.trim_start) source.trim_end = Math.min(duration, source.trim_start + 10);
    sync();
  };
  const setEnd = (value) => {
    source.trim_end = Math.min(duration, Math.max(Number(value) || 0, source.trim_start + 0.05));
    source.trim_start = Math.max(source.trim_start, source.trim_end - 10);
    sync();
  };
  startRange.addEventListener("input", () => setStart(startRange.value));
  endRange.addEventListener("input", () => setEnd(endRange.value));
  startOut.addEventListener("change", () => setStart(startOut.value));
  endOut.addEventListener("change", () => setEnd(endOut.value));

  video.addEventListener("timeupdate", () => {
    if (!video.paused && !video.seeking && video.currentTime >= source.trim_end) {
      video.pause();
      video.currentTime = source.trim_start;
    }
  });
  video.addEventListener("play", () => {
    if (video.currentTime < source.trim_start || video.currentTime >= source.trim_end) video.currentTime = source.trim_start;
  });

  const fpsSelect = h(
    "select",
    {
      class: "fps-select",
      "aria-label": "Target frame rate",
      onchange: (event) => {
        source.fps = parseFloat(event.target.value);
        sync();
      },
    },
    FPS_CHOICES.map((value) =>
      h("option", { value, selected: value === source.fps }, value + " fps")
    )
  );

  const timeline = h(
    "div",
    { class: "timeline" },
    h("p", { class: "editor-hint" }, "Source playback · trim up to 10 seconds, then render to see your crop and sound."),
    h("div", { class: "crop-stage", style: `aspect-ratio: ${source.width} / ${source.height}` }, video),
    h(
      "div",
      { class: "trim-row" },
      h("span", { class: "trim-label" }, "start"),
      startRange,
      startOut,
      h(
        "button",
        {
          class: "mini",
          type: "button",
          title: "Use playhead as start",
          onclick: () => {
            setStart(video.currentTime);
          },
        },
        "\u25c0"
      )
    ),
    h(
      "div",
      { class: "trim-row" },
      h("span", { class: "trim-label" }, "end"),
      endRange,
      endOut,
      h(
        "button",
        {
          class: "mini",
          type: "button",
          title: "Use playhead as end",
          onclick: () => {
            setEnd(video.currentTime);
          },
        },
        "\u25b6"
      )
    ),
    h(
      "div",
      { class: "trim-summary" },
      h("span", { class: "trim-label" }, "clip"),
      spanOut,
      h("span", { class: "trim-label" }, "speed"),
      fpsSelect,
      framesOut
    )
  );
  sync();
  timeline.append(clipEditor(source, video, timeline.querySelector(".crop-stage")));
  return timeline;
}

function clipSettings(source) {
  return {
    sid: source.sid, trim_start: source.trim_start, trim_end: source.trim_end,
    fps: source.fps, crop: source.crop || null, audio_mode: source.audio_mode,
    audio_sid: source.audio?.sid, audio_start: source.audio_start, volume: source.volume,
    padding: Number($("padding").value) || 0,
  };
}

function clipEditor(source, original, stage) {
  const editor = h("div", { class: "clip-editor" });
  const status = h("p", { class: "editor-hint", role: "status", "aria-live": "polite" });
  const result = h("div", { class: "clip-result", hidden: true });
  let revision = 0;
  source._invalidateClip = () => {
    revision++;
    if (!result.hidden) {
      result.querySelector("video")?.pause();
      result.hidden = true;
      status.textContent = "Settings changed. Render again to update your preview and download.";
    }
  };
  const overlay = h("div", { class: "crop-frame", hidden: !source.crop, "aria-hidden": "true" });
  stage.append(overlay);
  const cropState = source._cropState ||= { mode: "fit", zoom: 1, x: 0.5, y: 0.5 };
  const cropControls = h("div", { class: "crop-controls", hidden: cropState.mode === "fit" });
  const updateCrop = () => {
    cropControls.hidden = cropState.mode === "fit";
    overlay.hidden = cropControls.hidden;
    if (cropControls.hidden) source.crop = null;
    else {
      const side = Math.min(source.width, source.height) / cropState.zoom;
      const width = side / source.width, height = side / source.height;
      source.crop = { width, height, x: (1 - width) * cropState.x, y: (1 - height) * cropState.y };
      Object.assign(overlay.style, { left: `${source.crop.x * 100}%`, top: `${source.crop.y * 100}%`,
        width: `${width * 100}%`, height: `${height * 100}%` });
    }
    source._invalidateClip();
  };
  const cropSelect = h("select", { "aria-label": "Video crop", onchange: (event) => { cropState.mode = event.target.value; updateCrop(); } },
    h("option", { value: "fit", selected: cropState.mode === "fit" }, "Fit entire video"),
    h("option", { value: "square", selected: cropState.mode === "square" }, "Crop to square"));
  editor.append(h("label", { class: "field" }, h("span", {}, "Video crop"), cropSelect));
  for (const [key, label, min, max, step] of [["zoom", "Crop zoom", 1, 3, 0.05], ["x", "Horizontal position", 0, 1, 0.01], ["y", "Vertical position", 0, 1, 0.01]]) {
    cropControls.append(h("label", { class: "editor-slider" }, h("span", {}, label),
      h("input", { type: "range", min, max, step, value: cropState[key], "aria-label": label,
        oninput: (event) => { cropState[key] = Number(event.target.value); updateCrop(); } })));
  }
  editor.append(cropControls);
  updateCrop();

  const custom = h("div", { hidden: source.audio_mode !== "custom", class: "custom-audio" });
  const audioName = h("p", { class: "editor-hint" }, source.audio ? source.audio.label : "No custom sound added yet.");
  const audioPlayer = h("audio", { controls: true, preload: "metadata", hidden: !source.audio, src: source.audio?.media_url });
  const offset = h("input", { type: "number", min: 0, max: source.audio ? Math.max(0, source.audio.duration - 0.05) : 0,
    step: 0.05, value: source.audio_start, oninput: (event) => { source.audio_start = Number(event.target.value); source._invalidateClip(); } });
  const soundUrl = h("input", { type: "url", placeholder: "YouTube, platform, or direct audio/video URL", "aria-label": "Custom sound URL" });
  const soundFile = h("input", { type: "file", accept: "audio/*,video/*,.mp3,.wav,.m4a,.ogg,.opus,.flac,.mp4,.webm" });
  const importSound = async (file) => {
    if (!file && !soundUrl.value.trim()) { status.textContent = "Choose a file or paste a sound URL first."; return; }
    const form = new FormData();
    if (file) form.append("file", file); else form.append("url", soundUrl.value.trim());
    importButton.disabled = soundFile.disabled = true;
    status.textContent = "Reading sound…";
    try {
      const response = await fetch("/api/audio", { method: "POST", body: form });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Could not import sound.");
      source.audio = data;
      source.audio_start = 0;
      offset.value = 0;
      offset.max = Math.max(0, data.duration - 0.05);
      audioName.textContent = `${data.label} · ${fmtTime(data.duration)}`;
      audioPlayer.src = data.media_url;
      audioPlayer.hidden = false;
      source._invalidateClip();
      status.textContent = "Sound ready. Choose its starting point, then render your preview.";
    } catch (error) { status.textContent = error.message; }
    finally { importButton.disabled = soundFile.disabled = false; }
  };
  const importButton = h("button", { class: "secondary", type: "button", onclick: () => importSound() }, "Import sound from link");
  soundFile.addEventListener("change", () => { if (soundFile.files[0]) importSound(soundFile.files[0]); });
  custom.append(h("label", { class: "field" }, h("span", {}, "Upload your sound (or a video with sound)"), soundFile),
    h("label", { class: "field" }, h("span", {}, "Or import sound from a link"), soundUrl), importButton, audioName, audioPlayer,
    h("label", { class: "field" }, h("span", {}, "Sound starts at (seconds)"), offset),
    h("p", { class: "editor-hint" }, "Sound starts with the clip. Shorter audio is padded with silence; longer audio is trimmed."));
  const volumeOut = h("output", {}, `${Math.round(source.volume * 100)}%`);
  const volumeControl = h("label", { class: "editor-slider", hidden: source.audio_mode === "mute" }, h("span", {}, "Volume"),
    h("input", { type: "range", min: 0, max: 2, step: 0.05, value: source.volume, "aria-label": "Volume", oninput: (event) => {
      source.volume = Number(event.target.value); volumeOut.textContent = `${Math.round(source.volume * 100)}%`;
      original.volume = Math.min(source.volume, 1); source._invalidateClip();
    } }), volumeOut);
  original.muted = source.audio_mode !== "original";
  editor.append(h("label", { class: "field" }, h("span", {}, "Sound for MP4 export"),
    h("select", { "aria-label": "Sound for MP4 export", onchange: (event) => {
      source.audio_mode = event.target.value;
      custom.hidden = source.audio_mode !== "custom";
      volumeControl.hidden = source.audio_mode === "mute";
      original.muted = source.audio_mode !== "original";
      audioPlayer.pause(); source._invalidateClip();
    } }, h("option", { value: "original", selected: source.audio_mode === "original", disabled: !source.has_audio }, source.has_audio ? "Use video sound" : "Video has no audio"),
    h("option", { value: "custom", selected: source.audio_mode === "custom" }, "Add my own sound"),
    h("option", { value: "mute", selected: source.audio_mode === "mute" }, "Mute"))), custom, volumeControl);
  const renderButton = h("button", { class: "secondary", type: "button", onclick: async () => {
    renderButton.disabled = true;
    original.pause(); audioPlayer.pause();
    const currentRevision = revision;
    status.textContent = "Rendering your cropped clip and sound…";
    try {
      const response = await fetch("/api/clip", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(clipSettings(source)) });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Could not render clip.");
      if (revision !== currentRevision) { status.textContent = "Settings changed during rendering. Render again for the latest edits."; return; }
      result.replaceChildren(h("video", { controls: true, playsinline: true, preload: "metadata", src: data.preview_url, "aria-label": "Edited MP4 preview" }),
        h("a", { class: "secondary clip-download", href: data.download_url }, `Download MP4 · ${fmtBytes(data.size)}`));
      result.hidden = false;
      status.textContent = "Preview ready. MP4 keeps your sound; WhatsApp sticker packs are silent.";
    } catch (error) { status.textContent = error.message; }
    finally { renderButton.disabled = false; }
  } }, "Render clip preview");
  editor.append(renderButton, status, result);
  return editor;
}

async function build() {
  if (!state.sources.length) {
    setStatus("Add at least one source.", "error");
    return;
  }
  const payload = {
    title: $("title").value || "My Pack",
    author: $("author").value || "",
    padding: parseInt($("padding").value, 10) || 0,
    max_frames: parseInt($("maxFrames").value, 10) || 90,
    sources: state.sources.map((source) => ({
      sid: source.sid,
      label: source.label,
      trim_start: source.kind === "video" ? source.trim_start : null,
      trim_end: source.kind === "video" ? source.trim_end : null,
      fps: source.kind === "video" ? source.fps : null,
      keep_animation: source.keep_animation !== false,
      crop: source.crop || null,
      audio_mode: source.kind === "video" ? source.audio_mode : "mute",
    })),
  };

  const button = $("build");
  button.disabled = true;
  setStatus("Converting\u2026 this can take a moment.", "busy");
  try {
    const response = await fetch("/api/build", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      setStatus(data.error || "Build failed.", "error");
      return;
    }
    state.packs = data.packs;
    state.packIndex = 0;
    state.packId = null;
    state.warnings = data.warnings || [];
    renderPackList();
    selectPack(0);
    const total = data.total_stickers;
    const count = data.packs.length;
    setStatus(
      `Built ${total} sticker${total === 1 ? "" : "s"} in ${count} pack${count === 1 ? "" : "s"}.`,
      "ok"
    );
  } catch (error) {
    setStatus("Network error: " + error.message, "error");
  } finally {
    button.disabled = false;
  }
}

// Keep edits (order, cover) on the pack object so switching packs keeps them.
function saveCurrentPack() {
  const pack = state.packs[state.packIndex];
  // Only save when the editor state belongs to this pack (not right after a build).
  if (!pack || pack.pack_id !== state.packId) return;
  pack.stickers = state.stickers;
  pack.order = state.order;
  pack.cover = state.cover;
}

function selectPack(index) {
  saveCurrentPack();
  const pack = state.packs[index];
  if (!pack) return;
  state.packIndex = index;
  state.packId = pack.pack_id;
  state.stickers = pack.stickers;
  state.order = pack.order || pack.stickers.map((s) => s.sid);
  state.cover = pack.cover || (pack.stickers.find((s) => s.cover) || pack.stickers[0]).sid;
  state.title = pack.title;
  state.author = pack.author;
  render(pack);
  renderPackList();
}

function renderPackList() {
  const box = $("packList");
  box.innerHTML = "";
  state.packs.forEach((pack, index) => {
    box.append(
      h(
        "div",
        { class: "pack-row" + (index === state.packIndex ? " active" : "") },
        h("img", { src: pack.cover_url, alt: "" }),
        h(
          "div",
          { class: "pack-row-meta" },
          h("div", { class: "pack-row-title" }, pack.title),
          h(
            "div",
            { class: "pack-row-sub" },
            `${pack.count} ${pack.animated ? "animated" : "static"} \u00b7 ${fmtBytes(pack.total_bytes)}` +
              (pack.count < MIN_PER_PACK ? " \u00b7 too few" : "")
          )
        ),
        h("button", { class: "mini", type: "button", title: "Preview this pack", onclick: () => selectPack(index) }, "View"),
        h("a", { class: "mini link", href: pack.download_url, title: "Download .wastickers" }, "\u2193")
      )
    );
  });
}

function render(data) {
  $("result").hidden = false;
  $("packTitle").textContent = state.title;
  $("packAuthor").textContent = state.author ? "by " + state.author : "no author set";
  const packBytes = state.stickers.reduce((sum, s) => sum + s.size, 0);
  $("packStats").textContent = `${state.stickers.length}/${MAX_PER_PACK} stickers \u00b7 ${fmtBytes(packBytes)}`;
  $("coverImg").src = data.cover_url;
  $("packIcon").src = data.cover_url;

  const warnings = $("warnings");
  warnings.innerHTML = "";
  state.warnings.forEach((text) => warnings.append(h("div", { class: "warn" }, text)));

  $("chat").innerHTML = '<div class="bubble in">Tap a sticker below to drop it into the chat.</div>';
  renderTray();
  renderList();
  $("result").scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function bySid(sid) {
  return state.stickers.find((s) => s.sid === sid);
}

function renderTray() {
  const tray = $("tray");
  tray.innerHTML = "";
  state.order.forEach((sid, index) => {
    const sticker = bySid(sid);
    const cell = h("div", {
      class: "tray-cell" + (sticker.animated ? " animated" : ""),
      draggable: true,
      "data-index": index,
    });
    const img = h("img", { src: sticker.preview_url, alt: sticker.source });
    const kind = sticker.animated ? `animated, ${sticker.frames} frames` : "static";
    img.title = `${sticker.width}\u00d7${sticker.height} \u00b7 ${fmtBytes(sticker.size)} \u00b7 ${kind}`;
    cell.append(img);
    if (sticker.cover) {
      cell.append(h("span", { class: "cover-badge", title: "Pack cover" }, "\u2605"));
    }
    cell.addEventListener("click", () => sendSticker(sticker));
    cell.addEventListener("dragstart", (event) => {
      event.dataTransfer.setData("text/plain", String(index));
      event.dataTransfer.effectAllowed = "move";
      cell.classList.add("dragging");
    });
    cell.addEventListener("dragend", () => cell.classList.remove("dragging"));
    cell.addEventListener("dragover", (event) => {
      event.preventDefault();
      cell.classList.add("drop");
    });
    cell.addEventListener("dragleave", () => cell.classList.remove("drop"));
    cell.addEventListener("drop", (event) => {
      event.preventDefault();
      cell.classList.remove("drop");
      move(Number(event.dataTransfer.getData("text/plain")), index);
    });
    tray.append(cell);
  });
}

function renderList() {
  const list = $("list");
  list.innerHTML = "";
  state.order.forEach((sid, index) => {
    const sticker = bySid(sid);
    const li = h("li", { class: "item" + (sticker.fits ? "" : " bad") });
    li.append(h("img", { src: sticker.preview_url, alt: "" }));

    const bits = [
      `${sticker.width}\u00d7${sticker.height}`,
      fmtBytes(sticker.size),
      sticker.animated ? `${sticker.frames} frames` : "static",
      `limit ${fmtBytes(sticker.max_bytes)}`,
    ];
    const name = h("div", { class: "item-name", title: sticker.source }, truncate(sticker.source, 46));
    li.append(h("div", { class: "item-meta" }, name, h("div", { class: "item-sub" }, bits.join(" \u00b7 "))));

    const cover = miniButton("\u2605", sticker.cover ? "Current cover" : "Set as cover", () => setCover(sid));
    cover.classList.toggle("active", sticker.cover);
    const up = miniButton("\u2191", "Move up", () => move(index, index - 1));
    const down = miniButton("\u2193", "Move down", () => move(index, index + 1));
    up.disabled = index === 0;
    down.disabled = index === state.order.length - 1;
    li.append(h("div", { class: "item-actions" }, cover, up, down));
    list.append(li);
  });
}

function miniButton(label, title, onClick) {
  return h("button", { class: "mini", type: "button", title, onclick: onClick }, label);
}

function move(from, to) {
  if (Number.isNaN(from) || from === to || to < 0 || to >= state.order.length) return;
  const order = state.order.slice();
  const [item] = order.splice(from, 1);
  order.splice(to, 0, item);
  state.order = order;
  renderTray();
  renderList();
  persistOrder();
}

function setCover(sid) {
  state.cover = sid;
  state.stickers.forEach((s) => {
    s.cover = s.sid === sid;
  });
  const url = `/api/pack/${state.packId}/cover.png?t=${Date.now()}`;
  $("coverImg").src = url;
  $("packIcon").src = url;
  renderTray();
  renderList();
  renderPackList();
  persistOrder();
}

async function persistOrder() {
  if (!state.packId) return;
  try {
    await fetch(`/api/pack/${state.packId}/order`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ order: state.order, cover: state.cover }),
    });
  } catch (error) {
    setStatus("Could not sync order: " + error.message, "error");
  }
}

function sendSticker(sticker) {
  const chat = $("chat");
  const bubble = h("div", { class: "bubble out sticker-bubble" }, h("img", { src: sticker.preview_url, alt: sticker.source }));
  chat.append(bubble);
  bubble.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

document.addEventListener("DOMContentLoaded", () => {
  $("add").addEventListener("click", addSources);
  $("build").addEventListener("click", build);
  $("padding").addEventListener("input", () => state.sources.forEach((source) => source._invalidateClip?.()));
  $("download").addEventListener("click", () => {
    if (state.packId) window.location = `/api/pack/${state.packId}/download`;
  });
  renderSources();
});
