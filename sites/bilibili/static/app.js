/* Bilibili Web interactive client: auth modal/session, search dropdown, keyframe player, danmaku, 三连, comments, dynamics, messages */
(function () {
  function fmtTime(sec) {
    const s = Math.max(0, Math.floor(sec || 0));
    const m = Math.floor(s / 60);
    const r = s % 60;
    const h = Math.floor(m / 60);
    const mm = m % 60;
    if (h > 0) return `${h}:${String(mm).padStart(2, '0')}:${String(r).padStart(2, '0')}`;
    return `${String(mm).padStart(2, '0')}:${String(r).padStart(2, '0')}`;
  }

  // ---------------- 1. Login / Register Modal & Logout ----------------
  const loginBackdrop = document.getElementById('login-modal-backdrop');
  const loginError = document.getElementById('login-error');
  const loginTabs = [...document.querySelectorAll('[data-login-tab]')];
  const loginPanels = [...document.querySelectorAll('[data-login-panel]')];

  function switchLoginTab(name) {
    loginTabs.forEach((t) => t.classList.toggle('active', t.dataset.loginTab === name));
    loginPanels.forEach((p) => { p.style.display = p.dataset.loginPanel === name ? 'block' : 'none'; });
    if (loginError) loginError.textContent = '';
  }
  function openLoginModal(tab = 'password') {
    if (!loginBackdrop) return;
    switchLoginTab(tab);
    loginBackdrop.classList.add('open');
  }
  function closeLoginModal() {
    if (loginBackdrop) loginBackdrop.classList.remove('open');
  }

  window.openBiliLogin = openLoginModal;
  document.querySelectorAll('[data-open-login]').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.preventDefault();
      openLoginModal(btn.dataset.openLogin || 'password');
    });
  });
  loginTabs.forEach((t) => t.addEventListener('click', () => switchLoginTab(t.dataset.loginTab)));
  document.querySelectorAll('[data-close-modal]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const target = btn.closest('.modal-backdrop');
      if (target) target.classList.remove('open');
    });
  });
  document.querySelectorAll('.modal-backdrop').forEach((bd) => {
    bd.addEventListener('click', (e) => { if (e.target === bd) bd.classList.remove('open'); });
  });

  const tripleSyncChan = typeof BroadcastChannel !== 'undefined' ? new BroadcastChannel('bili-triple-sync') : null;
  if (tripleSyncChan) {
    tripleSyncChan.onmessage = (ev) => {
      const d = ev.data || {};
      if (!d.source || d.source === 'web') return;
      if (d.action === 'reset' || d.action === 'auth_change') {
        window.location.reload();
        return;
      }
      if (window.__biliWebSync && window.__biliWebSync.onSync(d)) {
        return; // Handled live with zero page reload!
      }
      if (d.action === 'publish' || d.action === 'dynamic') {
        setTimeout(() => window.location.reload(), 500);
      }
    };
  }

  async function apiPost(url, payload = {}) {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Bili-Surface': 'web' },
      body: JSON.stringify({ ...payload, surface: 'web' }),
    });
    const data = await res.json().catch(() => ({ ok: false, error: '请求失败' }));
    if (res.status === 401 && data.auth_required) {
      openLoginModal('password');
    } else if (data && data.ok && tripleSyncChan && !url.includes('/progress')) {
      const bvidMatch = url.match(/\/video\/([^/]+)/);
      const bvid = bvidMatch ? decodeURIComponent(bvidMatch[1]) : (window.__biliWebSync?.bvid || null);
      let act = payload.action || url.split('/').pop();
      if (url.includes('/auth/')) act = 'auth_change';
      tripleSyncChan.postMessage({
        source: 'web',
        action: act,
        detail: payload.text ? `发送弹幕「${String(payload.text).slice(0, 14)}」` : (payload.content ? `发表评论「${String(payload.content).slice(0, 14)}」` : act),
        bvid,
        video: data.video || null,
        danmaku: data.danmaku || null,
        danmaku_count: data.danmaku_count,
        comment: data.comment || null,
        is_followed: data.is_followed,
        follower_count: data.follower_count,
        coins_left: data.coins_left,
        ts: Date.now(),
      });
    }
    return { status: res.status, data };
  }

  // Password Login
  const pwForm = document.getElementById('login-password-form');
  if (pwForm) {
    pwForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const account = pwForm.querySelector('input[name="account"]').value.trim();
      const password = pwForm.querySelector('input[name="password"]').value;
      const { data } = await apiPost('/api/auth/login', { mode: 'password', account, password });
      if (data.ok) {
        closeLoginModal();
        window.location.reload();
      } else if (loginError) {
        loginError.textContent = data.error || '登录失败';
      }
    });
  }

  // SMS Login
  const smsSendBtn = document.getElementById('sms-send-btn');
  const smsForm = document.getElementById('login-sms-form');
  if (smsSendBtn && smsForm) {
    smsSendBtn.addEventListener('click', async () => {
      const phone = smsForm.querySelector('input[name="phone"]').value.trim();
      const { data } = await apiPost('/api/auth/send-code', { phone });
      if (data.ok) {
        smsSendBtn.textContent = '已发送';
        if (loginError) { loginError.style.color = '#00aeec'; loginError.textContent = data.message; }
      } else if (loginError) {
        loginError.style.color = '#f85a54';
        loginError.textContent = data.error || '发送失败';
      }
    });
    smsForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const phone = smsForm.querySelector('input[name="phone"]').value.trim();
      const code = smsForm.querySelector('input[name="code"]').value.trim();
      const { data } = await apiPost('/api/auth/login', { mode: 'sms', phone, code });
      if (data.ok) {
        closeLoginModal();
        window.location.reload();
      } else if (loginError) {
        loginError.style.color = '#f85a54';
        loginError.textContent = data.error || '验证失败';
      }
    });
  }

  // Register New Account
  const regForm = document.getElementById('login-register-form');
  if (regForm) {
    regForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const username = regForm.querySelector('input[name="username"]').value.trim();
      const uname = regForm.querySelector('input[name="uname"]').value.trim();
      const password = regForm.querySelector('input[name="password"]').value;
      const { data } = await apiPost('/api/auth/register', { username, uname, password });
      if (data.ok) {
        closeLoginModal();
        window.location.reload();
      } else if (loginError) {
        loginError.style.color = '#f85a54';
        loginError.textContent = data.error || '注册失败';
      }
    });
  }

  // Logout
  document.querySelectorAll('[data-logout-btn]').forEach((btn) => {
    btn.addEventListener('click', async (e) => {
      e.preventDefault();
      await apiPost('/api/auth/logout');
      window.location.reload();
    });
  });

  // ---------------- 2. Search Bar Hot-Search Dropdown ----------------
  const searchWrap = document.getElementById('bili-search-wrap');
  if (searchWrap) {
    const sInput = searchWrap.querySelector('input[name="q"]');
    if (sInput) {
      sInput.addEventListener('focus', () => searchWrap.classList.add('open'));
    }
    document.addEventListener('click', (e) => {
      if (!searchWrap.contains(e.target)) searchWrap.classList.remove('open');
    });
    const clearHistBtn = document.getElementById('clear-search-hist-btn');
    if (clearHistBtn) {
      clearHistBtn.addEventListener('click', async () => {
        const { data } = await apiPost('/api/search/history/clear');
        if (data.ok) {
          const box = document.getElementById('sd-hist-section');
          if (box) box.remove();
        }
      });
    }
  }

  // ---------------- 3. Homepage Carousel & Card Hover Preview + Watch Later ----------------
  const carousel = document.getElementById('bili-carousel');
  if (carousel) {
    const slides = [...carousel.querySelectorAll('.bili-slide')];
    const dots = [...carousel.querySelectorAll('.bili-dot')];
    let idx = 0;
    function show(n) {
      if (!slides.length) return;
      idx = (n + slides.length) % slides.length;
      slides.forEach((s, i) => s.classList.toggle('active', i === idx));
      dots.forEach((d, i) => d.classList.toggle('active', i === idx));
    }
    dots.forEach((d, i) => d.addEventListener('click', () => show(i)));
    const prev = carousel.querySelector('[data-carousel-prev]');
    const next = carousel.querySelector('[data-carousel-next]');
    if (prev) prev.addEventListener('click', () => show(idx - 1));
    if (next) next.addEventListener('click', () => show(idx + 1));
  }

  document.querySelectorAll('[data-preview-frames]').forEach((card) => {
    let frames = [];
    try { frames = JSON.parse(card.getAttribute('data-preview-frames') || '[]'); } catch (_) {}
    const img = card.querySelector('.bili-thumb-wrap img, .pop-thumb img');
    if (!img || frames.length < 2) return;
    const origSrc = img.getAttribute('src');
    let timer = null;
    let frameIdx = 0;
    card.addEventListener('mouseenter', () => {
      frameIdx = 0;
      timer = setInterval(() => {
        frameIdx = (frameIdx + 1) % frames.length;
        img.src = frames[frameIdx];
      }, 700);
    });
    card.addEventListener('mouseleave', () => {
      if (timer) clearInterval(timer);
      timer = null;
      img.src = origSrc;
    });
  });

  document.querySelectorAll('[data-card-wl]').forEach((btn) => {
    btn.addEventListener('click', async (e) => {
      e.preventDefault();
      e.stopPropagation();
      const bvid = btn.dataset.cardWl;
      const { data } = await apiPost(`/api/video/${encodeURIComponent(bvid)}/action`, { action: 'watch_later' });
      if (data.ok) {
        const active = Boolean(data.video.is_watch_later);
        btn.classList.toggle('active', active);
      }
    });
  });

  // Follow user buttons on /space and /search
  document.querySelectorAll('[data-follow-uid]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const uid = btn.dataset.followUid;
      const { data } = await apiPost(`/api/users/${encodeURIComponent(uid)}/follow`);
      if (data.ok) {
        btn.classList.toggle('active', Boolean(data.is_followed));
        btn.textContent = data.is_followed ? '已关注' : '+ 关注';
        const fcEl = document.getElementById('space-follower-count');
        if (fcEl && data.follower_count !== undefined) fcEl.textContent = String(data.follower_count);
      }
    });
  });

  // ---------------- 4. Video Watch Page Player, Danmaku, 三连, Modals & Comments ----------------
  const playerRoot = document.getElementById('bili-player');
  if (playerRoot) {
    const bvid = playerRoot.dataset.bvid;
    let duration = Math.max(10, Number(playerRoot.dataset.duration || 60));
    const origDuration = duration;
    const frames = JSON.parse(document.getElementById('frames-data').textContent || '[]');
    let danmakuList = JSON.parse(document.getElementById('danmaku-data').textContent || '[]');

    const stage = document.getElementById('player-stage');
    const rawVideoEl = document.getElementById('player-video');
    const canPlayMp4 = Boolean(rawVideoEl && rawVideoEl.dataset.src && rawVideoEl.canPlayType && rawVideoEl.canPlayType('video/mp4; codecs="avc1.42E01E"'));
    const videoEl = canPlayMp4 ? rawVideoEl : null;
    const frameImg = document.getElementById('player-frame-img');
    if (rawVideoEl && !canPlayMp4) {
      rawVideoEl.style.display = 'none';
      if (frameImg) frameImg.style.display = 'block';
    }
    function ensureWebVideoLoaded() {
      if (videoEl && !videoEl.getAttribute('src') && videoEl.dataset.src) {
        videoEl.setAttribute('src', videoEl.dataset.src);
      }
    }
    const centerBtn = document.getElementById('player-center-btn');
    const playBtn = document.getElementById('player-play-btn');
    const scrubber = document.getElementById('player-scrubber');
    const scrubPreview = document.getElementById('scrub-preview');
    const scrubPreviewImg = document.getElementById('scrub-preview-img');
    const scrubPreviewTime = document.getElementById('scrub-preview-time');
    const timeLabel = document.getElementById('player-time-label');
    const qualityBtn = document.getElementById('player-quality-btn');
    const speedBtn = document.getElementById('player-speed-btn');
    const muteBtn = document.getElementById('player-mute-btn');
    const dmToggle = document.getElementById('player-dm-toggle');
    const dmLayer = document.getElementById('danmaku-layer');

    let currentSec = Math.min(duration, Math.max(0, Number(playerRoot.dataset.resumeSec || 0)));
    let playing = false;
    let speed = 1;
    let danmakuEnabled = true;
    let tickTimer = null;
    let firedDanmaku = new Set();

    function mappedDmSec(rawSec) {
      const s = Number(rawSec || 0);
      if (!videoEl || duration <= 0 || origDuration <= duration + 2) return s;
      const hasEarly = danmakuList.some((d) => Number(d.time_sec || 0) <= duration);
      if (hasEarly) return s;
      return Math.min(duration - 1, Math.floor((s / Math.max(1, origDuration)) * duration));
    }

    function frameIndexFor(sec) {
      if (!frames.length) return -1;
      let best = 0;
      for (let i = 0; i < frames.length; i += 1) {
        if (frames[i].time_sec <= sec) best = i;
        else break;
      }
      return best;
    }

    function spawnDanmaku(item) {
      if (!danmakuEnabled || !dmLayer) return;
      const el = document.createElement('div');
      el.className = 'dm-item';
      el.textContent = item.text;
      el.style.color = item.color || '#ffffff';
      if (item.mode === 'top' || item.mode === 'bottom') {
        el.style.left = '50%';
        el.style.transform = 'translateX(-50%)';
        if (item.mode === 'bottom') el.style.bottom = '16px';
        else el.style.top = '14px';
        dmLayer.appendChild(el);
        setTimeout(() => el.remove(), 4000 / speed);
        return;
      }
      const lane = Math.floor(Math.random() * 6);
      el.style.top = `${14 + lane * 30}px`;
      el.style.left = '100%';
      dmLayer.appendChild(el);
      const width = stage.clientWidth || 800;
      const travel = width + el.offsetWidth + 80;
      const anim = el.animate(
        [{ transform: 'translateX(0px)' }, { transform: `translateX(-${travel}px)` }],
        { duration: Math.max(4500, 7500 / speed), easing: 'linear' }
      );
      anim.onfinish = () => el.remove();
    }

    function updateScrubFill(sec) {
      const pct = duration > 0 ? Math.max(0, Math.min(100, (sec / duration) * 100)) : 0;
      scrubber.style.setProperty('--pct', `${pct.toFixed(2)}%`);
    }

    function renderAt(sec, { triggerDanmaku = false, useFrame = true, seekVideo = false } = {}) {
      currentSec = Math.max(0, Math.min(duration, Math.floor(sec)));
      scrubber.value = String(currentSec);
      updateScrubFill(currentSec);
      timeLabel.textContent = `${fmtTime(currentSec)} / ${fmtTime(duration)}`;
      if (videoEl) {
        if (seekVideo && Number.isFinite(videoEl.duration) && videoEl.duration > 0) {
          videoEl.currentTime = Math.min(videoEl.duration - 0.1, Math.max(0, currentSec));
        }
      } else if (useFrame) {
        const fIdx = frameIndexFor(currentSec);
        if (fIdx >= 0 && frames[fIdx] && frameImg.getAttribute('src') !== frames[fIdx].src) {
          frameImg.src = frames[fIdx].src;
        }
      }
      if (triggerDanmaku) {
        for (const dm of danmakuList) {
          const dmAt = mappedDmSec(dm.time_sec);
          const key = `${dm.id}:${dmAt}`;
          if (!firedDanmaku.has(key) && Math.abs(dmAt - currentSec) <= 2) {
            firedDanmaku.add(key);
            spawnDanmaku(dm);
          }
        }
      }
    }

    function persistProgress() {
      fetch(`/api/video/${encodeURIComponent(bvid)}/progress`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Bili-Surface': 'web' },
        body: JSON.stringify({ time_sec: currentSec, surface: 'web' }),
      }).catch(() => {});
      if (tripleSyncChan) {
        tripleSyncChan.postMessage({ source: 'web', action: 'progress', detail: `播放进度 ${fmtTime(currentSec)}`, bvid, time_sec: currentSec, ts: Date.now() });
      }
    }

    const PLAY_SVG = '<svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor"><path d="M7.5 4.86a1 1 0 0 1 1.52-.85l10.8 6.64a1 1 0 0 1 0 1.7l-10.8 6.64a1 1 0 0 1-1.52-.85V4.86z"/></svg>';
    const PAUSE_SVG = '<svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="4.5" width="4.2" height="15" rx="1.4"/><rect x="13.8" y="4.5" width="4.2" height="15" rx="1.4"/></svg>';

    function syncPlayUi(isPlaying) {
      playing = isPlaying;
      stage.classList.toggle('playing', playing);
      playBtn.innerHTML = playing ? PAUSE_SVG : PLAY_SVG;
      centerBtn.innerHTML = playing ? PAUSE_SVG : PLAY_SVG;
    }

    function setPlaying(nextState) {
      if (videoEl) {
        if (nextState) {
          ensureWebVideoLoaded();
          if (Number.isFinite(videoEl.duration) && videoEl.currentTime >= videoEl.duration - 0.3) {
            videoEl.currentTime = 0;
            firedDanmaku.clear();
          }
          videoEl.playbackRate = speed;
          const p = videoEl.play();
          if (p && typeof p.catch === 'function') {
            p.catch(() => {
              videoEl.muted = true;
              videoEl.play().catch(() => {});
            });
          }
          syncPlayUi(true);
        } else {
          videoEl.pause();
          syncPlayUi(false);
          persistProgress();
        }
        return;
      }
      syncPlayUi(nextState);
      if (tickTimer) { clearInterval(tickTimer); tickTimer = null; }
      if (playing) {
        renderAt(currentSec, { triggerDanmaku: true, useFrame: true });
        tickTimer = setInterval(() => {
          if (currentSec + 1 >= duration) {
            renderAt(duration, { triggerDanmaku: true, useFrame: true });
            setPlaying(false);
            persistProgress();
            return;
          }
          renderAt(currentSec + 1, { triggerDanmaku: true, useFrame: true });
        }, Math.max(250, Math.round(1000 / speed)));
      } else {
        persistProgress();
      }
    }

    if (videoEl) {
      videoEl.addEventListener('loadedmetadata', () => {
        if (Number.isFinite(videoEl.duration) && videoEl.duration > 1) {
          duration = Math.max(1, Math.floor(videoEl.duration));
          scrubber.max = String(duration);
          if (currentSec >= duration - 3) currentSec = 0;
          if (currentSec > 0) videoEl.currentTime = currentSec;
          renderAt(currentSec, { triggerDanmaku: false, useFrame: false });
        }
      });
      videoEl.addEventListener('timeupdate', () => {
        if (Number.isFinite(videoEl.currentTime)) {
          renderAt(videoEl.currentTime, { triggerDanmaku: true, useFrame: false });
        }
      });
      videoEl.addEventListener('play', () => syncPlayUi(true));
      videoEl.addEventListener('pause', () => syncPlayUi(false));
      videoEl.addEventListener('ended', () => {
        syncPlayUi(false);
        persistProgress();
      });
    }
    if (muteBtn && videoEl) {
      muteBtn.addEventListener('click', () => {
        videoEl.muted = !videoEl.muted;
        muteBtn.style.opacity = videoEl.muted ? '0.45' : '1';
      });
    }

    const controlsBar = document.getElementById('player-controls-bar');
    if (controlsBar) controlsBar.addEventListener('click', (e) => e.stopPropagation());
    playBtn.addEventListener('click', (e) => { e.stopPropagation(); setPlaying(!playing); });
    centerBtn.addEventListener('click', (e) => { e.stopPropagation(); setPlaying(!playing); });
    stage.addEventListener('click', () => setPlaying(!playing));
    const wideBtn = document.getElementById('player-wide-btn');
    const watchLayout = document.getElementById('watch-layout');
    if (wideBtn && watchLayout) {
      wideBtn.addEventListener('click', () => watchLayout.classList.toggle('widescreen'));
    }
    const fullBtn = document.getElementById('player-full-btn');
    if (fullBtn && stage) {
      fullBtn.addEventListener('click', () => {
        if (!document.fullscreenElement) stage.requestFullscreen?.().catch(() => {});
        else document.exitFullscreen?.().catch(() => {});
      });
    }
    const dmCollapseBtn = document.getElementById('dm-collapse-btn');
    const dmSidePanel = document.getElementById('dm-side-panel');
    if (dmCollapseBtn && dmSidePanel) {
      dmCollapseBtn.addEventListener('click', () => {
        const open = dmSidePanel.classList.toggle('expanded');
        dmCollapseBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
      });
    }
    scrubber.addEventListener('input', () => {
      firedDanmaku.clear();
      renderAt(Number(scrubber.value), { triggerDanmaku: true, seekVideo: true });
    });
    scrubber.addEventListener('change', persistProgress);
    if (scrubPreview && scrubPreviewImg && scrubPreviewTime) {
      scrubber.addEventListener('mousemove', (e) => {
        const rect = scrubber.getBoundingClientRect();
        if (rect.width <= 0) return;
        const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
        const hoverSec = Math.round(ratio * duration);
        const fIdx = frameIndexFor(hoverSec);
        if (fIdx >= 0 && frames[fIdx]) scrubPreviewImg.src = frames[fIdx].src;
        scrubPreviewTime.textContent = fmtTime(hoverSec);
        const clampedPx = Math.max(84, Math.min(rect.width - 84, ratio * rect.width));
        scrubPreview.style.left = `${clampedPx}px`;
        scrubPreview.classList.add('visible');
      });
      scrubber.addEventListener('mouseleave', () => scrubPreview.classList.remove('visible'));
    }
    // Custom floating Quality & Speed menus (replaces native <select>)
    document.querySelectorAll('[data-quality]').forEach((opt) => {
      opt.addEventListener('click', () => {
        const val = opt.dataset.quality;
        if (qualityBtn) qualityBtn.textContent = val;
        opt.closest('.p-float-menu')?.querySelectorAll('[data-quality]').forEach((o) => o.classList.toggle('active', o === opt));
      });
    });
    document.querySelectorAll('[data-speed]').forEach((opt) => {
      opt.addEventListener('click', () => {
        speed = Number(opt.dataset.speed || 1);
        if (speedBtn) speedBtn.textContent = speed === 1 ? '倍速' : `${speed}x`;
        opt.closest('.p-float-menu')?.querySelectorAll('[data-speed]').forEach((o) => o.classList.toggle('active', o === opt));
        if (videoEl) videoEl.playbackRate = speed;
        else if (playing) setPlaying(true);
      });
    });

    // Danmaku color popover
    const dmSettingWrap = document.getElementById('dm-setting-wrap');
    const dmSettingBtn = document.getElementById('dm-setting-btn');
    const dmColorInput = document.getElementById('dm-color-input');
    if (dmSettingWrap && dmSettingBtn) {
      dmSettingBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        dmSettingWrap.classList.toggle('open');
      });
      document.addEventListener('click', (e) => {
        if (!dmSettingWrap.contains(e.target)) dmSettingWrap.classList.remove('open');
      });
      dmSettingWrap.querySelectorAll('[data-dm-color]').forEach((sw) => {
        sw.addEventListener('click', () => {
          if (dmColorInput) dmColorInput.value = sw.dataset.dmColor || '#ffffff';
          dmSettingWrap.querySelectorAll('[data-dm-color]').forEach((b) => b.classList.toggle('active', b === sw));
          dmSettingWrap.classList.remove('open');
        });
      });
    }

    dmToggle.addEventListener('click', () => {
      danmakuEnabled = !danmakuEnabled;
      dmToggle.classList.toggle('active', danmakuEnabled);
      if (!danmakuEnabled) dmLayer.innerHTML = '';
    });
    document.querySelectorAll('.dm-row[data-time-sec]').forEach((row) => {
      row.addEventListener('click', () => {
        firedDanmaku.clear();
        renderAt(mappedDmSec(row.dataset.timeSec || 0), { triggerDanmaku: true, useFrame: true, seekVideo: true });
      });
    });
    // Initial render keeps crisp HD cover poster until play/scrub begins
    renderAt(currentSec, { triggerDanmaku: false, useFrame: false });

    // Send Danmaku
    const dmForm = document.getElementById('danmaku-form');
    const dmListBox = document.getElementById('dm-table-wrap');
    if (dmForm) {
      dmForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const input = dmForm.querySelector('input[name="text"]');
        const colorEl = dmForm.querySelector('[name="color"]');
        const color = colorEl ? colorEl.value : '#ffffff';
        const text = (input.value || '').trim();
        if (!text) return;
        const { data } = await apiPost(`/api/video/${encodeURIComponent(bvid)}/danmaku`, { text, color, time_sec: currentSec });
        if (data.ok) {
          input.value = '';
          danmakuList.push(data.danmaku);
          spawnDanmaku(data.danmaku);
          const cntEl = document.getElementById('dm-count-label');
          if (cntEl) {
            const sp = cntEl.querySelector('span');
            if (sp) sp.textContent = fmtCount(data.danmaku_count);
            else cntEl.textContent = fmtCount(data.danmaku_count);
          }
          if (dmListBox) {
            const row = document.createElement('div');
            row.className = 'dm-row';
            row.dataset.timeSec = String(data.danmaku.time_sec);
            row.innerHTML = `<span class="t">${fmtTime(data.danmaku.time_sec)}</span><span class="txt"></span>`;
            row.querySelector('.txt').textContent = data.danmaku.text;
            row.addEventListener('click', () => renderAt(data.danmaku.time_sec, { triggerDanmaku: true, useFrame: true }));
            dmListBox.prepend(row);
          }
        }
      });
    }

    // 三连 Actions + Coin Modal + Favorite Folder Modal
    const toastEl = document.getElementById('action-toast');
    function showToast(msg) {
      if (!toastEl) return;
      toastEl.textContent = msg;
      setTimeout(() => { if (toastEl.textContent === msg) toastEl.textContent = ''; }, 2800);
    }
    function fmtCount(n) {
      const v = Number(n || 0);
      if (v >= 100000000) return `${(v / 100000000).toFixed(1)}亿`;
      if (v >= 10000) return `${(v / 10000).toFixed(1)}万`;
      return String(v);
    }
    function syncVideoStats(data) {
      const v = data.video;
      if (!v) return;
      const syncBtn = (act, active, countText) => {
        const el = document.querySelector(`[data-video-action="${act}"]`);
        if (!el) return;
        el.classList.toggle('active', Boolean(active));
        const span = el.querySelector('.cnt');
        if (span && countText !== undefined) span.textContent = fmtCount(countText);
      };
      syncBtn('like', v.is_liked, v.likes);
      syncBtn('coin', Number(v.coin_count) > 0, v.coins);
      syncBtn('favorite', v.is_favorited, v.favorites);
      syncBtn('watch_later', v.is_watch_later);
      syncBtn('share', false, v.shares);
      const fBtn = document.querySelector('[data-video-action="follow"]');
      if (fBtn && data.is_followed !== undefined) {
        fBtn.classList.toggle('active', Boolean(data.is_followed));
        const suffix = fBtn.dataset.followerFmt ? ` ${fBtn.dataset.followerFmt}` : '';
        fBtn.textContent = data.is_followed ? `已关注${suffix}` : `+ 关注${suffix}`;
      }
      const coinEl = document.getElementById('pop-coin-count');
      if (coinEl && data.coins_left !== undefined) coinEl.textContent = String(data.coins_left);
    }

    // Zero-Reload Cross-Surface Sync Handler for Web Video Player!
    window.__biliWebSync = {
      bvid,
      onSync(d) {
        if (d.bvid && d.bvid !== bvid) return false;
        const srcLabel = d.source === 'desktop' ? '桌面客户端' : d.source === 'mobile' ? '手机 App' : '其他端';
        if (d.action === 'danmaku' && d.danmaku) {
          danmakuList.push(d.danmaku);
          spawnDanmaku(d.danmaku);
          const cntEl = document.getElementById('dm-count-label');
          if (cntEl && d.danmaku_count !== undefined) {
            const sp = cntEl.querySelector('span');
            if (sp) sp.textContent = fmtCount(d.danmaku_count);
            else cntEl.textContent = fmtCount(d.danmaku_count);
          }
          if (dmListBox) {
            const row = document.createElement('div');
            row.className = 'dm-row';
            row.dataset.timeSec = String(d.danmaku.time_sec || 0);
            row.innerHTML = `<span class="t">${fmtTime(d.danmaku.time_sec || 0)}</span><span class="txt"></span>`;
            row.querySelector('.txt').textContent = d.danmaku.text;
            row.querySelector('.txt').style.color = d.danmaku.color || '';
            row.addEventListener('click', () => renderAt(d.danmaku.time_sec || 0, { triggerDanmaku: true, useFrame: true }));
            dmListBox.prepend(row);
          }
          showToast(`实时弹幕 ← ${srcLabel}：${d.danmaku.text}`);
          return true;
        }
        if (d.video) {
          syncVideoStats({ video: d.video, is_followed: d.is_followed, coins_left: d.coins_left });
          showToast(`无刷新同步 ← ${srcLabel}：${d.detail || d.action}`);
          return true;
        }
        if (d.action === 'follow' && d.is_followed !== undefined) {
          syncVideoStats({ video: {}, is_followed: d.is_followed });
          showToast(`无刷新同步 ← ${srcLabel}：${d.detail || '关注状态更新'}`);
          return true;
        }
        if (d.action === 'comment' && d.comment && commentList) {
          const c = d.comment;
          if (!commentList.querySelector(`[data-comment-id="${c.id}"]`)) {
            const item = document.createElement('article');
            item.className = 'comment-item';
            item.dataset.commentId = String(c.id);
            item.innerHTML = `<img class="comment-avatar" src="${c.author_avatar || '/static/avatars/user_alt.jpg'}" alt=""><div class="comment-main"><div class="comment-author"></div><p class="comment-body"></p><div class="comment-foot"><span>${c.created_str || '刚刚'}</span><button type="button" class="comment-action-btn" data-comment-like="${c.id}"><svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M9.5 21H5a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h4.5v11zm2 0V9.7l3.1-5.8A1.7 1.7 0 0 1 17.7 5l-.8 4H20a2 2 0 0 1 1.95 2.45l-1.5 7A2.4 2.4 0 0 1 18.1 21H11.5z"/></svg> <span class="cnt">${c.likes || 0}</span></button></div></div>`;
            item.querySelector('.comment-author').textContent = c.author || '用户';
            item.querySelector('.comment-body').textContent = c.content || '';
            item.querySelector('[data-comment-like]')?.addEventListener('click', handleCommentLike);
            commentList.prepend(item);
            const totalEl = document.getElementById('comment-total');
            if (totalEl) totalEl.textContent = String(Number(totalEl.textContent || 0) + 1);
          }
          showToast(`实时评论 ← ${srcLabel}：${(c.content || '').slice(0, 14)}`);
          return true;
        }
        if (d.action === 'offline_cache') {
          showToast(`无刷新同步 ← ${srcLabel}：${d.detail || '离线缓存已更新'}`);
          return true;
        }
        if (d.action === 'progress' && d.time_sec !== undefined && window.BiliShowHandoff && stage) {
          window.BiliShowHandoff(stage, srcLabel, Number(d.time_sec), (jumpSec) => {
            firedDanmaku.clear();
            renderAt(jumpSec, { triggerDanmaku: true, useFrame: true, seekVideo: true });
            showToast(`已从 ${srcLabel} 接力续播 ${fmtTime(jumpSec)}`);
          });
          return true;
        }
        return false;
      },
    };

    document.querySelectorAll('[data-video-action]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const action = btn.dataset.videoAction;
        if (action === 'coin' && document.getElementById('coin-modal-backdrop')) {
          // If logged out, trigger auth check first
          const { data: me } = await fetch('/api/auth/me').then((r) => r.json()).then((d) => ({ data: d }));
          if (!me.logged_in) { openLoginModal('password'); return; }
          document.getElementById('coin-modal-backdrop').classList.add('open');
          return;
        }
        const { data } = await apiPost(`/api/video/${encodeURIComponent(bvid)}/action`, { action });
        if (!data.ok) { if (!data.auth_required) showToast(data.error || '操作失败'); return; }
        syncVideoStats(data);
        const v = data.video;
        const labels = {
          like: v.is_liked ? '点赞成功' : '已取消点赞',
          favorite: v.is_favorited ? '已加入默认收藏夹' : '已取消收藏',
          watch_later: v.is_watch_later ? '已加入稍后再看' : '已移出稍后再看',
          share: '链接已复制',
          follow: data.is_followed ? '关注成功' : '已取消关注',
        };
        showToast(labels[action] || '操作成功');
      });
    });

    // Description expand/collapse & right-side utility feedback
    const descToggle = document.getElementById('desc-toggle-btn');
    const descText = document.getElementById('watch-desc-text');
    if (descToggle && descText) {
      descToggle.addEventListener('click', () => {
        const clamped = descText.classList.toggle('clamped');
        descToggle.textContent = clamped ? '展开更多' : '收起';
      });
    }
    const complaintBtn = document.getElementById('video-complaint-btn');
    if (complaintBtn) complaintBtn.addEventListener('click', () => showToast('已收到稿件反馈'));
    const noteBtn = document.getElementById('video-note-btn');
    if (noteBtn) noteBtn.addEventListener('click', () => showToast('笔记时间戳 ' + fmtTime(currentSec) + ' 已记录'));
    document.querySelectorAll('[data-comment-dislike]').forEach((b) => {
      b.addEventListener('click', () => b.classList.toggle('active'));
    });

    // Coin Modal Confirmation
    let selectedCoins = 1;
    document.querySelectorAll('[data-coin-amount]').forEach((opt) => {
      opt.addEventListener('click', () => {
        selectedCoins = Number(opt.dataset.coinAmount || 1);
        document.querySelectorAll('[data-coin-amount]').forEach((o) => o.classList.toggle('selected', o === opt));
      });
    });
    const confirmCoinBtn = document.getElementById('confirm-coin-btn');
    if (confirmCoinBtn) {
      confirmCoinBtn.addEventListener('click', async () => {
        const { data } = await apiPost(`/api/video/${encodeURIComponent(bvid)}/action`, { action: 'coin', amount: selectedCoins });
        document.getElementById('coin-modal-backdrop').classList.remove('open');
        if (!data.ok) { if (!data.auth_required) showToast(data.error || '投币失败'); return; }
        syncVideoStats(data);
        showToast(data.already_coined ? '本视频已达到投币上限' : `投币 ${selectedCoins} 枚成功`);
      });
    }

    // Comments: Post, Reply, Like, Delete
    const commentForm = document.getElementById('comment-form');
    const commentList = document.getElementById('comment-list');
    if (commentForm && commentList) {
      commentForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const ta = commentForm.querySelector('textarea[name="content"]');
        const content = (ta.value || '').trim();
        if (!content) return;
        const { data } = await apiPost(`/api/video/${encodeURIComponent(bvid)}/comments`, { content });
        if (data.ok) {
          ta.value = '';
          const c = data.comment;
          const item = document.createElement('article');
          item.className = 'comment-item';
          item.dataset.commentId = String(c.id);
          item.innerHTML = `<img class="comment-avatar" src="${c.author_avatar}" alt=""><div class="comment-main"><div class="comment-author"></div><p class="comment-body"></p><div class="comment-foot"><span>${c.created_str}</span><button type="button" class="comment-action-btn" data-comment-like="${c.id}"><svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M9.5 21H5a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h4.5v11zm2 0V9.7l3.1-5.8A1.7 1.7 0 0 1 17.7 5l-.8 4H20a2 2 0 0 1 1.95 2.45l-1.5 7A2.4 2.4 0 0 1 18.1 21H11.5z"/></svg> <span class="cnt">0</span></button><button type="button" class="comment-action-btn" data-comment-delete="${c.id}">删除</button></div></div>`;
          item.querySelector('.comment-author').textContent = c.author;
          item.querySelector('.comment-body').textContent = c.content;
          item.querySelector('[data-comment-like]').addEventListener('click', handleCommentLike);
          item.querySelector('[data-comment-delete]').addEventListener('click', handleCommentDelete);
          commentList.prepend(item);
          const totalEl = document.getElementById('comment-total');
          if (totalEl) totalEl.textContent = String(Number(totalEl.textContent || 0) + 1);
        }
      });
    }

    async function handleCommentLike(e) {
      const btn = e.currentTarget;
      const cid = btn.dataset.commentLike;
      const { data } = await apiPost(`/api/comments/${encodeURIComponent(cid)}/like`);
      if (data.ok) {
        btn.classList.toggle('active', Boolean(data.comment.is_liked));
        btn.querySelector('.cnt').textContent = String(data.comment.likes);
      }
    }
    async function handleCommentDelete(e) {
      const btn = e.currentTarget;
      const cid = btn.dataset.commentDelete;
      const { data } = await apiPost(`/api/comments/${encodeURIComponent(cid)}/delete`);
      if (data.ok) {
        const item = btn.closest('.comment-item');
        if (item) item.remove();
      }
    }
    document.querySelectorAll('[data-comment-like]').forEach((b) => b.addEventListener('click', handleCommentLike));
    document.querySelectorAll('[data-comment-delete]').forEach((b) => b.addEventListener('click', handleCommentDelete));
    document.querySelectorAll('[data-reply-toggle]').forEach((b) => {
      b.addEventListener('click', () => {
        const box = document.getElementById(`reply-box-${b.dataset.replyToggle}`);
        if (box) box.classList.toggle('open');
      });
    });
    document.querySelectorAll('[data-reply-submit]').forEach((b) => {
      b.addEventListener('click', async () => {
        const pid = b.dataset.replySubmit;
        const box = document.getElementById(`reply-box-${pid}`);
        const inp = box ? box.querySelector('input') : null;
        const content = inp ? inp.value.trim() : '';
        if (!content) return;
        const { data } = await apiPost(`/api/video/${encodeURIComponent(bvid)}/comments`, { content, parent_id: Number(pid) });
        if (data.ok) window.location.reload();
      });
    });
  }

  // ---------------- 5. Dynamics, Messages, Favorites, History, Profile, Creator ----------------
  const dynForm = document.getElementById('dynamic-post-form');
  if (dynForm) {
    dynForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const ta = dynForm.querySelector('textarea[name="content"]');
      const content = (ta.value || '').trim();
      if (!content) return;
      const { data } = await apiPost('/api/dynamics', { content });
      if (data.ok) window.location.reload();
    });
  }
  document.querySelectorAll('[data-dyn-like]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const { data } = await apiPost(`/api/dynamics/${encodeURIComponent(btn.dataset.dynLike)}/like`);
      if (data.ok) {
        btn.classList.toggle('active', Boolean(data.is_liked));
        btn.querySelector('.cnt').textContent = String(data.likes);
      }
    });
  });

  const chatForm = document.getElementById('chat-send-form');
  if (chatForm) {
    chatForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const toUid = Number(chatForm.querySelector('select[name="to_uid"]').value);
      const input = chatForm.querySelector('input[name="content"]');
      const content = (input.value || '').trim();
      if (!content) return;
      const { data } = await apiPost('/api/messages/send', { to_uid: toUid, content });
      if (data.ok) window.location.reload();
    });
  }

  const folderForm = document.getElementById('new-folder-form');
  if (folderForm) {
    folderForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const name = folderForm.querySelector('input[name="name"]').value.trim();
      if (!name) return;
      const { data } = await apiPost('/api/favorites/folders', { name });
      if (data.ok) window.location.reload();
    });
  }

  const clearHistoryBtn = document.getElementById('clear-history-btn');
  if (clearHistoryBtn) {
    clearHistoryBtn.addEventListener('click', async () => {
      const { data } = await apiPost('/api/history/clear');
      if (data.ok) window.location.reload();
    });
  }
  document.querySelectorAll('[data-remove-history]').forEach((btn) => {
    btn.addEventListener('click', async (e) => {
      e.preventDefault();
      const { data } = await apiPost('/api/history/clear', { bvid: btn.dataset.removeHistory });
      if (data.ok) window.location.reload();
    });
  });

  const profileForm = document.getElementById('profile-edit-form');
  if (profileForm) {
    profileForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const uname = profileForm.querySelector('input[name="uname"]').value.trim();
      const bio = profileForm.querySelector('input[name="bio"]').value.trim();
      const { data } = await apiPost('/api/user/profile', { uname, bio });
      if (data.ok) window.location.reload();
    });
  }

    const creatorForm = document.getElementById('creator-publish-form');
  if (creatorForm) {
    creatorForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const title = creatorForm.querySelector('input[name="title"]').value.trim();
      const channel = creatorForm.querySelector('select[name="channel"]').value;
      const cover = creatorForm.querySelector('select[name="cover"]').value;
      const description = creatorForm.querySelector('textarea[name="description"]').value.trim();
      const { data } = await apiPost('/api/creator/publish', { title, channel, cover, description });
      if (data.ok && data.url) window.location.href = data.url;
    });
  }

  // ---------------- 6. Search More-Filter Drawer & Back-to-top ----------------
  const moreFilterBtn = document.getElementById('search-more-filter-btn');
  const moreFilterPanel = document.getElementById('search-more-panel');
  if (moreFilterBtn && moreFilterPanel) {
    moreFilterBtn.addEventListener('click', () => {
      const open = moreFilterPanel.classList.toggle('open');
      moreFilterBtn.classList.toggle('open', open);
    });
  }

  const backTopBtn = document.getElementById('bili-back-top');
  if (backTopBtn) {
    const syncBackTop = () => backTopBtn.classList.toggle('visible', window.scrollY > 320);
    window.addEventListener('scroll', syncBackTop, { passive: true });
    syncBackTop();
    backTopBtn.addEventListener('click', () => window.scrollTo({ top: 0, behavior: 'smooth' }));
  }
})();
