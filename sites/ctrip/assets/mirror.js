'use strict';
window.addEventListener('error', event => console.error(event.message));
window.addEventListener('unhandledrejection', event => console.error(String(event.reason)));
window.addEventListener('keydown', event => {
  if (event.altKey && event.key === 'ArrowLeft') { event.preventDefault(); history.back(); }
  if (event.altKey && event.key === 'ArrowRight') { event.preventDefault(); history.forward(); }
});

const query = new URLSearchParams(location.search);
const all = (selector, root = document) => [...root.querySelectorAll(selector)];
const one = (selector, root = document) => root.querySelector(selector);
const cities = ['上海','北京','杭州','南京','广州','天津','武汉','西安','郑州','成都','深圳','苏州','济南','无锡','常州','合肥','大连','长春','贵阳','重庆','青岛','长沙','厦门','昆明','三亚','福州'];
const BASELINE_DATE = '2026-11-04';

function dialog(title, message) {
  let panel = one('#mirror-dialog');
  if (!panel) {
    panel = document.createElement('dialog');
    panel.id = 'mirror-dialog';
    panel.className = 'mirror-dialog';
    panel.innerHTML = '<h2></h2><p></p><button type="button">关闭</button>';
    panel.querySelector('button').addEventListener('click', () => panel.close());
    document.body.append(panel);
  }
  panel.querySelector('h2').textContent = title;
  panel.querySelector('p').textContent = message;
  panel.showModal();
}

function action(element, id, handler) {
  if (!element) return;
  if (id) element.id = id;
  if (!['A','BUTTON','INPUT','SELECT'].includes(element.tagName) || (element.tagName === 'A' && !element.hasAttribute('href'))) {
    element.setAttribute('role', 'button');
    element.tabIndex = 0;
    element.addEventListener('keydown', event => {
      if (event.target === element && (event.key === 'Enter' || event.key === ' ')) {
        event.preventDefault();
        element.click();
      }
    });
  }
  element.addEventListener('click', handler);
}

function bindDropdown(wrapper, trigger, getMenu, onToggle) {
  if (!wrapper || !trigger) return;
  let opened = false;
  const display = visible => {
    opened = visible;
    trigger.setAttribute('aria-expanded', String(visible));
    const menu = getMenu();
    if (menu) {
      if ('hidden' in menu && menu.hasAttribute('hidden')) menu.hidden = !visible;
      menu.style.display = visible ? '' : 'none';
    }
    if (onToggle) onToggle(visible);
  };
  wrapper.addEventListener('mouseenter', () => display(true));
  wrapper.addEventListener('mouseleave', () => {
    if (!wrapper.contains(document.activeElement)) display(false);
  });
  trigger.addEventListener('click', event => {
    event.preventDefault();
    event.stopPropagation();
    display(!opened);
  });
  wrapper.addEventListener('keydown', event => {
    if (event.key === 'Escape') { display(false); trigger.focus(); }
  });
  document.addEventListener('click', event => {
    if (!wrapper.contains(event.target)) display(false);
  });
  return display;
}

function installAccountOrderMenu(button) {
  if (!button || button.dataset.orderMenuBound) return;
  button.dataset.orderMenuBound = '1';
  button.id = 'header-orders';
  const wrapper = button.parentElement;
  let menu = one('#account-order-menu', wrapper);
  const display = bindDropdown(wrapper, button, () => menu, visible => {
    const arrow = one('.tl_icon_dropdown_lExig', wrapper);
    if (arrow) {
      arrow.classList.toggle('pc_home-dropup', visible);
      arrow.classList.toggle('pc_home-dropdown', !visible);
    }
  });
  button.setAttribute('aria-controls', 'account-order-menu');
  button.setAttribute('aria-expanded', 'false');
  if (!menu) {
    fetch('/api/account/order-menu').then(r => r.ok ? r.text() : '').then(markup => {
      if (!markup || one('#account-order-menu', wrapper)) return;
      wrapper.insertAdjacentHTML('beforeend', markup);
      menu = one('#account-order-menu', wrapper);
      if (display) display(false);
    }).catch(() => {});
  }
}

function installCustomerServiceMenu(button) {
  if (!button || button.dataset.csMenuBound) return;
  button.dataset.csMenuBound = '1';
  button.id = 'header-customer-service';
  button.setAttribute('aria-controls', 'customer-service-menu');
  button.setAttribute('aria-expanded', 'false');
  const wrapper = button.parentElement;
  let menu = one('#customer-service-menu', wrapper);
  const display = bindDropdown(wrapper, button, () => menu);
  if (!menu) {
    fetch('/api/customer-service/menu').then(r => r.ok ? r.text() : '').then(markup => {
      if (!markup || one('#customer-service-menu', wrapper)) return;
      wrapper.insertAdjacentHTML('beforeend', markup);
      menu = one('#customer-service-menu', wrapper);
      if (display) display(false);
    }).catch(() => {});
  }
}

function installMemberDropdown(wrapper) {
  const trigger = one('#header-member-btn', wrapper) || one('button', wrapper);
  const menu = one('#account-member-menu', wrapper);
  if (!trigger || !menu || trigger.dataset.memberBound) return;
  trigger.dataset.memberBound = '1';
  bindDropdown(wrapper, trigger, () => menu);
}

function renderUnifiedAccountBar(bar, state) {
  if (!bar) return;
  const p = state.profile || {};
  const avatar = p.avatar || '/assets/hotels/a7c43f81c4478e3125047b19.jpg';
  const nick = p.nickname || '旅途星辰';
  const level = p.member_level || '黄金贵宾';
  const points = p.points ?? 3680;
  const wallet = Math.round(Number(p.wallet_balance ?? 260));
  const unread = Number(state.unread_count || 0);

  let authItems = '';
  if (state.signed_in) {
    authItems =
      '<li class="tl_home_header_item_JJ5DU tl_first_item_d1lsj">' +
        '<div class="tl_nfes_home_header_login_wrapper_siwkn" data-member-menu-host="true">' +
          '<button type="button" id="header-member-btn" class="tl_nfes_home_header_login_IUsnp" aria-label="我的账户: ' + (state.display_name || '尊敬的黄金贵宾') + '" aria-expanded="false">' +
            '<img aria-hidden="true" src="' + avatar + '" alt="" style="border-radius:50%;width:24px;height:24px;object-fit:cover;">' +
            '<span class="ct-member-label">' + (state.display_name || '尊敬的黄金贵宾') + '</span>' +
            '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>' +
          '</button>' +
          '<div class="ct-member-dropdown" id="account-member-menu" style="display:none">' +
            '<div class="ct-member-dropdown-head">' +
              '<img src="' + avatar + '" alt="" style="width:36px;height:36px;border-radius:50%;object-fit:cover;">' +
              '<div><div class="ct-member-dropdown-name">' + nick + '</div><span style="display:inline-block;background:#ffe9c4;color:#7c4d00;font-size:11px;font-weight:600;padding:1px 8px;border-radius:10px;">' + level + '</span></div>' +
            '</div>' +
            '<a href="/my/profile">查看个人信息</a>' +
            '<a href="/my/home#points">我的积分 <span class="ct-drop-val">' + points + '</span></a>' +
            '<a href="/my/home#wallet">我的钱包 <span class="ct-drop-val">¥' + wallet + '</span></a>' +
            '<a href="/my/favorites">我的收藏</a>' +
            '<a href="/my/passengers">常用信息</a>' +
            '<a href="/gifts">会员商城</a>' +
            '<a href="/finance">合作卡</a>' +
            '<div class="ct-drop-sep"></div>' +
            '<form method="post" action="/signout" class="ct-signout-form"><button type="submit" class="ct-signout-btn" id="header-signout-btn">退出登录</button></form>' +
          '</div>' +
        '</div>' +
      '</li>';
  } else {
    authItems =
      '<li class="tl_home_header_item_JJ5DU tl_first_item_d1lsj">' +
        '<a href="/signin" id="header-signin" class="tl_nfes_home_header_login_not_frb4a" style="display:inline-flex;align-items:center;gap:4px;color:#0f294d;text-decoration:none;background:#f2f8fe;border-radius:16px;padding:6px 14px;font-size:13px;">登录 / 注册</a>' +
      '</li>';
  }

  const notifItem = state.signed_in
    ? '<li class="tl_home_header_item_JJ5DU"><div class="tl_space_vertical_line_Ng4Lz"></div></li>' +
      '<li class="tl_home_header_item_JJ5DU">' +
        '<a href="/my/messages" class="tl_notification_count_wrapper_Aa-WA" id="header-notifications" aria-label="通知">' +
          '<span class="tl_notification_count_font_SDRwz">通知</span>' +
          (unread > 0 ? '<span class="tl_notification_count_gVIWt">' + unread + '</span>' : '') +
        '</a>' +
      '</li>'
    : '';

  bar.innerHTML =
    authItems +
    '<li class="tl_home_header_item_JJ5DU"><div class="tl_space_vertical_line_Ng4Lz"></div></li>' +
    '<li class="tl_home_header_item_JJ5DU">' +
      '<div class="tl_pc_home_header_order_gcMhX">' +
        '<button type="button" class="tl_order_title_kSApX" id="header-orders">我的订单</button>' +
        '<i aria-hidden="true" class="pc_home-dropdown tl_icon_dropdown_lExig"></i>' +
      '</div>' +
    '</li>' +
    '<li class="tl_home_header_item_JJ5DU"><div class="tl_space_vertical_line_Ng4Lz"></div></li>' +
    '<li class="tl_home_header_item_JJ5DU">' +
      '<div title="携程客服" class="tl_header_icon_wrapper_GsnJ-">' +
        '<button type="button" aria-label="携程客服" id="header-customer-service">联系客服</button>' +
      '</div>' +
    '</li>' +
    notifItem;

  const memberHost = one('[data-member-menu-host="true"]', bar);
  if (memberHost) installMemberDropdown(memberHost);
  installAccountOrderMenu(one('#header-orders', bar));
  installCustomerServiceMenu(one('#header-customer-service', bar));
}

function syncSessionHeader() {
  const bar = one('#hp_nfes_accountbar');
  if (!bar) return;
  // Bind existing SSR dropdowns immediately if already present
  const existingHost = one('[data-member-menu-host="true"]', bar);
  if (existingHost) installMemberDropdown(existingHost);
  const existingOrders = one('#header-orders', bar) || one('.tl_order_title_kSApX', bar);
  if (existingOrders) installAccountOrderMenu(existingOrders);
  const existingCs = one('#header-customer-service', bar) || one('button[aria-label*="客服"]', bar);
  if (existingCs) installCustomerServiceMenu(existingCs);

  fetch('/api/session').then(r => r.ok ? r.json() : null).then(state => {
    if (!state) return;
    renderUnifiedAccountBar(bar, state);
  }).catch(() => {});
}

function installNavigation() {
  // 1. Bind left sidebar collapse hamburger toggle (.lsn_button_icon_dvatN)
  const collapseBtn = one('.lsn_button_icon_dvatN');
  if (collapseBtn && !collapseBtn.dataset.collapseBound) {
    collapseBtn.dataset.collapseBound = '1';
    collapseBtn.setAttribute('role', 'button');
    collapseBtn.setAttribute('tabindex', '0');
    collapseBtn.setAttribute('aria-label', '折叠或展开左侧导航栏');
    const toggleCollapse = () => {
      const collapsed = document.body.classList.toggle('ct-nav-collapsed');
      collapseBtn.setAttribute('aria-expanded', String(!collapsed));
      const small = one('.lsn_small_left_nav_container_KMgI-');
      if (small) small.classList.toggle('lsn_mini_left_nav_container_TASuN', collapsed);
      const container = one('#hp_container');
      if (container) {
        container.classList.toggle('left_is_mini', collapsed);
        container.style.paddingLeft = collapsed ? '76px' : '';
      }
    };
    collapseBtn.addEventListener('click', toggleCollapse);
    collapseBtn.addEventListener('keydown', e => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggleCollapse(); }
    });
  }

  // 2. Official 16-item Left Navigation & Submenus mapping (VF-01)
  const SUBMENU_ROUTES = {
    // 机票 8项
    '国内/国际/中国港澳台': ['/flights', 'nav-domestic-flights'],
    '特价机票': ['/flights?tab=deals', 'nav-flight-deals'],
    '航班动态': ['/flights/actualtime/search', 'nav-flight-status'],
    '值机选座': ['/orders?type=flight', 'nav-flight-checkin'],
    '退票改签': ['/orders?type=flight', 'nav-flight-refund'],
    '报销凭证': ['/orders?type=flight', 'nav-flight-invoice'],
    '机场攻略': ['/flights/airports', 'nav-airport-guides'],
    '定制包机': ['/customer-service', 'nav-flight-charter'],
    // 火车票 2项
    '国内火车票': ['/trains?scope=domestic', 'nav-domestic-trains'],
    '国际/中国港澳台': ['/trains?scope=intl', 'nav-intl-trains'],
    // 旅游 13项
    '旅游首页': ['/vacations', 'nav-vacation-home'],
    '跟团游': ['/vacations/grouptravel', 'nav-vac-group'],
    '私家团': ['/vacations/results?category=private', 'nav-vac-private'],
    '自由行': ['/vacations/results?category=free', 'nav-vac-free'],
    '邮轮': ['/vacations/results?category=cruise', 'nav-vac-cruise'],
    '一日游': ['/vacations/results?category=oneday', 'nav-vac-oneday'],
    '定制旅游': ['/vacations/results?category=custom', 'nav-vac-custom'],
    '周边游': ['/vacations/results?category=nearby', 'nav-vac-nearby'],
    '高端游': ['/vacations/results?category=luxury', 'nav-vac-luxury'],
    '游学': ['/vacations/results?category=study', 'nav-vac-study'],
    '签证': ['/vacations/results?category=visa', 'nav-vac-visa'],
    '保险': ['/vacations/results?category=insurance', 'nav-vac-ins'],
    '企业会奖': ['/vacations/results?category=mice', 'nav-vac-mice'],
    // 汽车·船票 2项
    '汽车票': ['/buses', 'nav-buses'],
    '船票': ['/ferries', 'nav-ferries'],
    // 用车 4项
    '国内租车': ['/cars/rental', 'nav-car-rental'],
    '境外租车': ['/cars/rental?region=overseas', 'nav-car-overseas'],
    '接送机站': ['/cars/transfers', 'nav-car-transfers'],
    '按天包车': ['/cars/charter', 'nav-car-charter'],
    // 全球购 2项
    '名店购': ['/gifts', 'nav-global-shop'],
    '外币兑换': ['/finance', 'nav-forex'],
    // 礼品卡 4项
    '礼品卡首页': ['/gifts', 'nav-gift-home'],
    '企业采购': ['/gifts?tab=corp', 'nav-gift-corp'],
    '心意送礼': ['/gifts?tab=send', 'nav-gift-send'],
    '礼品卡福袋': ['/gifts?tab=bag', 'nav-gift-bag'],
  };

  const MAIN_ROUTES = {
    '酒店': { href: '/hotels', id: 'nav-hotels', expandFirst: false },
    '机票': { href: '/flights', id: 'nav-flights', expandFirst: true },
    '火车票': { href: '/trains', id: 'nav-trains', expandFirst: true },
    '旅游': { href: '/vacations', id: 'nav-vacations', expandFirst: false },
    '门票·活动': { href: '/attractions', id: 'nav-attractions', expandFirst: false },
    '汽车·船票': { href: '/buses', id: 'nav-transport', expandFirst: true },
    '用车': { href: '/cars/rental', id: 'nav-cars', expandFirst: true },
    'AI行程助手': { href: '/ai-planner', id: 'nav-ai-planner', expandFirst: false },
    '攻略·景点': { href: '/guides/community', id: 'nav-guides', expandFirst: false },
    '旅游地图': { href: '/guides/shanghai', id: 'nav-map', expandFirst: false },
    '全球购': { href: '/gifts', id: 'nav-global', expandFirst: true },
    '礼品卡': { href: '/gifts', id: 'nav-gifts', expandFirst: true },
    '携程金融': { href: '/finance', id: 'nav-finance', expandFirst: false },
    '企业商旅': { href: '/corporate', id: 'nav-corporate', expandFirst: false },
    '老友会': { href: '/vacations?tag=senior', id: 'nav-senior', expandFirst: false },
    '关于携程': { href: '/about', id: 'nav-about', expandFirst: false },
  };

  // Rewrite all left-nav submenu links first and remove out-of-scope blocking
  all('#leftSideNavLayer a').forEach(link => {
    const title = link.textContent.trim();
    if (SUBMENU_ROUTES[title]) {
      const [href, id] = SUBMENU_ROUTES[title];
      link.href = href;
      link.id = id;
      link.removeAttribute('target');
      delete link.dataset.outOfScope;
    }
  });

  // Determine current active nav channel
  const activeNavAttr = document.body.dataset.activeNav || '';
  const path = location.pathname;
  const activeChannel = activeNavAttr || (
    path.startsWith('/hotels') ? 'hotels'
    : path.startsWith('/flights') ? 'flights'
    : path.startsWith('/trains') ? 'trains'
    : path.startsWith('/vacations') ? 'vacations'
    : path.startsWith('/attractions') ? 'attractions'
    : (path.startsWith('/buses') || path.startsWith('/ferries')) ? 'transport'
    : path.startsWith('/cars') ? 'cars'
    : path.startsWith('/ai-planner') ? 'ai'
    : path.startsWith('/guides') ? 'guides'
    : path.startsWith('/gifts') ? 'gifts'
    : path.startsWith('/finance') ? 'finance'
    : path.startsWith('/corporate') ? 'corporate'
    : path.startsWith('/about') ? 'about'
    : ''
  );
  const labelToKey = {
    '酒店': 'hotels', '机票': 'flights', '火车票': 'trains', '旅游': 'vacations',
    '门票·活动': 'attractions', '汽车·船票': 'transport', '用车': 'cars',
    'AI行程助手': 'ai', '攻略·景点': 'guides', '礼品卡': 'gifts',
    '携程金融': 'finance', '企业商旅': 'corporate', '关于携程': 'about',
  };

  all('#leftSideNavLayer button[aria-label*="打开菜单"], #leftSideNavLayer button.lsn_top_nav_qdgwe').forEach(button => {
    const label = button.textContent.trim().replace(/NEW/g, '').trim();
    const wrap = button.closest('.lsn_first_nav_wrap_LZamG') || button.parentElement;
    const menu = one('[class*="lsn_son_nav_wrap"]', wrap);
    const hasSubmenu = !!(menu && menu.querySelectorAll('a').length > 0);
    const cfg = MAIN_ROUTES[label];
    if (cfg && cfg.id) button.id = cfg.id;

    const isActive = !!(activeChannel && labelToKey[label] === activeChannel);
    if (activeChannel) {
      wrap.classList.toggle('lsn_first_nav_active_v6VGn', isActive);
    }

    const setExpanded = expanded => {
      if (!hasSubmenu) return;
      button.setAttribute('aria-expanded', String(expanded));
      menu.style.display = expanded ? 'block' : 'none';
      menu.classList.toggle('mirror-open', expanded);
      menu.classList.toggle('lsn_son_show_9gw-I', !expanded);
    };

    if (hasSubmenu) {
      setExpanded(isActive);
      // Hover opens submenu cleanly (critical for 旅游, 汽车·船票, 用车, 机票, 火车票!)
      wrap.addEventListener('mouseenter', () => {
        if (!document.body.classList.contains('ct-nav-collapsed')) setExpanded(true);
      });
      wrap.addEventListener('mouseleave', () => {
        if (!isActive && !wrap.dataset.pinnedOpen) setExpanded(false);
      });
    }

    button.addEventListener('click', event => {
      event.preventDefault();
      if (!cfg) return;
      if (hasSubmenu && cfg.expandFirst) {
        const currentlyOpen = button.getAttribute('aria-expanded') === 'true';
        if (!currentlyOpen) {
          wrap.dataset.pinnedOpen = '1';
          setExpanded(true);
        } else {
          location.assign(cfg.href);
        }
      } else {
        location.assign(cfg.href);
      }
    });
  });

  // Clean brand home link
  const brandLink = one('#logo_mfe_top_nfes') || all('a').find(a => a.textContent.trim() === '携程旅行网');
  if (brandLink) { brandLink.id = 'brand-home'; brandLink.href = '/'; }

  // Accessibility buttons in top bar (never hijack member button!)
  all('#topLayer button').forEach(button => {
    const label = (button.getAttribute('aria-label') || button.textContent).trim();
    if (label.includes('无障碍') || label === '关怀版') {
      button.addEventListener('click', () => {
        document.body.classList.toggle('mirror-large');
        dialog('无障碍辅助阅读', '已切换大字辅助模式，所有订票与账户控件均支持键盘 Tab 与 Enter 操作。');
      });
    }
  });

  // Sync unified session header (signed-in / signed-out + live unread badge)
  syncSessionHeader();

  // Global search bar (multi-keyword suggestions + history persistence + accurate routing)
  const globalSearch = one('#allSearchKeyword') || one('#_allSearchKeyword');
  const searchButton = one('#search_button_global');
  if (globalSearch && searchButton) {
    globalSearch.setAttribute('aria-label', '搜索任何旅游相关');
    searchButton.href = '/hotels/results';
    let searchVersion = 0;
    const hideSuggestions = () => { searchVersion++; const popup = one('#_allSearchResult'); if (popup) popup.style.display = 'none'; };
    const rememberSearch = kw => {
      const term = (kw || globalSearch.value || '').trim();
      if (!term) return Promise.resolve();
      return fetch('/api/global-search/history', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ keyword: term }),
      }).catch(() => {});
    };
    const showSuggestions = async () => {
      hideSuggestions();
      const version = ++searchVersion;
      const keyword = globalSearch.value.trim();
      const response = await fetch('/api/global-search/suggestions?keyword=' + encodeURIComponent(keyword));
      const content = await response.text();
      if (version !== searchVersion || !content) return;
      one('#_allSearchResult')?.remove();
      globalSearch.insertAdjacentHTML('beforebegin', content);
      const popup = one('#_allSearchResult');
      if (!popup) return;
      popup.style.display = 'block';
      all('#_search_history_upper a, .history_link[keyword]', popup).forEach(link => {
        const kw = (link.getAttribute('keyword') || link.textContent || '').trim();
        const currentHref = link.getAttribute('href') || '';
        if (!currentHref || currentHref === '/') {
          link.href = kw === '上海' ? '/guides/shanghai' : '/hotels/results?keyword=' + encodeURIComponent(kw);
        }
        link.addEventListener('click', () => {
          if (kw) { globalSearch.value = kw; rememberSearch(kw); }
          hideSuggestions();
        });
      });
      all('a[href]', popup).forEach(link => {
        if (link.classList.contains('search_close') || (link.classList.contains('history_link') && !link.hasAttribute('keyword'))) return;
        const href = link.getAttribute('href') || '';
        if (href && href !== '#' && href !== '/') {
          link.addEventListener('click', () => {
            const kw = globalSearch.value.trim();
            if (kw) rememberSearch(kw);
            hideSuggestions();
          });
        }
      });
      all('.history_link:not([keyword])', popup).forEach(link => {
        link.id = 'global-search-clear-history';
        link.setAttribute('role', 'button');
        link.tabIndex = 0;
        const clear = async ev => { ev?.preventDefault(); await fetch('/api/global-search/history', { method: 'DELETE' }); hideSuggestions(); };
        link.addEventListener('click', clear);
      });
      one('.search_close', popup)?.addEventListener('click', ev => { ev.preventDefault(); hideSuggestions(); });
    };
    const citySlugs = {
      '上海': '/guides/shanghai', '北京': '/guides/beijing', '三亚': '/guides/sanya',
      '杭州': '/guides/hangzhou', '成都': '/guides/chengdu', '广州': '/guides/guangzhou',
      '西安': '/guides/xian', '厦门': '/guides/xiamen',
    };
    const search = async event => {
      if (event) event.preventDefault();
      const val = globalSearch.value.trim();
      if (!val) return;
      await rememberSearch(val);
      if (val === '上海') { location.assign('/guides/shanghai'); return; }
      if (val.includes('迪士尼')) { location.assign('/attractions/shanghai/disneyland'); return; }
      if (val.includes('东方明珠') || val.includes('外滩')) { location.assign('/attractions/shanghai/oriental-pearl'); return; }
      if (val.includes('野生动物园')) { location.assign('/attractions/shanghai/wildlife-park'); return; }
      if (val.includes('动物园')) { location.assign('/attractions/shanghai/zoo'); return; }
      if (val.includes('机场')) { location.assign('/flights/airports'); return; }
      if (val.includes('机票') || val.includes('航班')) { location.assign('/flights'); return; }
      if (val.includes('火车') || val.includes('高铁') || val.includes('动车')) { location.assign('/trains'); return; }
      if (val.includes('旅游') || val.includes('度假') || val.includes('跟团') || val.includes('自由行') || val.includes('私家团') || val.includes('邮轮')) {
        const c = Object.keys(citySlugs).find(k => val.includes(k)) || '';
        location.assign(c ? '/vacations/results?destination=' + encodeURIComponent(c) : '/vacations/results');
        return;
      }
      if (val.includes('礼品卡')) { location.assign('/gifts'); return; }
      if (val.includes('AI') || val.includes('ai') || val.includes('行程')) { location.assign('/ai-planner'); return; }
      if (val.includes('商旅')) { location.assign('/corporate'); return; }
      if (val.includes('退票') || val.includes('改签') || val.includes('发票') || val.includes('客服') || val.includes('帮助') || val.includes('密码')) {
        location.assign('/help/search?key=' + encodeURIComponent(val));
        return;
      }
      if (val.includes('攻略') || val.includes('景点')) {
        const c = Object.keys(citySlugs).find(k => val.includes(k));
        location.assign(c ? citySlugs[c] : '/guides/community');
        return;
      }
      if (val.includes('酒店')) {
        const matchedCity = ['上海','北京','三亚','杭州','成都','广州'].find(c => val.includes(c)) || '';
        const p = new URLSearchParams();
        if (matchedCity) p.set('destination', matchedCity);
        const kw = val.replace('酒店', '').replace(matchedCity, '').trim();
        if (kw) p.set('keyword', kw);
        location.assign('/hotels/results?' + p);
        return;
      }
      if (citySlugs[val]) { location.assign(citySlugs[val]); return; }
      const matchedCity = ['上海','北京','三亚','杭州','成都','广州'].find(c => val.includes(c));
      if (matchedCity) {
        location.assign('/hotels/results?destination=' + encodeURIComponent(matchedCity) + '&keyword=' + encodeURIComponent(val));
        return;
      }
      location.assign('/hotels/results?keyword=' + encodeURIComponent(val));
    };
    searchButton.addEventListener('click', search);
    globalSearch.addEventListener('input', showSuggestions);
    globalSearch.addEventListener('focus', showSuggestions);
    globalSearch.addEventListener('keydown', event => {
      if (event.key === 'Enter') search(event);
      if (event.key === 'Escape') hideSuggestions();
    });
    globalSearch.closest('form')?.addEventListener('submit', search);
    document.addEventListener('click', event => { if (!globalSearch.parentElement.contains(event.target)) hideSuggestions(); });
  }
}

function cityField(input) {
  if (!input) return;
  input.setAttribute('list', 'cities');
  input.addEventListener('focus', () => {
    one('.mirror-city-list')?.remove();
    const list = document.createElement('div');
    list.className = 'mirror-city-list';
    list.setAttribute('aria-label', '热门城市');
    cities.slice(0, 12).forEach(city => {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = city;
      button.addEventListener('click', () => { input.value = city; list.remove(); input.focus(); one('.mirror-city-list')?.remove(); });
      list.append(button);
    });
    input.parentElement.append(list);
    input.addEventListener('keydown', event => { if (event.key === 'Escape' || event.key === 'Tab') list.remove(); }, { once: true });
    input.addEventListener('blur', () => setTimeout(() => list.remove(), 180), { once: true });
  });
}

async function trainDatePicker(departure, returning) {
  const response = await fetch('/assets/train-calendar.json');
  const fixture = await response.json();
  const today = BASELINE_DATE;
  const updateReturn = () => {
    const selected = new Date(departure.value + 'T12:00:00Z');
    if (Number.isNaN(selected.getTime())) return;
    selected.setUTCDate(selected.getUTCDate() + (fixture.default_return_offset_days || 2));
    returning.value = selected.toISOString().slice(0, 10);
    returning.dispatchEvent(new Event('input', { bubbles: true }));
    returning.dispatchEvent(new Event('change', { bubbles: true }));
  };
  if (!query.has('date')) {
    departure.value = today;
    departure.dispatchEvent(new Event('input', { bubbles: true }));
    departure.dispatchEvent(new Event('change', { bubbles: true }));
  }
  if (!query.has('return_date')) updateReturn();
  let activeInput = departure;
  let month = new Date(today + 'T12:00:00Z');
  month.setUTCDate(1);
  let wrapper = null;
  const close = () => {
    if (wrapper) wrapper.remove();
    wrapper = null;
    [departure, returning].forEach(input => input.setAttribute('aria-expanded', 'false'));
  };
  const render = () => {
    if (wrapper) wrapper.remove();
    wrapper = document.createElement('div');
    wrapper.className = activeInput === departure ? 'widget-calendar-depart-wrap' : 'widget-calendar-back-wrap';
    wrapper.innerHTML = '<div class="widget-calendar-mask"></div><div class="widget-box widget-calendar h5hide" id="train-calendar" role="dialog" aria-label="选择日期"><ul class="widget-calendar-hd"></ul></div>';
    const panel = one('.widget-calendar', wrapper);
    const header = one('.widget-calendar-hd', wrapper);
    for (let offset = 0; offset < 2; offset++) {
      const displayed = new Date(Date.UTC(month.getUTCFullYear(), month.getUTCMonth() + offset, 1, 12));
      const year = displayed.getUTCFullYear();
      const monthNumber = displayed.getUTCMonth() + 1;
      const title = document.createElement('li');
      title.innerHTML = '<h3>' + year + '年 ' + monthNumber + '月</h3>';
      const arrow = document.createElement('i');
      arrow.className = 'ifont-arr ' + (offset ? 'forward' : 'retreat');
      arrow.setAttribute('aria-label', offset ? '后两个月' : '前两个月');
      action(arrow, offset ? 'train-calendar-next' : 'train-calendar-previous', () => {
        month.setUTCMonth(month.getUTCMonth() + (offset ? 2 : -2));
        render();
      });
      title.append(arrow);
      header.append(title);
      const calendar = document.createElement('div');
      calendar.className = 'widget-calendar-bd';
      calendar.innerHTML = '<ul class="date-hd">' + ['日','一','二','三','四','五','六'].map(day => '<li>' + day + '</li>').join('') + '</ul><ul class="date-bd"></ul>';
      const days = one('.date-bd', calendar);
      const count = new Date(Date.UTC(year, monthNumber, 0)).getUTCDate();
      for (let empty = 0; empty < displayed.getUTCDay(); empty++) days.append(document.createElement('li'));
      for (let day = 1; day <= count; day++) {
        const value = year + '-' + String(monthNumber).padStart(2, '0') + '-' + String(day).padStart(2, '0');
        const cell = document.createElement('li');
        const disabled = value < today || value > fixture.latest || (activeInput === returning && value < departure.value);
        const holiday = value === today ? '今天' : (fixture.labels[value] || '');
        cell.className = disabled ? 'disabled' : value === activeInput.value ? 'cur' : '';
        cell.innerHTML = (holiday ? '<div class="ht">' + holiday + '</div>' : '') + '<strong>' + day + '</strong>' + (!disabled && value > fixture.direct_booking_until ? '<div class="bt tred">预约</div>' : '');
        cell.setAttribute('aria-label', value);
        if (disabled) cell.setAttribute('aria-disabled', 'true');
        else action(cell, 'train-calendar-day-' + value, () => {
          activeInput.value = value;
          activeInput.dispatchEvent(new Event('input', { bubbles: true }));
          activeInput.dispatchEvent(new Event('change', { bubbles: true }));
          if (activeInput === departure) updateReturn();
          close();
          activeInput.focus();
        });
        days.append(cell);
      }
      panel.append(calendar);
    }
    activeInput.closest('.train-search-bd').append(wrapper);
    one('.widget-calendar-mask', wrapper).addEventListener('click', close);
  };
  [departure, returning].forEach(input => {
    input.setAttribute('aria-haspopup', 'dialog');
    input.setAttribute('aria-controls', 'train-calendar');
    input.setAttribute('aria-expanded', 'false');
    const open = event => {
      if (event?.target?.closest?.('.cancel-return-btn')) return;
      close();
      activeInput = input;
      const selected = new Date(input.value + 'T12:00:00Z');
      month = Number.isNaN(selected.getTime()) || input.value < today ? new Date(today + 'T12:00:00Z') : selected;
      month.setUTCDate(1);
      input.setAttribute('aria-expanded', 'true');
      render();
    };
    input.parentElement.addEventListener('click', open);
    input.addEventListener('keydown', event => {
      if (event.key === 'ArrowDown') { event.preventDefault(); open(); one('[role="button"][id^="train-calendar-day-"]', wrapper)?.focus(); }
    });
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && wrapper) { close(); activeInput.focus(); }
  });
}

function trainSearch() {
  const origin = one('#label-departStation');
  const destination = one('#label-arriveStation');
  const date = one('#label-departDate');
  if (!origin || !destination || !date) return;
  const resultsPage = document.body.dataset.capture === 'train-results';
  const directRailLink = one('a[data-source-href="https://trains.ctrip.com/trainbooking/shanghai-beijing"]');
  if (directRailLink) {
    directRailLink.href = '/trainbooking/shanghai-beijing';
    directRailLink.removeAttribute('target');
  }
  origin.value = query.get('origin') || '';
  destination.value = query.get('destination') || '';
  origin.name = 'origin';
  destination.name = 'destination';
  origin.required = destination.required = true;
  cityField(origin);
  cityField(destination);
  date.type = 'text';
  date.classList.add('mirror-date');
  date.classList.remove('assist-ib-dom');
  date.min = BASELINE_DATE;
  date.value = query.get('date') || BASELINE_DATE;
  date.name = 'date';
  const returning = one('#label-returnDate');
  returning.type = 'text';
  returning.classList.add('mirror-date');
  returning.classList.remove('assist-ib-dom');
  returning.value = query.get('return_date') || '2026-11-06';
  returning.min = date.min;

  const validDate = value => {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
    const parsed = new Date(value + 'T12:00:00Z');
    return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
  };
  [date, returning].forEach(input => {
    input.inputMode = 'numeric';
    input.pattern = '[0-9]{4}-[0-9]{2}-[0-9]{2}';
    const dateLabel = input.parentElement.querySelector('strong');
    const weekdayLabel = input.parentElement.querySelectorAll('strong')[1];
    if (dateLabel) dateLabel.hidden = true;
    const updateWeekday = () => {
      const parsed = new Date(input.value + 'T12:00:00Z');
      if (weekdayLabel) weekdayLabel.textContent = validDate(input.value) ? ['星期日', '星期一', '星期二', '星期三', '星期四', '星期五', '星期六'][parsed.getUTCDay()] : '';
    };
    input.addEventListener('input', updateWeekday);
    input.addEventListener('change', updateWeekday);
    updateWeekday();
  });
  trainDatePicker(date, returning);

  let trip = query.get('trip') || 'oneway';
  const extra = document.createElement('div');
  extra.className = 'mirror-extra';
  extra.innerHTML = '<span id="train-search-error" class="mirror-search-error" role="alert"></span>';
  const searchBox = one('.index-search') || one('.train-search') || date.closest('.search-box-width-class') || date.parentElement.parentElement;
  if (resultsPage) extra.classList.add('mirror-result-extra');
  searchBox.append(extra);
  const passengerType = query.get('passenger_type') || 'adult';

  // Fixed round-trip / transfer mode switching (VF-06)
  function mode(value) {
    trip = value;
    const retBox = returning.parentElement;
    if (value === 'round') {
      retBox.style.setProperty('display', 'block', 'important');
      retBox.classList.add('mirror-return-visible');
      returning.removeAttribute('disabled');
    } else {
      retBox.style.setProperty('display', 'none', 'important');
      retBox.classList.remove('mirror-return-visible');
    }
    all('.train-search-hd .search-select li').forEach(li => {
      const btn = one('button', li);
      const lbl = (btn?.textContent || li.textContent).trim();
      const active = (lbl === '单程' && value === 'oneway') || (lbl === '往返' && value === 'round') || (lbl === '中转' && value === 'transfer');
      li.classList.toggle('cur', active);
      const ico = one('i', li);
      if (ico) {
        ico.classList.toggle('ifont-radioed', active);
        ico.classList.toggle('ifont-radio', !active);
      }
      if (btn) btn.setAttribute('aria-pressed', String(active));
    });
    const add = one('.add-fan');
    if (add) add.style.display = value === 'round' ? 'none' : '';
  }

  all('.train-search-hd .search-select li').forEach(li => {
    const button = one('button', li) || li;
    const label = button.textContent.trim();
    if (['单程','往返','中转'].includes(label)) {
      const value = label === '单程' ? 'oneway' : label === '往返' ? 'round' : 'transfer';
      action(button, 'train-trip-' + value, () => mode(value));
    }
  });
  action(one('.add-fan'), 'train-add-return', () => mode('round'));
  action(one('.cancel-return-btn'), 'train-cancel-return', event => { event.stopPropagation(); mode('oneway'); });
  action(one('.icon-chage'), 'train-swap', () => { const previous = origin.value; origin.value = destination.value; destination.value = previous; });
  action(one('.order-link'), 'train-orders', () => location.assign('/orders?type=train'));

  const button = all('button').find(element => element.textContent.trim() === '搜索');
  const error = one('#train-search-error');
  function submit(event) {
    event?.preventDefault();
    if (!origin.value && !destination.value) {
      origin.value = '上海';
      destination.value = '北京';
    }
    if (!origin.value || !destination.value) { error.textContent = '请输入出发城市和到达城市'; error.style.display = 'inline-block'; (!origin.value ? origin : destination).focus(); return; }
    if (origin.value === destination.value) { error.textContent = '出发城市和到达城市不能相同'; error.style.display = 'inline-block'; destination.focus(); return; }
    if (![...cities,'香港西九龙','空城','无结果','错误','故障'].includes(origin.value) || ![...cities,'香港西九龙','空城','无结果','错误','故障'].includes(destination.value)) { error.textContent = '请输入有效城市'; error.style.display = 'inline-block'; return; }
    if (!validDate(date.value) || date.value < date.min || (trip === 'round' && (!validDate(returning.value) || returning.value < date.value))) { error.textContent = '请选择有效出发 / 返回日期，不能早于 2026-11-04'; error.style.display = 'inline-block'; date.focus(); return; }
    const parameters = new URLSearchParams({ origin: origin.value, destination: destination.value, date: date.value, trip, passenger_type: passengerType });
    if (trip === 'round') parameters.set('return_date', returning.value);
    if (one('#train-fast')?.getAttribute('aria-checked') === 'true') parameters.set('fast', 'true');
    history.replaceState(null, '', location.pathname + '?' + parameters);
    button.textContent = '查询中…';
    button.setAttribute('aria-busy', 'true');
    setTimeout(() => location.assign('/trains/results?' + parameters), 150);
  }
  action(button, 'train-submit', submit);
  all('form.from,form.to').forEach(form => form.addEventListener('submit', submit));
  [origin, destination, date, returning].forEach(input => input.addEventListener('keydown', event => { if (event.key === 'Enter') submit(event); }));

  const fast = all('label,span,div,strong').find(element => element.textContent.trim() === '只搜高铁动车' && element.children.length === 0);
  action(fast?.parentElement, 'train-fast', event => {
    const target = event.currentTarget;
    const checked = target.getAttribute('aria-checked') !== 'true';
    target.setAttribute('aria-checked', String(checked));
    target.classList.toggle('mirror-filter-active', checked);
  });
  if (fast?.parentElement) { fast.parentElement.setAttribute('role', 'checkbox'); fast.parentElement.setAttribute('aria-checked', query.get('fast') === 'true' ? 'true' : 'false'); }
  mode(trip);

  // Fix popular departure cities (NEVER generate 北京到北京! VF-06)
  const popularDestPool = ['北京', '上海', '杭州', '南京', '广州', '苏州', '武汉', '西安', '成都', '深圳', '天津', '郑州'];
  all('.index-show-city li').forEach(element => action(element, 'popular-' + element.textContent.trim(), () => {
    const selectedOrigin = element.textContent.trim();
    origin.value = selectedOrigin;
    all('.index-show-city li').forEach(city => city.classList.toggle('cur', city === element));
    const destCandidates = popularDestPool.filter(c => c !== selectedOrigin);
    all('.hotline-list a').forEach((link, idx) => {
      const targetDest = destCandidates[idx % destCandidates.length];
      link.textContent = selectedOrigin + '到' + targetDest + '火车票';
      const parameters = new URLSearchParams({ origin: selectedOrigin, destination: targetDest, date: BASELINE_DATE, trip: 'oneway' });
      link.href = '/trains/results?' + parameters;
    });
  }));

  const railTab = one('#rail-nav [aria-current]')?.dataset.railTab;
  if (railTab) {
    all('#nav-domestic-trains, #nav-intl-trains').forEach(link => {
      link.classList.toggle('lsn_son_nav_active_E-1fy', link.id === 'nav-' + railTab + '-trains');
    });
  }
}

async function trainResults() {
  if (document.body.dataset.capture !== 'train-results') return;
  const fixtures = await fetch('/api/services/trains').then(response => response.json());
  const rows = all('.list-item[id^="trainlistitem"]');
  if (!rows.length) return;
  const parent = rows[0].parentElement;
  all('.list-open', parent).forEach(panel => panel.hidden = true);

  // Wire transfer recommendations cleanly (no /signin dead end, plus expandable more transfers!)
  const transferBox = one('.transfer-box');
  if (transferBox) {
    all('.btn-login', transferBox).forEach((btn, idx) => {
      btn.textContent = '选择方案';
      action(btn, 'transfer-choose-' + idx, () => {
        const parameters = new URLSearchParams(location.search);
        parameters.set('kind', 'trains');
        parameters.set('o', query.get('origin') || '上海');
        parameters.set('d', query.get('destination') || '北京');
        parameters.set('service', fixtures[idx % fixtures.length].service);
        parameters.set('trip', 'transfer');
        location.assign('/select?' + parameters);
      });
    });
    const moreTransferBtn = all('a, button, div', transferBox).find(el => el.textContent.trim().includes('查看更多中转方案') && el.children.length <= 1);
    if (moreTransferBtn) {
      let expandedTransfer = false;
      action(moreTransferBtn, 'train-more-transfers', () => {
        expandedTransfer = !expandedTransfer;
        let extra = one('#extra-transfer-cards', transferBox);
        if (!extra) {
          extra = document.createElement('div');
          extra.id = 'extra-transfer-cards';
          const o = query.get('origin') || '上海';
          const d = query.get('destination') || '北京';
          const plans = [
            { mid: '南京南', dep: '08:10', arr: '14:25', dur: '6时15分', wait: '换乘20分', svc: 'G2', price: 545 },
            { mid: '济南西', dep: '10:05', arr: '16:10', dur: '6时05分', wait: '换乘18分', svc: 'G4', price: 562 },
          ];
          extra.innerHTML = plans.map(pl =>
            '<div class="card-white list-item" style="margin-top:8px;padding:12px 16px;display:flex;justify-content:space-between;align-items:center;">' +
              '<div><strong>' + pl.dep + '</strong> ' + o + ' → <span style="color:#0086f6;font-weight:600;">' + pl.mid + '中转（' + pl.wait + '）</span> → <strong>' + pl.arr + '</strong> ' + d + ' <span style="color:#718096;font-size:12px;">全程' + pl.dur + '</span></div>' +
              '<div style="display:flex;align-items:center;gap:12px;"><strong style="color:#f70;">¥' + pl.price + '起</strong><a href="/select?kind=trains&o=' + encodeURIComponent(o) + '&d=' + encodeURIComponent(d) + '&date=' + encodeURIComponent(query.get('date') || BASELINE_DATE) + '&service=' + pl.svc + '&trip=transfer" class="btn-orange" style="padding:6px 14px;border-radius:4px;color:#fff;text-decoration:none;font-size:13px;">选择方案</a></div>' +
            '</div>'
          ).join('');
          moreTransferBtn.before(extra);
        }
        extra.hidden = !expandedTransfer;
        moreTransferBtn.textContent = expandedTransfer ? '收起更多中转方案' : '查看更多中转方案';
      });
    }
  }

  const state = new URLSearchParams(location.search);
  rows.forEach((row, index) => {
    const item = fixtures[index];
    if (!item) { row.remove(); return; }
    row.dataset.service = item.service;
    row.dataset.price = item.price;
    row.dataset.time = item.departure;
    row.dataset.duration = item.duration;
    row.dataset.available = String(item.available);
    row.dataset.arrival = item.arrival;
    row.dataset.originStation = item.origin_station;
    row.dataset.destinationStation = item.destination_station;
    const oStation = query.get('origin') === '上海' ? item.origin_station : (query.get('origin') || item.origin_station);
    const dStation = query.get('destination') === '北京' ? item.destination_station : (query.get('destination') || item.destination_station);
    one('.from .station', row).textContent = oStation;
    one('.to .station', row).textContent = dStation;
    one('.login-desc', row).textContent = item.available ? '¥' + item.price + ' 起' : '售罄';
    const button = one('.btn-login', row);
    button.textContent = item.available ? '选择' : '售罄';
    button.id = 'choose-' + item.service;
    button.disabled = !item.available;
    if (item.available) button.addEventListener('click', () => {
      const parameters = new URLSearchParams(location.search);
      parameters.set('kind', 'trains');
      parameters.set('o', query.get('origin'));
      parameters.set('d', query.get('destination'));
      parameters.set('service', item.service);
      location.assign('/select?' + parameters);
    });

    // Bind inline stopover timetable expansion (VF-06)
    const midBox = one('.mid', row);
    const checi = one('.checi', row);
    const toggleStops = () => {
      let panel = one('.ct-train-stops-panel', row);
      if (panel) { panel.hidden = !panel.hidden; return; }
      panel = document.createElement('div');
      panel.className = 'ct-train-stops-panel';
      panel.innerHTML =
        '<table class="ct-train-stops-table"><thead><tr><th>站序</th><th>站名</th><th>到站时间</th><th>发车时间</th><th>停留</th></tr></thead><tbody>' +
        '<tr><td>01</td><td>' + oStation + '</td><td>始发站</td><td>' + item.departure + '</td><td>—</td></tr>' +
        '<tr><td>02</td><td>南京南</td><td>途经</td><td>正点发车</td><td>2分钟</td></tr>' +
        '<tr><td>03</td><td>济南西</td><td>途经</td><td>正点发车</td><td>2分钟</td></tr>' +
        '<tr><td>04</td><td>' + dStation + '</td><td>' + item.arrival + '</td><td>终点站</td><td>—</td></tr>' +
        '</tbody></table>';
      row.append(panel);
    };
    if (checi) {
      checi.style.cursor = 'pointer';
      action(checi, 'train-stops-' + item.service, toggleStops);
    }
    if (midBox && !one('.ct-jingting-btn', midBox)) {
      const jtBtn = document.createElement('button');
      jtBtn.type = 'button';
      jtBtn.className = 'ct-jingting-btn';
      jtBtn.id = 'train-jingting-' + item.service;
      jtBtn.textContent = '经停信息';
      jtBtn.addEventListener('click', toggleStops);
      midBox.append(jtBtn);
    }
  });

  const empty = document.createElement('p');
  empty.className = 'mirror-empty';
  empty.id = 'train-empty-filter';
  empty.textContent = '暂无符合筛选条件的车次';
  parent.insertBefore(empty, rows[0]);
  const filterControls = [];
  const summary = all('h2 > span').find(element => /共\d+车次/.test(element.textContent));

  function apply(push = true) {
    filterControls.forEach(({ element, key, value }) => {
      const checked = key === 'type' ? (state.get(key) || '').split(',').includes(value) : state.get(key) === value;
      element.setAttribute('aria-checked', String(checked));
      element.classList.remove('mirror-filter-active');
      const icon = one('.ifont-checkbox, .ifont-checked', element);
      icon?.classList.toggle('ifont-checked', checked);
      icon?.classList.toggle('ifont-checkbox', !checked);
    });
    all('.sort-left li').forEach((element, index) => element.classList.toggle('cur', ['time', 'duration', 'price'][index] === (state.get('sort') || 'time')));
    const type = state.get('type') || '';
    const start = Number(state.get('period') || -1);
    const available = state.get('available') === 'true';
    const arriving = Number(state.get('arrival_period') || -1);
    let count = 0;
    rows.forEach(row => {
      const hour = Number(row.dataset.time.split(':')[0]);
      const arrivalHour = Number(row.dataset.arrival.split(':')[0]);
      const selectedSeat = state.get('seat_filter') || '';
      const highspeed = /^[GCD]/.test(row.dataset.service);
      row.hidden = (available && row.dataset.available !== 'true') || (type && !type.includes(row.dataset.service[0])) || (state.get('fast') === 'true' && !highspeed) || (start >= 0 && (hour < start || hour >= start + 6)) || (arriving >= 0 && (arrivalHour < arriving || arrivalHour >= arriving + 6)) || (state.get('origin_station') && state.get('origin_station') !== row.dataset.originStation) || (state.get('destination_station') && state.get('destination_station') !== row.dataset.destinationStation) || (selectedSeat && (highspeed ? !['二等座','一等座','商务座','无座'].includes(selectedSeat) : ['二等座','一等座','商务座','优选一等座'].includes(selectedSeat)));
      if (!row.hidden) count++;
    });
    const key = state.get('sort') || 'time';
    rows.sort((left, right) => key === 'time' ? left.dataset.time.localeCompare(right.dataset.time) : Number(left.dataset[key]) - Number(right.dataset[key])).forEach(row => parent.insertBefore(row, empty));
    empty.hidden = count > 0;
    if (summary) summary.textContent = (state.get('trip') === 'round' ? '往返 ' : state.get('trip') === 'transfer' ? '中转 ' : '单程 ') + (state.get('date') || BASELINE_DATE) + ' (共' + count + '车次)';
    if (push) history.pushState(null, '', '?' + state);
  }

  all('.sort-left li').forEach((element, index) => action(element, 'train-sort-' + ['time','duration','price'][index], () => { state.set('sort', ['time','duration','price'][index]); apply(); }));
  all('.filter-list .select-type li').forEach(element => {
    const label = (one('strong', element)?.textContent || element.textContent).trim();
    let key = ''; let value = '';
    if (label === '仅显示有票车次') { key = 'available'; value = 'true'; }
    else if (label === '高铁(G/C)') { key = 'type'; value = 'GC'; }
    else if (label === '动车(D)') { key = 'type'; value = 'D'; }
    else if (label === '普通(Z/T/K)') { key = 'type'; value = 'ZTK'; }
    else if (label === '其他(L/Y)') { key = 'type'; value = 'LY'; }
    if (!key) {
      const section = element.closest('.screen-right-bd');
      const heading = one('h4', section)?.textContent.trim();
      if (heading === '坐席') { key = 'seat_filter'; value = label; }
      if (heading === '出发车站') { key = 'origin_station'; value = label; }
      if (heading === '到达车站') { key = 'destination_station'; value = label; }
    }
    if (!key) return;
    filterControls.push({ element, key, value });
    action(element, 'train-filter-' + (key === 'available' ? 'available' : value), () => {
      if (key === 'type') {
        const values = (state.get(key) || '').split(',').filter(Boolean);
        const next = values.includes(value) ? values.filter(item => item !== value) : [...values, value];
        if (next.length) state.set(key, next.join(',')); else state.delete(key);
      } else if (state.get(key) === value) state.delete(key); else state.set(key, value);
      apply(key !== 'type' || value !== 'GC');
    });
    element.setAttribute('role', 'checkbox');
    element.setAttribute('aria-checked', String(state.get(key) === value));
  });
  const periods = all('.filter-list li').filter(element => /00:00|06:00|12:00|18:00/.test(element.textContent) && !one('li', element));
  periods.slice(0, 8).forEach((element, index) => action(element, 'train-period-' + index, () => {
    const key = index < 4 ? 'period' : 'arrival_period';
    const value = String((index % 4) * 6);
    if (state.get(key) === value) state.delete(key); else state.set(key, value);
    element.classList.toggle('mirror-filter-active', state.get(key) === value);
    apply();
  }));
  all('.screen-right .reset').forEach((element, index) => action(element, 'train-filter-reset-' + index, () => {
    ['available','type','period','arrival_period','origin_station','destination_station','seat_filter','fast'].forEach(key => state.delete(key));
    all('.mirror-filter-active').forEach(item => item.classList.remove('mirror-filter-active'));
    all('[aria-checked=true]', one('.screen-right')).forEach(item => item.setAttribute('aria-checked', 'false'));
    apply();
  }));
  const expand = all('.screen-right *').find(element => element.textContent.trim() === '展开' && element.children.length <= 1);
  if (expand) one('.filter-list')?.classList.add('mirror-filter-collapsed');
  action(expand, 'train-filter-expand', () => {
    const opened = expand.getAttribute('aria-expanded') !== 'true';
    expand.setAttribute('aria-expanded', String(opened));
    expand.textContent = opened ? '收起' : '展开';
    one('.filter-list').classList.toggle('mirror-filter-collapsed', !opened);
    one('.filter-list').classList.toggle('mirror-filter-expanded', opened);
    all('.filter-list .screen-right-bd').slice(3).forEach(element => element.style.display = opened ? 'block' : 'none');
  });

  const dateItems = all('.date-list li');
  const firstDate = Date.parse(BASELINE_DATE + 'T00:00:00Z');
  const dayMilliseconds = 86400000;
  let dateOffset = 0;
  const previousDates = one('.list-date-select .forward');
  const nextDates = one('.list-date-select .next');
  function renderDateStrip() {
    dateItems.forEach((element, index) => {
      const date = new Date(firstDate + (dateOffset + index) * dayMilliseconds);
      const value = date.toISOString().slice(0, 10);
      element.dataset.date = value;
      one('.date', element).textContent = value.slice(5);
      one('.week', element).textContent = dateOffset + index === 0 ? '今天' : dateOffset + index === 1 ? '明天' : '周' + '日一二三四五六'[date.getUTCDay()];
      element.classList.toggle('cur', value === (state.get('date') || BASELINE_DATE));
      const link = one('a', element);
      if (link) {
        const parameters = new URLSearchParams(state);
        parameters.set('date', value);
        link.href = '?' + parameters;
        link.setAttribute('aria-label', value + '出发');
      }
    });
    if (previousDates) {
      previousDates.classList.toggle('disabled', dateOffset === 0);
      previousDates.setAttribute('aria-disabled', String(dateOffset === 0));
    }
  }
  dateItems.forEach((element, index) => action(element, 'train-day-' + index, event => {
    event.preventDefault();
    state.set('date', element.dataset.date);
    location.assign('?' + state);
  }));
  action(previousDates, 'train-date-previous', () => { dateOffset = Math.max(0, dateOffset - dateItems.length); renderDateStrip(); });
  action(nextDates, 'train-date-next', () => { dateOffset += dateItems.length; renderDateStrip(); });
  renderDateStrip();
  window.addEventListener('popstate', () => { [...state.keys()].forEach(key => state.delete(key)); new URLSearchParams(location.search).forEach((value, key) => state.set(key, value)); apply(false); });
  apply(false);
}

function flightControls() {
  // Flight passenger form quick-fill & validation (VF-06)
  if (document.body.dataset.capture === 'workflow' && one('#passenger-form')) {
    const pForm = one('#passenger-form');
    const pVal = one('#passenger-validation');
    all('.quick-pax-chip').forEach(chip => {
      chip.addEventListener('click', () => {
        all('.quick-pax-chip').forEach(c => c.classList.remove('active'));
        chip.classList.add('active');
        if (one('#passenger-name')) one('#passenger-name').value = chip.dataset.name || '';
        if (one('#passenger-document')) one('#passenger-document').value = chip.dataset.doc || '';
        if (one('#contact-phone')) one('#contact-phone').value = chip.dataset.phone || '';
        if (pVal) pVal.textContent = '';
      });
    });
    const validate = () => {
      const name = (one('#passenger-name')?.value || '').trim();
      const doc = (one('#passenger-document')?.value || '').trim();
      const phone = (one('#contact-phone')?.value || '').trim();
      const consent = one('#passenger-consent');
      if (name.length < 2) return '请输入有效的乘机人姓名（至少2个字符）';
      if (!/^(\d{17}[\dXx]|SIM\d{6})$/.test(doc)) return '请输入有效的18位中国大陆身份证号码';
      if (!/^1\d{10}$/.test(phone)) return '请输入有效的11位联系手机号码';
      if (consent && !consent.checked) return '请先勾选同意预订与退改签规则';
      return '';
    };
    pForm.addEventListener('invalid', event => {
      event.preventDefault();
      if (pVal) pVal.textContent = validate() || '请检查并完善必填乘客信息';
    }, true);
    pForm.addEventListener('submit', event => {
      const err = validate();
      if (err) {
        event.preventDefault();
        if (pVal) pVal.textContent = err;
      } else if (pVal) {
        pVal.textContent = '';
      }
    });
  }

  if (!one('#flight-items')) return;
  const state = new URLSearchParams(location.search);
  const available = one('#flight-available');
  const direct = one('#flight-direct');
  const carrier = one('#flight-carrier');
  function apply(push = true) {
    if (available) available.checked = state.get('available') === 'true';
    if (direct) direct.checked = state.get('direct') !== 'false';
    if (carrier) carrier.value = state.get('carrier') || '';
    const rows = all('.flight-result');
    rows.forEach(row => {
      row.hidden =
        (available?.checked && row.dataset.available !== 'true') ||
        (direct?.checked && row.dataset.direct === 'false') ||
        (carrier?.value && row.dataset.carrier !== carrier.value);
    });
    rows.sort((left, right) => state.get('sort') === 'price'
      ? Number(left.dataset.price) - Number(right.dataset.price)
      : left.dataset.time.localeCompare(right.dataset.time)
    ).forEach(row => one('#flight-items').append(row));
    if (one('#flight-empty')) one('#flight-empty').hidden = rows.some(row => !row.hidden);
    if (push) history.pushState(null, '', '?' + state);
  }
  available?.addEventListener('change', () => { state.set('available', String(available.checked)); apply(); });
  direct?.addEventListener('change', () => { state.set('direct', String(direct.checked)); apply(); });
  carrier?.addEventListener('change', () => { state.set('carrier', carrier.value); apply(); });
  one('#flight-sort-price')?.addEventListener('click', () => { state.set('sort', 'price'); apply(); });
  one('#flight-sort-time')?.addEventListener('click', () => { state.set('sort', 'time'); apply(); });
  one('#flight-filter-reset')?.addEventListener('click', () => { ['available','carrier','sort','direct'].forEach(k => state.delete(k)); apply(); });
  window.addEventListener('popstate', () => { [...state.keys()].forEach(k => state.delete(k)); new URLSearchParams(location.search).forEach((v, k) => state.set(k, v)); apply(false); });
  apply(false);
}

function capturedFlightSearch() {
  if (document.body.dataset.capture !== 'flight-home') return;
  const form = one('#flight-search');
  if (!form) return;
  form.noValidate = true;
  const origin = one('#flight-origin');
  const destination = one('#flight-destination');
  const departure = one('#flight-date');
  const returning = one('#flight-return');
  const error = one('#search-validation');
  let trip = query.get('trip') || 'oneway';
  let passengerType = query.get('passenger_type') || 'adult';
  let cabinType = query.get('cabin') || 'all';
  origin.value = query.get('from') || query.get('origin') || '上海';
  destination.value = query.get('to') || query.get('destination') || '北京';
  departure.value = query.get('depart') || query.get('date') || BASELINE_DATE;
  returning.value = query.get('return_date') || '2026-11-06';

  const modes = all('.form-select-radio-group > li', form);
  function mode(value) {
    trip = value;
    modes.forEach((element, index) => {
      element.classList.toggle('active', (index === 0 && value === 'oneway') || (index === 1 && value === 'round'));
      element.setAttribute('aria-checked', String(element.classList.contains('active')));
    });
    if (one('#owADatewrap', form)) one('#owADatewrap', form).style.display = value === 'round' ? '' : 'none';
    if (one('.hide-without-ainimate', form)) one('.hide-without-ainimate', form).style.display = value === 'round' ? 'none' : 'block';
    returning.required = value === 'round';
  }
  modes.forEach((element, index) => {
    action(element, 'flight-trip-' + ['oneway','round','multi'][index], () => {
      if (index === 2) { mode('round'); return; }
      mode(index === 0 ? 'oneway' : 'round');
    });
    element.setAttribute('role', 'radio');
  });
  mode(trip);
  action(one('.oneway a', form), 'flight-add-return', () => mode('round'));
  action(one('.switch-btn', form), 'flight-swap', () => { const value = origin.value; origin.value = destination.value; destination.value = value; });

  [origin, destination].forEach(input => {
    const picker = one('.city-picker-selector', input.closest('.cflt-poi'));
    if (!picker) return;
    input.addEventListener('focus', () => { all('.city-picker-selector', form).forEach(item => item.classList.add('hide')); picker.classList.remove('hide'); });
    input.addEventListener('keydown', event => { if (event.key === 'Escape' || event.key === 'Tab') picker.classList.add('hide'); });
    all('.cities li', picker).forEach((city, index) => action(city, input.id + '-city-' + index, () => { input.value = city.getAttribute('title') || city.textContent.trim(); picker.classList.add('hide'); }));
    all('.city-picker-tabs li', picker).forEach((tab, index) => action(tab, input.id + '-cities-tab-' + index, () => {
      all('.city-picker-tabs li', picker).forEach(item => item.classList.toggle('active', item === tab));
      all('.cities li', picker).forEach(city => city.hidden = index !== 0 && !tab.textContent.includes((city.getAttribute('data-u_remark') || '').split('[')[1]?.[0]));
    }));
  });
  document.addEventListener('click', event => { if (!event.target.closest('.cflt-poi')) all('.city-picker-selector', form).forEach(picker => picker.classList.add('hide')); });

  const passengers = all('.domestic-item', form);
  function renderPassenger() {
    passengers.forEach((element, index) => {
      const checked = index === 0 && passengerType === 'child';
      element.classList.toggle('active', checked);
      element.setAttribute('aria-checked', String(checked));
    });
  }
  passengers.forEach((element, index) => {
    action(element, index === 0 ? 'flight-passenger-child' : 'flight-passenger-infant', () => {
      if (index === 1) { dialog('携带婴儿说明', '携带婴儿（14天-2周岁）同行请致电携程机票专线 95010 协助办理关联出票。'); return; }
      passengerType = passengerType === 'child' ? 'adult' : 'child'; renderPassenger();
    });
    element.setAttribute('role', 'checkbox');
  });
  renderPassenger();

  const cabin = one('.class-grade-select', form);
  action(one('.flt-subclass .form-select-v3', form), 'flight-cabin-menu', () => { if (cabin) cabin.style.display = cabin.style.display === 'none' ? 'block' : 'none'; });
  if (cabin) {
    all('li', cabin).forEach((element, index) => action(element, 'flight-cabin-' + index, () => {
      cabinType = ['all','economy','business'][index];
      one('.flt-subclass .form-select-v3 span', form).textContent = element.textContent.replace(/[^\u4e00-\u9fff/]/g, '');
      all('li', cabin).forEach(item => item.classList.toggle('active', item === element));
      cabin.style.display = 'none';
    }));
  }
  if (cabinType !== 'all') one('#flight-cabin-' + (cabinType === 'business' ? 2 : 1))?.click();

  form.addEventListener('submit', event => {
    event.preventDefault();
    if (!origin.value || !destination.value) { error.textContent = '请输入出发城市和到达城市'; return; }
    if (origin.value === destination.value) { error.textContent = '出发城市和到达城市不能相同'; return; }
    if (![...cities,'空城','故障','错误','无结果'].includes(origin.value) || ![...cities,'空城','故障','错误','无结果'].includes(destination.value)) { error.textContent = '请输入有效城市'; return; }
    if (!departure.value || departure.value < BASELINE_DATE || (trip === 'round' && (!returning.value || returning.value < departure.value))) { error.textContent = '请选择有效日期，出发日期不能早于 2026-11-04'; return; }
    const parameters = new URLSearchParams({ origin: origin.value, destination: destination.value, date: departure.value, trip, passenger_type: passengerType, cabin: cabinType });
    if (trip === 'round') parameters.set('return_date', returning.value);
    history.replaceState(null, '', '/flights?' + parameters);
    one('#flight-submit').textContent = '查询中…';
    form.setAttribute('aria-busy', 'true');
    setTimeout(() => location.assign('/flights/results?' + parameters), 150);
  });

  // Wire top tabs & 更多服务 (机场攻略 -> /flights/airports! VF-06)
  const tabs = one('.search-box-tabs > .nav-tabs');
  const serviceRouteMap = {
    '报销凭证': '/orders?type=flight',
    '机场攻略': '/flights/airports',
    '国内机场大全': '/flights/airports',
    '退票改签': '/orders?type=flight',
    '值机选座': '/orders?type=flight',
    '在线选座': '/orders?type=flight',
    '定制包机': '/cars/charter',
    '航班动态': '/flights/actualtime/search',
    '特价机票': '/flights?tab=deals',
  };
  if (tabs) {
    all('a', tabs).forEach(link => {
      const txt = link.textContent.trim();
      if (serviceRouteMap[txt]) {
        link.href = serviceRouteMap[txt];
        delete link.dataset.outOfScope;
      }
    });
  }
  const tpl = one('#flight-services-content');
  if (tpl && tabs) {
    const services = tpl.content.firstElementChild.cloneNode(true);
    services.hidden = true;
    one('.search-box-tabs').append(services);
    all('a', services).forEach((link, index) => {
      const txt = link.textContent.trim();
      link.id = 'flight-service-' + index;
      delete link.dataset.outOfScope;
      link.href = serviceRouteMap[txt] || '/flights/airports';
    });
    action(tabs.lastElementChild, 'flight-tab-services', () => {
      one('.tab-content', one('.search-box-tabs')).hidden = true;
      services.hidden = false;
      all(':scope > li', tabs).forEach(item => item.classList.toggle('active', item === tabs.lastElementChild));
    });
    action(one('.tab-flight-search', tabs), 'flight-tab-search', () => {
      one('.tab-content', one('.search-box-tabs')).hidden = false;
      services.hidden = true;
      all(':scope > li', tabs).forEach(item => item.classList.toggle('active', item === tabs.firstElementChild));
    });
  }

  // Populate 低价速报 & 航空公司特惠专区 from SQLite /api/flights/deals (VF-06)
  const renderDealsInto = (container, deals) => {
    if (!container) return;
    if (!deals.length) {
      container.innerHTML = '<div style="padding:20px;text-align:center;color:#718096;">暂无该航司特价航线</div>';
      return;
    }
    container.innerHTML = '<div class="ct-deals-grid">' + deals.slice(0, 6).map(d =>
      '<a class="ct-deal-card" href="/flights/results?origin=' + encodeURIComponent(d.origin) + '&destination=' + encodeURIComponent(d.destination) + '&date=' + BASELINE_DATE + '&trip=oneway&carrier=' + encodeURIComponent(d.carrier) + '">' +
        '<div><div class="ct-deal-route">' + d.origin + ' → ' + d.destination + '</div><div class="ct-deal-meta">' + d.carrier + ' ' + d.service + ' · ' + d.departure + '起飞</div></div>' +
        '<div><div class="ct-deal-price">¥' + d.price + '</div><span class="ct-deal-tag">' + (d.discount_tag || '直飞特惠') + '</span></div>' +
      '</a>'
    ).join('') + '</div>';
  };

  const lowPriceBoxes = all('.low-price-map-route-bd, .low-price-map-route-no-result-bd, .low-price-flights-no-result-bd, .low-price-map-no-result');
  if (lowPriceBoxes.length) {
    lowPriceBoxes.forEach(box => {
      box.classList.remove('low-price-map-route-no-result-bd');
      box.classList.remove('low-price-flights-no-result-bd');
      box.classList.remove('low-price-map-no-result');
      box.innerHTML = '<div style="padding:18px;text-align:center;color:#66758c;font-size:13px;">正在加载实时低价特惠航线…</div>';
    });
    fetch('/api/flights/deals').then(r => r.ok ? r.json() : { deals: [] }).then(data => {
      lowPriceBoxes.forEach(box => renderDealsInto(box, data.deals || []));
    }).catch(() => {});
  }

  if (query.get('tab') === 'cities') destination.focus();

  // Distinct /flights?tab=deals mode: highlight sidebar & surface deals banner
  if (query.get('tab') === 'deals') {
    all('#leftSideNavLayer .lsn_son_nav_LbhRN').forEach(a => {
      a.classList.toggle('lsn_son_nav_active_E-1fy', a.textContent.includes('特价机票'));
    });
    const host = one('.search-box-tabs') || one('#flight-search');
    if (host && !one('#ct-flight-deals-banner')) {
      const b = document.createElement('div');
      b.id = 'ct-flight-deals-banner';
      b.style.cssText = 'margin:0 auto 14px;padding:12px 18px;background:linear-gradient(90deg,#fff7eb 0%,#fff 100%);border:1px solid #ffd591;border-radius:8px;display:flex;justify-content:space-between;align-items:center;font-size:14px;color:#874d00;';
      b.innerHTML = '<span><strong>🔥 特价机票专区</strong> · 精选国内低至 2.8 折直飞特惠航线，点击下方航线卡片立即预订</span><a href="#airline-deals-section" style="color:#0086f6;font-weight:600;text-decoration:none;">直达航司特惠 ↓</a>';
      host.parentElement?.insertBefore(b, host);
    }
  }

  const airlinePref = one('.airline_preference');
  if (airlinePref) {
    airlinePref.id = 'airline-deals-section';
    const dealsHost = document.createElement('div');
    dealsHost.id = 'ct-airline-deals-grid';
    airlinePref.append(dealsHost);
    const loadCarrierDeals = carrierName => {
      const qs = carrierName ? '?carrier=' + encodeURIComponent(carrierName) : '';
      fetch('/api/flights/deals' + qs).then(r => r.ok ? r.json() : { deals: [] }).then(data => {
        const list = (data.deals || []).length ? data.deals : [];
        if (list.length) renderDealsInto(dealsHost, list);
        else fetch('/api/flights/deals').then(r => r.json()).then(d2 => renderDealsInto(dealsHost, d2.deals || []));
      }).catch(() => {});
    };
    const airlineTabs = all('.airline-item', airlinePref);
    airlineTabs.forEach((tab, idx) => {
      tab.style.cursor = 'pointer';
      action(tab, 'flight-airline-tab-' + idx, () => {
        airlineTabs.forEach(item => item.classList.toggle('active', item === tab));
        const name = one('.airline-name', tab)?.textContent.trim() || '';
        loadCarrierDeals(name);
      });
    });
    const firstCarrier = one('.airline-item.active .airline-name', airlinePref)?.textContent.trim() || '';
    loadCarrierDeals(firstCarrier);
  }
}

function signinPage() {
  if (document.body.dataset.capture !== 'train-auth-boundary') return;
  // Ensure inputs are NEVER readOnly!
  all('input').forEach(input => { input.readOnly = false; input.disabled = false; });

  const accountPanel = one('[data-testid="accountPanel"]');
  const dynamicPanel = one('[data-testid="dynamicPanel"]');
  const toggleDynamic = one('.login-entry-dynamic');
  const titleEl = one('.lg_loginbox_title');
  let smsMode = false;

  if (toggleDynamic && accountPanel && dynamicPanel) {
    toggleDynamic.href = '#switch-login-mode';
    toggleDynamic.addEventListener('click', event => {
      event.preventDefault();
      smsMode = !smsMode;
      accountPanel.style.display = smsMode ? 'none' : 'block';
      dynamicPanel.style.display = smsMode ? 'block' : 'none';
      if (titleEl) titleEl.textContent = smsMode ? '手机验证码登录' : '账号密码登录';
      toggleDynamic.textContent = smsMode ? '账号密码登录' : '验证码登录';
    });
  }

  const sendCodeBtn = one('#signin-send-code');
  const smsErr = one('#signin-sms-error');
  if (sendCodeBtn) {
    sendCodeBtn.addEventListener('click', event => {
      event.preventDefault();
      const tel = (one('#signin-tel')?.value || '').trim();
      if (!/^1\d{10}$/.test(tel)) {
        if (smsErr) { smsErr.textContent = '请先输入有效的11位手机号'; smsErr.style.display = 'block'; }
        return;
      }
      if (smsErr) { smsErr.textContent = '短信验证码已发送至 ' + tel + '，请输入 6 位验证码（如 123456）'; smsErr.style.color = '#068953'; smsErr.style.display = 'block'; }
      sendCodeBtn.textContent = '已发送(60s)';
    });
  }

  const pwdForm = one('#signin-password-form');
  const pwdErr = one('#signin-error');
  if (pwdForm) {
    pwdForm.addEventListener('submit', event => {
      const acct = (one('#signin-account')?.value || '').trim();
      const pwd = (one('#signin-password')?.value || '').trim();
      if (!acct) {
        event.preventDefault();
        if (pwdErr) { pwdErr.textContent = '请输入国内手机号、用户名或邮箱'; pwdErr.style.display = 'block'; }
        one('#signin-account')?.focus();
      } else if (pwd.length < 4) {
        event.preventDefault();
        if (pwdErr) { pwdErr.textContent = '登录密码长度不能少于4位'; pwdErr.style.display = 'block'; }
        one('#signin-password')?.focus();
      }
    });
  }

  const smsForm = one('#signin-sms-form');
  if (smsForm) {
    smsForm.addEventListener('submit', event => {
      const tel = (one('#signin-tel')?.value || '').trim();
      const code = (one('#signin-code')?.value || '').trim();
      if (!/^1\d{10}$/.test(tel)) {
        event.preventDefault();
        if (smsErr) { smsErr.textContent = '请输入有效的11位中国大陆手机号'; smsErr.style.color = '#f5190a'; smsErr.style.display = 'block'; }
      } else if (!/^\d{4,6}$/.test(code)) {
        event.preventDefault();
        if (smsErr) { smsErr.textContent = '请输入4-6位短信验证码'; smsErr.style.color = '#f5190a'; smsErr.style.display = 'block'; }
      }
    });
  }
}

function homepageRecommendations() {
  if (document.body.dataset.capture !== 'home') return;

  // Wire homepage 酒店推荐 cards to real local hotel detail pages
  const recommendations = one('.pas_hotel-container_D5uyO');
  if (recommendations) {
    const list = one('.pas_hotel_8EyaF', recommendations);
    let offset = 0;
    const items = all('li', list);
    const move = direction => {
      if (!items.length) return;
      const visibleCount = Math.max(1, Math.round(recommendations.clientWidth / items[0].getBoundingClientRect().width));
      offset = Math.max(0, Math.min(items.length - visibleCount, offset + direction));
      const spacing = items[1] ? items[1].offsetLeft - items[0].offsetLeft : 260;
      list.style.transform = 'translateX(-' + offset * spacing + 'px)';
      const previous = one('[class*="pas_left_"]', recommendations);
      const next = one('[class*="pas_right_"]', recommendations);
      previous?.classList.toggle('pas_hidden_EArZH', offset === 0);
      next?.classList.toggle('pas_hidden_EArZH', offset === items.length - visibleCount);
    };
    action(one('[class*="pas_left_"]', recommendations), 'home-hotels-previous', () => move(-1));
    action(one('[class*="pas_right_"]', recommendations), 'home-hotels-next', () => move(1));
    const fallbackIds = ['6245432', '439892', '441585', '15330994', '201001', '301001'];
    all('a', recommendations).forEach((link, index) => {
      const match = (link.dataset.sourceHref || '').match(/\/hotels\/(6245432|15330994|439892|441585)\.html/);
      link.href = '/hotels/' + (match ? match[1] : fallbackIds[index % fallbackIds.length]);
      link.id = 'home-hotel-' + index;
      delete link.dataset.outOfScope;
    });
  }

  // Homepage banners carousels
  const promotions = one('#marketAdvert');
  if (promotions) {
    const promotionSlides = all('.adsdk-slide', promotions);
    const promotionBullets = all('.adsdk-pagination-bullet', promotions);
    promotionBullets.forEach((bullet, index) => action(bullet, 'home-promotion-slide-' + index, () => {
      promotionSlides.forEach((slide, position) => { slide.hidden = position !== index; slide.classList.toggle('adsdk-slide-active', position === index); });
      promotionBullets.forEach((item, position) => item.classList.toggle('adsdk-pagination-bullet-active', position === index));
    }));
  }
  const player = one('#marketPlayer');
  if (player) {
    const slides = all('.adsdk-slide', player);
    const bullets = all('.adsdk-pagination-bullet', player);
    bullets.forEach((bullet, index) => action(bullet, 'home-guide-slide-' + index, () => {
      slides.forEach((slide, position) => { slide.hidden = position !== index; slide.classList.toggle('adsdk-slide-active', position === index); });
      bullets.forEach((item, position) => item.classList.toggle('adsdk-pagination-bullet-active', position === index));
    }));
  }

  // Wire homepage city tabs for hotel recommendations (上海/北京/广州/三亚/更多)
  const cityHotelMap = {
    '上海': '/hotels/results?destination=%E4%B8%8A%E6%B5%B7',
    '北京': '/hotels/results?destination=%E5%8C%97%E4%BA%AC',
    '广州': '/hotels/results?destination=%E5%B9%BF%E5%B7%9E',
    '三亚': '/hotels/results?destination=%E4%B8%89%E4%BA%9A',
    '杭州': '/hotels/results?destination=%E6%9D%AD%E5%B7%9E',
    '成都': '/hotels/results?destination=%E6%88%90%E9%83%BD',
    '更多': '/hotels/results',
  };
  all('[class*="pas_hotel"] button, [class*="pas_city"], [class*="pas_tab"] span, [class*="pas_tab"] li').forEach(el => {
    const t = el.textContent.trim();
    if (cityHotelMap[t] && !el.dataset.cityWired) {
      el.dataset.cityWired = '1';
      el.style.cursor = 'pointer';
      el.addEventListener('click', () => location.assign(cityHotelMap[t]));
    }
  });

}

function wireDeadCaptureLinks() {
  // Rewrite residual href-less or out-of-scope captured <a> tags across all pages to valid local routes
  const routeByText = [
    [/关于携程|携程热点|联系我们|诚聘英才|旅游度假资质|企业公民|安全中心|Trip\.com/, '/about'],
    [/商旅|企业差旅|会议旅游|企业采购/, '/corporate'],
    [/礼品卡|任我行/, '/gifts'],
    [/金融|拿去花|程涨宝|外币/, '/finance'],
    [/AI|行程助手|智能规划/, '/ai-planner'],
    [/旅游地图|上海攻略/, '/guides/shanghai'],
    [/攻略|游记|目的地|社区/, '/guides/community'],
    [/迪士尼/, '/attractions/shanghai/disneyland'],
    [/野生动物园/, '/attractions/shanghai/wildlife-park'],
    [/东方明珠/, '/attractions/shanghai/oriental-pearl'],
    [/动物园/, '/attractions/shanghai/zoo'],
    [/门票|景点/, '/attractions'],
    [/机场/, '/flights/airports'],
    [/特价机票|机票|航班/, '/flights'],
    [/火车|高铁/, '/trains'],
    [/汽车票/, '/buses'],
    [/船票/, '/ferries'],
    [/接送机/, '/cars/transfers'],
    [/包车/, '/cars/charter'],
    [/租车|用车/, '/cars/rental'],
    [/跟团|自由行|私家团|邮轮|旅游|度假|当季热卖|周边游|三亚|云南|桂林/, '/vacations/results'],
    [/酒店|民宿|客栈/, '/hotels/results'],
    [/客服|保障|投诉|帮助|指南|新手|常见问题|协议|声明|隐私/, '/help'],
    [/订单/, '/orders'],
  ];
  all('a').forEach(link => {
    if (link.closest('#_allSearchResult, #account-order-menu, #customer-service-menu')) return;
    if (link.getAttribute('role') === 'button' || link.classList.contains('search_close') || link.classList.contains('history_link')) return;
    const href = (link.getAttribute('href') || '').trim();
    const isLocalPath = href.startsWith('/') && !href.startsWith('//');
    const isExternalUrl = /^https?:\/\//i.test(href) && !href.startsWith(location.origin);
    const isOut = (link.dataset.outOfScope !== undefined && !isLocalPath) || isExternalUrl;
    if (!href || href === '#' || href.startsWith('javascript:') || isOut) {
      const text = (link.textContent || link.getAttribute('title') || link.getAttribute('aria-label') || '').trim();
      const src = ((link.dataset.sourceHref || href || '')).toLowerCase();
      let target = '';
      const vacDetailPool = ['p3541461', 'p28615681', 'p24784160', 'p31058201', 'p80512201', 'p40128801', 'p50219901', 'p60314401'];
      if (src.includes('vacations.ctrip.com/travel/detail') || src.includes('vacations.ctrip.com/tour/detail')) {
        if (text.includes('迪士尼')) target = '/vacations/detail/p28615681';
        else if (text.includes('东方明珠') || text.includes('外滩')) target = '/vacations/detail/p31058201';
        else if (text.includes('三亚')) target = '/vacations/detail/p40128801';
        else if (text.includes('北京') || text.includes('故宫')) target = '/vacations/detail/p50219901';
        else if (text.includes('云南') || text.includes('丽江')) target = '/vacations/detail/p60314401';
        else if (text.includes('桂林')) target = '/vacations/detail/p70416601';
        else if (text.includes('成都') || text.includes('九寨')) target = '/vacations/detail/p90615501';
        else if (text.includes('杭州') || text.includes('西湖') || text.includes('普陀') || text.includes('丽水')) target = '/vacations/detail/' + vacDetailPool[(wireDeadCaptureLinks._vacIdx = ((wireDeadCaptureLinks._vacIdx || 0) + 1)) % vacDetailPool.length];
        else target = '/vacations/detail/' + vacDetailPool[(wireDeadCaptureLinks._vacIdx = ((wireDeadCaptureLinks._vacIdx || 0) + 1)) % vacDetailPool.length];
      }
      else if (src.includes('vacations.ctrip.com') || src.includes('cruise.ctrip.com') || src.includes('weekend.ctrip.com')) {
        const cleanPlace = text.replace(/\s+/g, '').replace(/(热门|精选|更多|全部|查看|产品|旅游|跟团游|自由行|私家团)$/g, '');
        if (cleanPlace.length >= 2 && cleanPlace.length <= 10 && !/[0-9¥￥]/.test(cleanPlace)) {
          target = '/vacations/results?destination=' + encodeURIComponent(cleanPlace);
        } else {
          target = '/vacations/results';
        }
      }
      else if (src.includes('hotels.ctrip.com')) target = '/hotels/results';
      else if (src.includes('flights.ctrip.com/booking/airport-guides') || src.includes('hot-airport')) target = '/flights/airports';
      else if (src.includes('flights.ctrip.com')) {
        const routeCities = cities.filter(c => text.includes(c));
        if (routeCities.length >= 2) {
          target = '/flights/results?origin=' + encodeURIComponent(routeCities[0]) + '&destination=' + encodeURIComponent(routeCities[1]) + '&date=' + BASELINE_DATE + '&trip=oneway';
        } else if (routeCities.length === 1 && routeCities[0] !== '上海') {
          target = '/flights/results?origin=%E4%B8%8A%E6%B5%B7&destination=' + encodeURIComponent(routeCities[0]) + '&date=' + BASELINE_DATE + '&trip=oneway';
        } else {
          target = '/flights';
        }
      }
      else if (src.includes('trains.ctrip.com')) target = '/trains';
      else if (src.includes('piao.ctrip.com') || src.includes('huodong.ctrip.com')) target = '/attractions';
      else if (src.includes('car.ctrip.com/airport-transfers')) target = '/cars/transfers';
      else if (src.includes('car.ctrip.com/chartered')) target = '/cars/charter';
      else if (src.includes('car.ctrip.com')) target = '/cars/rental';
      else if (src.includes('bus.ctrip.com')) target = '/buses';
      else if (src.includes('ship.ctrip.com')) target = '/ferries';
      else if (src.includes('lipin.ctrip.com')) target = '/gifts';
      else if (src.includes('you.ctrip.com') || src.includes('travel-guide')) target = '/guides/community';
      else if (src.includes('ct.ctrip.com') || src.includes('mice.ctrip.com')) target = '/corporate';
      else if (src.includes('kefu.ctrip.com')) target = '/customer-service';
      else if (src.includes('help.ctrip.com')) target = '/help';
      else if (src.includes('my.ctrip.com')) target = '/orders';
      else {
        const hit = routeByText.find(([re]) => re.test(text));
        target = hit ? hit[1] : '/about';
      }
      link.href = target;
      link.removeAttribute('target');
      delete link.dataset.outOfScope;
    }
  });
}

function communityDirectoryCarousel() {
  if (document.body.dataset.capture !== 'community-home') return;
  const carousel = one('.city-exhibition-bottom-box');
  const pages = all('.city-exhibition-bottom-box-item', carousel);
  const previous = one('.city-exhibition-bottom-arrow.left');
  const next = one('.city-exhibition-bottom-arrow.right');
  if (!carousel || !pages.length || !previous || !next) return;
  let pageIndex = 0;
  const update = () => {
    carousel.scrollLeft = pageIndex * carousel.clientWidth;
    previous.classList.toggle('is-closed', pageIndex === 0);
    next.classList.toggle('is-closed', pageIndex === pages.length - 1);
  };
  action(previous, 'community-stories-previous', () => { pageIndex = Math.max(0, pageIndex - 1); update(); });
  action(next, 'community-stories-next', () => { pageIndex = Math.min(pages.length - 1, pageIndex + 1); update(); });
  window.addEventListener('resize', update);
  update();
}

function shanghaiWildlifeDirectoryCard() {
  if (document.body.dataset.capture !== 'shanghai-guide') return;
  const directories = all('.guide-main');
  const directory = directories[0];
  if (!directory) return;
  const secondaryDirectory = directories[1];
  if (!one('[data-local-directory-card="shanghai-wildlife"]')) {
    const card = document.createElement('a');
    card.className = 'guide-main-item';
    card.href = '/attractions/shanghai/wildlife-park';
    card.dataset.localDirectoryCard = 'shanghai-wildlife';
    card.innerHTML = '<div class="guide-main-item-top" aria-hidden="true" style="background-image:url(/assets/guides/50790037cf18b767002b75f4.jpg)"></div><div class="guide-main-item-bottom"><p class="title">上海野生动物园</p><p class="tag"><span>4.7分</span><span>13w条点评</span></p><p class="txt">与世界各地动物亲密接触</p></div>';
    const cards = all('.guide-main-item', directory);
    const haichangCard = cards.find(item => one('.title', item)?.textContent.trim() === '上海海昌海洋公园');
    if (haichangCard) haichangCard.replaceWith(card);
    else directory.insertBefore(card, directory.children[1] || null);
  }
  const zooCard = secondaryDirectory && all('.guide-main-item', secondaryDirectory).find(item => item.dataset.sourceHref === 'https://you.ctrip.com/sight/shanghai2/4651499.html?poiType=3');
  if (zooCard) {
    zooCard.href = '/attractions/shanghai/zoo';
    one('.guide-main-item-top', zooCard).style.backgroundImage = 'url(/assets/guides/zoo/cf50ead561f416975e94321a.jpg)';
    one('.title', zooCard).textContent = '上海动物园';
    one('.tag', zooCard).innerHTML = '<span>4.8分</span><span>2.8w条点评</span>';
    one('.txt', zooCard).textContent = '观珍稀动物度亲子时光';
  }
}

function guideResponsiveNavigation() {
  if (!['home', 'shanghai-guide', 'community-home', 'vacation-home', 'gift-home', 'flight-home'].includes(document.body.dataset.capture)) return;
  const compactViewport = matchMedia('(max-width: 1120px)');
  const update = () => {
    const compact = compactViewport.matches;
    const classes = [
      ['.lsn_small_left_nav_container_KMgI-', 'lsn_mini_left_nav_container_TASuN'],
      ['.lsn_top_button_wrap_t3-TA', 'lsn_icon_center_uNT-6'],
      ['button.lsn_top_nav_qdgwe', 'lsn_top_nav_show_none_content_pfZ8n'],
      ['.lsn_son_nav_wrap_TJFu2', 'lsn_son_hidden_vhA4D'],
    ];
    classes.forEach(([selector, className]) => all(selector).forEach(element => element.classList.toggle(className, compact)));
    const container = one('#hp_container');
    if (!container) return;
    container.classList.toggle('left_is_mini', compact);
    if (compact) container.style.paddingLeft = '76px';
    else container.style.removeProperty('padding-left');
  };
  compactViewport.addEventListener('change', update);
  update();
}

function vacationHomePolish() {
  if (document.body.dataset.capture !== 'vacation-home') return;
  // Eliminate 2200+ self-loop city-picker anchors (<a href="/vacations" data-source-href="https://vacations.ctrip.com/">北京</a>)
  all('a[href="/vacations"]').forEach(link => {
    if (link.closest('#leftSideNavLayer, #topLayer')) return;
    const txt = (link.textContent || '').trim();
    if (txt && txt.length >= 2 && txt.length <= 12 && !['旅游首页', '旅游', '首页', '更多', '搜 索', '搜索'].includes(txt)) {
      link.href = '/vacations/results?destination=' + encodeURIComponent(txt);
    } else if (link.id !== 'nav-vacation-home') {
      link.href = '/vacations/results';
    }
  });
  const aroundList = one('.around_product .product_list');
  if (aroundList && all('li:not(.more_product)', aroundList).length <= 1) {
    const cards = [
      { id: 'p80512201', title: '杭州西湖+灵隐寺+宋城+乌镇2日1晚周边游', img: '/assets/hotels/0df31a0ac88928fbae091032.jpg', price: 698, tag: '周边游' },
      { id: 'p3541461', title: '苏州+乌镇+杭州3日2晚跟团游·双水乡纯玩', img: '/assets/vacations/c9a018caf59ab360f81b6a70.jpg', price: 1199, tag: '跟团游' },
      { id: 'p31058201', title: '东方明珠+浦江游览+城隍庙+外滩一日游', img: '/assets/vacations/6172c8e8c76e839f8c231992.jpg', price: 368, tag: '一日游' },
      { id: 'p28615681', title: '上海+上海迪士尼度假区3日2晚私家团', img: '/assets/vacations/5d26d6418b08e11818c2f727.jpg', price: 2180, tag: '私家团' },
      { id: 'p24784160', title: '上海+苏州+杭州+乌镇5日4晚跟团游', img: '/assets/vacations/6338aeeed2cb36c96aca63d8.jpg', price: 1890, tag: '跟团游' },
      { id: 'p80512202', title: '杭州西湖+千岛湖中心湖区3日2晚自由行', img: '/assets/hotels/2442da03cf8fe5d596a63cc8.jpg', price: 960, tag: '自由行' },
    ];
    const moreLi = one('li.more_product', aroundList);
    aroundList.innerHTML = cards.map(c =>
      '<li style="float:left;width:224px;margin:0 0 14px 14px;background:#fff;border:1px solid #eef1f5;border-radius:6px;overflow:hidden;">' +
        '<a href="/vacations/detail/' + c.id + '" style="display:block;text-decoration:none;">' +
          '<div style="position:relative;height:132px;overflow:hidden;"><img src="' + c.img + '" alt="' + c.title + '" style="width:100%;height:100%;object-fit:cover;display:block;"><span style="position:absolute;top:6px;left:6px;background:#35b52e;color:#fff;font-size:11px;padding:1px 6px;border-radius:2px;">' + c.tag + '</span></div>' +
          '<div style="padding:8px 10px;"><div style="font-size:13px;color:#222;line-height:1.4;height:36px;overflow:hidden;">' + c.title + '</div><div style="margin-top:6px;color:#ff6600;font-size:16px;font-weight:700;">¥' + c.price + '<em style="font-style:normal;font-size:12px;color:#8c96a4;margin-left:2px;">起</em></div></div>' +
        '</a>' +
      '</li>'
    ).join('');
    if (moreLi) aroundList.append(moreLi);
  }
}

function fixEmptyCapturedImages() {
  // Replace empty-src decorative placeholder <img> on captured pages with clean local assets or hide decorative empties
  all('img').forEach(img => {
    const raw = (img.getAttribute('src') || '').trim();
    if (!raw || raw === 'about:blank') {
      img.style.display = 'none';
      img.setAttribute('aria-hidden', 'true');
    }
  });
}

function scrubBrokenPuaIcons() {
  // Replace unloaded icon-font PUA glyph characters (U+E000-U+F8FF & U+F0000+) rendered inside non-official icon spans
  const cap = document.body.dataset.capture || '';
  if (!['flight-home', 'shanghai-guide', 'ai-planner'].some(k => cap.startsWith(k))) return;
  const puaRe = /[\uE000-\uF8FF]|[\uDB80-\uDBBF][\uDC00-\uDFFF]/g;
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    if (!node.nodeValue || !puaRe.test(node.nodeValue)) continue;
    const p = node.parentElement;
    if (!p || p.closest('#leftSideNavLayer, #topLayer, .pc_home-search')) continue;
    node.nodeValue = node.nodeValue.replace(puaRe, '');
  }
}

guideResponsiveNavigation();
communityDirectoryCarousel();
shanghaiWildlifeDirectoryCard();
const datalist = document.createElement('datalist');
datalist.id = 'cities';
cities.forEach(city => { const option = document.createElement('option'); option.value = city; datalist.append(option); });
document.body.append(datalist);
installNavigation();
homepageRecommendations();
trainSearch();
trainResults();
flightControls();
capturedFlightSearch();
signinPage();
wireDeadCaptureLinks();
vacationHomePolish();
fixEmptyCapturedImages();
scrubBrokenPuaIcons();
