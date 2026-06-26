function loadScript(url) {
  return new Promise((resolve, reject) => {
    if (document.querySelector('script[src="' + url + '"]')) return resolve();
    const s = document.createElement('script');
    s.src = url;
    s.async = true;
    s.onload = () => resolve();
    s.onerror = () => reject(new Error('Failed to load ' + url));
    document.head.appendChild(s);
  });
}

function initConsoleRedirect() {
  if (window.pywebview && window.pywebview.api && window.pywebview.api.log) {
    const originalLog = console.log;
    const originalError = console.error;
    const originalWarn = console.warn;

    console.log = function (...args) {
      originalLog.apply(console, args);
      try { window.pywebview.api.log("[INFO] " + args.map(a => typeof a === 'object' ? JSON.stringify(a) : a).join(" ")); } catch (e) { }
    };

    console.error = function (...args) {
      originalError.apply(console, args);
      try { window.pywebview.api.log("[ERROR] " + args.map(a => typeof a === 'object' ? JSON.stringify(a) : a).join(" ")); } catch (e) { }
    };

    console.warn = function (...args) {
      originalWarn.apply(console, args);
      try { window.pywebview.api.log("[WARN] " + args.map(a => typeof a === 'object' ? JSON.stringify(a) : a).join(" ")); } catch (e) { }
    };
  }
}

function maskToken(t) { return (!t) ? '—' : (t.length > 4 ? '••••' + t.slice(-4) : '••••'); }
function maskId(id) { return (!id) ? 'Unknown' : (id.length > 6 ? id.slice(0, 3) + '…' + id.slice(-2) : id); }

const isWebview = /WebView2/i.test(navigator.userAgent) ||
  window.location.hostname === "127.0.0.1" ||
  window.location.hostname === "localhost" ||
  !!(window.chrome && window.chrome.webview) ||
  !!(window.webkit && window.webkit.messageHandlers) ||
  !!window.pywebview;

const fallbackConfig = {
  title: "Error - ClickPlayer",
  error: "يرجى تشغيل الفيديو من خلال الرابط المخصص في متصفح المنصة.",
  student: { id: "Unknown student", token: "No token" },
  sources: []
};

let video = document.getElementById("player");
let audio = document.getElementById("audioTrack");
const loading = document.getElementById("loading");
const studentWatermark = document.getElementById("studentWatermark");
const seekLeft = document.getElementById("seekLeft");
const seekRight = document.getElementById("seekRight");
const shell = document.querySelector(".player-shell");

const hideLoading = () => loading.classList.add("is-hidden");
const showLoading = () => loading.classList.remove("is-hidden");

let player = null;
let hls = null;
let currentLoadedUrl = "";
let currentAudioUrl = "";
let isSwitchingQuality = false;
let hlsRetries = 0;
let loadingFallbackTimeout = null;
let bufferStallTimeout = null;
let currentConfig = null;

function isHls(url) {
  return /\.m3u8($|\?)/i.test(url || "");
}

// === تحسين نظام مزامنة الصوت ===
function syncAudio() {
  if (!audio.src) return;
  audio.playbackRate = video.playbackRate;
  audio.volume = video.volume;
  audio.muted = video.muted;
}

// Named handlers to allow clean binding and unbinding
let syncLoopInterval = null;
let bufferAheadTimeout = null;
let isForcingBuffer = false;

function startSyncLoop() {
  if (syncLoopInterval) clearInterval(syncLoopInterval);
  syncLoopInterval = setInterval(() => {
    if (!audio.src) return;
    if (isSwitchingQuality) return;

    const vReady = video.readyState >= 3;
    const aReady = audio.readyState >= 3;

    // 1. Keep audio time snapped to video time
    if (Math.abs(audio.currentTime - video.currentTime) > 0.25) {
      audio.currentTime = video.currentTime;
    }

    // 2. Determine if we are stalling
    const needsBuffering = (!vReady || !aReady);

    if (needsBuffering && !video.paused && !isForcingBuffer) {
      isForcingBuffer = true;
      video.pause();
      audio.pause();
      const plyrEl = document.querySelector('.plyr');
      if (plyrEl) plyrEl.classList.add('plyr--loading');
    }

    if (isForcingBuffer) {
      if (vReady && aReady) {
        if (!bufferAheadTimeout) {
          bufferAheadTimeout = setTimeout(() => {
            isForcingBuffer = false;
            bufferAheadTimeout = null;
            const plyrEl = document.querySelector('.plyr');
            if (plyrEl) plyrEl.classList.remove('plyr--loading');

            // Play both, but only if user actually intended to play
            // Since we forced pause, we assume they meant to play
            let playPromise = video.play();
            if (playPromise !== undefined) {
               playPromise.then(() => {
                 audio.play().catch(()=>{});
               }).catch(()=>{
                 // If video play was aborted or failed, ensure audio stays paused
                 audio.pause();
               });
            } else {
               audio.play().catch(()=>{});
            }
          }, 1500);
        }
      } else {
        if (bufferAheadTimeout) {
          clearTimeout(bufferAheadTimeout);
          bufferAheadTimeout = null;
        }
      }
    } else {
      // Normal playback synchronization
      if (!video.paused && audio.paused && aReady) {
        audio.play().catch(()=>{});
      } else if (video.paused && !audio.paused) {
        audio.pause();
      }
    }
  }, 100);
}

const handlePlay = () => {
  if (audio.src) {
    // Sync time before attempting to play to avoid audio starting from 0
    if (Math.abs(audio.currentTime - video.currentTime) > 0.25) {
      audio.currentTime = video.currentTime;
    }
    // Attempt play immediately to capture user gesture
    let playPromise = audio.play();
    if (playPromise !== undefined) {
      playPromise.catch((err) => {
        console.warn("Audio play blocked by gesture/autoplay policy:", err);
      });
    }
  }
};

const handlePause = () => {};
const handleWaiting = () => {};
const handleSeeking = () => {};
const handleSeeked = () => {};
const handlePlaying = () => {};
const handleRateChange = () => { syncAudio(); };
const handleVolumeChange = () => { syncAudio(); };
const handleTimeUpdate = () => { syncAudio(); };

function unbindAudioSync() {
  if (syncLoopInterval) {
    clearInterval(syncLoopInterval);
    syncLoopInterval = null;
  }
  if (!video) return;
  video.removeEventListener("play", handlePlay);
  video.removeEventListener("ratechange", handleRateChange);
  video.removeEventListener("volumechange", handleVolumeChange);
  video.removeEventListener("timeupdate", handleTimeUpdate);
}

function bindAudioSync() {
  unbindAudioSync();
  if (!video) return;
  startSyncLoop();
  video.addEventListener("play", handlePlay);
  video.addEventListener("ratechange", handleRateChange);
  video.addEventListener("volumechange", handleVolumeChange);
  video.addEventListener("timeupdate", handleTimeUpdate);
}

async function cleanupPlayer() {
  if (loadingFallbackTimeout) { clearTimeout(loadingFallbackTimeout); loadingFallbackTimeout = null; }
  if (bufferStallTimeout) { clearTimeout(bufferStallTimeout); bufferStallTimeout = null; }
  unbindAudioSync();
  if (hls) { try { hls.destroy(); } catch (e) { } hls = null; }
  if (player && typeof player.destroy === 'function') { try { player.destroy(); } catch (e) { } player = null; }
  currentLoadedUrl = "";
  currentAudioUrl = "";
  isSwitchingQuality = false;
  hlsRetries = 0;

  video.removeAttribute("src");
  try { video.load(); } catch (e) { }
  video.innerHTML = '';

  audio.pause();
  audio.removeAttribute("src");
  try { audio.load(); } catch (e) { }
}
// ===== QUALITY SWITCH =====
let _pendingSwitch = null;

async function setSource(source, keepTime = false, wasPlaying = true) {
  if (currentLoadedUrl && currentLoadedUrl === source.videoUrl) return;
  currentLoadedUrl = source.videoUrl;

  isSwitchingQuality = keepTime;
  const savedTime = keepTime ? video.currentTime : 0;

  // ألغي أي switch سابق لم يكتمل
  if (_pendingSwitch) {
    _pendingSwitch.cancelled = true;
    _pendingSwitch = null;
  }

  const switchCtx = { cancelled: false };
  _pendingSwitch = switchCtx;

  if (loadingFallbackTimeout) clearTimeout(loadingFallbackTimeout);

  // لو مش quality switch (أول تحميل) → نوري الـ loading فوراً
  // لو quality switch → نأخر الـ loading 400ms عشان لو الفيديو اتحمل بسرعة مش هنوريه أصلاً
  let loadingTimer = null;
  if (!keepTime) {
    showLoading();
  } else {
    loadingTimer = setTimeout(() => {
      if (!switchCtx.cancelled) showLoading();
    }, 400);
  }

  // ✅ HLS
  if (isHls(source.videoUrl)) {
    if (hls) { hls.destroy(); hls = null; }
    if (typeof Hls === 'undefined') {
      try { await loadScript('https://cdn.jsdelivr.net/npm/hls.js@1'); } catch (e) { }
    }
    if (window.Hls && Hls.isSupported()) {
      hls = new Hls({
        maxBufferLength: 10, maxMaxBufferLength: 30,
        startLevel: -1, enableWorker: true, lowLatencyMode: true
      });
      hls.on(Hls.Events.MANIFEST_PARSED, () => {
        if (switchCtx.cancelled) return;
        if (loadingTimer) clearTimeout(loadingTimer);
        isSwitchingQuality = false;
        if (keepTime) {
          video.currentTime = savedTime;
          if (audio.src) { try { audio.currentTime = savedTime; } catch (e) { } }
        }
        syncAudio(true);
        hideLoading();
        if (wasPlaying) {
          setTimeout(() => { video.play().catch(err => console.warn("Autoplay blocked:", err.message)); }, 50);
        }
      });
     hls.on(Hls.Events.ERROR, (event, data) => {
        if (!data || !data.fatal) return;
        
        if (data.type === Hls.ErrorTypes.NETWORK_ERROR) {
          if (hlsRetries < 3) {
            hlsRetries++;
            console.warn(`HLS Network Error, retrying... (${hlsRetries}/3)`);
            setTimeout(() => { try { hls.startLoad(); } catch (e) { } }, 1000 * hlsRetries);
          } else {
            // استنفاد مرات المحاولة، عرض واجهة الخطأ
            hideLoading();
            showErrorUI("انقطع الاتصال بالشبكة. يرجى التحقق من جودة الإنترنت وإعادة تشغيل التطبيق.");
          }
        } else if (data.type === Hls.ErrorTypes.MEDIA_ERROR) {
          console.warn("HLS Media Error, trying to recover...");
          try { hls.recoverMediaError(); } catch (e) { }
        } else {
          hideLoading();
          showErrorUI("حدث خطأ غير متوقع أثناء معالجة بيانات الفيديو. يرجى التواصل مع الدعم الفني.");
        }
      });
      hls.attachMedia(video);
      hls.loadSource(source.videoUrl);
    } else {
      video.src = source.videoUrl;
      video.addEventListener("canplay", () => {
        if (switchCtx.cancelled) return;
        if (loadingTimer) clearTimeout(loadingTimer);
        hideLoading();
        isSwitchingQuality = false;
        if (keepTime) video.currentTime = savedTime;
        if (wasPlaying) video.play().catch(() => {});
      }, { once: true });
      video.load();
    }
    return;
  }

  // ✅ MP4: تغيير مباشر — بدون preload video مخفي
  // الطريقة القديمة كانت بتعمل video element مخفي وتحمل الفيديو فيه أولاً
  // وده كان بيسبب: (1) تحميل مزدوج (2) انتظار 3-6 ثواني على نت بطيء (3) تعطل الزرار
  const audioNeedsLoad = source.audioUrl !== currentAudioUrl;
  if (audioNeedsLoad) {
    currentAudioUrl = source.audioUrl || "";
    audio.pause();
    if (source.audioUrl) {
      audio.src = source.audioUrl;
      audio.load();
    } else {
      audio.removeAttribute("src");
      audio.load();
    }
  } else {
    audio.pause();
  }

  // غيّر الـ source مباشرة
  video.src = source.videoUrl;
  video.load();

  const finishSwitch = () => {
    if (switchCtx.cancelled) return;
    if (loadingTimer) { clearTimeout(loadingTimer); loadingTimer = null; }

    isSwitchingQuality = false;
    _pendingSwitch = null;

    if (keepTime && savedTime > 0) {
      try { video.currentTime = savedTime; } catch (e) { }
    }

    // مزامنة الصوت
    if (audio.src) {
      try { audio.currentTime = video.currentTime; } catch (e) { }
    }
    syncAudio(true);
    hideLoading();

    if (wasPlaying) {
      video.play().catch(err => console.warn("Autoplay blocked:", err.message));
    }
  };

  // ننتظر loadeddata — ده أسرع event يقول إن الفيديو جاهز للتشغيل
  let finished = false;
  const onLoaded = () => {
    if (finished) return;
    finished = true;
    video.removeEventListener("loadeddata", onLoaded);
    finishSwitch();
  };
  video.addEventListener("loadeddata", onLoaded, { once: true });

  // Fallback: لو loadeddata ما جتش في ثانية ونص، نكمّل على طول
  setTimeout(() => {
    if (!finished) {
      finished = true;
      video.removeEventListener("loadeddata", onLoaded);
      finishSwitch();
    }
  }, 1500);
}
function closeApp() {
  try {
    if (window.pywebview && window.pywebview.api && window.pywebview.api.close_app) window.pywebview.api.close_app();
    else window.close();
  } catch (e) { window.close(); }
}

function resetContentContainers() {
  document.getElementById("iframeContainer").style.display = "none";
  document.getElementById("iframeContainer").innerHTML = "";
  document.getElementById("pdfContainer").style.display = "none";
  const pdfIframe = document.querySelector("#pdfContainer iframe");
  if (pdfIframe) pdfIframe.remove();
}
function showErrorUI(message) {
  document.getElementById("errorMessage").textContent = message;
  document.getElementById("errorContainer").style.display = "flex";
  
  // إيقاف الفيديو إن كان يعمل
  if (video) video.pause();
  if (audio) audio.pause();
}
async function configurePlayer(config) {
  currentConfig = config;
  await cleanupPlayer();

  video = document.getElementById("player");
  audio = document.getElementById("audioTrack");
  bindAudioSync();

  resetContentContainers();
  document.title = config.title || "ClickPlayer";

  if (config.error) {
    if (config.error === "يرجى تشغيل الفيديو من خلال الرابط المخصص في متصفح المنصة.") {
      return; // Keep landing page visible, no error box
    }
    document.getElementById("errorMessage").textContent = config.error;
    document.getElementById("errorContainer").style.display = "flex";
    document.getElementById("errorCloseBtn").textContent = "إغلاق التطبيق";
    return;
  }

  if (config.watermark) studentWatermark.textContent = config.watermark;
  else studentWatermark.textContent = `Student: ${maskId(config.student.id)} | Token: ${maskToken(config.student.token)}`;

  if (config.content_type === "iframe" && config.iframe_url) {
    const container = document.getElementById("iframeContainer");
    const iframe = document.createElement("iframe");
    iframe.src = config.iframe_url;
    iframe.allow = "autoplay; encrypted-media; fullscreen; picture-in-picture";
    iframe.allowFullscreen = true;
    container.appendChild(iframe);
    container.style.display = "block";
    hideLoading();
    return;
  }

  if (config.content_type === "pdf" && config.pdf_url) {
    const container = document.getElementById("pdfContainer");
    const iframe = document.createElement("iframe");
    iframe.src = config.pdf_url + "#toolbar=0&navpanes=0";
    container.appendChild(iframe);
    container.style.display = "flex";
    hideLoading();
    return;
  }

  if (!config.sources || config.sources.length === 0) {
    document.getElementById("errorMessage").textContent = "لم يتم العثور على مصادر فيديو صالحة للتشغيل.";
    document.getElementById("errorContainer").style.display = "flex";
    return;
  }

  if (typeof Plyr === 'undefined') {
    try { await loadScript('https://cdn.plyr.io/3.7.8/plyr.polyfilled.js'); } catch (e) { }
  }

  // إزالة جودة 0 وضبط 360 كافتراضي
  const rawQualities = config.sources.map(s => parseInt(s.label)).filter(q => !isNaN(q) && q > 0);
  const validQualities = isHls(config.sources[0].videoUrl)
    ? [1080, 720, 480, 360, 240]
    : Array.from(new Set(rawQualities)).sort((a, b) => b - a);

  let defaultQuality = 360;
  if (!validQualities.includes(360) && validQualities.length > 0) {
    defaultQuality = validQualities[validQualities.length - 1];
  }

  // تحديد المصدر المبدئي (360p إن وجد)
  let initialSource = config.sources[0];
  const targetSource = config.sources.find(s => s.label === `${defaultQuality}p`);
  if (targetSource) {
    initialSource = targetSource;
  }

  await setSource(initialSource);

  player = new Plyr(video, {
    clickToPlay: false,
    controls: ["play-large", "play", "progress", "current-time", "duration", "mute", "volume", "settings", "fullscreen"],
    settings: ["quality", "speed"],
    speed: { selected: 1, options: [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.25, 2.5, 2.75, 3] },
    fullscreen: { enabled: true, fallback: true, container: '.player-shell' },
    quality: {
      default: defaultQuality,
      options: validQualities,

      // forced: true عشان إحنا اللي بندير تغيير الجودة يدوياً عبر onChange
      forced: true,

      onChange: (newQuality) => {
        if (!newQuality || newQuality === 0) return;

        // HLS: تغيير الـ level مباشرةً
        if (isHls(config.sources[0].videoUrl) && hls) {
          let bestIndex = -1;
          let minDiff = Infinity;
          hls.levels.forEach((level, index) => {
            const diff = Math.abs(level.height - newQuality);
            if (diff < minDiff) { minDiff = diff; bestIndex = index; }
          });
          if (bestIndex !== -1) hls.currentLevel = bestIndex;
          return;
        }

        // MP4: بدّل الـ source مع الحفاظ على التايم
        const label = `${newQuality}p`;
        const selected = config.sources.find((s) => s.label === label);
        if (!selected || selected.videoUrl === currentLoadedUrl) return;
        const wasPlaying = !video.paused;
        setSource(selected, true, wasPlaying);
      }
    }
  });

  player.on('enterfullscreen', () => { try { if (window.pywebview && window.pywebview.api) window.pywebview.api.toggle_fullscreen(); } catch (e) { } });
  player.on('exitfullscreen', () => { try { if (window.pywebview && window.pywebview.api) window.pywebview.api.toggle_fullscreen(); } catch (e) { } });
}

// === Global Event Listeners and Audio Sync Initialization ===
function updateShellFullscreenClass() {
  const isFs = !!(document.fullscreenElement && document.fullscreenElement === shell) || !!(document.webkitFullscreenElement && document.webkitFullscreenElement === shell);
  if (isFs) shell.classList.add('is-fullscreen');
  else shell.classList.remove('is-fullscreen');
}
document.addEventListener('fullscreenchange', updateShellFullscreenClass);

function showSeekFeedback(element) {
  element.classList.add("show");
  setTimeout(() => element.classList.remove("show"), 600);
}

if (shell) {
  shell.addEventListener('dblclick', (e) => { e.preventDefault(); e.stopPropagation(); }, true);

  let clickCount = 0;
  let lastClickSide = null;
  let clickTimer = null;
  const CLICK_WINDOW = 400;

  shell.addEventListener("click", (e) => {
    if (e.target.closest('.plyr__controls') || e.target.closest('.plyr__menu') || e.target.closest('.plyr__captions') || e.target.closest('.plyr__control--overlaid') || e.target.closest('.brand') || e.target.closest('.student-watermark') || e.target.closest('.seek-feedback')) return;

    const rect = shell.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const percentage = x / rect.width;
    const side = percentage < 0.3 ? 'left' : (percentage > 0.7 ? 'right' : 'middle');

    if (side === 'left' || side === 'right') {
      if (lastClickSide === side) clickCount += 1;
      else { clickCount = 1; lastClickSide = side; }

      if (clickTimer) clearTimeout(clickTimer);

      clickTimer = setTimeout(() => { clickCount = 0; lastClickSide = null; clickTimer = null; }, CLICK_WINDOW);

      if (clickCount >= 2) {
        e.preventDefault(); e.stopPropagation();
        if (side === 'left') {
          video.currentTime = Math.max(0, video.currentTime - 10);
          showSeekFeedback(seekLeft);
        } else {
          video.currentTime = Math.min(video.duration || 0, video.currentTime + 10);
          showSeekFeedback(seekRight);
        }
        clickCount = 0; lastClickSide = null;
        if (clickTimer) { clearTimeout(clickTimer); clickTimer = null; }
      }
    }
  }, true);
}

bindAudioSync();

window.addEventListener("pywebviewready", async () => {
  initConsoleRedirect();
  try {
    const config = await window.pywebview.api.get_config();
    await configurePlayer(config);
  } catch (err) { alert("Error configuring player: " + err.message); }
});

window.addEventListener("DOMContentLoaded", async () => {
  if (isWebview) return;
  try { await configurePlayer(fallbackConfig); } catch (err) { }
});
// === نظام العلامة المائية المتحركة ===
function animateWatermark() {
  const watermark = document.getElementById("studentWatermark");
  if (!watermark || watermark.style.display === 'none') return;

  const shell = document.querySelector('.player-shell');
  if (!shell) return;

  const shellRect = shell.getBoundingClientRect();
  const wRect = watermark.getBoundingClientRect();

  // حساب أقصى حدود الشاشة لمنع العلامة من الخروج خارج الإطار
  // خصم 60 بيكسل من الأسفل لعدم تغطية شريط التحكم
  const maxX = Math.max(0, shellRect.width - wRect.width - 20);
  const maxY = Math.max(0, shellRect.height - wRect.height - 60); 

  // توليد موقع عشوائي جديد
  const randomX = Math.floor(Math.random() * maxX);
  const randomY = Math.floor(Math.random() * maxY);

  // تطبيق الموقع الجديد
  watermark.style.left = `${randomX}px`;
  watermark.style.top = `${randomY}px`;
}

// تشغيل دالة الحركة كل 4 ثواني
setInterval(animateWatermark, 4000);