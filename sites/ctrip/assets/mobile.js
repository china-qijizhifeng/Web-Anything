(function () {
  'use strict';

  function qs(sel, root) {
    return (root || document).querySelector(sel);
  }

  function qsa(sel, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(sel));
  }

  var toastTimer = null;
  function showToast(msg) {
    var el = qs('#m-toast');
    if (!el) return;
    el.textContent = msg;
    el.classList.add('is-show');
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      el.classList.remove('is-show');
    }, 2400);
  }

  function notifyDual(eventName, detail) {
    try {
      if (window.parent && window.parent !== window) {
        window.parent.postMessage(
          { type: 'ctrip-sync', source: 'mobile', event: eventName, detail: detail || {} },
          window.location.origin
        );
      }
    } catch (e) {
      // Ignore cross-origin frame errors
    }
  }

  function updateTabBadge(tabKey, count) {
    var badge = qs('[data-tab-badge="' + tabKey + '"]');
    if (!badge) return;
    var n = parseInt(count, 10) || 0;
    if (n > 0) {
      badge.textContent = n > 99 ? '99+' : String(n);
      badge.classList.remove('m-hide');
    } else {
      badge.textContent = '0';
      badge.classList.add('m-hide');
    }
  }

  // Pure geometric SVG QR matrix (21x21, zero <text>, zero external xmlns)
  function buildQrSvg(seedText) {
    var size = 21;
    var grid = [];
    for (var r = 0; r < size; r++) {
      grid[r] = [];
      for (var c = 0; c < size; c++) {
        grid[r][c] = 0;
      }
    }

    function drawFinder(sr, sc) {
      for (var dr = 0; dr < 7; dr++) {
        for (var dc = 0; dc < 7; dc++) {
          var border = dr === 0 || dr === 6 || dc === 0 || dc === 6;
          var core = dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4;
          grid[sr + dr][sc + dc] = border || core ? 1 : 0;
        }
      }
    }

    function isReserved(r, c) {
      if (r < 8 && c < 8) return true;
      if (r < 8 && c >= size - 8) return true;
      if (r >= size - 8 && c < 8) return true;
      if (r === 6 || c === 6) return true;
      return false;
    }

    drawFinder(0, 0);
    drawFinder(0, size - 7);
    drawFinder(size - 7, 0);

    for (var i = 8; i < size - 8; i++) {
      grid[6][i] = i % 2 === 0 ? 1 : 0;
      grid[i][6] = i % 2 === 0 ? 1 : 0;
    }

    var h = 2166136261;
    var text = String(seedText || 'CTRIP');
    for (var idx = 0; idx < text.length; idx++) {
      h ^= text.charCodeAt(idx);
      h = Math.imul(h, 16777619) >>> 0;
    }

    var state = h || 123456789;
    for (var rr = 0; rr < size; rr++) {
      for (var cc = 0; cc < size; cc++) {
        if (isReserved(rr, cc)) continue;
        state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
        grid[rr][cc] = (state >>> 28) % 2;
      }
    }

    var rects = ['<rect x="0" y="0" width="21" height="21" fill="#FFFFFF"></rect>'];
    for (var y = 0; y < size; y++) {
      for (var x = 0; x < size; x++) {
        if (grid[y][x]) {
          rects.push('<rect x="' + x + '" y="' + y + '" width="1" height="1" fill="#0F294D"></rect>');
        }
      }
    }
    return (
      '<svg viewBox="0 0 21 21" width="152" height="152" role="img" aria-label="电子核销二维码">' +
      rects.join('') +
      '</svg>'
    );
  }

  function openOverlay(id) {
    var el = qs('#' + id);
    if (el) el.classList.add('is-open');
  }

  function closeAllOverlays() {
    qsa('.m-overlay.is-open').forEach(function (el) {
      el.classList.remove('is-open');
    });
  }

  // 1. King Kong 2-Page Carousel
  function initKingKong() {
    var track = qs('#m-kk-track');
    if (!track) return;
    var page = 1;
    var dots = qsa('[data-kk-dot]');
    var switchBtn = qs('#m-kk-switch');

    function setPage(p) {
      page = p === 2 ? 2 : 1;
      track.classList.toggle('is-page-2', page === 2);
      dots.forEach(function (d) {
        d.classList.toggle('is-active', parseInt(d.getAttribute('data-kk-dot'), 10) === page);
      });
      if (switchBtn) {
        switchBtn.textContent = page === 1 ? '更多服务' : '返回主屏';
      }
    }

    dots.forEach(function (d) {
      d.addEventListener('click', function () {
        setPage(parseInt(d.getAttribute('data-kk-dot'), 10));
      });
    });

    if (switchBtn) {
      switchBtn.addEventListener('click', function () {
        setPage(page === 1 ? 2 : 1);
      });
    }

    var startX = 0;
    track.addEventListener('touchstart', function (e) {
      if (e.touches && e.touches.length) startX = e.touches[0].clientX;
    }, { passive: true });
    track.addEventListener('touchend', function (e) {
      if (!e.changedTouches || !e.changedTouches.length) return;
      var dx = e.changedTouches[0].clientX - startX;
      if (dx < -35) setPage(2);
      if (dx > 35) setPage(1);
    }, { passive: true });
  }

  // 2. Daily Sign-In FAB
  function initDailySignIn() {
    var btn = qs('#m-daily-signin-btn');
    if (!btn) return;
    btn.addEventListener('click', function () {
      btn.disabled = true;
      fetch('/api/mobile/daily-signin', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        body: JSON.stringify({})
      })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          btn.disabled = false;
          if (!data || !data.ok) {
            showToast('签到暂不可用，请稍后重试');
            return;
          }
          btn.classList.add('is-done');
          var lbl = qs('#m-daily-signin-label');
          if (lbl) lbl.textContent = btn.classList.contains('m-v2-hdr-link') ? '已签' : '已签到';
          var homePts = qs('#m-home-points');
          if (homePts && typeof data.points === 'number') homePts.textContent = String(data.points);
          var myPts = qs('#m-my-points');
          if (myPts && typeof data.points === 'number') myPts.textContent = String(data.points);
          if (typeof data.unread_count === 'number') {
            updateTabBadge('messages', data.unread_count);
          }
          if (data.already_signed_in) {
            showToast('今日已签到，当前积分 ' + data.points);
          } else {
            showToast('签到成功！+20 积分已入账（共 ' + data.points + ' 分）');
            if (location.pathname === '/m/community/tasks') location.reload();
            notifyDual('daily-signin', { points: data.points, unread_count: data.unread_count });
          }
        })
        .catch(function () {
          btn.disabled = false;
          showToast('网络开小差了，请稍后重试');
        });
    });
  }

  // 3. Universal Booking Bottom Sheet
  var activeBookCfg = null;

  function recalcBookTotal() {
    if (!activeBookCfg) return;
    var qtyEl = qs('#m-book-qty-val');
    var qty = qtyEl ? parseInt(qtyEl.textContent, 10) || 1 : 1;
    var unit = activeBookCfg.unitPrice || 0;
    var mode = activeBookCfg.mode || 'generic';
    var total = unit * qty;
    var note = '';

    if (mode === 'hotel') {
      var nights = activeBookCfg.nights || 1;
      var subtotal = unit * qty * nights;
      var coupon = subtotal >= 300 ? 30 : (subtotal >= 150 ? 15 : 0);
      total = Math.max(1, subtotal - coupon);
      note = qty + '间' + nights + '晚' + (coupon ? ' · 已享立减 ¥' + coupon : '');
    } else if (mode === 'car' && activeBookCfg.carMode === 'rental') {
      var diffChk = qs('#m-book-diff-return');
      var diffFee = diffChk && diffChk.checked ? 60 : 0;
      total = unit * qty + diffFee;
      note = qty + '天租期' + (diffFee ? ' · 含异地还车 ¥60' : ' · 同店取还');
    } else if (mode === 'train') {
      var seatSel = qs('#m-book-seat-select');
      var seatVal = seatSel ? seatSel.value : '二等座';
      var delta = seatVal === '商务座' ? 600 : (seatVal === '一等座' ? 220 : 0);
      total = (activeBookCfg.basePrice + delta) * qty;
      note = seatVal + ' × ' + qty + '张';
    } else if (mode === 'flight') {
      var cabinSel = qs('#m-book-cabin-select');
      var cabinVal = cabinSel ? cabinSel.value : activeBookCfg.cabin || 'economy';
      var fPrice = cabinVal === 'business' ? activeBookCfg.bizPrice : activeBookCfg.ecoPrice;
      total = fPrice * qty;
      note = (cabinVal === 'business' ? '公务舱' : '经济舱') + ' · 含税费';
    } else if (mode === 'vacation') {
      total = unit * qty;
      note = qty + '位成人出行';
    } else {
      note = '共 ' + qty + (activeBookCfg.unitLabel || '份');
    }

    var totalEl = qs('#m-book-total');
    var noteEl = qs('#m-book-price-note');
    var hiddenQty = qs('#m-book-qty-input');
    if (totalEl) totalEl.textContent = '¥' + total;
    if (noteEl) noteEl.textContent = note;
    if (hiddenQty) hiddenQty.value = String(qty);
  }

  function openBookingSheet(trigger) {
    var overlay = qs('#m-book-overlay');
    var form = qs('#m-book-form');
    if (!overlay || !form) return;

    var mode = trigger.getAttribute('data-book-mode') || 'ticket';
    var action = trigger.getAttribute('data-book-action') || '';
    var title = trigger.getAttribute('data-book-title') || '确认预订';
    var sub = trigger.getAttribute('data-book-sub') || '';
    var price = parseInt(trigger.getAttribute('data-book-price') || '0', 10) || 0;
    var unitLabel = trigger.getAttribute('data-book-unit') || '张';
    var qtyName = trigger.getAttribute('data-book-qty-name') || 'qty';
    var qtyLabel = trigger.getAttribute('data-book-qty-label') || '预订数量';
    var defaultQty = parseInt(trigger.getAttribute('data-book-qty-default') || '1', 10) || 1;
    var needDoc = trigger.getAttribute('data-book-need-doc') === '1';
    var dateVal = trigger.getAttribute('data-book-date') || '2026-11-04';
    var hideQty = trigger.getAttribute('data-book-hide-qty') === '1';

    var extraFields = {};
    try {
      extraFields = JSON.parse(trigger.getAttribute('data-book-fields') || '{}');
    } catch (e) {
      extraFields = {};
    }

    activeBookCfg = {
      mode: mode,
      unitPrice: price,
      basePrice: price,
      ecoPrice: parseInt(trigger.getAttribute('data-eco-price') || String(price), 10) || price,
      bizPrice: parseInt(trigger.getAttribute('data-biz-price') || String(price + 900), 10) || (price + 900),
      cabin: extraFields.cabin || 'economy',
      nights: parseInt(trigger.getAttribute('data-book-nights') || '1', 10) || 1,
      carMode: extraFields.mode || '',
      unitLabel: unitLabel,
      qtyName: qtyName,
      needDoc: needDoc
    };

    form.setAttribute('action', action);
    var tEl = qs('#m-book-sheet-title');
    var sEl = qs('#m-book-sheet-sub');
    if (tEl) tEl.textContent = title;
    if (sEl) sEl.textContent = sub;

    var hiddenWrap = qs('#m-book-hidden-fields');
    if (hiddenWrap) {
      hiddenWrap.innerHTML = '';
      Object.keys(extraFields).forEach(function (k) {
        var inp = document.createElement('input');
        inp.type = 'hidden';
        inp.name = k;
        inp.value = String(extraFields[k]);
        hiddenWrap.appendChild(inp);
      });
    }

    var dateInput = qs('#m-book-date');
    var dateRow = qs('#m-book-date-row');
    if (dateInput) dateInput.value = dateVal;
    if (dateRow) dateRow.classList.toggle('m-hide', mode === 'hotel');

    var qtyRow = qs('#m-book-qty-row');
    var qtyLblEl = qs('#m-book-qty-label');
    var qtyValEl = qs('#m-book-qty-val');
    var qtyInp = qs('#m-book-qty-input');
    if (qtyRow) qtyRow.classList.toggle('m-hide', hideQty);
    if (qtyLblEl) qtyLblEl.textContent = qtyLabel;
    if (qtyValEl) qtyValEl.textContent = String(defaultQty);
    if (qtyInp) {
      qtyInp.name = qtyName;
      qtyInp.value = String(defaultQty);
    }

    var docRow = qs('#m-book-doc-row');
    var docInp = qs('#m-book-doc');
    if (docRow) docRow.classList.toggle('m-hide', !needDoc);
    if (docInp) docInp.required = needDoc;

    var seatRow = qs('#m-book-seat-row');
    if (seatRow) seatRow.classList.toggle('m-hide', mode !== 'train');
    var cabinRow = qs('#m-book-cabin-row');
    var cabinSel = qs('#m-book-cabin-select');
    if (cabinRow) cabinRow.classList.toggle('m-hide', mode !== 'flight');
    if (cabinSel && activeBookCfg.cabin) cabinSel.value = activeBookCfg.cabin;

    var diffRow = qs('#m-book-diff-row');
    var diffChk = qs('#m-book-diff-return');
    if (diffRow) diffRow.classList.toggle('m-hide', !(mode === 'car' && activeBookCfg.carMode === 'rental'));
    var pageSameSwitch = qs('#m-car-same-switch');
    if (diffChk && pageSameSwitch) diffChk.checked = !pageSameSwitch.checked;

    var errEl = qs('#m-book-error');
    if (errEl) {
      errEl.textContent = '';
      errEl.classList.add('m-hide');
    }

    recalcBookTotal();
    openOverlay('m-book-overlay');
  }

  function initBookingSheet() {
    var form = qs('#m-book-form');
    if (!form) return;

    var minusBtn = qs('#m-book-qty-minus');
    var plusBtn = qs('#m-book-qty-plus');
    var qtyValEl = qs('#m-book-qty-val');

    if (minusBtn && qtyValEl) {
      minusBtn.addEventListener('click', function () {
        var n = Math.max(1, (parseInt(qtyValEl.textContent, 10) || 1) - 1);
        qtyValEl.textContent = String(n);
        recalcBookTotal();
      });
    }
    if (plusBtn && qtyValEl) {
      plusBtn.addEventListener('click', function () {
        var n = Math.min(10, (parseInt(qtyValEl.textContent, 10) || 1) + 1);
        qtyValEl.textContent = String(n);
        recalcBookTotal();
      });
    }

    var seatSel = qs('#m-book-seat-select');
    if (seatSel) seatSel.addEventListener('change', recalcBookTotal);

    var cabinSel = qs('#m-book-cabin-select');
    if (cabinSel) cabinSel.addEventListener('change', recalcBookTotal);

    var diffChk = qs('#m-book-diff-return');
    if (diffChk) diffChk.addEventListener('change', recalcBookTotal);

    qsa('[data-pax-fill]').forEach(function (chip) {
      chip.addEventListener('click', function () {
        qsa('[data-pax-fill]').forEach(function (c) { c.classList.remove('is-active'); });
        chip.classList.add('is-active');
        var nameInp = qs('#m-book-passenger');
        var phoneInp = qs('#m-book-phone');
        var docInp = qs('#m-book-doc');
        if (nameInp) nameInp.value = chip.getAttribute('data-pax-name') || '';
        if (phoneInp) phoneInp.value = chip.getAttribute('data-pax-phone') || '';
        if (docInp) docInp.value = chip.getAttribute('data-pax-doc') || '';
      });
    });

    form.addEventListener('submit', function (e) {
      e.preventDefault();
      var errEl = qs('#m-book-error');
      var submitBtn = qs('#m-book-submit');
      var passenger = (qs('#m-book-passenger') && qs('#m-book-passenger').value || '').trim();
      var phone = (qs('#m-book-phone') && qs('#m-book-phone').value || '').trim();
      var doc = (qs('#m-book-doc') && qs('#m-book-doc').value || '').trim().toUpperCase();

      if (passenger.length < 2) {
        if (errEl) { errEl.textContent = '请填写至少2个字符的出行人姓名'; errEl.classList.remove('m-hide'); }
        return;
      }
      if (!/^1\d{10}$/.test(phone)) {
        if (errEl) { errEl.textContent = '请输入有效的11位中国大陆手机号'; errEl.classList.remove('m-hide'); }
        return;
      }
      if (activeBookCfg && activeBookCfg.needDoc && !/^\d{17}[\dXx]$/.test(doc)) {
        if (errEl) { errEl.textContent = '请输入有效的18位身份证号码'; errEl.classList.remove('m-hide'); }
        return;
      }

      var payload = {};
      var fd = new FormData(form);
      fd.forEach(function (v, k) { payload[k] = v; });
      var diffChkNow = qs('#m-book-diff-return');
      if (diffChkNow && !qs('#m-book-diff-row').classList.contains('m-hide')) {
        payload.diff_return = diffChkNow.checked ? '1' : '0';
      }

      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = '正在提交...';
      }

      fetch(form.getAttribute('action'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        body: JSON.stringify(payload)
      })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          if (data && data.ok) {
            notifyDual('order-created', { order_id: data.order_id });
            window.location.href = data.redirect || '/m/trips';
          } else {
            if (errEl) {
              errEl.textContent = (data && data.error) || '提交失败，请检查填写信息';
              errEl.classList.remove('m-hide');
            }
            if (submitBtn) {
              submitBtn.disabled = false;
              submitBtn.textContent = '立即支付并预订';
            }
          }
        })
        .catch(function () {
          if (errEl) {
            errEl.textContent = '网络请求异常，请重试';
            errEl.classList.remove('m-hide');
          }
          if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.textContent = '立即支付并预订';
          }
        });
    });
  }

  // 4. Ticket Detail: Quick Date Pills & Left SKU Group Nav
  function initTicketDetail() {
    var dateBtns = qsa('[data-quick-date]');
    if (dateBtns.length) {
      dateBtns.forEach(function (btn) {
        btn.addEventListener('click', function () {
          dateBtns.forEach(function (b) { b.classList.remove('is-active'); });
          btn.classList.add('is-active');
          var iso = btn.getAttribute('data-quick-date');
          qsa('[data-book-trigger]').forEach(function (t) {
            t.setAttribute('data-book-date', iso);
          });
        });
      });
    }

    var groupBtns = qsa('[data-sku-group-btn]');
    if (groupBtns.length) {
      groupBtns.forEach(function (btn) {
        btn.addEventListener('click', function () {
          groupBtns.forEach(function (b) { b.classList.remove('is-active'); });
          btn.classList.add('is-active');
          var grp = btn.getAttribute('data-sku-group-btn');
          qsa('[data-sku-group]').forEach(function (card) {
            var match = grp === 'ALL' || card.getAttribute('data-sku-group') === grp;
            card.classList.toggle('m-hide', !match);
          });
        });
      });
    }
  }

  // 5. Cars Page Controls
  function initCarsPage() {
    var catBtns = qsa('[data-car-cat-btn]');
    if (catBtns.length) {
      catBtns.forEach(function (btn) {
        btn.addEventListener('click', function () {
          catBtns.forEach(function (b) { b.classList.remove('is-active'); });
          btn.classList.add('is-active');
          var cat = btn.getAttribute('data-car-cat-btn');
          var shown = 0;
          qsa('[data-car-cat]').forEach(function (card) {
            var ok = cat === '全部' || card.getAttribute('data-car-cat') === cat;
            card.classList.toggle('m-hide', !ok);
            if (ok) shown++;
          });
          var empty = qs('#m-car-empty');
          if (empty) empty.classList.toggle('m-hide', shown > 0);
        });
      });
    }

    var segBtns = qsa('[data-transfer-seg]');
    var segInput = qs('#m-transfer-type-input');
    if (segBtns.length) {
      segBtns.forEach(function (btn) {
        btn.addEventListener('click', function () {
          segBtns.forEach(function (b) { b.classList.remove('is-active'); });
          btn.classList.add('is-active');
          var val = btn.getAttribute('data-transfer-seg');
          if (segInput) segInput.value = val;
          var aInp = qs('#m-transfer-airport');
          var dInp = qs('#m-transfer-dropoff');
          if (aInp && dInp) {
            aInp.placeholder = val === 'dropoff' ? '选择送达机场' : '请关联航班行程';
            dInp.placeholder = val === 'dropoff' ? '输入上车地点' : '输入目的地';
          }
          qsa('[data-book-trigger][data-book-mode="car"]').forEach(function (t) {
            try {
              var f = JSON.parse(t.getAttribute('data-book-fields') || '{}');
              f.transfer_type = val;
              t.setAttribute('data-book-fields', JSON.stringify(f));
            } catch (e) {}
          });
        });
      });
    }

    var transferSearchBtn = qs('#m-transfer-query-btn');
    if (transferSearchBtn) {
      transferSearchBtn.addEventListener('click', function () {
        var aVal = (qs('#m-transfer-airport') && qs('#m-transfer-airport').value || '').trim();
        var dVal = (qs('#m-transfer-dropoff') && qs('#m-transfer-dropoff').value || '').trim();
        qsa('[data-book-trigger][data-book-mode="car"]').forEach(function (t) {
          try {
            var f = JSON.parse(t.getAttribute('data-book-fields') || '{}');
            if (aVal) f.pickup = aVal;
            if (dVal) f.dropoff = dVal;
            t.setAttribute('data-book-fields', JSON.stringify(f));
          } catch (e) {}
        });
        showToast('已为您匹配接送机专车报价');
        var list = qs('#m-transfer-list');
        if (list) list.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
    }
  }

  // 6. Origin/Destination Swapper
  function initSwapButtons() {
    qsa('[data-swap-pair]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var ids = (btn.getAttribute('data-swap-pair') || '').split(',');
        if (ids.length !== 2) return;
        var a = qs('#' + ids[0].trim());
        var b = qs('#' + ids[1].trim());
        if (a && b) {
          var tmp = a.value;
          a.value = b.value;
          b.value = tmp;
        }
      });
    });
  }

  // 7. Hotels Price & Star Bottom Sheet + Favorite Toggle
  function initHotelsControls() {
    var overlay = qs('#m-hotel-price-overlay');
    if (overlay) {
      var minInp = qs('#m-ps-min');
      var maxInp = qs('#m-ps-max');
      var starInp = qs('#m-ps-star');
      var priceChips = qsa('[data-price-range]', overlay);
      var starChips = qsa('[data-star-val]', overlay);

      priceChips.forEach(function (chip) {
        chip.addEventListener('click', function () {
          var active = chip.classList.contains('is-active');
          priceChips.forEach(function (c) { c.classList.remove('is-active'); });
          if (!active) {
            chip.classList.add('is-active');
            if (minInp) minInp.value = chip.getAttribute('data-min') || '';
            if (maxInp) maxInp.value = chip.getAttribute('data-max') || '';
          } else {
            if (minInp) minInp.value = '';
            if (maxInp) maxInp.value = '';
          }
        });
      });

      starChips.forEach(function (chip) {
        chip.addEventListener('click', function () {
          chip.classList.toggle('is-active');
          var vals = starChips
            .filter(function (c) { return c.classList.contains('is-active'); })
            .map(function (c) { return c.getAttribute('data-star-val'); });
          if (starInp) starInp.value = vals.join(',');
        });
      });

      var clearBtn = qs('#m-ps-clear');
      if (clearBtn) {
        clearBtn.addEventListener('click', function () {
          priceChips.forEach(function (c) { c.classList.remove('is-active'); });
          starChips.forEach(function (c) { c.classList.remove('is-active'); });
          if (minInp) minInp.value = '';
          if (maxInp) maxInp.value = '';
          if (starInp) starInp.value = '';
        });
      }
    }

    // Hotel Favorite Toggle
    qsa('[data-fav-toggle]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var payload = {
          item_type: btn.getAttribute('data-item-type') || 'hotel',
          item_id: btn.getAttribute('data-item-id') || '',
          title: btn.getAttribute('data-item-title') || '',
          city: btn.getAttribute('data-item-city') || '',
          price: btn.getAttribute('data-item-price') || 0,
          score: btn.getAttribute('data-item-score') || 4.8,
          image: btn.getAttribute('data-item-image') || '',
          url: btn.getAttribute('data-item-url') || ''
        };
        fetch('/api/favorites/toggle', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
          body: JSON.stringify(payload)
        })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            if (!data || !data.ok) return;
            btn.classList.toggle('is-fav', !!data.favorited);
            var lbl = qs('[data-fav-label]', btn);
            if (lbl) lbl.textContent = data.favorited ? '已收藏' : '收藏';
            showToast(data.favorited ? '已加入收藏夹（双端同步）' : '已取消收藏');
            notifyDual('favorite-toggle', { favorited: data.favorited, count: data.count });
          })
          .catch(function () {
            showToast('收藏操作失败，请重试');
          });
      });
    });
  }

  // 8. Messages Center
  function initMessagesPage() {
    var titleEl = qs('#m-msg-title-count');
    function syncMsgHeading(unread) {
      if (titleEl) {
        titleEl.textContent = unread > 0 ? '消息 (' + unread + ')' : '消息';
      }
      updateTabBadge('messages', unread);
    }

    qsa('[data-msg-read]').forEach(function (card) {
      card.addEventListener('click', function (e) {
        if (e.target && e.target.closest('[data-msg-delete]')) return;
        var msgId = card.getAttribute('data-msg-read');
        var body = qs('[data-msg-body]', card);
        if (body) body.classList.toggle('m-clamp-2');
        if (!card.classList.contains('is-unread')) return;
        fetch('/api/messages/' + msgId + '/read', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
          body: JSON.stringify({})
        })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            if (data && data.ok) {
              card.classList.remove('is-unread');
              var dot = qs('.m-unread-dot', card);
              if (dot) dot.remove();
              syncMsgHeading(data.unread_count);
              notifyDual('message-read', { unread_count: data.unread_count });
            }
          });
      });
    });

    var readAllBtn = qs('#m-msg-read-all');
    if (readAllBtn) {
      readAllBtn.addEventListener('click', function () {
        fetch('/api/messages/read-all', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
          body: JSON.stringify({})
        })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            if (data && data.ok) {
              qsa('.m-msg-item.is-unread').forEach(function (el) { el.classList.remove('is-unread'); });
              qsa('.m-unread-dot').forEach(function (d) { d.remove(); });
              qsa('[data-cat-badge]').forEach(function (b) { b.classList.add('m-hide'); });
              syncMsgHeading(0);
              showToast('已全部标为已读');
              notifyDual('message-read-all', { unread_count: 0 });
            }
          });
      });
    }

    qsa('[data-msg-delete]').forEach(function (btn) {
      btn.addEventListener('click', function (e) {
        e.stopPropagation();
        var msgId = btn.getAttribute('data-msg-delete');
        fetch('/api/messages/' + msgId + '/delete', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
          body: JSON.stringify({})
        })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            if (data && data.ok) {
              var card = btn.closest('.m-msg-item');
              if (card) card.remove();
              syncMsgHeading(data.unread_count);
              showToast('消息已删除');
              notifyDual('message-delete', { unread_count: data.unread_count });
            }
          });
      });
    });
  }

  // 9. Trips Page: QR Boarding Pass / E-Voucher, Online Check-In, Cancel, Right Filter Drawer
  function openQrModal(info) {
    var overlay = qs('#m-qr-overlay');
    if (!overlay) return;
    var head = qs('#m-qr-head-title');
    var title = qs('#m-qr-order-title');
    var sub = qs('#m-qr-order-sub');
    var bpGrid = qs('#m-qr-bp-grid');
    var seatV = qs('#m-qr-seat');
    var gateV = qs('#m-qr-gate');
    var paxV = qs('#m-qr-pax');
    var codeV = qs('#m-qr-verify-code');
    var frame = qs('#m-qr-svg-box');
    var tip = qs('#m-qr-tip');

    if (head) head.textContent = info.label || '电子出行凭证';
    if (title) title.textContent = info.title || '';
    if (sub) sub.textContent = '订单号 ' + (info.order_id || '') + ' · ' + (info.travel_date || '');
    if (bpGrid) {
      var hasSeat = Boolean(info.seat_no || info.gate);
      bpGrid.classList.toggle('m-hide', !hasSeat);
      if (seatV) seatV.textContent = info.seat_no || '-';
      if (gateV) gateV.textContent = info.gate || '-';
      if (paxV) paxV.textContent = info.passenger || '-';
    }
    if (codeV) codeV.textContent = '核销码：' + (info.verify_code || info.order_id);
    if (frame) frame.innerHTML = buildQrSvg((info.order_id || '') + '|' + (info.verify_code || ''));
    if (tip) tip.textContent = info.tip || '请向工作人员出示此电子二维码核验使用';

    openOverlay('m-qr-overlay');
  }

  function initTripsPage() {
    var root = qs('#m-trips-page');
    if (!root) return;

    if (root.getAttribute('data-created') === '1') {
      showToast('预订成功！订单已同步至行程中心');
      notifyDual('order-created', { order_id: root.getAttribute('data-highlight') || '' });
    }

    // Filter drawer chips
    var drawer = qs('#m-trip-filter-overlay');
    if (drawer) {
      var statusInp = qs('#m-tf-status');
      var kindInp = qs('#m-tf-kind');
      var sChips = qsa('[data-tf-status]', drawer);
      var kChips = qsa('[data-tf-kind]', drawer);

      sChips.forEach(function (c) {
        c.addEventListener('click', function () {
          sChips.forEach(function (x) { x.classList.remove('is-active'); });
          c.classList.add('is-active');
          if (statusInp) statusInp.value = c.getAttribute('data-tf-status') || '';
        });
      });

      kChips.forEach(function (c) {
        c.addEventListener('click', function () {
          kChips.forEach(function (x) { x.classList.remove('is-active'); });
          c.classList.add('is-active');
          if (kindInp) kindInp.value = c.getAttribute('data-tf-kind') || 'all';
        });
      });

      var resetBtn = qs('#m-tf-reset');
      if (resetBtn) {
        resetBtn.addEventListener('click', function () {
          sChips.forEach(function (x) { x.classList.toggle('is-active', x.getAttribute('data-tf-status') === ''); });
          kChips.forEach(function (x) { x.classList.toggle('is-active', x.getAttribute('data-tf-kind') === 'all'); });
          if (statusInp) statusInp.value = '';
          if (kindInp) kindInp.value = 'all';
        });
      }
    }

    // Online Check-In
    qsa('[data-checkin-btn]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var orderId = btn.getAttribute('data-checkin-btn');
        btn.disabled = true;
        fetch('/api/mobile/checkin', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
          body: JSON.stringify({ order_id: orderId, seat_pref: 'window' })
        })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            btn.disabled = false;
            if (!data || !data.ok) {
              showToast((data && data.error) || '暂不可办理值机');
              return;
            }
            var bp = data.boarding_pass;
            btn.textContent = bp.kind === 'flight' ? '查看登机牌 (' + bp.seat_no + ')' : '查看电子客票 (' + bp.seat_no + ')';
            if (typeof data.unread_count === 'number') {
              updateTabBadge('messages', data.unread_count);
            }
            openQrModal({
              label: bp.label,
              order_id: bp.order_id,
              title: bp.title,
              travel_date: bp.travel_date,
              seat_no: bp.seat_no,
              gate: bp.gate,
              passenger: bp.passenger,
              verify_code: bp.verify_code,
              tip: bp.boarding
            });
            showToast('在线选座/值机成功：座位 ' + bp.seat_no);
            notifyDual('checkin', { order_id: orderId, seat_no: bp.seat_no });
          })
          .catch(function () {
            btn.disabled = false;
            showToast('网络请求失败，请重试');
          });
      });
    });

    // View Voucher / Already Checked-In Boarding Pass
    qsa('[data-voucher-btn]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        openQrModal({
          label: btn.getAttribute('data-v-label') || '电子出行凭证',
          order_id: btn.getAttribute('data-v-id') || '',
          title: btn.getAttribute('data-v-title') || '',
          travel_date: btn.getAttribute('data-v-date') || '',
          seat_no: btn.getAttribute('data-v-seat') || '',
          gate: btn.getAttribute('data-v-gate') || '',
          passenger: btn.getAttribute('data-v-pax') || '',
          verify_code: btn.getAttribute('data-v-code') || '',
          tip: btn.getAttribute('data-v-tip') || '请出示电子二维码扫码核验'
        });
      });
    });

    // Cancel Order Modal
    var pendingCancelId = '';
    var pendingCancelCard = null;
    qsa('[data-cancel-trigger]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        pendingCancelId = btn.getAttribute('data-cancel-trigger');
        pendingCancelCard = btn.closest('.m-trip-card');
        var lbl = qs('#m-cancel-order-label');
        if (lbl) lbl.textContent = btn.getAttribute('data-cancel-title') + '（' + pendingCancelId + '）';
        openOverlay('m-cancel-overlay');
      });
    });

    var confirmCancelBtn = qs('#m-cancel-confirm-btn');
    if (confirmCancelBtn) {
      confirmCancelBtn.addEventListener('click', function () {
        if (!pendingCancelId) return;
        confirmCancelBtn.disabled = true;
        fetch('/api/mobile/orders/' + encodeURIComponent(pendingCancelId) + '/cancel', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
          body: JSON.stringify({})
        })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            confirmCancelBtn.disabled = false;
            closeAllOverlays();
            if (!data || !data.ok) {
              showToast((data && data.error) || '取消失败');
              return;
            }
            if (pendingCancelCard) {
              var badge = qs('.m-status-badge', pendingCancelCard);
              if (badge) {
                badge.textContent = '已取消';
                badge.className = 'm-status-badge m-status-badge--cancel';
              }
              qsa('[data-checkin-btn],[data-voucher-btn],[data-cancel-trigger]', pendingCancelCard).forEach(function (b) {
                b.remove();
              });
            }
            if (typeof data.upcoming_count === 'number') updateTabBadge('trips', data.upcoming_count);
            if (typeof data.unread_count === 'number') updateTabBadge('messages', data.unread_count);
            showToast('订单已取消，预计原路退回 ¥' + data.refund_amount);
            notifyDual('order-cancelled', { order_id: pendingCancelId });
          })
          .catch(function () {
            confirmCancelBtn.disabled = false;
            showToast('网络请求失败，请重试');
          });
      });
    }
  }

  // 10. Community Feed & L2 Detail Page: SQLite Like, Comment, Follow, Gallery & TripAsk
  function initCommunityPage() {
    var searchToggle = qs('#m-comm-search-toggle');
    var searchBar = qs('#m-comm-search-bar');
    if (searchToggle && searchBar) {
      searchToggle.addEventListener('click', function () {
        searchBar.classList.toggle('m-hide');
        var inp = qs('input', searchBar);
        if (inp && !searchBar.classList.contains('m-hide')) inp.focus();
      });
    }

    qsa('[data-buddy-greet]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var name = btn.getAttribute('data-buddy-greet') || '搭子';
        btn.textContent = '已打招呼 ✓';
        btn.disabled = true;
        showToast('已向 ' + name + ' 发送约伴招呼');
      });
    });

    // Gallery thumbnail switcher on /m/community/<slug>
    var detailHero = qs('#m-comm-detail-hero');
    var thumbs = qsa('[data-comm-gallery-thumb]');
    if (detailHero && thumbs.length) {
      thumbs.forEach(function (tb) {
        tb.addEventListener('click', function () {
          var src = tb.getAttribute('data-comm-gallery-thumb');
          if (src) detailHero.src = src;
          thumbs.forEach(function (x) {
            x.style.borderColor = x === tb ? '#0086F6' : 'transparent';
          });
        });
      });
    }

    // Real SQLite Like Toggle (Feed & Detail)
    qsa('[data-comm-like]').forEach(function (btn) {
      btn.addEventListener('click', function (e) {
        e.preventDefault();
        e.stopPropagation();
        var slug = btn.getAttribute('data-comm-like');
        if (!slug) return;
        btn.disabled = true;
        fetch('/api/mobile/community/' + encodeURIComponent(slug) + '/like', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
          body: JSON.stringify({})
        })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            btn.disabled = false;
            if (!data || !data.ok) {
              showToast((data && data.error) || '点赞失败');
              return;
            }
            var liked = !!data.liked;
            qsa('[data-comm-like="' + slug + '"]').forEach(function (b) {
              b.classList.toggle('is-liked', liked);
              b.style.color = liked ? '#FF4D4F' : (b.classList.contains('m-comm-act-item') ? '#1F2937' : '#0F294D');
              if (!b.classList.contains('m-comm-act-item')) {
                b.style.borderColor = liked ? '#FF4D4F' : '#CBD5E1';
                b.style.background = liked ? '#FFF1F2' : '#FFFFFF';
              }
              var svg = qs('svg', b);
              if (svg) svg.setAttribute('fill', liked ? '#FF4D4F' : 'none');
            });
            qsa('[data-like-count="' + slug + '"]').forEach(function (el) {
              el.textContent = String(data.likes_count);
            });
            qsa('[data-like-label="' + slug + '"]').forEach(function (el) {
              el.textContent = liked ? '已点赞' : '点赞';
            });
            showToast(liked ? '已点赞该攻略 👍' : '已取消点赞');
          })
          .catch(function () {
            btn.disabled = false;
            showToast('网络开小差了，请稍后重试');
          });
      });
    });

    // Real SQLite Follow Author Toggle (Feed & Detail)
    qsa('[data-comm-follow="1"]').forEach(function (btn) {
      btn.addEventListener('click', function (e) {
        e.preventDefault();
        e.stopPropagation();
        var author = btn.getAttribute('data-author') || '';
        if (!author) return;
        btn.disabled = true;
        fetch('/api/mobile/community/follow', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
          body: JSON.stringify({ author: author })
        })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            btn.disabled = false;
            if (!data || !data.ok) return;
            var flw = !!data.followed;
            qsa('[data-comm-follow="1"]').forEach(function (b) {
              if (b.getAttribute('data-author') !== author) return;
              b.classList.toggle('is-followed', flw);
              b.textContent = flw ? '已关注 ✓' : '关注';
              b.style.background = flw ? '#0086F6' : '';
              b.style.color = flw ? '#FFFFFF' : '';
              b.style.borderColor = flw ? '#0086F6' : '';
            });
            showToast(flw ? ('已关注 ' + author) : ('已取消关注 ' + author));
          })
          .catch(function () {
            btn.disabled = false;
          });
      });
    });

    // Inline Quick Comment Form on Feed Cards
    qsa('[data-comm-inline-form]').forEach(function (form) {
      form.addEventListener('submit', function (e) {
        e.preventDefault();
        var slug = form.getAttribute('data-comm-inline-form');
        var inp = qs('input[name="content"]', form);
        var txt = inp ? inp.value.trim() : '';
        if (!slug || !txt) {
          showToast('请输入评论内容');
          return;
        }
        fetch('/api/mobile/community/' + encodeURIComponent(slug) + '/comment', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
          body: JSON.stringify({ content: txt })
        })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            if (!data || !data.ok) {
              showToast((data && data.error) || '发表评论失败');
              return;
            }
            if (inp) inp.value = '';
            qsa('[data-comment-count="' + slug + '"]').forEach(function (el) {
              el.textContent = String(data.comment_count);
            });
            showToast('评论已发表并保存 ✓');
          })
          .catch(function () {
            showToast('网络开小差了，请稍后重试');
          });
      });
    });

    // Full Comment Form on /m/community/<slug> Detail Page
    var detailForm = qs('#m-comm-detail-comment-form');
    if (detailForm) {
      detailForm.addEventListener('submit', function (e) {
        e.preventDefault();
        var slug = detailForm.getAttribute('data-slug');
        var inp = qs('#m-comm-detail-input');
        var txt = inp ? inp.value.trim() : '';
        if (!slug || !txt) {
          showToast('请输入评论内容');
          return;
        }
        fetch('/api/mobile/community/' + encodeURIComponent(slug) + '/comment', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
          body: JSON.stringify({ content: txt })
        })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            if (!data || !data.ok || !data.comment) {
              showToast((data && data.error) || '发表评论失败');
              return;
            }
            if (inp) inp.value = '';
            var empty = qs('#m-comm-empty-msg');
            if (empty) empty.remove();
            var list = qs('#m-comm-comments-list');
            if (list) {
              var c = data.comment;
              var item = document.createElement('div');
              item.style.cssText = 'padding:9px 10px;background:#F0F7FF;border-radius:9px;border:1px solid #BFDBFE;';
              item.innerHTML =
                '<div style="display:flex;align-items:center;justify-content:space-between;gap:6px;margin-bottom:4px;">' +
                  '<div style="display:flex;align-items:center;gap:6px;">' +
                    '<img src="' + escapeHtml(c.avatar) + '" alt="' + escapeHtml(c.author) + '" style="width:20px;height:20px;border-radius:50%;object-fit:cover;">' +
                    '<strong style="font-size:12px;color:#0F294D;">' + escapeHtml(c.author) + '</strong>' +
                  '</div>' +
                  '<span style="font-size:10.5px;color:#94A3B8;">' + escapeHtml(c.created_at) + '</span>' +
                '</div>' +
                '<div style="font-size:12.5px;color:#334155;line-height:1.55;">' + escapeHtml(c.content) + '</div>';
              list.insertBefore(item, list.firstChild);
            }
            qsa('[data-comment-count="' + slug + '"]').forEach(function (el) {
              el.textContent = String(data.comment_count);
            });
            showToast('评论已发表并保存 ✓');
          })
          .catch(function () {
            showToast('网络开小差了，请稍后重试');
          });
      });
    }

    // TripAsk Overlay Submit Form
    var askForm = qs('#m-trip-ask-form');
    if (askForm) {
      askForm.addEventListener('submit', function (e) {
        e.preventDefault();
        var inp = qs('#m-trip-ask-input');
        var q = inp ? inp.value.trim() : '';
        if (q.length < 2) {
          showToast('请输入至少 2 个字的求助问题');
          return;
        }
        fetch('/api/mobile/community/trip-ask', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
          body: JSON.stringify({ question: q })
        })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            if (!data || !data.ok) {
              showToast((data && data.error) || '发布失败');
              return;
            }
            if (inp) inp.value = '';
            var head = qs('#m-trip-ask-headline');
            if (head) head.textContent = q;
            var list = qs('#m-trip-ask-list');
            if (list && data.asks && data.asks.length) {
              list.innerHTML = data.asks.map(function (a) {
                return '<div style="padding:9px 10px;background:#F6F8FB;border-radius:9px;border:1px solid #E5EAF2;">' +
                  '<div style="font-size:12.5px;font-weight:700;color:#0F294D;">' + escapeHtml(a.question) + '</div>' +
                  '<div style="font-size:11.5px;color:#455873;margin-top:4px;line-height:1.5;">' + escapeHtml(a.answer) + '</div>' +
                  '<div style="font-size:10px;color:#8592A6;margin-top:4px;">' + escapeHtml(a.author + ' · ' + a.created_at) + '</div>' +
                '</div>';
              }).join('');
            }
            showToast('求助已发布到同路人社区 ✓');
          })
          .catch(function () {
            showToast('网络开小差了，请稍后重试');
          });
      });
    }
  }

  function escapeHtml(str) {
    return String(str || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  // Global Event Delegation for Overlays & Booking Triggers
  document.addEventListener('click', function (e) {
    var openBtn = e.target.closest('[data-open-overlay]');
    if (openBtn) {
      e.preventDefault();
      openOverlay(openBtn.getAttribute('data-open-overlay'));
      return;
    }

    var closeBtn = e.target.closest('[data-close-overlay]');
    if (closeBtn) {
      e.preventDefault();
      closeAllOverlays();
      return;
    }

    if (e.target.classList && e.target.classList.contains('m-overlay')) {
      closeAllOverlays();
      return;
    }

    var bookBtn = e.target.closest('[data-book-trigger]');
    if (bookBtn) {
      e.preventDefault();
      openBookingSheet(bookBtn);
    }
  });

  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') closeAllOverlays();
  });

  function initV2NativeEnhancements() {
    // 1. Expandable "+14个更多产品" Drawer on /m
    var moreBtn = qs('#m-v2-more-toggle');
    var moreDrawer = qs('#m-v2-more-drawer');
    var moreLabel = qs('#m-v2-more-label');
    if (moreBtn && moreDrawer) {
      moreBtn.addEventListener('click', function () {
        var isHidden = moreDrawer.classList.toggle('m-hide');
        moreBtn.setAttribute('aria-expanded', isHidden ? 'false' : 'true');
        if (moreLabel) moreLabel.textContent = isHidden ? '+14个更多产品' : '收起更多产品';
      });
    }

    // 2. Home Waterfall Feed Category Filter Tabs
    var feedTabs = qsa('[data-feed-filter]');
    if (feedTabs.length) {
      feedTabs.forEach(function (tab) {
        tab.addEventListener('click', function () {
          var kind = tab.getAttribute('data-feed-filter') || 'all';
          feedTabs.forEach(function (t) {
            t.classList.toggle('is-active', t === tab);
          });
          qsa('#m-home-feed-grid [data-feed-kind]').forEach(function (card) {
            var match = kind === 'all' || card.getAttribute('data-feed-kind') === kind;
            card.classList.toggle('m-hide', !match);
          });
        });
      });
    }

    // 3. Hotel Live Points Deduction Toggle
    var ptsToggle = qs('#m-hotel-pts-toggle');
    if (ptsToggle) {
      var saveAmt = parseInt(ptsToggle.getAttribute('data-pts-save') || '14', 10) || 14;
      var hintEl = qs('#m-pts-deduct-hint');
      ptsToggle.addEventListener('change', function () {
        var on = !!ptsToggle.checked;
        qsa('[data-hotel-price]').forEach(function (el) {
          var base = parseInt(el.getAttribute('data-hotel-price') || '0', 10) || 0;
          var shown = on ? Math.max(1, base - saveAmt) : base;
          el.innerHTML = '¥' + shown + '<small>起</small>';
        });
        if (hintEl) {
          hintEl.textContent = on ? ('已按积分抵扣 ¥' + saveAmt + ' 显示折后价') : '打开开关看积分抵后价';
        }
        showToast(on ? ('已开启积分抵扣（立减 ¥' + saveAmt + '）') : '已恢复原价显示');
      });
    }
    // 4. CSP-safe auto-submit controls (e.g. /m/tickets city switcher)
    qsa('[data-auto-submit="1"]').forEach(function (el) {
      el.addEventListener('change', function () {
        if (el.form) el.form.submit();
      });
    });

    // 4b. CSP-safe segmented tab / cabin / trip-type toggles (Hotel & Flight Search Home)
    qsa('[data-m-seg-group]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var grp = btn.getAttribute('data-m-seg-group');
        var val = btn.getAttribute('data-m-seg-val') || '';
        var inpId = btn.getAttribute('data-m-seg-input');
        qsa('[data-m-seg-group="' + grp + '"]').forEach(function (peer) {
          peer.classList.toggle('is-active', peer === btn);
        });
        if (inpId) {
          var inp = qs('#' + inpId);
          if (inp) inp.value = val;
        }
      });
    });

    // 5. Smart Stack-Based Back Navigation for .m-back-btn (pops /m/* referrer history before fallback href)
    qsa('a.m-back-btn').forEach(function (link) {
      link.addEventListener('click', function (e) {
        try {
          var ref = document.referrer || '';
          if (ref && window.history.length > 1) {
            var u = new URL(ref);
            if (u.origin === window.location.origin && u.pathname.indexOf('/m') === 0 && u.pathname !== window.location.pathname) {
              e.preventDefault();
              window.history.back();
            }
          }
        } catch (_) {}
      });
    });

    // 6. Mobile Hotel Detail Live Room Filter Engine + Room Detail Sheet
    var roomFilters = qsa('[data-m-room-filter]');
    if (roomFilters.length) {
      var applyMRoomFilter = function (mode) {
        roomFilters.forEach(function (b) {
          b.classList.toggle('is-active', b.getAttribute('data-m-room-filter') === mode);
        });
        var vis = 0;
        qsa('[data-m-room-card="1"]').forEach(function (card) {
          var bf = card.getAttribute('data-has-breakfast') === '1';
          var fc = card.getAttribute('data-free-cancel') === '1';
          var bed = card.getAttribute('data-bed-text') || '';
          var ok = true;
          if (mode === 'breakfast') ok = bf;
          else if (mode === 'free_cancel') ok = fc;
          else if (mode === 'king') ok = bed.indexOf('大床') !== -1;
          else if (mode === 'twin') ok = bed.indexOf('双床') !== -1 || bed.indexOf('两张') !== -1;
          card.classList.toggle('m-hide', !ok);
          if (ok) vis += 1;
        });
        var cntEl = qs('#m-room-vis-cnt');
        if (cntEl) cntEl.textContent = String(vis);
        var emp = qs('#m-room-empty');
        if (emp) emp.classList.toggle('m-hide', vis > 0);
      };
      roomFilters.forEach(function (btn) {
        btn.addEventListener('click', function () {
          applyMRoomFilter(btn.getAttribute('data-m-room-filter') || 'all');
        });
      });
      var resetBtn = qs('#m-room-filter-reset');
      if (resetBtn) {
        resetBtn.addEventListener('click', function () {
          applyMRoomFilter('all');
        });
      }
    }

    var rdOverlay = qs('#m-room-detail-overlay');
    var activeRdRoomId = null;
    if (rdOverlay) {
      qsa('[data-m-room-detail="1"]').forEach(function (trigger) {
        trigger.addEventListener('click', function () {
          activeRdRoomId = trigger.getAttribute('data-room-id');
          var setTxt = function (id, v) { var el = qs(id); if (el) el.textContent = v || ''; };
          setTxt('#m-rd-title', trigger.getAttribute('data-room-name'));
          setTxt('#m-rd-bed', trigger.getAttribute('data-room-bed'));
          setTxt('#m-rd-area', trigger.getAttribute('data-room-area'));
          setTxt('#m-rd-window', trigger.getAttribute('data-room-window'));
          setTxt('#m-rd-breakfast', trigger.getAttribute('data-room-breakfast'));
          setTxt('#m-rd-cancel', trigger.getAttribute('data-room-cancel'));
          setTxt('#m-rd-orig', '¥' + (trigger.getAttribute('data-room-orig') || ''));
          setTxt('#m-rd-price', '¥' + (trigger.getAttribute('data-room-price') || ''));
          var img = qs('#m-rd-img');
          if (img && trigger.getAttribute('data-room-img')) img.src = trigger.getAttribute('data-room-img');
          openOverlay('m-room-detail-overlay');
        });
      });
      var rdBookBtn = qs('#m-rd-book-btn');
      if (rdBookBtn) {
        rdBookBtn.addEventListener('click', function () {
          closeAllOverlays();
          if (activeRdRoomId) {
            var realBook = qs('#m-room-book-' + activeRdRoomId);
            if (realBook) openBookingSheet(realBook);
          }
        });
      }
    }
  }

  function initWalletPage() {
    qsa('[data-m-topup]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var amount = Number(btn.getAttribute('data-m-topup') || 0);
        if (amount <= 0) return;
        fetch('/api/wallet/topup', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
          body: JSON.stringify({ amount: amount })
        })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            if (!data || !data.ok) return;
            var bal = qs('#m-wallet-balance');
            if (bal) bal.textContent = '¥' + Number(data.wallet_balance).toFixed(2);
            showToast('充值成功 +¥' + amount);
            notifyDual('wallet-topup', { amount: amount });
          })
          .catch(function () { showToast('充值失败，请重试'); });
      });
    });
  }

  document.addEventListener('DOMContentLoaded', function () {
    initKingKong();
    initV2NativeEnhancements();
    initDailySignIn();
    initBookingSheet();
    initTicketDetail();
    initCarsPage();
    initSwapButtons();
    initHotelsControls();
    initMessagesPage();
    initTripsPage();
    initCommunityPage();
    initWalletPage();
    notifyDual('mobile-navigate', { path: window.location.pathname + window.location.search });
  });
})();

document.querySelectorAll('.mc-confirm').forEach(form => {
  form.addEventListener('submit', event => {
    if (!confirm('确认' + form.querySelector('button').textContent + '？')) event.preventDefault();
  });
});
document.querySelectorAll('.mc input[type=checkbox]').forEach(box => {
  box.addEventListener('change', () => box.form.requestSubmit());
});
document.querySelectorAll('[data-refund]').forEach(button => {
  button.onclick = async () => {
    if (!confirm('确认' + button.textContent + '？')) return;
    button.disabled = true;
    try {
      const response = await fetch('/api/mobile/orders/' + encodeURIComponent(button.dataset.refund) + '/cancel', {method:'POST'});
      if (response.ok) location.reload();
      else alert((await response.json()).error);
    } catch { alert('请检查网络后重试'); }
    finally { button.disabled = false; }
  };
});
const scanInput = document.querySelector('#mc-photo');
if (scanInput) scanInput.onchange = async () => {
  if (!scanInput.files.length) return;
  try {
    const detector = new BarcodeDetector({formats:['qr_code']});
    const [code] = await detector.detect(await createImageBitmap(scanInput.files[0]));
    const field = document.querySelector('.mc input[name=code]');
    field.value = code.rawValue;
    field.form.requestSubmit();
  } catch {
    document.querySelector('.mc [role=status]').textContent = '无法识别，请手动输入订单号或核验码';
  }
};
