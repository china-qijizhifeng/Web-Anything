/* Bilibili Mobile App JS (/m) — Zero-Reload Live Danmaku Sync, Native Card Action Sheet, Danmaku Color & Comment Likes */
(() => {
  const SURFACE = 'mobile';
  const syncChan = typeof BroadcastChannel !== 'undefined' ? new BroadcastChannel('bili-triple-sync') : null;
  let mobilePlayerApi = null;

  function showToast(msg) {
    let el = document.getElementById('m-toast');
    if (!el) {
      el = document.createElement('div');
      el.id = 'm-toast';
      el.className = 'm-toast';
      document.body.appendChild(el);
    }
    el.textContent = msg;
    el.classList.add('show');
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.remove('show'), 2100);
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
    return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
  }

  function updateMobileActionsInPlace(bvid, v) {
    if (!bvid || !v) return false;
    let touched = false;
    const syncBtn = (actName, on, cnt) => {
      document.querySelectorAll(`[data-m-action="${actName}"][data-bvid="${bvid}"]`).forEach((el) => {
        touched = true;
        el.classList.toggle('active', Boolean(on));
        const s = el.querySelector('[data-cnt]');
        if (s && cnt !== undefined) s.textContent = fmtCount(cnt);
      });
    };
    if (v.likes !== undefined) syncBtn('like', v.is_liked, v.likes);
    if (v.coins !== undefined) syncBtn('coin', (v.coin_count || 0) > 0, v.coins);
    if (v.favorites !== undefined) syncBtn('favorite', v.is_favorited, v.favorites);
    if (v.shares !== undefined) syncBtn('share', false, v.shares);
    return touched;
  }

  function prependMobileComment(c) {
    const list = document.getElementById('m-cmt-list');
    if (!list || !c) return false;
    if (c.id && list.querySelector(`[data-m-cmt-like="${c.id}"]`)) return true;
    const div = document.createElement('div');
    div.style.cssText = 'display:flex;gap:10px;padding:12px 14px;background:#fff;border-bottom:1px solid #f1f2f3';
    div.innerHTML = `<img src="${c.author_avatar || '/static/avatars/user_alt.jpg'}" style="width:32px;height:32px;border-radius:50%;object-fit:cover;flex-shrink:0">
      <div style="flex:1;min-width:0"><div class="mc-au" style="font-size:12px;color:#61666d;font-weight:600"></div>
      <div class="mc-txt" style="font-size:13.5px;margin:4px 0 6px;line-height:1.45"></div>
      <div style="font-size:11px;color:#9499a0;display:flex;gap:14px;align-items:center"><span>${c.created_str || '刚刚'}</span>
      <button type="button" class="m-cmt-like-btn" data-m-cmt-like="${c.id || 0}">赞 <span>${c.likes || 0}</span></button></div></div>`;
    div.querySelector('.mc-au').textContent = c.author || '用户';
    div.querySelector('.mc-txt').textContent = c.content || '';
    list.prepend(div);
    const cnt = document.getElementById('m-cmt-cnt');
    if (cnt) cnt.textContent = String(Number(cnt.textContent || 0) + 1);
    return true;
  }

  // Zero-Reload Live Sync Listener
  if (syncChan) {
    syncChan.onmessage = (ev) => {
      const d = ev.data || {};
      if (!d.source || d.source === SURFACE) return;
      if (d.action === 'reset' || d.action === 'auth_change') {
        location.reload();
        return;
      }
      const srcName = d.source === 'desktop' ? '桌面端' : 'Web端';

      if (d.action === 'danmaku' && d.danmaku && mobilePlayerApi && mobilePlayerApi.bvid === d.bvid) {
        mobilePlayerApi.receiveDanmaku(d.danmaku, d.danmaku_count);
        showToast(`实时弹幕 ← ${srcName}：${d.danmaku.text}`);
        return;
      }
      if (d.video && d.bvid && updateMobileActionsInPlace(d.bvid, d.video)) {
        showToast(`无刷新同步 ← ${srcName}：${d.detail || d.action}`);
        return;
      }
      if (d.action === 'offline_cache' && d.bvid && d.is_cached !== undefined) {
        const btns = document.querySelectorAll(`[data-m-cache="${d.bvid}"]`);
        if (btns.length) {
          btns.forEach((btn) => {
            btn.classList.toggle('active', Boolean(d.is_cached));
            btn.textContent = d.is_cached ? '✓ 已离线缓存' : '离线缓存';
          });
          showToast(`无刷新同步 ← ${srcName}：${d.is_cached ? '已离线缓存' : '已取消缓存'}`);
          return;
        }
      }
      if (d.action === 'follow' && d.is_followed !== undefined) {
        const fBtns = document.querySelectorAll('[data-m-follow]');
        if (fBtns.length) {
          fBtns.forEach((btn) => {
            btn.classList.toggle('following', Boolean(d.is_followed));
            btn.textContent = d.is_followed ? '已关注' : '+ 关注';
          });
          const fc = document.getElementById('m-up-fans');
          if (fc && d.follower_count !== undefined) fc.textContent = `${fmtCount(d.follower_count)}粉丝`;
          showToast(`无刷新同步 ← ${srcName}：${d.is_followed ? '已关注' : '取消关注'}`);
          return;
        }
      }
      if (d.action === 'comment' && d.comment && mobilePlayerApi && mobilePlayerApi.bvid === d.bvid) {
        prependMobileComment(d.comment);
        showToast(`实时评论 ← ${srcName}：${(d.comment.content || '').slice(0, 12)}`);
        return;
      }
      if (d.action === 'progress' && d.time_sec !== undefined && mobilePlayerApi && mobilePlayerApi.bvid === d.bvid) {
        mobilePlayerApi.showHandoff(srcName, Number(d.time_sec));
        return;
      }
      if (d.action) {
        showToast(`同步来自 ${srcName}：${d.detail || d.action}`);
        if (d.action === 'publish' || d.action === 'dynamic') setTimeout(() => location.reload(), 500);
      }
    };
  }

  document.addEventListener('DOMContentLoaded', () => {
    // Center pink '+' Publish Sheet
    const plusBtn = document.getElementById('m-plus-fab');
    const pubSheet = document.getElementById('m-publish-sheet');
    if (plusBtn && pubSheet) {
      plusBtn.addEventListener('click', () => pubSheet.classList.add('open'));
      pubSheet.addEventListener('click', (e) => {
        if (e.target === pubSheet || e.target.closest('[data-close-sheet]')) pubSheet.classList.remove('open');
      });
    }

    // Native-style Mobile Home Card Action Sheet (⋮)
    const cardSheet = document.getElementById('m-card-sheet');
    let sheetBvid = null;
    if (cardSheet) {
      document.querySelectorAll('[data-open-card-sheet]').forEach((btn) => {
        btn.addEventListener('click', (e) => {
          e.preventDefault();
          e.stopPropagation();
          sheetBvid = btn.dataset.openCardSheet;
          const tEl = document.getElementById('m-cs-title');
          if (tEl) tEl.textContent = btn.dataset.cardTitle || '视频操作';
          const wlLbl = document.getElementById('m-cs-wl-lbl');
          if (wlLbl) wlLbl.textContent = btn.dataset.cardWl === '1' ? '移出稍后再看' : '加入稍后再看';
          const caLbl = document.getElementById('m-cs-cache-lbl');
          if (caLbl) caLbl.textContent = btn.dataset.cardCached === '1' ? '取消离线缓存' : '离线缓存 (1080P 高清)';
          cardSheet.classList.add('open');
        });
      });
      cardSheet.addEventListener('click', (e) => {
        if (e.target === cardSheet || e.target.closest('[data-close-sheet]')) cardSheet.classList.remove('open');
      });

      document.getElementById('m-cs-wl')?.addEventListener('click', async () => {
        if (!sheetBvid) return;
        const { data } = await postJSON(`/api/video/${sheetBvid}/action`, { action: 'watch_later' });
        cardSheet.classList.remove('open');
        if (data.ok) {
          const on = Boolean(data.video?.is_watch_later);
          const trigger = document.querySelector(`[data-open-card-sheet="${sheetBvid}"]`);
          if (trigger) trigger.dataset.cardWl = on ? '1' : '0';
          showToast(on ? '已加入稍后再看' : '已移出稍后再看');
          broadcastSync('watch_later', on ? `稍后再看 ${sheetBvid}` : `取消稍后再看 ${sheetBvid}`, sheetBvid, { video: data.video });
        }
      });

      document.getElementById('m-cs-cache')?.addEventListener('click', async () => {
        if (!sheetBvid) return;
        const { data } = await postJSON(`/api/offline-cache/${sheetBvid}`, { quality: '1080P 高清' });
        cardSheet.classList.remove('open');
        if (data.ok) {
          const on = Boolean(data.is_cached);
          const trigger = document.querySelector(`[data-open-card-sheet="${sheetBvid}"]`);
          if (trigger) trigger.dataset.cardCached = on ? '1' : '0';
          showToast(on ? '已加入离线缓存' : '已移除离线缓存');
          broadcastSync('offline_cache', on ? `手机端缓存 ${sheetBvid}` : `移除缓存 ${sheetBvid}`, sheetBvid, { is_cached: on });
        }
      });

      document.getElementById('m-cs-fav')?.addEventListener('click', async () => {
        if (!sheetBvid) return;
        const { data } = await postJSON(`/api/video/${sheetBvid}/action`, { action: 'favorite' });
        cardSheet.classList.remove('open');
        if (data.ok) {
          const on = Boolean(data.video?.is_favorited);
          showToast(on ? '已收藏到默认收藏夹' : '已取消收藏');
          broadcastSync('favorite', on ? '手机端收藏视频' : '取消收藏', sheetBvid, { video: data.video });
        }
      });

      document.getElementById('m-cs-hide')?.addEventListener('click', () => {
        cardSheet.classList.remove('open');
        const card = document.querySelector(`.m-card[data-card-bvid="${sheetBvid}"]`);
        if (card) card.style.opacity = '0.35';
        showToast('已减少类似推荐');
      });
    }

    // Mobile Publish Dynamic form
    const mDynForm = document.getElementById('m-dyn-form');
    if (mDynForm) {
      mDynForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const ta = mDynForm.querySelector('textarea[name="content"]');
        const content = (ta.value || '').trim();
        if (!content) return;
        const { data } = await postJSON('/api/dynamics', { content });
        if (data.ok) {
          showToast('动态发布成功');
          broadcastSync('dynamic', `手机端发布动态「${content.slice(0, 14)}」`);
          location.href = '/m/dynamic';
        } else {
          showToast(data.error || '请先登录');
        }
      });
    }

    // Mobile Quick Upload Video form
    const mPubForm = document.getElementById('m-pub-form');
    if (mPubForm) {
      mPubForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const fd = new FormData(mPubForm);
        const { data } = await postJSON('/api/creator/publish', {
          title: fd.get('title'), channel: fd.get('channel') || '生活',
          description: fd.get('description') || '', cover: fd.get('cover') || '',
        });
        if (data.ok) {
          showToast('手机端投稿成功！');
          broadcastSync('publish', `手机端投稿《${fd.get('title')}》`, data.bvid);
          location.href = `/m/video/${data.bvid}`;
        } else {
          showToast(data.error || '投稿失败');
        }
      });
    }

    // Quick account switch / logout
    document.querySelectorAll('[data-m-switch]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const account = btn.dataset.mSwitch;
        const { data } = await postJSON('/api/auth/login', { mode: 'password', account, password: 'bili2026' });
        if (data.ok) {
          broadcastSync('auth_change', `手机端切换账号 ${data.user?.uname || account}`);
          location.reload();
        }
      });
    });
    document.querySelectorAll('[data-m-logout]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        await postJSON('/api/auth/logout');
        broadcastSync('auth_change', '退出登录');
        location.reload();
      });
    });

    // Video actions (like, coin, favorite, share, triple, watch_later)
    document.querySelectorAll('[data-m-action]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const bvid = btn.dataset.bvid;
        const action = btn.dataset.mAction;
        if (action === 'dislike') {
          btn.classList.toggle('active');
          showToast('已记录反馈，将减少类似推荐');
          return;
        }
        const { data } = await postJSON(`/api/video/${bvid}/action`, { action });
        if (!data.ok) { showToast(data.error || '请先登录'); return; }
        const v = data.video || {};
        updateMobileActionsInPlace(bvid, v);
        const msgMap = {
          like: v.is_liked ? '点赞成功' : '取消点赞',
          coin: data.already_coined ? '已投满2枚硬币' : `投币成功，余 ${data.coins_left} 币`,
          favorite: v.is_favorited ? '已收藏到默认收藏夹' : '取消收藏',
          share: '已分享视频',
          triple: '一键三连成功！（三端零刷新同步）',
          watch_later: v.is_watch_later ? '已加入稍后再看' : '移出稍后再看',
        };
        showToast(msgMap[action] || '操作成功');
        broadcastSync(action, msgMap[action] || action, bvid, { video: v, coins_left: data.coins_left });
      });
    });

    // Offline cache button (inside ⋮ overflow sheet or action bar)
    document.querySelectorAll('[data-m-cache]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const bvid = btn.dataset.mCache;
        const { data } = await postJSON(`/api/offline-cache/${bvid}`, { quality: '1080P 高清' });
        if (data.ok) {
          btn.classList.toggle('active', Boolean(data.is_cached));
          const sp = btn.querySelector('span');
          if (sp) sp.textContent = data.is_cached ? '✓ 已加入离线缓存（点击移除）' : '离线缓存 (1080P 高清)';
          else btn.textContent = data.is_cached ? '✓ 已离线缓存' : '离线缓存';
          document.getElementById('m-player-more-sheet')?.classList.remove('open');
          showToast(data.is_cached ? '已加入离线缓存（三端同步）' : '已取消离线缓存');
          broadcastSync('offline_cache', data.is_cached ? `手机端缓存 ${bvid}` : `移除缓存 ${bvid}`, bvid, { is_cached: Boolean(data.is_cached) });
        }
      });
    });

    // Follow UP
    document.querySelectorAll('[data-m-follow]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const uid = btn.dataset.mFollow;
        const { data } = await postJSON(`/api/users/${uid}/follow`);
        if (data.ok) {
          btn.classList.toggle('following', Boolean(data.is_followed));
          btn.textContent = data.is_followed ? '已关注' : '+ 关注';
          const fc = document.getElementById('m-up-fans');
          if (fc && data.follower_count !== undefined) fc.textContent = `${fmtCount(data.follower_count)}粉丝`;
          showToast(data.is_followed ? '关注成功' : '已取消关注');
          broadcastSync('follow', data.is_followed ? `关注UP ${uid}` : `取关UP ${uid}`, mobilePlayerApi?.bvid || null, {
            is_followed: data.is_followed,
            follower_count: data.follower_count,
          });
        } else {
          showToast(data.error || '请先登录');
        }
      });
    });

    // Dynamic like
    document.querySelectorAll('[data-m-dyn-like]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const did = btn.dataset.mDynLike;
        const { data } = await postJSON(`/api/dynamics/${did}/like`);
        if (data.ok) {
          btn.classList.toggle('active', Boolean(data.is_liked));
          const sp = btn.querySelector('span');
          if (sp) sp.textContent = String(data.likes);
          broadcastSync('dynamic_like', '手机端点亮动态赞');
        }
      });
    });

    // Mobile Comment Like delegation
    document.addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-m-cmt-like]');
      if (!btn) return;
      const cid = btn.dataset.mCmtLike;
      const { data } = await postJSON(`/api/comments/${cid}/like`);
      if (data.ok && data.comment) {
        btn.classList.toggle('active', Boolean(data.comment.is_liked));
        const sp = btn.querySelector('span');
        if (sp) sp.textContent = String(data.comment.likes);
        broadcastSync('comment_like', '手机端点亮评论赞');
      }
    });

    // Video Tabs (简介 / 评论)
    document.querySelectorAll('[data-m-vtab]').forEach((tbtn) => {
      tbtn.addEventListener('click', () => {
        const key = tbtn.dataset.mVtab;
        document.querySelectorAll('[data-m-vtab]').forEach((b) => b.classList.toggle('active', b === tbtn));
        document.querySelectorAll('[data-m-vpanel]').forEach((p) => {
          p.style.display = p.dataset.mVpanel === key ? 'block' : 'none';
        });
      });
    });

    // Mobile Video Player Stage
    const mStage = document.getElementById('m-video-stage');
    if (mStage) {
      const bvid = mStage.dataset.bvid;
      let duration = Math.max(10, Number(mStage.dataset.duration || 180));
      const origDuration = duration;
      let frames = [], dmList = [];
      try { frames = JSON.parse(mStage.dataset.frames || '[]'); } catch (_) {}
      try { dmList = JSON.parse(mStage.dataset.danmaku || '[]'); } catch (_) {}
      const rawVideoEl = document.getElementById('m-stage-video');
      const canPlayMp4 = Boolean(rawVideoEl && rawVideoEl.dataset.src && rawVideoEl.canPlayType && rawVideoEl.canPlayType('video/mp4; codecs="avc1.42E01E"'));
      const videoEl = canPlayMp4 ? rawVideoEl : null;
      const unmutePill = document.getElementById('m-unmute-pill');
      const img = document.getElementById('m-stage-img');
      if (rawVideoEl && !canPlayMp4) {
        rawVideoEl.style.display = 'none';
        if (img) img.style.display = 'block';
        const mc = document.getElementById('m-motion-canvas');
        if (mc) mc.style.display = 'block';
      }
      const dmLayer = document.getElementById('m-dm-layer');
      const fill = document.getElementById('m-prog-fill');
      const prog = document.getElementById('m-prog');
      const timeLbl = document.getElementById('m-time-lbl');
      const playBtn = document.getElementById('m-play-btn');

      let playing = true;
      let dmOn = true;
      let curSec = Number(mStage.dataset.resume || 0);

      function mappedDmSec(rawSec) {
        const s = Number(rawSec || 0);
        if (!videoEl || duration <= 0 || origDuration <= duration + 2) return s;
        const hasEarly = dmList.some((d) => Number(d.time_sec || 0) <= duration);
        if (hasEarly) return s;
        return Math.min(duration - 0.5, (s / Math.max(1, origDuration)) * duration);
      }

      let dmLane = 0;
      function spawnDm(text, color = '#ffffff', mode = 'scroll') {
        if (!dmOn || !dmLayer || !text) return;
        const el = document.createElement('div');
        el.className = 'm-dm-fly';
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
        const lane = dmLane % 4;
        dmLane += 1;
        el.style.top = `${8 + lane * 28}px`;
        dmLayer.appendChild(el);
        setTimeout(() => el.remove(), 8200);
      }

      const mMotionCanvas = document.getElementById('m-motion-canvas');
      const mMotion = (!videoEl && mMotionCanvas && window.BiliMotionStage) ? new window.BiliMotionStage(mMotionCanvas, frames, duration) : null;
      const mSpeeds = [1.0, 1.25, 1.5, 2.0];
      let mSpeedIdx = 0;

      mobilePlayerApi = {
        bvid,
        receiveDanmaku(dm, totalCount) {
          dmList.push(dm);
          spawnDm(dm.text, dm.color, dm.mode);
          const c = document.getElementById('m-dm-cnt');
          if (c && totalCount !== undefined) c.textContent = fmtCount(totalCount);
        },
        showHandoff(srcName, sec) {
          if (window.BiliShowHandoff) {
            window.BiliShowHandoff(mStage, srcName, sec, (jumpSec) => {
              curSec = Math.max(0, Math.min(duration, jumpSec));
              if (videoEl && Number.isFinite(videoEl.duration) && videoEl.duration > 0) {
                videoEl.currentTime = Math.min(videoEl.duration - 0.1, curSec);
              }
              previousDmSec = curSec;
              render();
              if (mMotion) mMotion.draw(curSec);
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
            spawnDm(dm.text, dm.color, dm.mode);
          }
        }
        previousDmSec = sec;
      }

      function render() {
        if (fill) fill.style.width = `${duration > 0 ? Math.min(100, (curSec / duration) * 100) : 0}%`;
        if (timeLbl) timeLbl.textContent = `${fmtTime(curSec)} / ${fmtTime(duration)}`;
        if (!videoEl && frames.length && img) {
          const fi = Math.max(0, Math.min(frames.length - 1, Math.floor((curSec / duration) * frames.length)));
          if (frames[fi] && img.dataset.cur !== frames[fi].src) {
            img.src = frames[fi].src;
            img.dataset.cur = frames[fi].src;
          }
        }
      }

      if (videoEl) {
        videoEl.volume = 0.85;
        videoEl.addEventListener('loadedmetadata', () => {
          if (Number.isFinite(videoEl.duration) && videoEl.duration > 1) {
            duration = videoEl.duration;
            if (curSec >= duration - 3 || curSec < 0) curSec = 0;
            if (curSec > 0) videoEl.currentTime = curSec;
            previousDmSec = curSec;
            render();
          }
        });
        videoEl.addEventListener('timeupdate', () => {
          if (Number.isFinite(videoEl.currentTime)) {
            curSec = videoEl.currentTime;
            render();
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
        const ensureMobileVideoSrc = () => {
          if (!videoEl.getAttribute('src') && videoEl.dataset.src) {
            videoEl.setAttribute('src', videoEl.dataset.src);
          }
        };
        const startAutoplay = () => {
          ensureMobileVideoSrc();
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
            videoEl.volume = 0.85;
            unmutePill.style.display = 'none';
            showToast('声音已开启');
          });
        }
        mStage.addEventListener('click', (e) => {
          if (e.target.closest('a, button, .m-player-ctrl, .bili-handoff-pill, .bili-unmute-pill')) return;
          ensureMobileVideoSrc();
          if (videoEl.paused) videoEl.play().catch(() => {});
          else videoEl.pause();
        });
        render();
      } else {
        render();
        let lastM = performance.now();
        function mRaf(now) {
          const dt = Math.max(0, Math.min(0.1, (now - lastM) / 1000));
          lastM = now;
          if (playing) {
            curSec = (curSec + dt * mSpeeds[mSpeedIdx]) % duration;
            render();
            dispatchDanmaku(curSec);
          }
          if (mMotion) mMotion.draw(curSec);
          requestAnimationFrame(mRaf);
        }
        requestAnimationFrame(mRaf);
      }

      if (playBtn) {
        playBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          if (videoEl) {
            if (!videoEl.getAttribute('src') && videoEl.dataset.src) {
              videoEl.setAttribute('src', videoEl.dataset.src);
            }
            if (videoEl.paused) videoEl.play().catch(() => {});
            else videoEl.pause();
            return;
          }
          playing = !playing;
          playBtn.textContent = playing ? '⏸' : '▶';
        });
      }
      document.getElementById('m-full-btn')?.addEventListener('click', (e) => {
        e.stopPropagation();
        if (!document.fullscreenElement) mStage.requestFullscreen?.().catch(() => {});
        else document.exitFullscreen?.().catch(() => {});
      });
      if (prog) {
        prog.addEventListener('click', async (e) => {
          e.stopPropagation();
          const r = prog.getBoundingClientRect();
          const ratio = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
          curSec = Math.floor(ratio * duration);
          if (videoEl && Number.isFinite(videoEl.duration) && videoEl.duration > 0) {
            videoEl.currentTime = Math.min(videoEl.duration - 0.1, ratio * videoEl.duration);
          }
          previousDmSec = curSec;
          render();
          if (mMotion) mMotion.draw(curSec);
          await postJSON(`/api/video/${bvid}/progress`, { time_sec: curSec });
          broadcastSync('progress', `手机端进度 ${fmtTime(curSec)}`, bvid, { time_sec: curSec });
        });
      }

      // Authentic Top-Right ⋮ Overflow Action Sheet + Speed Cycle + Desc Expand
      const moreBtn = document.getElementById('m-player-more-btn');
      const moreSheet = document.getElementById('m-player-more-sheet');
      if (moreBtn && moreSheet) {
        moreBtn.addEventListener('click', (e) => { e.stopPropagation(); moreSheet.classList.add('open'); });
        moreSheet.addEventListener('click', (e) => {
          if (e.target === moreSheet || e.target.closest('[data-close-sheet]')) moreSheet.classList.remove('open');
        });
        document.getElementById('m-speed-cycle-btn')?.addEventListener('click', () => {
          mSpeedIdx = (mSpeedIdx + 1) % mSpeeds.length;
          if (videoEl) videoEl.playbackRate = mSpeeds[mSpeedIdx];
          const lbl = document.getElementById('m-speed-val');
          if (lbl) lbl.textContent = `${mSpeeds[mSpeedIdx]}x ›`;
          showToast(`倍速已切换为 ${mSpeeds[mSpeedIdx]}x`);
        });
      }
      const mDescToggle = document.getElementById('m-desc-toggle');
      const mDescBody = document.getElementById('m-desc-body');
      if (mDescToggle && mDescBody) {
        mDescToggle.addEventListener('click', () => {
          const open = mDescBody.style.display === 'none';
          mDescBody.style.display = open ? 'block' : 'none';
          mDescToggle.textContent = open ? '⌃' : '⌄';
        });
      }

      // Authentic Bilibili Mobile Long-Press Like (650ms) -> Circular Charging Ring 一键三连!
      const likeTripleBtn = document.getElementById('m-like-triple-btn');
      if (likeTripleBtn) {
        let lpTimer = null;
        let lpFired = false;
        const chargeBtns = [
          likeTripleBtn,
          document.querySelector(`[data-m-action="coin"][data-bvid="${bvid}"]`),
          document.querySelector(`[data-m-action="favorite"][data-bvid="${bvid}"]`),
        ].filter(Boolean);

        const cancelCharge = () => {
          clearTimeout(lpTimer);
          chargeBtns.forEach((b) => b.classList.remove('charging'));
        };
        likeTripleBtn.addEventListener('pointerdown', () => {
          lpFired = false;
          chargeBtns.forEach((b) => b.classList.add('charging'));
          lpTimer = setTimeout(async () => {
            lpFired = true;
            cancelCharge();
            const { data } = await postJSON(`/api/video/${bvid}/action`, { action: 'triple' });
            if (data.ok) {
              updateMobileActionsInPlace(bvid, data.video || {});
              showToast('长按蓄力完成 · 一键三连成功！');
              broadcastSync('triple', '长按一键三连成功', bvid, { video: data.video, coins_left: data.coins_left });
            }
          }, 650);
        });
        likeTripleBtn.addEventListener('pointerup', cancelCharge);
        likeTripleBtn.addEventListener('pointerleave', cancelCharge);
        likeTripleBtn.addEventListener('click', (e) => {
          if (lpFired) { e.stopImmediatePropagation(); e.preventDefault(); lpFired = false; }
        }, true);
      }

      // Nested Comment Reply Toggle & Submit
      document.addEventListener('click', (e) => {
        const rb = e.target.closest('[data-m-reply-open]');
        if (!rb) return;
        const form = document.getElementById(`m-reply-form-${rb.dataset.mReplyOpen}`);
        if (form) {
          form.style.display = form.style.display === 'flex' ? 'none' : 'flex';
          if (form.style.display === 'flex') form.querySelector('input')?.focus();
        }
      });
      document.addEventListener('submit', async (e) => {
        const rForm = e.target.closest('.m-inline-reply-form');
        if (!rForm) return;
        e.preventDefault();
        const pid = rForm.dataset.parentId;
        const inp = rForm.querySelector('input[name="content"]');
        const content = (inp.value || '').trim();
        if (!content) return;
        const { data } = await postJSON(`/api/video/${rForm.dataset.bvid}/comments`, { content, parent_id: Number(pid) });
        if (data.ok && data.comment) {
          inp.value = '';
          rForm.style.display = 'none';
          const box = document.querySelector(`[data-sub-box="${pid}"]`);
          if (box) {
            box.style.display = 'block';
            const line = document.createElement('div');
            line.style.cssText = 'font-size:12px;line-height:1.45;margin-bottom:4px';
            line.innerHTML = `<span style="color:#00aeec;font-weight:500"></span>：`;
            line.querySelector('span').textContent = data.comment.author || '我';
            line.appendChild(document.createTextNode(data.comment.content));
            box.appendChild(line);
          }
          showToast('楼中楼回复成功');
        }
      });

      // Danmaku color cycler dot
      const dmColors = ['#ff6699', '#00aeec', '#ffd700', '#52c41a', '#ffffff'];
      let dmColorIdx = 0;
      const colorBtn = document.getElementById('m-dm-color-btn');
      const colorInp = document.getElementById('m-dm-color');
      if (colorBtn && colorInp) {
        colorBtn.addEventListener('click', () => {
          dmColorIdx = (dmColorIdx + 1) % dmColors.length;
          const c = dmColors[dmColorIdx];
          colorInp.value = c;
          colorBtn.style.background = c;
        });
      }

      const dmForm = document.getElementById('m-dm-form');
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
            spawnDm(dm.text, dm.color, dm.mode);
            const c = document.getElementById('m-dm-cnt');
            if (c && data.danmaku_count !== undefined) c.textContent = fmtCount(data.danmaku_count);
            showToast('弹幕已发送（三端实时同飞）');
            broadcastSync('danmaku', `手机端发弹幕「${text.slice(0, 12)}」`, bvid, {
              danmaku: dm,
              danmaku_count: data.danmaku_count,
            });
          }
        });
      }
    }

    // Mobile Comment Submit
    const mCmtForm = document.getElementById('m-cmt-form');
    if (mCmtForm) {
      mCmtForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const bvid = mCmtForm.dataset.bvid;
        const inp = mCmtForm.querySelector('input[name="content"]');
        const content = (inp.value || '').trim();
        if (!content) return;
        const { data } = await postJSON(`/api/video/${bvid}/comments`, { content });
        if (data.ok && data.comment) {
          inp.value = '';
          prependMobileComment(data.comment);
          showToast('评论成功');
          broadcastSync('comment', `手机端评论「${content.slice(0, 14)}」`, bvid, { comment: data.comment });
        }
      });
    }

    // Kakashi Mobile Channel Drawer (≡)
    const chanBtn = document.getElementById('m-open-chan-drawer');
    const chanSheet = document.getElementById('m-chan-sheet');
    if (chanBtn && chanSheet) {
      chanBtn.addEventListener('click', () => chanSheet.classList.add('open'));
      chanSheet.addEventListener('click', (e) => {
        if (e.target === chanSheet || e.target.closest('[data-close-sheet]')) chanSheet.classList.remove('open');
      });
    }

    // Mobile Mall Coupon Claim + Product Order Sheet
    const couponBtn = document.getElementById('m-claim-coupon-btn');
    if (couponBtn) {
      couponBtn.addEventListener('click', () => {
        couponBtn.textContent = '已领取 ✓';
        couponBtn.disabled = true;
        showToast('已领取 ¥27 新人券包');
      });
    }
    const mallSheet = document.getElementById('m-mall-sheet');
    let activeMallId = null;
    if (mallSheet) {
      document.querySelectorAll('[data-mall-item]').forEach((card) => {
        card.addEventListener('click', () => {
          activeMallId = card.dataset.mallItem;
          document.getElementById('m-ms-img').src = card.dataset.mallImg || '';
          document.getElementById('m-ms-title').textContent = card.dataset.mallTitle || '';
          document.getElementById('m-ms-tag').textContent = card.dataset.mallTag || '';
          document.getElementById('m-ms-price').textContent = card.dataset.mallPrice || '';
          mallSheet.classList.add('open');
        });
      });
      mallSheet.addEventListener('click', (e) => {
        if (e.target === mallSheet || e.target.closest('[data-close-sheet]')) mallSheet.classList.remove('open');
      });
      document.getElementById('m-ms-buy')?.addEventListener('click', async () => {
        if (!activeMallId) return;
        const { data } = await postJSON('/m/api/mall/order', { item_id: activeMallId });
        mallSheet.classList.remove('open');
        if (data.ok) {
          const badge = document.getElementById('m-mall-order-badge');
          if (badge) {
            badge.textContent = String(data.order_cnt || 1);
            badge.style.display = 'flex';
          }
          showToast(`已下单 ¥${data.price} · 可在「我的-会员购订单」查看`);
          broadcastSync('mall_order', `会员购下单 ${data.title || ''}`);
        } else {
          showToast(data.error || '下单失败');
        }
      });
    }

    // Mobile Clear History in Settings
    document.getElementById('m-clear-hist-btn')?.addEventListener('click', async () => {
      const { data } = await postJSON('/api/history/clear');
      if (data.ok) {
        showToast('已清理观看历史');
        broadcastSync('history_clear', '清理观看历史');
        location.reload();
      }
    });

    // Mobile interactive settings preference toggles
    document.querySelectorAll('[data-m-set-pref]').forEach((btn) => {
      const key = 'bili_m_pref_' + btn.dataset.mSetPref;
      const opts = (btn.dataset.options || '').split(',').filter(Boolean);
      const valEl = btn.querySelector('[data-val]');
      const saved = localStorage.getItem(key);
      if (saved && valEl) valEl.textContent = `${saved} ›`;
      btn.addEventListener('click', () => {
        if (!opts.length || !valEl) return;
        const cur = localStorage.getItem(key) || opts[0];
        const next = opts[(opts.indexOf(cur) + 1) % opts.length];
        localStorage.setItem(key, next);
        valEl.textContent = `${next} ›`;
        showToast(`已切换为：${next}`);
      });
    });

    // Mobile Dark Mode Toggle
    const initMTheme = () => {
      if (localStorage.getItem('bili_mobile_theme') === 'dark') {
        document.documentElement.setAttribute('data-m-theme', 'dark');
      }
    };
    initMTheme();
    document.getElementById('m-dark-toggle')?.addEventListener('click', () => {
      const dark = document.documentElement.getAttribute('data-m-theme') === 'dark';
      if (dark) {
        document.documentElement.removeAttribute('data-m-theme');
        localStorage.setItem('bili_mobile_theme', 'light');
        showToast('已切换至日间模式');
      } else {
        document.documentElement.setAttribute('data-m-theme', 'dark');
        localStorage.setItem('bili_mobile_theme', 'dark');
        showToast('已切换至夜间模式');
      }
    });
  });
})();
