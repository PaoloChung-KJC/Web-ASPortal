// KJC CS 현장 사이트 — 외근 직원이 폰으로 CS 건을 보고 현장 기록 · 사진 · 영상 · 작업 완료 보고를 올린다.
// 고객 사이트(frontend/portal.jsx)와 코드를 나누지 않는 단독 화면. 사진 줄이기 · 영상 구간 고르기 · 예시 고르기 창은 portal.jsx 에서 옮겨 왔다.
// 서버 주소는 /api/cs (운영은 이 폴더가 CS 사이트의 /). 설계: crm-rma docs/superpowers/specs/2026-12-07-cs-field-site-design.md 5-4
const { useState, useEffect, useRef, useCallback } = React;

const API = "/api/cs";
const TOKEN_KEY = "cs_token";
const NET_MSG = "연결이 원활하지 않습니다. 잠시 후 다시 시도해 주세요";
const BAD_PHOTO_MSG = "이 사진은 올릴 수 없습니다";
// 현장 사진 · 영상 한도 — backend services/photo._LIMITS["field"] · video.VIDEO_LIMITS["field"] 와 같게 (건당, 현장 직원 모두 합쳐)
const PHOTO_MAX = 30;
const VIDEO_MAX = 10;
const PHOTO_LONG_SIDE = 2048; // 고객 사이트와 같게 2K
const VIDEO_MAX_MB = 1024;
const VIDEO_MAX_SEC = 60; // 1분 넘는 영상은 구간을 고른다(backend video.TRIM_MAX_SEC)
const VIDEO_EXT = /\.(mp4|m4v|mov|3gp|3g2|webm|mkv)$/i;
const CONTENT_MAX = 4000; // backend routers/cs.CONTENT_MAX
// 기록 종류 — 서버 /options 를 못 읽었을 때 쓰는 기본 (코드 고정: 방문 · 회수 · 메모)
const DEFAULT_KINDS = [{ code: "VISIT", name: "방문" }, { code: "PICKUP", name: "회수" }, { code: "MEMO", name: "메모" }];

// ---- 브라우저 저장소 (사생활 보호 모드 등에서 막혀도 화면은 동작) ----

function readStore(key) {
  try { return window.localStorage.getItem(key); } catch (e) { return null; }
}

function writeStore(key, value) {
  try {
    if (value == null) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, value);
  } catch (e) { /* 저장 못 해도 화면은 계속 */ }
}

// ---- 서버 호출 ----

// 401 은 App 이 받아 로그인 화면으로 바꾼다
const authEvents = { onLost: null };

function apiError(status, message) {
  const e = new Error(message);
  e.status = status;
  return e;
}

async function api(path, opts = {}) {
  const { method = "GET", body, blob } = opts;
  const headers = {};
  const token = readStore(TOKEN_KEY);
  if (token) headers.Authorization = `Bearer ${token}`;
  let payload;
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(API + path, { method, headers, body: payload, cache: "no-store" });
  } catch (e) {
    throw apiError(0, NET_MSG);
  }
  if (res.ok) {
    try { return blob ? await res.blob() : await res.json(); } catch (e) { throw apiError(0, NET_MSG); }
  }
  let detail = "";
  try {
    const j = await res.json();
    if (j && typeof j.detail === "string") detail = j.detail;
  } catch (e) { /* 본문이 JSON 이 아니면 아래 기본 문구 */ }
  if (res.status === 401 && authEvents.onLost) authEvents.onLost(detail);
  if (!detail) detail = res.status >= 502 ? NET_MSG : `요청을 처리하지 못했습니다 (오류 ${res.status})`;
  throw apiError(res.status, detail);
}

// 사진·영상 한 개 올리기. 진행률(0~100)을 알려 주려고 fetch 대신 XMLHttpRequest — 오류 처리는 api() 와 같게
function uploadMedia(caseId, item, n, onProgress) {
  const form = new FormData();
  form.append("file", item.blob, item.kind === "video" ? (item.name || `video-${n}.mp4`) : `photo-${n}.jpg`);
  if (item.trim) { // 고른 구간 — 서버가 이 구간(최대 1분)만 남긴다
    form.append("trim_start", item.trim.start.toFixed(3));
    form.append("trim_end", item.trim.end.toFixed(3));
  }
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API}/cases/${caseId}/photos`);
    const token = readStore(TOKEN_KEY);
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    if (onProgress && xhr.upload) {
      xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(Math.floor((e.loaded / e.total) * 100)); };
    }
    xhr.onerror = () => reject(apiError(0, NET_MSG));
    xhr.ontimeout = () => reject(apiError(0, NET_MSG));
    xhr.onload = () => {
      let j = null;
      try { j = JSON.parse(xhr.responseText); } catch (e) { /* 아래에서 처리 */ }
      if (xhr.status >= 200 && xhr.status < 300) {
        if (j) resolve(j); else reject(apiError(0, NET_MSG));
        return;
      }
      let detail = j && typeof j.detail === "string" ? j.detail : "";
      if (xhr.status === 401 && authEvents.onLost) authEvents.onLost(detail);
      if (xhr.status === 413) detail = `파일이 너무 큽니다. 영상은 한 개 ${VIDEO_MAX_MB.toLocaleString()}MB 까지 올릴 수 있습니다`;
      if (!detail) detail = xhr.status >= 502 ? NET_MSG : `요청을 처리하지 못했습니다 (오류 ${xhr.status})`;
      reject(apiError(xhr.status, detail));
    };
    xhr.send(form);
  });
}

const isVideoFile = (f) => (f.type ? f.type.startsWith("video/") : VIDEO_EXT.test(f.name || ""));
const isVideoPhoto = (p) => !!(p.content_type && p.content_type.startsWith("video/"));

let keySeq = 0;
const nextKey = () => `k${Date.now().toString(36)}-${(keySeq += 1)}`;

// ---- 날짜 ----

function todayLocal() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

// 서버 시각(ISO) → 'YYYY-MM-DD HH:mm' (이 기기 시각). 못 읽으면 받은 글 그대로
function fmtDateTime(s) {
  if (!s) return "";
  const d = new Date(s);
  if (Number.isNaN(d.getTime())) return String(s);
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

// ---- 예시 문구: 글 칸 맨 위의 '· 문구' 줄들 + 빈 줄 + 자유 글 (portal.jsx composeSymptom · splitSymptom 과 같은 규칙) ----

function splitPhrases(text, phrases) {
  const lines = String(text || "").split("\n");
  const picks = [];
  let i = 0;
  while (i < lines.length && lines[i].startsWith("· ") && phrases.includes(lines[i].slice(2))) {
    picks.push(lines[i].slice(2));
    i += 1;
  }
  if (picks.length && i < lines.length && lines[i] === "") i += 1;
  return { picks, extra: lines.slice(i).join("\n") };
}

// 고른 문구 아래로 이어 쓰기 쉽게, 자유 글이 없으면 끝에 줄바꿈 하나
function composePhrases(picks, extra) {
  const lines = picks.map((p) => `· ${p}`).join("\n");
  if (!lines) return extra || "";
  if ((extra || "").trim()) return `${lines}\n\n${extra}`;
  return `${lines}\n`;
}

// ---- 사진 줄이기 (긴 변 2K, JPEG 0.8) ----

async function decodeImage(file) {
  if (typeof window.createImageBitmap === "function") {
    try {
      const bmp = await window.createImageBitmap(file);
      return { src: bmp, w: bmp.width, h: bmp.height, release: () => { if (bmp.close) bmp.close(); } };
    } catch (e) { /* 아래 <img> 방식으로 다시 시도 */ }
  }
  const url = URL.createObjectURL(file);
  try {
    const img = await new Promise((resolve, reject) => {
      const im = new Image();
      im.onload = () => resolve(im);
      im.onerror = () => reject(new Error("decode"));
      im.src = url;
    });
    return { src: img, w: img.naturalWidth, h: img.naturalHeight, release: () => URL.revokeObjectURL(url) };
  } catch (e) {
    URL.revokeObjectURL(url);
    throw e;
  }
}

async function shrinkImage(file) {
  const d = await decodeImage(file);
  const canvas = document.createElement("canvas");
  try {
    if (!d.w || !d.h) throw new Error("size");
    const scale = Math.min(1, PHOTO_LONG_SIDE / Math.max(d.w, d.h));
    canvas.width = Math.max(1, Math.round(d.w * scale));
    canvas.height = Math.max(1, Math.round(d.h * scale));
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("canvas");
    ctx.fillStyle = "#ffffff"; // 투명 PNG 는 흰 바탕으로
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(d.src, 0, 0, canvas.width, canvas.height);
    const out = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.8));
    if (!out) throw new Error("encode");
    return out;
  } finally {
    d.release();
    canvas.width = 0; // 폰 메모리 반환
    canvas.height = 0;
  }
}

// 영상 길이(초). 브라우저가 못 여는 형식이거나 8초 안에 못 읽으면 null
function videoDuration(file) {
  return new Promise((resolve) => {
    const v = document.createElement("video");
    const url = URL.createObjectURL(file);
    let done = false;
    const finish = (d) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      v.removeAttribute("src");
      try { v.load(); } catch (e) { /* 무시 */ }
      URL.revokeObjectURL(url);
      resolve(d);
    };
    const timer = setTimeout(() => finish(null), 8000);
    v.preload = "metadata";
    v.muted = true;
    v.onloadedmetadata = () => {
      if (Number.isFinite(v.duration) && v.duration > 0) { finish(v.duration); return; }
      // 일부 webm 은 길이가 Infinity 로 나온다 → 끝으로 한 번 옮겨 보면 진짜 길이가 나온다
      v.ontimeupdate = () => { v.ontimeupdate = null; finish(Number.isFinite(v.duration) ? v.duration : null); };
      try { v.currentTime = 1e9; } catch (e) { finish(null); }
    };
    v.onerror = () => finish(null);
    v.src = url;
  });
}

// 고른 파일들을 올릴 준비: 사진은 줄이고(2K, 미리 보기 주소도 만든다), 영상은 그대로(서버가 FHD 로 줄인다).
// 한도를 넘는 몫은 받지 않고, 쓸 수 없는 파일은 이름을 모아 알린다. onStep(n, m) 으로 준비 진행을 알린다
async function prepareFiles(files, photoRoom, videoRoom, onStep) {
  const items = [];
  const bad = [];
  const tooBig = [];
  const skipped = [];
  let overPhoto = 0;
  let overVideo = 0;
  for (let i = 0; i < files.length; i++) {
    const f = files[i];
    if (onStep) onStep(i + 1, files.length);
    if (isVideoFile(f)) {
      if (videoRoom <= 0) { overVideo += 1; continue; }
      if (f.size > VIDEO_MAX_MB * 1024 * 1024) { tooBig.push(f.name || "영상"); continue; }
      // 길이를 잰다. 1분이 넘으면 구간을 고르게 하고, 길이를 못 재면(브라우저가 못 여는 형식) 서버가 앞 1분만 남긴다
      const duration = await videoDuration(f);
      let trim = null;
      if (duration == null) trim = { start: 0, end: VIDEO_MAX_SEC };
      else if (duration > VIDEO_MAX_SEC + 0.5) {
        trim = await askTrim(f, duration, { start: 0, end: VIDEO_MAX_SEC });
        if (!trim) { skipped.push(f.name || "영상"); continue; }
      }
      videoRoom -= 1;
      items.push({ key: nextKey(), kind: "video", blob: f, name: f.name || "", duration, trim, state: "wait", error: "" });
      continue;
    }
    if (photoRoom <= 0) { overPhoto += 1; continue; }
    try {
      const blob = await shrinkImage(f);
      items.push({ key: nextKey(), kind: "photo", blob, name: f.name || "", preview: URL.createObjectURL(blob), state: "wait", error: "" });
      photoRoom -= 1;
    } catch (e) { bad.push(f.name || "사진"); }
  }
  const notes = [];
  if (bad.length) notes.push({ kind: "warn", text: `${BAD_PHOTO_MSG} — ${bad.join(", ")}` });
  if (tooBig.length) notes.push({ kind: "warn", text: `영상은 한 개 ${VIDEO_MAX_MB.toLocaleString()}MB 까지 올릴 수 있습니다 — ${tooBig.join(", ")}` });
  if (overPhoto > 0) notes.push({ kind: "warn", text: `현장 사진은 한 건에 최대 ${PHOTO_MAX}장까지 올릴 수 있습니다. ${overPhoto}장은 넣지 않았습니다` });
  if (overVideo > 0) notes.push({ kind: "warn", text: `현장 영상은 한 건에 최대 ${VIDEO_MAX}개까지 올릴 수 있습니다. ${overVideo}개는 넣지 않았습니다` });
  if (skipped.length) notes.push({ kind: "warn", text: `구간을 고르지 않아 넣지 않았습니다 — ${skipped.join(", ")}` });
  return { items, notes };
}

// 2026-11-25(고객 사이트와 같음): 웹 화면의 [찍기]로 바로 찍으면 폰이 화질을 낮춰 넘긴다 → 카메라 앱으로 찍고 고르게 안내.
// 아이폰은 '사진 보관함', 안드로이드(갤럭시 등)는 '갤러리' — 모르면 둘 다 적는다
function phoneKind() {
  const ua = (navigator.userAgent || "") + " " + (navigator.platform || "");
  if (/iPhone|iPad|iPod/i.test(ua) || (/Mac/i.test(ua) && navigator.maxTouchPoints > 1)) return "ios";
  if (/Android/i.test(ua)) return "android";
  return "";
}

function CaptureTip() {
  const kind = phoneKind();
  const where = kind === "ios" ? "사진 보관함" : kind === "android" ? "갤러리" : "사진 보관함(갤러리)";
  return (
    <p className="capture-tip">
      <b>영상은 휴대폰 카메라 앱으로 먼저 찍어 주세요.</b> 그다음 아래 버튼을 눌러 <b>{where}</b>에서 고르면 됩니다.
      이 화면에서 바로 찍으면 화질이 낮게 저장될 수 있습니다.
    </p>
  );
}

function fmtTime(sec) {
  const s = Math.max(0, Math.round(sec));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

// ---- 영상 구간 선택 (1분이 넘는 영상) — portal.jsx 와 같은 동작. askTrim() 으로 열고 {start, end} 또는 null(취소)을 받는다 ----

const trimBus = { open: null };
function askTrim(file, duration, initial) {
  return new Promise((resolve) => {
    if (!trimBus.open) { resolve(initial); return; } // 창을 띄울 곳이 없으면 앞 1분
    trimBus.open({ file, duration, initial, resolve });
  });
}

function TrimHost() {
  const [req, setReq] = useState(null);
  useEffect(() => {
    trimBus.open = (r) => setReq(r);
    return () => { trimBus.open = null; };
  }, []);
  if (!req) return null;
  const close = (result) => { req.resolve(result); setReq(null); };
  return <TrimSheet file={req.file} duration={req.duration} initial={req.initial} onDone={close} />;
}

function TrimSheet({ file, duration, initial, onDone }) {
  const maxLen = Math.min(VIDEO_MAX_SEC, duration);
  const [range, setRange] = useState(() => {
    const s = Math.max(0, Math.min(initial.start, duration - 1));
    return { start: s, end: Math.min(duration, Math.max(s + 1, Math.min(initial.end, s + maxLen))) };
  });
  const [url] = useState(() => URL.createObjectURL(file));
  const [playing, setPlaying] = useState(false);
  const videoRef = useRef(null);
  const trackRef = useRef(null);
  const boxRef = useRef(null);
  const drag = useRef(null);
  const rangeRef = useRef(range);
  rangeRef.current = range;

  useEffect(() => {
    const prev = document.activeElement;
    if (boxRef.current) boxRef.current.focus();
    document.body.classList.add("no-scroll");
    return () => {
      document.body.classList.remove("no-scroll");
      URL.revokeObjectURL(url);
      if (prev && prev.focus) prev.focus();
    };
  }, [url]);

  const seek = (t) => { const v = videoRef.current; if (v) { try { v.currentTime = t; } catch (e) { /* 무시 */ } } };
  const stop = () => { const v = videoRef.current; if (v) v.pause(); setPlaying(false); };
  const togglePlay = () => {
    const v = videoRef.current;
    if (!v) return;
    if (playing) { stop(); return; }
    seek(range.start);
    v.play().then(() => setPlaying(true)).catch(() => setPlaying(false));
  };
  const onTime = () => {
    const v = videoRef.current;
    if (v && playing && v.currentTime >= rangeRef.current.end) { stop(); seek(rangeRef.current.start); }
  };

  // what: "start" | "end" | "move" — 시작은 끝보다 1초 이상 앞, 길이는 최대 1분
  const apply = (what, t, grabOffset) => {
    setRange((r) => {
      let { start, end } = r;
      if (what === "start") {
        start = Math.min(Math.max(t, end - maxLen, 0), end - 1);
        seek(start);
      } else if (what === "end") {
        end = Math.max(Math.min(t, start + maxLen, duration), start + 1);
        seek(end);
      } else {
        const len = end - start;
        start = Math.min(Math.max(t - grabOffset, 0), duration - len);
        end = start + len;
        seek(start);
      }
      return { start, end };
    });
  };
  const timeAt = (clientX) => {
    const box = trackRef.current.getBoundingClientRect();
    return Math.min(Math.max((clientX - box.left) / box.width, 0), 1) * duration;
  };
  const onDown = (what) => (e) => {
    e.preventDefault();
    e.stopPropagation();
    stop();
    const t = timeAt(e.clientX);
    drag.current = { what, offset: t - rangeRef.current.start };
    e.currentTarget.setPointerCapture && e.currentTarget.setPointerCapture(e.pointerId);
  };
  const onMove = (e) => {
    if (!drag.current) return;
    apply(drag.current.what, timeAt(e.clientX), drag.current.offset);
  };
  const onUp = () => { drag.current = null; };
  const onKey = (what) => (e) => {
    const step = e.shiftKey ? 5 : 1;
    const delta = e.key === "ArrowLeft" || e.key === "ArrowDown" ? -step : e.key === "ArrowRight" || e.key === "ArrowUp" ? step : 0;
    if (!delta) return;
    e.preventDefault();
    stop();
    const r = rangeRef.current;
    if (what === "move") apply("move", r.start + delta, 0);
    else apply(what, (what === "start" ? r.start : r.end) + delta, 0);
  };

  const pct = (t) => `${(t / duration) * 100}%`;
  const len = range.end - range.start;
  return (
    <div className="sheet-wrap">
      <div className="sheet sheet-trim" role="dialog" aria-modal="true" aria-labelledby="trim-title" tabIndex={-1} ref={boxRef}>
        <div className="sheet-head">
          <h2 className="sheet-title" id="trim-title">영상 구간 선택</h2>
          <button type="button" className="sheet-close" onClick={() => onDone(null)} aria-label="닫기">✕</button>
        </div>
        <p className="sheet-hint">영상은 1분까지 올릴 수 있습니다(이 영상은 {fmtTime(duration)}). 양쪽 손잡이로 길이를, 가운데를 끌어 위치를 정해 주세요.</p>
        <div className="trim-video">
          <video ref={videoRef} src={url} playsInline preload="metadata" onTimeUpdate={onTime}
            onLoadedMetadata={() => seek(range.start)} onPause={() => setPlaying(false)} />
        </div>
        <div className="trim-body">
          <div className="trim-times">
            <span>{fmtTime(range.start)} ~ {fmtTime(range.end)}</span>
            <b>{fmtTime(len)} 선택</b>
          </div>
          <div className="trim-track" ref={trackRef} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={onUp}
            onPointerDown={(e) => { // 빈 곳을 누르면 그 자리로 구간을 옮긴다
              if (e.target !== e.currentTarget) return;
              stop();
              const r = rangeRef.current;
              apply("move", timeAt(e.clientX), (r.end - r.start) / 2);
            }}>
            <div className="trim-sel" style={{ left: pct(range.start), width: pct(len) }}
              role="slider" tabIndex={0} aria-label="구간 위치" aria-valuemin={0} aria-valuemax={Math.round(duration)}
              aria-valuenow={Math.round(range.start)} aria-valuetext={`${fmtTime(range.start)}부터`}
              onPointerDown={onDown("move")} onKeyDown={onKey("move")} />
            <div className="trim-handle trim-handle-start" style={{ left: pct(range.start) }}
              role="slider" tabIndex={0} aria-label="시작" aria-valuemin={0} aria-valuemax={Math.round(duration)}
              aria-valuenow={Math.round(range.start)} aria-valuetext={fmtTime(range.start)}
              onPointerDown={onDown("start")} onKeyDown={onKey("start")}><span /></div>
            <div className="trim-handle trim-handle-end" style={{ left: pct(range.end) }}
              role="slider" tabIndex={0} aria-label="끝" aria-valuemin={0} aria-valuemax={Math.round(duration)}
              aria-valuenow={Math.round(range.end)} aria-valuetext={fmtTime(range.end)}
              onPointerDown={onDown("end")} onKeyDown={onKey("end")}><span /></div>
          </div>
          <div className="trim-scale"><span>0:00</span><span>{fmtTime(duration)}</span></div>
          <button type="button" className="btn btn-secondary btn-block" onClick={togglePlay}>
            {playing ? "■ 멈춤" : "▶ 고른 구간 재생"}
          </button>
          <p className="field-hint">저장할 때 시작 위치가 1~2초 앞당겨질 수 있습니다.</p>
        </div>
        <div className="sheet-foot trim-foot">
          <button type="button" className="btn btn-secondary btn-lg" onClick={() => onDone(null)}>취소</button>
          <button type="button" className="btn btn-primary btn-lg" onClick={() => { stop(); onDone({ start: range.start, end: range.end }); }}>
            이 구간 사용
          </button>
        </div>
      </div>
    </div>
  );
}

// ---- 창 공통 (아래에서 올라오는 창 — 폰. PC·태블릿은 가운데 창). Esc 로 닫고, 닫으면 초점을 되돌린다 ----

function useSheet(boxRef, onClose) {
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    const prev = document.activeElement;
    if (boxRef.current) boxRef.current.focus();
    const onKey = (e) => { if (e.key === "Escape") { e.preventDefault(); closeRef.current(); } };
    document.addEventListener("keydown", onKey);
    document.body.classList.add("no-scroll");
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.classList.remove("no-scroll");
      if (prev && prev.focus) prev.focus();
    };
  }, [boxRef]);
}

// 예시 문구 고르기 — portal.jsx 의 증상 선택 창과 같은 체크 목록(여러 개)
function PhraseSheet({ phrases, selected, onDone, onClose }) {
  const [picked, setPicked] = useState(selected);
  // 창 자체에 초점을 둔다 — 첫 항목에 두면 그 항목에 초점 테두리가 떠서 골라 둔 것처럼 보인다
  const boxRef = useRef(null);
  useSheet(boxRef, onClose);
  const toggle = (s) => setPicked((p) => (p.includes(s) ? p.filter((x) => x !== s) : p.concat([s])));
  // 고른 순서가 아니라 목록 순서로 담는다
  const done = () => onDone(phrases.filter((s) => picked.includes(s)));
  return (
    <div className="sheet-wrap" onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="sheet" role="dialog" aria-modal="true" aria-labelledby="phrase-title" tabIndex={-1} ref={boxRef}>
        <div className="sheet-head">
          <h2 className="sheet-title" id="phrase-title">예시 문구 선택</h2>
          <button type="button" className="sheet-close" onClick={onClose} aria-label="닫기">✕</button>
        </div>
        <p className="sheet-hint">해당하는 것을 모두 골라 주세요. 고른 문구는 글 칸 맨 위에 한 줄씩 들어갑니다.</p>
        {phrases.length === 0 ? (
          <p className="sheet-hint sheet-empty">등록된 예시 문구가 없습니다. 글 칸에 직접 입력해 주세요.</p>
        ) : (
          <ul className="sheet-list">
            {phrases.map((s) => {
              const on = picked.includes(s);
              return (
                <li key={s}>
                  <button type="button" className={"sheet-item" + (on ? " on" : "")} aria-pressed={on} onClick={() => toggle(s)}>
                    <span className="sheet-check" aria-hidden="true">{on ? "✓" : ""}</span>
                    <span className="sheet-text">{s}</span>
                  </button>
                </li>
              );
            })}
          </ul>
        )}
        <div className="sheet-foot">
          <button type="button" className="btn btn-primary btn-lg btn-block" onClick={done}>
            {picked.length ? `선택 완료 (${picked.length})` : "선택 완료"}
          </button>
        </div>
      </div>
    </div>
  );
}

// 작업 완료 보고 확인 창 (메모는 써도 되고 안 써도 된다)
// error: 보고 실패 문구(409 밖) — 창을 닫지 않고 쓴 메모를 둔 채 창 안에 보여 준다
function DoneSheet({ busy, error, onSubmit, onClose }) {
  const [note, setNote] = useState("");
  const boxRef = useRef(null);
  const close = useCallback(() => { if (!busy) onClose(); }, [busy, onClose]);
  useSheet(boxRef, close);
  return (
    <div className="sheet-wrap" onClick={(e) => { if (e.target === e.currentTarget) close(); }}>
      <div className="sheet" role="dialog" aria-modal="true" aria-labelledby="done-title" tabIndex={-1} ref={boxRef}>
        <div className="sheet-head">
          <h2 className="sheet-title" id="done-title">작업 완료 보고</h2>
          <button type="button" className="sheet-close" onClick={close} aria-label="닫기">✕</button>
        </div>
        <div className="sheet-body">
          {error && <Banner kind="error">{error}</Banner>}
          <p className="done-ask">이 건의 현장 작업을 마쳤다고 사무실에 알릴까요?</p>
          <p className="field-hint">보고한 뒤에는 사진 · 영상을 더 올리거나 지울 수 없습니다. 글 기록은 계속 남길 수 있습니다.</p>
          <div className="field">
            <label htmlFor="done-note">메모 <span className="opt">(선택)</span></label>
            <textarea id="done-note" value={note} onChange={(e) => setNote(e.target.value)} rows={3}
              maxLength={CONTENT_MAX - 20} placeholder="사무실에 남길 말이 있으면 적어 주세요" disabled={busy} />
          </div>
        </div>
        <div className="sheet-foot sheet-foot-2">
          <button type="button" className="btn btn-secondary btn-lg" onClick={close} disabled={busy}>취소</button>
          <button type="button" className="btn btn-primary btn-lg" onClick={() => onSubmit(note)} disabled={busy}>
            {busy ? <><Spinner /> 보고하는 중…</> : "완료 보고하기"}
          </button>
        </div>
      </div>
    </div>
  );
}

// ---- 화면 전환 (location.hash — 폰 뒤로 가기 동작) ----

function parseHash() {
  const h = (window.location.hash || "").replace(/^#/, "");
  const m = h.match(/^\/case\/(\d+)$/);
  if (m) return { name: "case", id: Number(m[1]), key: `case:${m[1]}` };
  return { name: "list", key: "list" };
}

function useRoute() {
  const [route, setRoute] = useState(parseHash);
  useEffect(() => {
    const on = () => setRoute(parseHash());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return route;
}

// SSO 로그인에서 돌아오면 주소 # 뒤에 token= 또는 error= 가 붙어 온다 → 토큰은 저장하고 주소에서 지운다(기록 · 화면에 남지 않게)
function takeLoginFragment() {
  const h = (window.location.hash || "").replace(/^#/, "");
  if (!/^(token|error)=/.test(h)) return "";
  let token = "";
  let error = "";
  try {
    const p = new URLSearchParams(h);
    token = p.get("token") || "";
    error = p.get("error") || "";
  } catch (e) { error = "로그인 결과를 읽지 못했습니다. 다시 로그인해 주세요"; }
  try {
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
  } catch (e) { window.location.hash = ""; }
  if (token) writeStore(TOKEN_KEY, token);
  return error;
}

const LOGIN_ERROR = takeLoginFragment();

// ---- 공통 조각 ----

function Banner({ kind, children, action }) {
  return (
    <div className={`banner banner-${kind}`} role={kind === "error" ? "alert" : "status"}>
      <span className="banner-mark" aria-hidden="true">{kind === "ok" ? "✓" : kind === "info" ? "i" : "!"}</span>
      <div className="banner-text">{children}</div>
      {action}
    </div>
  );
}

function Messages({ items }) {
  if (!items || !items.length) return null;
  return items.map((m, i) => <Banner key={i} kind={m.kind}>{m.text}</Banner>);
}

function Spinner() {
  return <span className="spin" aria-hidden="true" />;
}

function Loading({ text }) {
  return (
    <div className="loading" role="status">
      <Spinner /> {text || "불러오는 중…"}
    </div>
  );
}

// 올리기 진행 — 'n/m 올리는 중', 영상은 그 파일의 보낸 % 를 막대에 반영한다
function UploadProgress({ up }) {
  const { current, total, label, pct } = up;
  const share = total ? 100 / total : 0;
  const width = Math.round(Math.max(current - 1, 0) * share + (pct != null ? (pct / 100) * share : 0));
  return (
    <div className="progress" role="status" aria-live="polite">
      <div className="progress-text">
        {current}/{total} {label}{pct != null ? ` · ${pct}%` : ""}
      </div>
      <div className="progress-bar" aria-hidden="true"><span style={{ width: `${width}%` }} /></div>
      {pct != null && <div className="progress-sub">영상은 크기에 따라 시간이 걸립니다. 화면을 닫지 말고 기다려 주세요.</div>}
    </div>
  );
}

// 상태: 둥근 꼬리표 대신 네모 칸에 글자
function StatusText({ label }) {
  return <span className="st">{label}</span>;
}

function DoneMark() {
  return <span className="done-mark">현장 완료 보고됨</span>;
}

// 정보 칸: 회색 이름 칸 + 값 칸 (ERP 식 격자)
function InfoRow({ label, children, value, multiline }) {
  const content = children !== undefined ? children : value;
  const empty = content == null || content === false || (typeof content === "string" && content.trim() === "");
  return (
    <div className="info-row">
      <dt>{label}</dt>
      <dd className={`${multiline ? "multiline" : ""}${empty ? " none" : ""}`}>{empty ? "—" : content}</dd>
    </div>
  );
}

// 전화 걸기 링크 — 숫자 · + 만 남긴다
function TelLink({ phone }) {
  if (!phone || !String(phone).trim()) return null;
  const num = String(phone).replace(/[^0-9+]/g, "");
  if (!num) return String(phone);
  return <a className="link-act" href={`tel:${num}`}>{phone} <span className="link-sub">전화</span></a>;
}

// ---- 로그인 ----

function LoginScreen({ notice, error }) {
  const [going, setGoing] = useState(false);
  const start = () => {
    setGoing(true);
    window.location.href = `${API}/oidc/login`;
  };
  return (
    <section className="login">
      <div className="login-head">
        <h1>CS 현장 로그인</h1>
        <p className="lead">NAS 계정으로 로그인합니다. 외부 CS 접속이 허용된 직원만 쓸 수 있습니다.</p>
      </div>
      {notice && <Banner kind="info">{notice}</Banner>}
      {error && <Banner kind="error">{error}</Banner>}
      <button type="button" className="btn btn-primary btn-block btn-lg" onClick={start} disabled={going}>
        {going ? <><Spinner /> 로그인 화면으로 가는 중…</> : "NAS 계정으로 로그인"}
      </button>
      <p className="hint">접속이 안 되면 사무실에 '외부 CS 접속' 허용을 요청해 주세요.</p>
    </section>
  );
}

// ---- 목록 ----

function CaseRow({ row }) {
  return (
    <li>
      <a className="case-card" href={`#/case/${row.id}`}>
        <div className="case-card-top">
          <span className="case-co">{row.company_name || "고객사 없음"}</span>
          <StatusText label={row.status_label} />
        </div>
        {row.site_name && <div className="case-site">{row.site_name}</div>}
        <p className="case-card-symptom">{row.symptom_head || "증상 내용 없음"}</p>
        <div className="case-card-meta">
          <span className="case-no">{row.as_no}</span>
          <span>접수 {row.received_date}</span>
          {row.field_done_at && <DoneMark />}
        </div>
      </a>
    </li>
  );
}

function ListScreen({ q, setQ }) {
  const [text, setText] = useState(q);
  const [rows, setRows] = useState([]);
  const [st, setSt] = useState({ loading: true, error: "" });
  const reqId = useRef(0);

  const load = useCallback(async (query) => {
    const my = ++reqId.current;
    setSt({ loading: true, error: "" });
    try {
      const r = await api(`/cases?q=${encodeURIComponent(query)}`);
      if (my !== reqId.current) return;
      setRows(r.rows || []);
      setSt({ loading: false, error: "" });
    } catch (e) {
      if (my !== reqId.current) return;
      setSt({ loading: false, error: e.message });
    }
  }, []);

  useEffect(() => { load(q); }, [q, load]);

  // 치는 동안 잠깐 멈추면 바로 찾는다 (조회 단추를 누르지 않아도)
  useEffect(() => {
    if (text.trim() === q) return undefined;
    const t = setTimeout(() => setQ(text.trim()), 400);
    return () => clearTimeout(t);
  }, [text, q, setQ]);

  const submit = (e) => {
    e.preventDefault();
    if (text.trim() === q) load(q); else setQ(text.trim());
  };

  return (
    <section>
      <h1 className="page-title">진행 중인 CS</h1>
      <form className="search" role="search" onSubmit={submit}>
        <label htmlFor="q" className="sr-only">고객사 · 현장명 · A/S 번호로 찾기</label>
        <input id="q" type="search" value={text} onChange={(e) => setText(e.target.value)}
          placeholder="고객사 · 현장명 · A/S 번호" autoComplete="off" enterKeyHint="search" />
        <button type="submit" className="btn btn-secondary">조회</button>
      </form>
      {st.error && (
        <Banner kind="error" action={
          <button type="button" className="btn btn-secondary btn-sm" onClick={() => load(q)}>다시 시도</button>
        }>{st.error}</Banner>
      )}
      {st.loading && rows.length === 0 && <Loading text="목록을 불러오는 중…" />}
      {!st.loading && !st.error && rows.length === 0 && (
        <div className="card empty">
          <p className="empty-title">{q ? "찾는 건이 없습니다" : "진행 중인 CS 건이 없습니다"}</p>
          <p className="empty-text">{q ? "다른 말로 찾아 보세요." : "사무실이 구분을 CS 로 정한 진행 중인 건만 여기에 나옵니다."}</p>
        </div>
      )}
      {rows.length > 0 && (
        <>
          <p className="list-count">{rows.length}건{st.loading ? " · 새로 읽는 중…" : ""}</p>
          <ul className="case-list">
            {rows.map((r) => <CaseRow key={r.id} row={r} />)}
          </ul>
        </>
      )}
    </section>
  );
}

// ---- 상세: 사진 · 영상 ----

// 영상은 미리 받지 않는다(크다) — 누르면 그때 받아 재생 창을 연다
function VideoThumb({ photoId, index, caption, onOpen, onRemove, removing }) {
  const [st, setSt] = useState("idle"); // idle | loading | missing | error
  const live = useRef(true);
  useEffect(() => () => { live.current = false; }, []);
  const open = () => {
    if (st === "loading") return;
    setSt("loading");
    api(`/photos/${photoId}`, { blob: true }).then((b) => {
      if (!live.current) return;
      setSt("idle");
      onOpen(URL.createObjectURL(b), index, "video");
    }).catch((e) => {
      if (live.current) setSt(e.status === 404 ? "missing" : "error");
    });
  };
  return (
    <li className="thumb">
      <button type="button" className="thumb-open thumb-video-tile" onClick={open} aria-label={`영상 ${index + 1} 재생`}>
        {st === "loading" ? <Spinner /> : <span className="thumb-play" aria-hidden="true">▶</span>}
        <span className="thumb-video-text">
          {st === "missing" ? "영상 없음" : st === "error" ? "불러오지 못함 — 다시 누르기" : st === "loading" ? "불러오는 중…" : "영상 보기"}
        </span>
      </button>
      {caption && <span className="thumb-cap">{caption}</span>}
      {onRemove && (
        <button type="button" className="thumb-remove" disabled={removing} onClick={() => onRemove(photoId)}
          aria-label={`영상 ${index + 1} 지우기`}>지우기</button>
      )}
    </li>
  );
}

// 사진은 인증을 붙여 받아 blob 주소로 보여 준다 (<img src="/api/..."> 직접은 토큰이 안 붙는다)
function PhotoThumb({ photoId, index, caption, onOpen, onRemove, removing }) {
  const [st, setSt] = useState({ state: "loading", url: "" });
  useEffect(() => {
    let live = true;
    let made = "";
    api(`/photos/${photoId}`, { blob: true }).then((b) => {
      if (!live) return;
      made = URL.createObjectURL(b);
      setSt({ state: "ok", url: made });
    }).catch((e) => {
      if (live) setSt({ state: e.status === 404 ? "missing" : "error", url: "" });
    });
    return () => {
      live = false;
      if (made) URL.revokeObjectURL(made);
    };
  }, [photoId]);

  return (
    <li className="thumb">
      {st.state === "ok" ? (
        <button type="button" className="thumb-open" onClick={() => onOpen(st.url, index, "photo")}
          aria-label={`사진 ${index + 1} 크게 보기`}>
          <img src={st.url} alt="" />
        </button>
      ) : (
        <div className="thumb-empty">
          {st.state === "loading" ? <Spinner /> : st.state === "missing" ? "사진 없음" : "불러오지 못함"}
        </div>
      )}
      {caption && <span className="thumb-cap">{caption}</span>}
      {onRemove && (
        <button type="button" className="thumb-remove" disabled={removing} onClick={() => onRemove(photoId)}
          aria-label={`사진 ${index + 1} 지우기`}>지우기</button>
      )}
    </li>
  );
}

function PhotoViewer({ url, kind, onClose }) {
  const closeRef = useRef(null);
  useSheet(closeRef, onClose);
  return (
    <div className="viewer" role="dialog" aria-modal="true" aria-label={kind === "video" ? "영상 보기" : "사진 보기"}
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="viewer-bar">
        <span className="viewer-count">{kind === "video" ? "영상" : "사진"}</span>
        <button ref={closeRef} type="button" className="btn viewer-close" onClick={onClose}>닫기</button>
      </div>
      {kind === "video"
        ? <video className="viewer-img viewer-video" src={url} controls autoPlay playsInline />
        : <img className="viewer-img" src={url} alt="크게 본 사진" />}
    </div>
  );
}

function MediaGroup({ title, list, onOpen, onRemove, removing, empty }) {
  const nPhoto = list.filter((p) => !isVideoPhoto(p)).length;
  const nVideo = list.length - nPhoto;
  return (
    <div className="media-group">
      <h3 className="sub-title">{title} <span className="opt">(사진 {nPhoto}장 · 영상 {nVideo}개)</span></h3>
      {list.length === 0 ? <p className="muted small">{empty}</p> : (
        <ul className="thumbs">
          {list.map((p, i) => {
            const Thumb = isVideoPhoto(p) ? VideoThumb : PhotoThumb;
            const who = p.uploaded_by === "field" ? `현장 · ${p.uploaded_by_name || ""}` : p.uploaded_by === "customer" ? "" : (p.uploaded_by_name || "직원");
            return (
              <Thumb key={p.id} photoId={p.id} index={i} caption={who} onOpen={onOpen}
                onRemove={onRemove && p.mine ? onRemove : null} removing={removing} />
            );
          })}
        </ul>
      )}
    </div>
  );
}

// ---- 상세: 기록 ----

function LogEditForm({ log, kinds, busy, onSave, onCancel }) {
  const [f, setF] = useState({ log_date: log.log_date || todayLocal(), kind: log.kind || kinds[0].code, content: log.content || "" });
  const [error, setError] = useState("");
  const set = (k) => (e) => setF((x) => ({ ...x, [k]: e.target.value }));
  const submit = (e) => {
    e.preventDefault();
    if (!f.log_date) { setError("날짜를 넣어 주세요"); return; }
    if (!f.content.trim()) { setError("내용을 입력해 주세요"); return; }
    setError("");
    onSave(f);
  };
  const idp = `le-${log.id}`;
  return (
    <form className="log-edit" onSubmit={submit} noValidate>
      {error && <Banner kind="error">{error}</Banner>}
      <fieldset disabled={busy}>
        <div className="row-2">
          <div className="field">
            <label htmlFor={`${idp}-kind`}>종류</label>
            <select id={`${idp}-kind`} value={f.kind} onChange={set("kind")}>
              {kinds.map((k) => <option key={k.code} value={k.code}>{k.name}</option>)}
            </select>
          </div>
          <div className="field">
            <label htmlFor={`${idp}-date`}>날짜</label>
            <input id={`${idp}-date`} type="date" value={f.log_date} onChange={set("log_date")} required />
          </div>
        </div>
        <div className="field">
          <label htmlFor={`${idp}-content`}>내용</label>
          <textarea id={`${idp}-content`} value={f.content} onChange={set("content")} maxLength={CONTENT_MAX} rows={4} />
        </div>
        <div className="actions">
          <button type="submit" className="btn btn-primary">{busy ? <><Spinner /> 저장하는 중…</> : "저장"}</button>
          <button type="button" className="btn btn-secondary" onClick={onCancel}>취소</button>
        </div>
      </fieldset>
    </form>
  );
}

function LogList({ logs, kinds, editingId, busy, onEdit, onSave, onCancel }) {
  if (!logs.length) return <p className="muted small">아직 기록이 없습니다.</p>;
  return (
    <ol className="logs">
      {logs.map((l) => (
        <li key={l.id} className={"log" + (l.source === "field" ? " log-field" : "")}>
          <div className="log-head">
            <span className="log-date">{l.log_date}</span>
            {l.kind_name && <span className="log-kind">{l.kind_name}</span>}
            <span className="log-src">{l.source === "field" ? "현장" : "사무실"}</span>
            {l.created_by_name && <span className="log-who">{l.created_by_name}</span>}
            {l.mine && editingId !== l.id && (
              <button type="button" className="btn btn-secondary btn-xs log-edit-btn" disabled={busy} onClick={() => onEdit(l.id)}>고치기</button>
            )}
          </div>
          {editingId === l.id ? (
            <LogEditForm log={l} kinds={kinds} busy={busy} onSave={(f) => onSave(l.id, f)} onCancel={onCancel} />
          ) : (
            <>
              <p className="log-content multiline">{l.content}</p>
              {l.updated && <p className="log-upd">수정됨({fmtDateTime(l.updated.at)} · {l.updated.by_name})</p>}
            </>
          )}
        </li>
      ))}
    </ol>
  );
}

// ---- 상세: 현장 보고 올리기 ----
// 카톡 올리듯: 문구 고르기 · 글 · 사진 · 영상을 한 번에 → [올리기]. 글이 있으면 기록 먼저, 그다음 파일을 하나씩.
// 실패한 파일은 목록에 남아 [실패한 것 다시 올리기] 로 그것만 다시 보낸다.

function PendingThumb({ item, onRemove, disabled }) {
  return (
    <li className={"thumb pend" + (item.state === "fail" ? " pend-fail" : "")}>
      {item.kind === "photo" ? (
        <div className="thumb-open pend-img"><img src={item.preview} alt="" /></div>
      ) : (
        <div className="thumb-open thumb-video-tile">
          <span className="thumb-play" aria-hidden="true">▶</span>
          <span className="thumb-video-text">
            {item.trim ? `${fmtTime(item.trim.start)}~${fmtTime(item.trim.end)}` : item.duration ? fmtTime(item.duration) : "영상"}
          </span>
        </div>
      )}
      {item.state === "fail" && <span className="thumb-cap pend-err">올리지 못함</span>}
      <button type="button" className="thumb-remove" disabled={disabled} onClick={() => onRemove(item.key)}
        aria-label={`${item.kind === "video" ? "영상" : "사진"} 빼기`}>빼기</button>
    </li>
  );
}

function Composer({ c, kinds, phrases, onPosted, begin, end, locked, pendingRef }) {
  const [text, setText] = useState("");
  const [kind, setKind] = useState(kinds[0].code);
  const [date, setDate] = useState(todayLocal);
  const [items, setItems] = useState([]);
  const [msgs, setMsgs] = useState([]);
  const [phase, setPhase] = useState(""); // "" | prepare | log | upload
  const [up, setUp] = useState(null);
  const [showPhrases, setShowPhrases] = useState(false);
  const fileRef = useRef(null);
  const textRef = useRef(null);
  const itemsRef = useRef(items);
  itemsRef.current = items;

  // 화면을 떠나면 미리 보기 주소를 돌려준다
  useEffect(() => () => { itemsRef.current.forEach((it) => { if (it.preview) URL.revokeObjectURL(it.preview); }); }, []);

  const done = !!c.field_done_at;
  const busy = !!phase || locked;
  // 아직 안 올린 글 · 파일 수 — [작업 완료 보고] 전에 먼저 올리라고 알리는 데 쓴다
  pendingRef.current = (text.trim() ? 1 : 0) + (done ? 0 : items.length);
  const mine = (c.photos || []).filter((p) => p.uploaded_by === "field");
  const photoRoom = PHOTO_MAX - mine.filter((p) => !isVideoPhoto(p)).length - items.filter((x) => x.kind === "photo").length;
  const videoRoom = VIDEO_MAX - mine.filter(isVideoPhoto).length - items.filter((x) => x.kind === "video").length;
  const failed = items.filter((x) => x.state === "fail").length;

  // 화면 전체의 '하는 중'(CaseScreen begin/end)과 함께 잡는다 — 올리는 동안 지우기 · 완료 보고를 막는다
  const lock = (p) => {
    if (!begin("compose")) return false;
    setPhase(p);
    return true;
  };
  const unlock = () => { end(); setPhase(""); };

  const pickedPhrases = splitPhrases(text, phrases).picks;
  const onPhrases = (picks) => {
    setShowPhrases(false);
    const { extra } = splitPhrases(text, phrases);
    const next = composePhrases(picks, extra);
    setText(next);
    // 고른 뒤 바로 이어 쓰게 글 칸 끝으로
    setTimeout(() => {
      const t = textRef.current;
      if (t) { t.focus(); try { t.setSelectionRange(next.length, next.length); } catch (e) { /* 무시 */ } }
    }, 0);
  };
  const closePhrases = useCallback(() => setShowPhrases(false), []);

  const onPick = async (e) => {
    const files = Array.from(e.target.files || []);
    e.target.value = "";
    if (!files.length) return;
    if (!lock("prepare")) return;
    setMsgs([]);
    setUp({ label: "준비하는 중", current: 1, total: files.length, pct: null });
    const r = await prepareFiles(files, photoRoom, videoRoom, (n, m) => setUp({ label: "준비하는 중", current: n, total: m, pct: null }));
    setUp(null);
    setItems((list) => list.concat(r.items));
    setMsgs(r.notes);
    unlock();
  };

  const removeItem = (key) => {
    setItems((list) => list.filter((x) => {
      if (x.key !== key) return true;
      if (x.preview) URL.revokeObjectURL(x.preview);
      return false;
    }));
  };

  const submit = async () => {
    const content = text.trim();
    const todo = done ? [] : items.filter((x) => x.state !== "ok");
    if (!content && !todo.length) {
      setMsgs([{ kind: "warn", text: "올릴 글이나 사진 · 영상을 넣어 주세요" }]);
      return;
    }
    if (content.length > CONTENT_MAX) {
      setMsgs([{ kind: "warn", text: `글은 ${CONTENT_MAX.toLocaleString()}자까지 쓸 수 있습니다` }]);
      return;
    }
    if (!lock(content ? "log" : "upload")) return;
    setMsgs([]);
    const out = [];
    let changed = false;
    // 1) 글 → 기록 한 줄
    if (content) {
      try {
        await api(`/cases/${c.id}/logs`, { method: "POST", body: { content, kind, log_date: date || todayLocal() } });
        setText("");
        changed = true;
        out.push({ kind: "ok", text: "기록을 올렸습니다" });
      } catch (err) {
        setMsgs([{ kind: "error", text: `기록을 올리지 못했습니다 — ${err.message}` }]);
        unlock();
        return; // 글을 그대로 두고 멈춘다(파일은 아직 안 보냄)
      }
    }
    // 2) 파일을 하나씩
    if (todo.length) {
      setPhase("upload");
      let ok = 0;
      let lastErr = "";
      let closed = false;
      for (let i = 0; i < todo.length; i++) {
        const it = todo[i];
        const label = it.kind === "video" ? "영상 올리는 중" : "사진 올리는 중";
        setUp({ label, current: i + 1, total: todo.length, pct: null });
        try {
          await uploadMedia(c.id, it, i + 1, it.kind === "video" ? (pct) => setUp({ label, current: i + 1, total: todo.length, pct }) : null);
          ok += 1;
          changed = true;
          if (it.preview) URL.revokeObjectURL(it.preview);
          setItems((list) => list.filter((x) => x.key !== it.key));
        } catch (err) {
          if (err.status === 401) { end(); return; } // 로그인 화면으로 바뀐다
          lastErr = err.message;
          if (err.status === 409) { closed = true; break; } // 그사이 작업 완료 보고됨 — 나머지도 안 된다
          setItems((list) => list.map((x) => (x.key === it.key ? { ...x, state: "fail", error: err.message } : x)));
        }
      }
      setUp(null);
      if (ok) out.push({ kind: "ok", text: `사진 · 영상 ${ok}개를 올렸습니다` });
      if (closed) {
        // 남은 파일은 더 올릴 수 없으니 목록을 비우고, 건을 다시 읽어 '현장 완료 보고됨'으로 바꾼다
        setItems((list) => { list.forEach((x) => { if (x.preview) URL.revokeObjectURL(x.preview); }); return []; });
        out.push({ kind: "warn", text: `${todo.length - ok}개를 올리지 못했습니다 — ${lastErr}` });
        changed = true;
      } else if (ok < todo.length) out.push({ kind: "warn", text: `${todo.length - ok}개를 올리지 못했습니다 — ${lastErr || NET_MSG}. 아래 [실패한 것 다시 올리기]를 눌러 주세요` });
    }
    setMsgs(out);
    unlock();
    if (changed) onPosted();
  };

  const canSend = !busy && (text.trim() || (!done && items.length));
  return (
    <div className="card composer" id="report">
      <h2 className="section-title">현장 보고 올리기</h2>
      <Messages items={msgs} />
      <div className="field">
        <div className="field-top">
          <label htmlFor="r-text">내용</label>
          <button type="button" className="btn btn-secondary btn-sm" disabled={busy} onClick={() => setShowPhrases(true)}>
            예시에서 고르기{pickedPhrases.length ? ` (${pickedPhrases.length})` : ""}
          </button>
        </div>
        <textarea id="r-text" ref={textRef} value={text} onChange={(e) => setText(e.target.value)} disabled={busy}
          maxLength={CONTENT_MAX} rows={5} placeholder="현장에서 한 일 · 확인한 것을 적어 주세요" />
      </div>
      <div className="row-2">
        <div className="field">
          <label htmlFor="r-kind">종류</label>
          <select id="r-kind" value={kind} onChange={(e) => setKind(e.target.value)} disabled={busy}>
            {kinds.map((k) => <option key={k.code} value={k.code}>{k.name}</option>)}
          </select>
        </div>
        <div className="field">
          <label htmlFor="r-date">날짜</label>
          <input id="r-date" type="date" value={date} onChange={(e) => setDate(e.target.value)} disabled={busy} />
        </div>
      </div>

      {done ? (
        <p className="hint">작업 완료 보고를 한 건이라 사진 · 영상은 더 올릴 수 없습니다. 글 기록은 올릴 수 있습니다.</p>
      ) : (
        <div className="field">
          <span className="field-label">사진 · 영상 <span className="opt">(여러 개 고르기)</span></span>
          <CaptureTip />
          <label htmlFor="r-files" className="sr-only">사진 · 영상 파일 고르기</label>
          <input id="r-files" ref={fileRef} type="file" accept="image/*,video/*" multiple className="sr-only" tabIndex={-1} onChange={onPick} />
          <button type="button" className="btn btn-photo btn-block" disabled={busy || (photoRoom <= 0 && videoRoom <= 0)}
            onClick={() => fileRef.current && fileRef.current.click()}>
            <span className="btn-photo-mark" aria-hidden="true">＋</span> 사진 · 영상 고르기
          </button>
          {items.length > 0 && (
            <ul className="thumbs pend-list">
              {items.map((it) => <PendingThumb key={it.key} item={it} onRemove={removeItem} disabled={busy} />)}
            </ul>
          )}
        </div>
      )}

      {up && <UploadProgress up={up} />}
      <button type="button" className="btn btn-primary btn-lg btn-block" disabled={!canSend} onClick={submit}>
        {phase === "log" ? <><Spinner /> 기록 올리는 중…</>
          : phase === "upload" ? <><Spinner /> 올리는 중…</>
          : phase === "prepare" ? <><Spinner /> 준비하는 중…</>
          : !done && failed && !text.trim() && failed === items.length ? `실패한 것 다시 올리기 (${failed})`
          : !done && items.length ? `올리기 (사진 · 영상 ${items.length}개)` : "올리기"}
      </button>
      {showPhrases && <PhraseSheet phrases={phrases} selected={pickedPhrases} onDone={onPhrases} onClose={closePhrases} />}
    </div>
  );
}

// ---- 상세 ----

function CaseScreen({ id, kinds, phrases }) {
  const [c, setC] = useState(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [msgs, setMsgs] = useState([]);
  const [busy, setBusy] = useState(""); // remove | log | done
  const [editingId, setEditingId] = useState(null);
  const [askDone, setAskDone] = useState(false);
  const [doneError, setDoneError] = useState("");
  const [viewer, setViewer] = useState(null); // {url, kind}
  const busyRef = useRef(false);
  const pendingRef = useRef(0);

  const reload = useCallback(async (quiet) => {
    if (!quiet) setLoading(true);
    try {
      const r = await api(`/cases/${id}`);
      setC(r);
      setLoadError("");
    } catch (e) {
      if (quiet) setMsgs((m) => m.concat([{ kind: "error", text: e.message }]));
      else setLoadError(e.message);
    } finally {
      setLoading(false);
    }
  }, [id]);
  useEffect(() => { reload(false); }, [reload]);

  // 영상 창의 blob 주소는 창을 닫을 때 돌려준다 (사진 주소는 미리 보기 칸이 주인)
  const closeViewer = useCallback(() => setViewer((v) => {
    if (v && v.kind === "video") URL.revokeObjectURL(v.url);
    return null;
  }), []);
  const openViewer = useCallback((url, index, kind) => setViewer({ url, kind: kind || "photo" }), []);

  const begin = (what) => {
    if (busyRef.current) return false;
    busyRef.current = true;
    setBusy(what);
    return true;
  };
  const end = () => { busyRef.current = false; setBusy(""); };

  const removePhoto = async (pid) => {
    const target = (c.photos || []).find((p) => p.id === pid);
    const what = target && isVideoPhoto(target) ? "영상" : "사진";
    if (!window.confirm(`이 ${what}을 지울까요?`)) return;
    if (!begin("remove")) return;
    try {
      await api(`/cases/${id}/photos/${pid}`, { method: "DELETE" });
      closeViewer();
      setMsgs([{ kind: "ok", text: `${what}을 지웠습니다` }]);
    } catch (e) {
      setMsgs([{ kind: "error", text: e.message }]);
    }
    await reload(true);
    end();
  };

  const saveLog = async (logId, f) => {
    if (!begin("log")) return;
    try {
      await api(`/cases/${id}/logs/${logId}`, { method: "PUT", body: { log_date: f.log_date, kind: f.kind, content: f.content } });
      setEditingId(null);
      setMsgs([{ kind: "ok", text: "기록을 고쳤습니다" }]);
      await reload(true);
    } catch (e) {
      setMsgs([{ kind: "error", text: e.message }]);
    }
    end();
  };

  const closeDone = useCallback(() => setAskDone(false), []);
  const openDone = () => {
    // 고르기만 하고 [올리기]를 안 누른 글 · 사진이 있으면 먼저 올리게 한다(완료 보고 뒤에는 사진을 못 올린다)
    if (pendingRef.current > 0) {
      setMsgs([{ kind: "warn", text: "아직 올리지 않은 글 · 사진 · 영상이 있습니다. '현장 보고 올리기'의 [올리기]를 먼저 눌러 주세요" }]);
      window.scrollTo(0, 0);
      return;
    }
    setMsgs([]);
    setDoneError("");
    setAskDone(true);
  };
  const reportDone = async (note) => {
    if (!begin("done")) return;
    setDoneError("");
    try {
      const r = await api(`/cases/${id}/done`, { method: "POST", body: { note: note.trim() || null } });
      setC(r);
      setAskDone(false);
      setMsgs([{ kind: "ok", text: "작업 완료 보고를 올렸습니다" }]);
    } catch (e) {
      if (e.status === 409) { // 이미 보고됨 — 창을 닫고 건을 다시 읽는다
        setAskDone(false);
        setMsgs([{ kind: "error", text: e.message }]);
        reload(true);
      } else {
        setDoneError(e.message); // 창은 그대로(쓴 메모 유지), 문구는 창 안에
      }
    }
    end();
  };

  if (loading && !c) {
    return <section><a className="back" href="#/">← 목록</a><Loading text="건 내용을 불러오는 중…" /></section>;
  }
  if (!c) {
    return (
      <section>
        <a className="back" href="#/">← 목록</a>
        <Banner kind="error" action={<button type="button" className="btn btn-secondary btn-sm" onClick={() => reload(false)}>다시 시도</button>}>
          {loadError || NET_MSG}
        </Banner>
      </section>
    );
  }

  const photos = c.photos || [];
  const customerMedia = photos.filter((p) => p.uploaded_by === "customer");
  const staffMedia = photos.filter((p) => p.uploaded_by !== "customer");
  const done = !!c.field_done_at;
  const addr = [c.site_address, c.site_address_detail].filter((x) => x && String(x).trim()).join(" ");
  const part = [c.item_name, c.part_no].filter((x) => x && String(x).trim()).join(" / ");
  const anyBusy = !!busy;

  return (
    <section>
      <a className="back" href="#/">← 목록</a>
      <Messages items={msgs} />

      <div className="card case-head">
        <div className="case-head-top">
          <h1 className="case-head-no">{c.as_no}</h1>
          <StatusText label={c.status_label} />
        </div>
        <p className="case-head-co">{c.company_name || "고객사 없음"}{c.site_name ? ` · ${c.site_name}` : ""}</p>
        <p className="case-head-date">접수일 {c.received_date}</p>
        {done && (
          <p className="done-line" role="status">
            현장 완료 보고됨({fmtDateTime(c.field_done_at)}{c.field_done_by_name ? ` · ${c.field_done_by_name}` : ""})
          </p>
        )}
      </div>

      <div className="card">
        <h2 className="section-title">건 내용</h2>
        <dl className="info">
          <InfoRow label="고객사" value={c.company_name} />
          <InfoRow label="현장명" value={c.site_name} />
          <InfoRow label="주소">
            {c.site_address && String(c.site_address).trim() ? (
              <a className="link-act" href={`https://map.kakao.com/?q=${encodeURIComponent(c.site_address)}`} target="_blank" rel="noopener noreferrer">
                {addr} <span className="link-sub">지도</span>
              </a>
            ) : (addr || null)}
          </InfoRow>
          <InfoRow label="현장 연락처">{c.site_phone ? <TelLink phone={c.site_phone} /> : null}</InfoRow>
          <InfoRow label="접수자" value={c.reporter_name} />
          <InfoRow label="접수자 연락처">{c.reporter_phone ? <TelLink phone={c.reporter_phone} /> : null}</InfoRow>
          <InfoRow label="제품군" value={c.product_group_name} />
          <InfoRow label="모델명" value={c.model_text} />
          <InfoRow label="품명 / Part No" value={part} />
          <InfoRow label="수량" value={c.qty != null ? String(c.qty) : ""} />
          <InfoRow label="증상" value={c.symptom} multiline />
        </dl>
      </div>

      <div className="card">
        <h2 className="section-title">사진 · 영상</h2>
        <MediaGroup title="고객이 올린 것" list={customerMedia} onOpen={openViewer} empty="고객이 올린 사진 · 영상이 없습니다." />
        <MediaGroup title="직원 · 현장" list={staffMedia} onOpen={openViewer} empty="직원 · 현장 사진이 없습니다."
          onRemove={done ? null : removePhoto} removing={anyBusy} />
      </div>

      <div className="card">
        <h2 className="section-title">처리 기록 <span className="opt">({(c.logs || []).length}건)</span></h2>
        <LogList logs={c.logs || []} kinds={kinds} editingId={editingId} busy={anyBusy}
          onEdit={(lid) => { setMsgs([]); setEditingId(lid); }} onSave={saveLog} onCancel={() => setEditingId(null)} />
      </div>

      <Composer c={c} kinds={kinds} phrases={phrases} begin={begin} end={end} locked={anyBusy && busy !== "compose"}
        pendingRef={pendingRef} onPosted={() => reload(true)} />

      <div className="card done-card">
        <h2 className="section-title">작업 완료 보고</h2>
        {done ? (
          <p className="done-line">현장 완료 보고됨({fmtDateTime(c.field_done_at)}{c.field_done_by_name ? ` · ${c.field_done_by_name}` : ""})</p>
        ) : (
          <>
            <p className="hint">현장 작업을 다 마쳤으면 눌러 주세요. 사무실에 '현장 완료'로 알려집니다.</p>
            <button type="button" className="btn btn-primary btn-lg btn-block" disabled={anyBusy} onClick={openDone}>
              작업 완료 보고
            </button>
          </>
        )}
      </div>

      {askDone && <DoneSheet busy={busy === "done"} error={doneError} onSubmit={reportDone} onClose={closeDone} />}
      {viewer && <PhotoViewer url={viewer.url} kind={viewer.kind} onClose={closeViewer} />}
    </section>
  );
}

// ---- 전체 틀 ----

function Shell({ name, loggedIn, onLogout, children, mainRef }) {
  return (
    <div className="app">
      <header className="topbar">
        <div className="wrap topbar-in">
          <a className="brand" href="#/">
            <span className="brand-name"><span className="brand-kjc">KJC</span> CS 현장</span>
            {name && <span className="brand-company">{name}</span>}
          </a>
          {loggedIn && (
            <nav className="top-actions" aria-label="계정">
              <button type="button" className="top-link" onClick={onLogout}>로그아웃</button>
            </nav>
          )}
        </div>
      </header>
      <main id="main" className="wrap" tabIndex={-1} ref={mainRef}>{children}</main>
    </div>
  );
}

function App() {
  const [token, setToken] = useState(() => readStore(TOKEN_KEY));
  const [me, setMe] = useState(null);
  const [opts, setOpts] = useState({ kinds: DEFAULT_KINDS, phrases: [] });
  const [boot, setBoot] = useState({ loading: false, error: "" });
  const [notice, setNotice] = useState("");
  const [loginError, setLoginError] = useState(LOGIN_ERROR);
  const [q, setQ] = useState("");
  const route = useRoute();
  const mainRef = useRef(null);
  const firstRoute = useRef(true);

  const signOut = useCallback((msg) => {
    writeStore(TOKEN_KEY, null);
    setToken(null);
    setMe(null);
    setNotice(msg || "");
  }, []);

  useEffect(() => {
    authEvents.onLost = (detail) => signOut(detail || "다시 로그인해 주세요");
    return () => { authEvents.onLost = null; };
  }, [signOut]);

  const loadMe = useCallback(async () => {
    setBoot({ loading: true, error: "" });
    try {
      const m = await api("/me");
      setMe(m);
      setBoot({ loading: false, error: "" });
      // 기록 종류 · 예시 문구 — 못 읽어도 기본 종류로 쓸 수 있다
      api("/options").then((o) => {
        setOpts({
          kinds: o && Array.isArray(o.kinds) && o.kinds.length ? o.kinds : DEFAULT_KINDS,
          phrases: o && Array.isArray(o.phrases) ? o.phrases : [],
        });
      }).catch(() => { /* 기본값 그대로 */ });
    } catch (e) {
      setBoot({ loading: false, error: e.status === 401 ? "" : e.message });
    }
  }, []);

  useEffect(() => {
    if (token && !me) loadMe();
  }, [token]); // eslint-disable-line react-hooks/exhaustive-deps

  // 화면이 바뀌면 맨 위로, 화면 읽기 프로그램은 본문부터
  useEffect(() => {
    if (firstRoute.current) { firstRoute.current = false; return; }
    window.scrollTo(0, 0);
    if (mainRef.current) mainRef.current.focus({ preventScroll: true });
  }, [route.key]);

  const logout = () => {
    setLoginError("");
    signOut("로그아웃했습니다");
  };

  if (!token) {
    return (
      <Shell mainRef={mainRef}>
        <LoginScreen notice={notice} error={loginError} />
      </Shell>
    );
  }

  if (!me) {
    return (
      <Shell loggedIn onLogout={logout} mainRef={mainRef}>
        {boot.error ? (
          <Banner kind="error" action={<button type="button" className="btn btn-secondary btn-sm" onClick={loadMe}>다시 시도</button>}>
            {boot.error}
          </Banner>
        ) : <Loading />}
      </Shell>
    );
  }

  const screen = route.name === "case"
    ? <CaseScreen key={route.id} id={route.id} kinds={opts.kinds} phrases={opts.phrases} />
    : <ListScreen q={q} setQ={setQ} />;

  return (
    <Shell name={me.display_name} loggedIn onLogout={logout} mainRef={mainRef}>
      {screen}
    </Shell>
  );
}

ReactDOM.createRoot(document.getElementById("root")).render(<><App /><TrimHost /></>);
