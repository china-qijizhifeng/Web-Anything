/* Bilibili macOS Desktop Client JS — Zero-Reload Live Danmaku Sync, Quality/Color Controls, Keyboard Shortcuts & Dark/Light Theme */
(() => {
  const SURFACE = 'desktop';
  const syncChan = typeof BroadcastChannel !== 'undefined' ? new BroadcastChannel('bili-triple-sync') : null;
  let livePlayerApi = null;

  function initTheme() {
    const params = new URLSearchParams(location.search);
    const forced = params.get('theme');
    const saved = forced || localStorage.getItem('bili_desktop_theme') || 'light';
    if (saved === 'dark') document.documentElement.setAttribute('data-theme', 'dark');
    else document.documentElement.removeAttribute('data-theme');
    updateThemeIcon();
  }

  function updateThemeIcon() {
    const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
    document.querySelectorAll('[data-theme-toggle]').forEach((btn) => {
      btn.setAttribute('title', isDark ? '切换浅色模式' : '切换深色模式');
      btn.classList.toggle('active', isDark);
    });
  }

  function toggleTheme() {
    const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
    const next = isDark ? 'light' : 'dark';
    if (next === 'dark') document.documentElement.setAttribute('data-theme', 'dark');
    else document.documentElement.removeAttribute('data-theme');
    localStorage.setItem('bili_desktop_theme', next);
    updateThemeIcon();
    showToast(next === 'dark' ? '已切换至深色模式' : '已切换至浅色模式');
  }

  function showToast(msg) {
    let el = document.getElementById('d-toast');
    if (!el) {
      el = document.createElement('div');
      el.id = 'd-toast';
      el.className = 'd-toast';
      document.body.appendChild(el);
    }
    el.textContent = msg;
    el.classList.add('show');
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.remove('show'), 2200);
  }

  function broadcastSync(action, detail, bvid = null, extra = {}) {
    if (syncChan) {
      syncChan.postMessage({ source: SURFACE, action, detail, bvid, ...extra, ts: Date.now() });
    }
  }

  async function postJSON(url, body = {}) {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Bili-Surface': SURFACE },
      body: JSON.stringify({ ...body, surface: SURFACE }),
    });
    const data = await res.json().catch(() => ({}));
    return { status: res.status, data };
  }

  function fmtCount(n) {
    const num = Number(n || 0);
    if (num >= 100000000) return (num / 100000000).toFixed(1) + '亿';
    if (num >= 10000) return (num / 10000).toFixed(1) + '万';
    return String(num);
  }

  function fmtTime(sec) {
    const s = Math.max(0, Math.floor(sec || 0));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`;
  }

  function updateActionButtonsInPlace(bvid, v) {
    if (!bvid || !v) return false;
    let touched = false;
    const setBtn = (actName, isOn, count) => {
      document.querySelectorAll(`[data-d-action="${actName}"][data-bvid="${bvid}"]`).forEach((b) => {
        touched = true;
        b.classList.toggle('active', Boolean(isOn));
        const lbl = b.querySelector('[data-cnt]');
        if (lbl && count !== undefined) lbl.textContent = fmtCount(count);
      });
    };
    if (v.likes !== undefined) setBtn('like', v.is_liked, v.likes);
    if (v.coins !== undefined) setBtn('coin', (v.coin_count || 0) > 0, v.coins);
    if (v.favorites !== undefined) setBtn('favorite', v.is_favorited, v.favorites);
    if (v.shares !== undefined) setBtn('share', false, v.shares);
    if (v.is_watch_later !== undefined) {
      document.querySelectorAll(`[data-d-wl="${bvid}"]`).forEach((b) => {
        touched = true;
        b.classList.toggle('active', Boolean(v.is_watch_later));
      });
    }
    return touched;
  }

  function prependDesktopComment(c) {
    const list = document.getElementById('d-cmt-list');
    if (!list || !c) return false;
    if (c.id && list.querySelector(`[data-d-cmt-like="${c.id}"]`)) return true;
    const node = document.createElement('div');
    node.className = 'd-cmt-item bili-live-flash';
    node.innerHTML = `<img src="${c.author_avatar || '/static/avatars/user_alt.jpg'}" alt="">
      <div class="d-cmt-body">
        <div class="d-cmt-author"></div>
        <div class="d-cmt-text"></div>
        <div class="d-cmt-foot"><span>${c.created_str || '刚刚'}</span><button type="button" data-d-cmt-like="${c.id || 0}">👍 <span>${c.likes || 0}</span></button></div>
      </div>`;
    node.querySelector('.d-cmt-author').textContent = c.author || '用户';
    node.querySelector('.d-cmt-text').textContent = c.content || '';
    list.prepend(node);
    const tabCnt = document.getElementById('d-cmt-tab-cnt');
    if (tabCnt) tabCnt.textContent = String(Number(tabCnt.textContent || 0) + 1);
    return true;
  }

  // Zero-Reload BroadcastChannel Listener
  if (syncChan) {
    syncChan.onmessage = (ev) => {
      const d = ev.data || {};
      if (!d.source || d.source === SURFACE) return;
      if (d.action === 'reset' || d.action === 'auth_change') {
        location.reload();
        return;
      }
      const srcName = d.source === 'mobile' ? '手机 App' : 'Web 网页端';

      // 1. Live Danmaku Sync -> fly immediately & prepend to Desktop Danmaku Drawer!
      if (d.action === 'danmaku' && d.danmaku && livePlayerApi && livePlayerApi.bvid === d.bvid) {
        livePlayerApi.receiveDanmaku(d.danmaku, d.danmaku_count);
        showToast(`实时弹幕 ← ${srcName}：${d.danmaku.text}`);
        return;
      }
      // 2. Live Action Buttons Sync (like / coin / favorite / share / triple / watch_later)
      if (d.video && d.bvid && updateActionButtonsInPlace(d.bvid, d.video)) {
        showToast(`无刷新同步 ← ${srcName}：${d.detail || d.action}`);
        return;
      }
      // 3. Live Offline Cache Toggle Sync
      if (d.action === 'offline_cache' && d.bvid && d.is_cached !== undefined) {
        const btns = document.querySelectorAll(`[data-d-cache="${d.bvid}"]`);
        if (btns.length) {
          btns.forEach((btn) => {
            btn.classList.toggle('active', Boolean(d.is_cached));
            const lbl = btn.querySelector('[data-cnt]');
            if (lbl) lbl.textContent = d.is_cached ? '已缓存' : '缓存';
          });
          showToast(`无刷新同步 ← ${srcName}：${d.is_cached ? '已离线缓存' : '已取消缓存'}`);
          return;
        }
      }
      // 4. Live Follow Toggle Sync
      if (d.action === 'follow' && d.is_followed !== undefined) {
        const fBtns = document.querySelectorAll('[data-d-follow]');
        if (fBtns.length) {
          fBtns.forEach((btn) => {
            btn.classList.toggle('following', Boolean(d.is_followed));
            btn.textContent = d.is_followed ? '已关注' : '+ 关注';
          });
          const fc = document.getElementById('d-up-fans');
          if (fc && d.follower_count !== undefined) fc.textContent = `${fmtCount(d.follower_count)}粉丝`;
          showToast(`无刷新同步 ← ${srcName}：${d.is_followed ? '已关注 UP 主' : '已取消关注'}`);
          return;
        }
      }
      // 5. Live Comment Sync
      if (d.action === 'comment' && d.comment && livePlayerApi && livePlayerApi.bvid === d.bvid) {
        prependDesktopComment(d.comment);
        showToast(`实时评论 ← ${srcName}：${(d.comment.content || '').slice(0, 14)}`);
        return;
      }
      // 6. Cross-Surface Playback Progress Handoff Pill!
      if (d.action === 'progress' && d.time_sec !== undefined && livePlayerApi && livePlayerApi.bvid === d.bvid) {
        livePlayerApi.showHandoff(srcName, Number(d.time_sec));
        return;
      }

      if (d.action) {
        showToast(`已同步来自 ${srcName}：${d.detail || d.action}`);
        if (d.action === 'publish' || d.action === 'dynamic') {
          setTimeout(() => location.reload(), 500);
        }
      }
    };
  }

  document.addEventListener('DOMContentLoaded', () => {
    initTheme();

    document.querySelectorAll('[data-theme-toggle]').forEach((btn) => btn.addEventListener('click', toggleTheme));

    // Clear Desktop Search History
    const clearHistBtn = document.getElementById('d-clear-search-hist');
    if (clearHistBtn) {
      clearHistBtn.addEventListener('click', async (e) => {
        e.preventDefault();
        e.stopPropagation();
        const { data } = await postJSON('/api/search/history/clear');
        if (data.ok) {
          document.getElementById('d-sd-hist-wrap')?.remove();
          showToast('已清空搜索历史');
        }
      });
    }

    // Account popover toggle
    const avBtn = document.getElementById('d-avatar-btn');
    const pop = document.getElementById('d-user-pop');
    if (avBtn && pop) {
      avBtn.addEventListener('click', (e) => { e.stopPropagation(); pop.classList.toggle('open'); });
      document.addEventListener('click', (e) => { if (!pop.contains(e.target) && e.target !== avBtn) pop.classList.remove('open'); });
    }

    // Quick account switch
    document.querySelectorAll('[data-switch-account]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const account = btn.dataset.switchAccount;
        const { data } = await postJSON('/api/auth/login', { mode: 'password', account, password: 'bili2026' });
        if (data.ok) {
          broadcastSync('auth_change', `切换账号为 ${data.user?.uname || account}`);
          location.reload();
        } else {
          showToast(data.error || '切换失败');
        }
      });
    });

    document.querySelectorAll('[data-d-logout]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        await postJSON('/api/auth/logout');
        broadcastSync('auth_change', '退出登录');
        location.reload();
      });
    });

    // Hover frame cycling on cards
    document.querySelectorAll('.d-card[data-preview-frames]').forEach((card) => {
      const img = card.querySelector('.d-thumb img');
      if (!img) return;
      let frames = [];
      try { frames = JSON.parse(card.dataset.previewFrames || '[]'); } catch (_) {}
      if (frames.length <= 1) return;
      const orig = img.getAttribute('src');
      let timer = null, idx = 0;
      card.addEventListener('mouseenter', () => {
        clearInterval(timer);
        idx = 1;
        timer = setInterval(() => { img.src = frames[idx % frames.length]; idx += 1; }, 650);
      });
      card.addEventListener('mouseleave', () => { clearInterval(timer); img.src = orig; });
    });

    // Card Watch-Later toggle
    document.querySelectorAll('[data-d-wl]').forEach((btn) => {
      btn.addEventListener('click', async (e) => {
        e.preventDefault();
        e.stopPropagation();
        const bvid = btn.dataset.dWl;
        const { data } = await postJSON(`/api/video/${bvid}/action`, { action: 'watch_later' });
        if (data.ok) {
          const active = Boolean(data.video?.is_watch_later);
          btn.classList.toggle('active', active);
          showToast(active ? '已加入稍后再看' : '已移出稍后再看');
          broadcastSync('watch_later', active ? `稍后再看 ${bvid}` : `取消稍后再看 ${bvid}`, bvid, { video: data.video });
        } else {
          showToast(data.error || '请先登录');
        }
      });
    });

    // Player / Selected Video Action Buttons (like, coin, favorite, share, triple)
    document.querySelectorAll('[data-d-action]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const bvid = btn.dataset.bvid;
        const action = btn.dataset.dAction;
        const { data } = await postJSON(`/api/video/${bvid}/action`, { action });
        if (!data.ok) { showToast(data.error || '请先登录'); return; }
        const v = data.video || {};
        updateActionButtonsInPlace(bvid, v);
        const labelMap = {
          like: v.is_liked ? '点赞成功' : '已取消点赞',
          coin: data.already_coined ? '已经投过 2 枚硬币啦' : `投币成功，剩余 ${data.coins_left} 硬币`,
          favorite: v.is_favorited ? '已加入默认收藏夹' : '已取消收藏',
          share: '已复制视频链接并记录分享',
          triple: '一键三连成功！赞·币·藏零刷新同步',
        };
        showToast(labelMap[action] || '操作成功');
        broadcastSync(action, labelMap[action] || action, bvid, { video: v, coins_left: data.coins_left });
      });
    });

    // Offline Cache toggle
    document.querySelectorAll('[data-d-cache]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const bvid = btn.dataset.dCache;
        const { data } = await postJSON(`/api/offline-cache/${bvid}`, { quality: '1080P 高清' });
        if (!data.ok) { showToast(data.error || '请先登录'); return; }
        const cached = Boolean(data.is_cached);
        btn.classList.toggle('active', cached);
        const lbl = btn.querySelector('[data-cnt]');
        if (lbl) lbl.textContent = cached ? '已缓存' : '缓存';
        showToast(cached ? `已加入桌面端离线缓存 (${data.size_mb || 68}MB)` : '已从离线缓存移除');
        broadcastSync('offline_cache', cached ? `离线缓存 ${bvid}` : `移除缓存 ${bvid}`, bvid, { is_cached: cached });
      });
    });

    // Follow UP button
    document.querySelectorAll('[data-d-follow]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const uid = btn.dataset.dFollow;
        const { data } = await postJSON(`/api/users/${uid}/follow`);
        if (!data.ok) { showToast(data.error || '请先登录'); return; }
        btn.classList.toggle('following', Boolean(data.is_followed));
        btn.textContent = data.is_followed ? '已关注' : '+ 关注';
        const fc = document.getElementById('d-up-fans');
        if (fc && data.follower_count !== undefined) fc.textContent = `${fmtCount(data.follower_count)}粉丝`;
        showToast(data.is_followed ? '关注成功' : '已取消关注');
        broadcastSync('follow', data.is_followed ? `关注UP主 ${uid}` : `取关UP主 ${uid}`, livePlayerApi?.bvid || null, {
          is_followed: data.is_followed,
          follower_count: data.follower_count,
        });
      });
    });

    // Player right sidebar tabs (简介 / 评论 / 弹幕)
    document.querySelectorAll('[data-side-tab]').forEach((tabBtn) => {
      tabBtn.addEventListener('click', () => {
        const target = tabBtn.dataset.sideTab;
        document.querySelectorAll('[data-side-tab]').forEach((b) => b.classList.toggle('active', b === tabBtn));
        document.querySelectorAll('[data-side-panel]').forEach((p) => {
          p.style.display = p.dataset.sidePanel === target ? 'block' : 'none';
        });
      });
    });

    // Dedicated Player / Selected Stage Playback + Live Danmaku + Color Picker + Quality + Shortcuts
    const stage = document.getElementById('d-video-stage');
    if (stage) {
      const bvid = stage.dataset.bvid;
      let duration = Math.max(10, Number(stage.dataset.duration || 180));
      const origDuration = duration;
      let frames = [], dmList = [];
      try { frames = JSON.parse(stage.dataset.frames || '[]'); } catch (_) {}
      try { dmList = JSON.parse(stage.dataset.danmaku || '[]'); } catch (_) {}

      const rawVideoEl = document.getElementById('d-stage-video');
      const canPlayMp4 = Boolean(rawVideoEl && rawVideoEl.dataset.src && rawVideoEl.canPlayType && rawVideoEl.canPlayType('video/mp4; codecs="avc1.42E01E"'));
      const videoEl = canPlayMp4 ? rawVideoEl : null;
      const unmutePill = document.getElementById('d-unmute-pill');
      const img = document.getElementById('d-stage-img');
      if (rawVideoEl && !canPlayMp4) {
        rawVideoEl.style.display = 'none';
        if (img) img.style.display = 'block';
        const mc = document.getElementById('d-motion-canvas');
        if (mc) mc.style.display = 'block';
      }
      const dmLayer = document.getElementById('d-dm-layer');
      const playBtn = document.getElementById('d-play-toggle');
      const timeLbl = document.getElementById('d-time-label');
      const progTrack = document.getElementById('d-progress-track');
      const progFill = document.getElementById('d-progress-fill');
      const dmToggle = document.getElementById('d-dm-toggle');
      const speedBtn = document.getElementById('d-speed-btn');

      let playing = true;
      let dmEnabled = true;
      let curSec = Number(stage.dataset.resume || 0);
      const speeds = [1, 1.25, 1.5, 2];
      let speedIdx = 0;

      function mappedDmSec(rawSec) {
        const s = Number(rawSec || 0);
        if (!videoEl || duration <= 0 || origDuration <= duration + 2) return s;
        const hasEarly = dmList.some((d) => Number(d.time_sec || 0) <= duration);
        if (hasEarly) return s;
        return Math.min(duration - 0.5, (s / Math.max(1, origDuration)) * duration);
      }

      let dmLane = 0;
      function spawnDanmaku(text, color = '#ffffff', mode = 'scroll') {
        if (!dmEnabled || !dmLayer || !text) return;
        const el = document.createElement('div');
        el.className = 'd-dm-item';
        el.textContent = text;
        el.style.color = color || '#ffffff';
        if (mode === 'top' || mode === 'bottom') {
          el.style.animation = 'none';
          el.style.left = '50%';
          el.style.transform = 'translateX(-50%)';
          if (mode === 'bottom') el.style.bottom = '16px';
          else el.style.top = '12px';
          dmLayer.appendChild(el);
          setTimeout(() => el.remove(), 4000);
          return;
        }
        const lane = dmLane % 5;
        dmLane += 1;
        el.style.top = `${10 + lane * 34}px`;
        dmLayer.appendChild(el);
        setTimeout(() => el.remove(), 9200);
      }

      function prependDanmakuRow(dm) {
        const box = document.getElementById('d-dm-list');
        if (!box || !dm) return;
        const row = document.createElement('div');
        row.className = 'd-dm-list-row bili-live-flash';
        row.dataset.seekSec = String(dm.time_sec || 0);
        row.innerHTML = `<span class="d-dm-t">${fmtTime(dm.time_sec || 0)}</span><span class="d-dm-txt"></span><span class="d-dm-au"></span>`;
        const txt = row.querySelector('.d-dm-txt');
        txt.textContent = dm.text || '';
        txt.style.color = dm.color || '#e3e5e7';
        row.querySelector('.d-dm-au').textContent = dm.author || '观众';
        row.addEventListener('click', () => seekTo(mappedDmSec(row.dataset.seekSec || 0)));
        box.prepend(row);
        const tabCnt = document.getElementById('d-dm-tab-cnt');
        if (tabCnt) tabCnt.textContent = String(Number(tabCnt.textContent || 0) + 1);
      }

      function renderFrame() {
        const pct = duration > 0 ? Math.min(100, (curSec / duration) * 100) : 0;
        if (progFill) progFill.style.width = `${pct}%`;
        if (timeLbl) timeLbl.textContent = `${fmtTime(curSec)} / ${fmtTime(duration)}`;
        if (!videoEl && frames.length > 0 && img) {
          const fi = Math.max(0, Math.min(frames.length - 1, Math.floor((curSec / duration) * frames.length)));
          if (frames[fi] && img.dataset.cur !== frames[fi].src) {
            img.src = frames[fi].src;
            img.dataset.cur = frames[fi].src;
          }
        }
      }

      function seekTo(sec) {
        curSec = Math.max(0, Math.min(duration, Number(sec || 0)));
        if (videoEl && Number.isFinite(videoEl.duration) && videoEl.duration > 0) {
          videoEl.currentTime = Math.min(videoEl.duration - 0.1, curSec);
        }
        previousDmSec = curSec;
        renderFrame();
        showToast(`已跳转至 ${fmtTime(curSec)}`);
      }

      // Wire clickable existing danmaku rows
      document.querySelectorAll('.d-dm-list-row[data-seek-sec]').forEach((row) => {
        row.addEventListener('click', () => seekTo(mappedDmSec(row.dataset.seekSec || 0)));
      });

      // Only run synthetic Ken-Burns Motion Canvas if no real MP4 video exists!
      const motionCanvas = document.getElementById('d-motion-canvas');
      const motionEngine = (!videoEl && motionCanvas && window.BiliMotionStage) ? new window.BiliMotionStage(motionCanvas, frames, duration) : null;
      const vp = stage.querySelector('.d-stage-viewport');

      // Expose Live Zero-Reload API to BroadcastChannel listener
      livePlayerApi = {
        bvid,
        receiveDanmaku(dm, totalCount) {
          dmList.push(dm);
          spawnDanmaku(dm.text, dm.color, dm.mode);
          prependDanmakuRow(dm);
          const cnt = document.getElementById('d-dm-count');
          if (cnt && totalCount !== undefined) cnt.textContent = fmtCount(totalCount);
        },
        showHandoff(srcName, sec) {
          if (window.BiliShowHandoff && vp) {
            window.BiliShowHandoff(vp, srcName, sec, (jumpSec) => {
              curSec = Math.max(0, Math.min(duration, jumpSec));
              if (videoEl && Number.isFinite(videoEl.duration) && videoEl.duration > 0) {
                videoEl.currentTime = Math.min(videoEl.duration - 0.1, curSec);
              }
              previousDmSec = curSec;
              renderFrame();
              if (motionEngine) motionEngine.draw(curSec);
              showToast(`已从 ${srcName} 接力续播 ${fmtTime(curSec)}`);
            });
          }
        },
      };

      let previousDmSec = curSec;
      function dispatchDanmaku(sec) {
        const wrapped = sec < previousDmSec;
        for (const dm of dmList) {
          const at = mappedDmSec(dm.time_sec || 0);
          if (wrapped ? (at > previousDmSec || at <= sec) : (at > previousDmSec && at <= sec)) {
            spawnDanmaku(dm.text, dm.color, dm.mode);
          }
        }
        previousDmSec = sec;
      }

      if (videoEl) {
        videoEl.volume = 0.75;
        videoEl.addEventListener('loadedmetadata', () => {
          if (Number.isFinite(videoEl.duration) && videoEl.duration > 1) {
            duration = videoEl.duration;
            if (curSec >= duration - 3 || curSec < 0) curSec = 0;
            if (curSec > 0) videoEl.currentTime = curSec;
            previousDmSec = curSec;
            renderFrame();
          }
        });
        videoEl.addEventListener('timeupdate', () => {
          if (Number.isFinite(videoEl.currentTime)) {
            curSec = videoEl.currentTime;
            renderFrame();
            dispatchDanmaku(curSec);
          }
        });
        videoEl.addEventListener('play', () => {
          playing = true;
          if (playBtn) playBtn.textContent = '⏸';
        });
        videoEl.addEventListener('pause', () => {
          playing = false;
          if (playBtn) playBtn.textContent = '▶';
        });
        const ensureDesktopVideoSrc = () => {
          if (!videoEl.getAttribute('src') && videoEl.dataset.src) {
            videoEl.setAttribute('src', videoEl.dataset.src);
          }
        };
        // Auto-start real video gently after load settles so poster renders immediately and networkidle stays clean
        const startAutoplay = () => {
          ensureDesktopVideoSrc();
          if (!videoEl.paused) return;
          const tryAutoplay = videoEl.play();
          if (tryAutoplay && typeof tryAutoplay.catch === 'function') {
            tryAutoplay.catch(() => {
              videoEl.muted = true;
              if (unmutePill) unmutePill.style.display = 'inline-flex';
              videoEl.play().catch(() => {
                playing = false;
                if (playBtn) playBtn.textContent = '▶';
              });
            });
          }
        };
        if (document.readyState === 'complete') setTimeout(startAutoplay, 850);
        else window.addEventListener('load', () => setTimeout(startAutoplay, 850), { once: true });
        if (unmutePill) {
          unmutePill.addEventListener('click', (e) => {
            e.stopPropagation();
            videoEl.muted = false;
            videoEl.volume = Math.max(0.5, Number(document.getElementById('d-vol-slider')?.value || 75) / 100);
            unmutePill.style.display = 'none';
            const vb = document.getElementById('d-vol-btn');
            if (vb) vb.style.opacity = '1';
            showToast('声音已开启');
          });
        }
        renderFrame();
      } else {
        renderFrame();
        let lastRaf = performance.now();
        function rafLoop(now) {
          const dt = Math.max(0, Math.min(0.1, (now - lastRaf) / 1000));
          lastRaf = now;
          if (playing) {
            curSec = (curSec + dt * speeds[speedIdx]) % duration;
            renderFrame();
            dispatchDanmaku(curSec);
          }
          if (motionEngine) motionEngine.draw(curSec);
          requestAnimationFrame(rafLoop);
        }
        requestAnimationFrame(rafLoop);
      }

      function togglePlay() {
        if (videoEl) {
          if (!videoEl.getAttribute('src') && videoEl.dataset.src) {
            videoEl.setAttribute('src', videoEl.dataset.src);
          }
          if (videoEl.paused) {
            videoEl.play().catch(() => {});
          } else {
            videoEl.pause();
          }
          return;
        }
        playing = !playing;
        if (playBtn) playBtn.textContent = playing ? '⏸' : '▶';
      }
      function toggleDm() {
        dmEnabled = !dmEnabled;
        if (dmToggle) dmToggle.classList.toggle('active', dmEnabled);
        if (dmLayer) dmLayer.style.display = dmEnabled ? 'block' : 'none';
        showToast(dmEnabled ? '弹幕已开启' : '弹幕已关闭');
      }

      if (playBtn) playBtn.addEventListener('click', togglePlay);
      if (vp) vp.addEventListener('click', (e) => {
        if (e.target.closest('.bili-handoff-pill, .bili-unmute-pill, .d-selected-arrows, .d-selected-overlay')) return;
        togglePlay();
      });
      if (dmToggle) dmToggle.addEventListener('click', toggleDm);

      // Volume / Mute + Fullscreen + Description Expand
      const volBtn = document.getElementById('d-vol-btn');
      const volSlider = document.getElementById('d-vol-slider');
      let muted = false;
      if (volBtn && volSlider) {
        volBtn.addEventListener('click', () => {
          muted = videoEl ? !videoEl.muted : !muted;
          if (videoEl) {
            videoEl.muted = muted;
            if (!muted && videoEl.volume === 0) videoEl.volume = 0.75;
            if (!muted && unmutePill) unmutePill.style.display = 'none';
          }
          volBtn.style.opacity = muted ? '0.45' : '1';
          volSlider.value = muted ? '0' : String(Math.round((videoEl ? videoEl.volume : 0.75) * 100));
          showToast(muted ? '已静音' : `音量 ${volSlider.value}%`);
        });
        volSlider.addEventListener('input', () => {
          const v = Number(volSlider.value);
          muted = v === 0;
          if (videoEl) {
            videoEl.volume = v / 100;
            videoEl.muted = muted;
            if (!muted && unmutePill) unmutePill.style.display = 'none';
          }
          volBtn.style.opacity = muted ? '0.45' : '1';
        });
      }
      document.getElementById('d-full-btn')?.addEventListener('click', () => {
        if (!document.fullscreenElement) stage.requestFullscreen?.().catch(() => {});
        else document.exitFullscreen?.().catch(() => {});
      });
      const descToggle = document.getElementById('d-desc-toggle');
      const descBody = document.getElementById('d-desc-body');
      if (descToggle && descBody) {
        descToggle.addEventListener('click', () => {
          const open = descBody.style.display === 'none';
          descBody.style.display = open ? 'block' : 'none';
          descToggle.textContent = open ? '收起 ⌃' : '展开 ⌄';
        });
      }

      if (progTrack) {
        progTrack.addEventListener('click', async (e) => {
          const rect = progTrack.getBoundingClientRect();
          const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
          curSec = Math.floor(ratio * duration);
          if (videoEl && Number.isFinite(videoEl.duration) && videoEl.duration > 0) {
            videoEl.currentTime = Math.min(videoEl.duration - 0.1, ratio * videoEl.duration);
          }
          previousDmSec = curSec;
          renderFrame();
          if (motionEngine) motionEngine.draw(curSec);
          await postJSON(`/api/video/${bvid}/progress`, { time_sec: curSec });
          broadcastSync('progress', `播放进度 ${fmtTime(curSec)}`, bvid, { time_sec: curSec });
        });
      }

      if (speedBtn) {
        speedBtn.addEventListener('click', () => {
          speedIdx = (speedIdx + 1) % speeds.length;
          if (videoEl) videoEl.playbackRate = speeds[speedIdx];
          speedBtn.textContent = `${speeds[speedIdx]}x`;
          showToast(`播放倍速：${speeds[speedIdx]}x`);
        });
      }

      // Quality selector popover
      const qualWrap = document.getElementById('d-quality-wrap');
      const qualBtn = document.getElementById('d-quality-btn');
      if (qualWrap && qualBtn) {
        qualBtn.addEventListener('click', (e) => { e.stopPropagation(); qualWrap.classList.toggle('open'); });
        document.addEventListener('click', (e) => { if (!qualWrap.contains(e.target)) qualWrap.classList.remove('open'); });
        qualWrap.querySelectorAll('[data-d-quality]').forEach((opt) => {
          opt.addEventListener('click', () => {
            const q = opt.dataset.dQuality;
            qualBtn.textContent = q;
            qualWrap.querySelectorAll('[data-d-quality]').forEach((o) => o.classList.toggle('active', o === opt));
            qualWrap.classList.remove('open');
            showToast(`画质已切换至 ${q}`);
          });
        });
      }

      // Danmaku color swatches
      const colorInp = document.getElementById('d-dm-color');
      document.querySelectorAll('[data-d-color]').forEach((sw) => {
        sw.addEventListener('click', () => {
          if (colorInp) colorInp.value = sw.dataset.dColor;
          document.querySelectorAll('[data-d-color]').forEach((b) => b.classList.toggle('active', b === sw));
        });
      });

      // Authentic Desktop Long-Press 👍 (650ms) -> 一键三连!
      const dLikeBtn = document.getElementById('d-like-triple-btn');
      if (dLikeBtn) {
        let lpTimer = null;
        let lpFired = false;
        dLikeBtn.addEventListener('pointerdown', () => {
          lpFired = false;
          lpTimer = setTimeout(async () => {
            lpFired = true;
            const { data } = await postJSON(`/api/video/${bvid}/action`, { action: 'triple' });
            if (data.ok) {
              updateActionButtonsInPlace(bvid, data.video || {});
              showToast('长按蓄力完成 · 一键三连成功！');
              broadcastSync('triple', '长按一键三连成功', bvid, { video: data.video, coins_left: data.coins_left });
            }
          }, 650);
        });
        dLikeBtn.addEventListener('pointerup', () => clearTimeout(lpTimer));
        dLikeBtn.addEventListener('pointerleave', () => clearTimeout(lpTimer));
        dLikeBtn.addEventListener('click', (e) => {
          if (lpFired) { e.stopImmediatePropagation(); e.preventDefault(); lpFired = false; }
        }, true);
      }

      // Send danmaku -> SQLite + immediate overlay + drawer prepend + live broadcast!
      const dmForm = document.getElementById('d-dm-form');
      if (dmForm) {
        dmForm.addEventListener('submit', async (e) => {
          e.preventDefault();
          const inp = dmForm.querySelector('input[name="text"]');
          const text = (inp.value || '').trim();
          if (!text) return;
          const color = colorInp ? colorInp.value : '#ff6699';
          const { data } = await postJSON(`/api/video/${bvid}/danmaku`, { text, time_sec: Math.floor(curSec), color });
          if (data.ok) {
            inp.value = '';
            const dm = data.danmaku || { text, time_sec: Math.floor(curSec), color, author: '我' };
            dmList.push(dm);
            spawnDanmaku(dm.text, dm.color, dm.mode);
            prependDanmakuRow(dm);
            const cnt = document.getElementById('d-dm-count');
            if (cnt && data.danmaku_count !== undefined) cnt.textContent = fmtCount(data.danmaku_count);
            showToast('弹幕发送成功（三端实时同飞）');
            broadcastSync('danmaku', `发送弹幕「${text.slice(0, 14)}」`, bvid, {
              danmaku: dm,
              danmaku_count: data.danmaku_count,
            });
          } else {
            showToast(data.error || '请先登录');
          }
        });
      }

      // Mini-Player & Pin toggle + Keyboard Shortcuts (Space / D / S)
      const pipBtn = document.getElementById('d-pip-btn');
      const pipBox = document.getElementById('d-mini-pip');
      function togglePip() {
        if (!pipBox || !pipBtn) return;
        pipBox.classList.toggle('open');
        pipBtn.classList.toggle('active', pipBox.classList.contains('open'));
        showToast(pipBox.classList.contains('open') ? '已开启桌面小窗模式' : '已关闭小窗模式');
      }
      if (pipBtn && pipBox) {
        pipBtn.addEventListener('click', togglePip);
        pipBox.querySelector('[data-close-pip]')?.addEventListener('click', () => {
          pipBox.classList.remove('open');
          pipBtn.classList.remove('active');
        });
      }
      const pinBtn = document.getElementById('d-pin-btn');
      if (pinBtn) {
        pinBtn.addEventListener('click', () => {
          pinBtn.classList.toggle('active');
          showToast(pinBtn.classList.contains('active') ? '播放窗口已置顶' : '已取消置顶');
        });
      }

      document.addEventListener('keydown', (e) => {
        const tag = (e.target?.tagName || '').toLowerCase();
        if (tag === 'input' || tag === 'textarea' || e.target?.isContentEditable || e.metaKey || e.ctrlKey) return;
        if (e.code === 'Space') { e.preventDefault(); togglePlay(); }
        else if (e.key.toLowerCase() === 'd') { e.preventDefault(); toggleDm(); }
        else if (e.key.toLowerCase() === 's') { e.preventDefault(); togglePip(); }
      });
    }

    // Comment composer in Desktop Player / Selected
    const cmtForm = document.getElementById('d-cmt-form');
    if (cmtForm) {
      cmtForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const bvid = cmtForm.dataset.bvid;
        const inp = cmtForm.querySelector('input[name="content"]');
        const content = (inp.value || '').trim();
        if (!content) return;
        const { data } = await postJSON(`/api/video/${bvid}/comments`, { content });
        if (data.ok && data.comment) {
          inp.value = '';
          prependDesktopComment(data.comment);
          showToast('评论发布成功');
          broadcastSync('comment', `发表评论「${content.slice(0, 14)}」`, bvid, { comment: data.comment });
        } else {
          showToast(data.error || '请先登录');
        }
      });
    }

    // Comment like delegation
    document.addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-d-cmt-like]');
      if (!btn) return;
      const cid = btn.dataset.dCmtLike;
      const { data } = await postJSON(`/api/comments/${cid}/like`);
      if (data.ok && data.comment) {
        btn.classList.toggle('active', Boolean(data.comment.is_liked));
        const sp = btn.querySelector('span');
        if (sp) sp.textContent = String(data.comment.likes);
        broadcastSync('comment_like', '点赞评论');
      }
    });

    // Dynamic post & like
    const dynForm = document.getElementById('d-dyn-form');
    if (dynForm) {
      dynForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const ta = dynForm.querySelector('textarea[name="content"]');
        const content = (ta.value || '').trim();
        if (!content) return;
        const { data } = await postJSON('/api/dynamics', { content });
        if (data.ok) {
          showToast('动态发布成功');
          broadcastSync('dynamic', `发布动态「${content.slice(0, 14)}」`);
          location.reload();
        } else {
          showToast(data.error || '请先登录');
        }
      });
    }
    document.querySelectorAll('[data-d-dyn-like]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const did = btn.dataset.dDynLike;
        const { data } = await postJSON(`/api/dynamics/${did}/like`);
        if (data.ok) {
          btn.classList.toggle('active', Boolean(data.is_liked));
          const sp = btn.querySelector('span');
          if (sp) sp.textContent = String(data.likes);
          broadcastSync('dynamic_like', '点赞动态');
        }
      });
    });

    // Creator publish form in Desktop
    const pubForm = document.getElementById('d-publish-form');
    if (pubForm) {
      pubForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const fd = new FormData(pubForm);
        const { data } = await postJSON('/api/creator/publish', {
          title: fd.get('title'), channel: fd.get('channel'),
          description: fd.get('description'), cover: fd.get('cover'),
        });
        if (data.ok) {
          showToast('投稿发布成功！');
          broadcastSync('publish', `投稿《${fd.get('title')}》`, data.bvid);
          location.href = `/desktop/video/${data.bvid}`;
        } else {
          showToast(data.error || '投稿失败');
        }
      });
    }

    // Message form in Desktop
    const msgForm = document.getElementById('d-msg-form');
    if (msgForm) {
      msgForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const fd = new FormData(msgForm);
        const toUid = Number(fd.get('to_uid'));
        const { data } = await postJSON('/api/messages/send', {
          to_uid: toUid, content: fd.get('content'),
        });
        if (data.ok) {
          showToast('私信已发送');
          broadcastSync('message', '发送私信');
          location.href = `/desktop/message?tab=chat&to=${encodeURIComponent(toUid)}`;
        } else {
          showToast(data.error || '发送失败');
        }
      });
    }

    // Kakashi PC Modals (Settings account switch + Dynamic compose FAB)
    const openModal = (id) => document.getElementById(id)?.classList.add('open');
    document.getElementById('d-open-acct-modal')?.addEventListener('click', () => openModal('d-acct-modal'));
    document.getElementById('d-open-dyn-modal')?.addEventListener('click', () => openModal('d-dyn-modal'));
    document.querySelectorAll('.d-modal-bg').forEach((bg) => {
      bg.addEventListener('click', (e) => {
        if (e.target === bg || e.target.closest('[data-close-modal]')) bg.classList.remove('open');
      });
    });

    // Settings theme select dropdown
    const themeSel = document.getElementById('d-theme-select');
    if (themeSel) {
      themeSel.value = document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
      themeSel.addEventListener('change', () => {
        const next = themeSel.value === 'dark' ? 'dark' : 'light';
        if (next === 'dark') document.documentElement.setAttribute('data-theme', 'dark');
        else document.documentElement.removeAttribute('data-theme');
        localStorage.setItem('bili_desktop_theme', next);
        updateThemeIcon();
        showToast(next === 'dark' ? '已切换至深色模式' : '已切换至浅色模式');
      });
    }

    // Settings right TOC active link highlight
    document.querySelectorAll('.d-set-toc a').forEach((link) => {
      link.addEventListener('click', () => {
        document.querySelectorAll('.d-set-toc a').forEach((a) => a.classList.remove('active'));
        link.classList.add('active');
      });
    });

    // Clear watch history button (shared SQLite state)
    document.querySelectorAll('#d-clear-history-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const { data } = await postJSON('/api/history/clear');
        if (data.ok) {
          showToast('已清空历史记录');
          broadcastSync('history_clear', '清空历史记录');
          location.reload();
        }
      });
    });

    // Cache reset button in settings
    document.getElementById('d-reset-state-btn')?.addEventListener('click', async () => {
      await fetch('/_reset', { method: 'POST' });
      broadcastSync('reset', '恢复初始状态');
      location.href = '/desktop';
    });
  });
})();
