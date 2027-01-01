/* ============================================================
   喂养本 · 前端交互脚本（无构建链，原生 JS）
   负责：主题、记录人选择、弹层、清单勾选与条目编辑、toast、PWA 注册
   ============================================================ */
'use strict';

(function () {
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  // 局部导航会替换 body，这里只保存跨页面状态；具体元素与事件在 initApp 中重新绑定。
  let body = document.body;
  let CSRF = body.dataset.csrf || '';
  let toastEl = null;
  let toastMsg = null;
  let toastAct = null;
  let toastTimer = null;
  let toastAction = null;
  let lastToast = null;
  let cleanupApp = null;
  let appAbort = null;
  let navAbort = null;
  let navSeq = 0;
  const pageCache = new Map();
  const scrollPositions = new Map();
  const PAGE_CACHE_MS = 60 * 1000;

  /* ---------------- 局部导航 ---------------- */
  function navProgress(show) {
    let el = $('#navProgress');
    if (!el) {
      el = document.createElement('div');
      el.id = 'navProgress';
      el.className = 'nav-progress';
      document.body.appendChild(el);
    }
    el.classList.toggle('show', !!show);
  }

  function hideToast() { if (toastEl) toastEl.classList.remove('show'); lastToast = null; }
  function showToast(msg, opts = {}) {
    lastToast = { msg, opts };
    if (!toastEl) return;
    toastMsg.textContent = msg;
    if (opts.act) {
      toastAct.hidden = false;
      toastAct.textContent = opts.act;
      toastAction = opts.onAct || null;
    } else {
      toastAct.hidden = true;
      toastAction = null;
    }
    toastEl.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(hideToast, opts.duration || 3000);
  }

  function applyPage(html, url, push) {
    const parsed = new DOMParser().parseFromString(html, 'text/html');
    const previousToast = lastToast;
    const oldBody = document.body;
    const oldScroll = window.scrollY;
    if (oldBody && oldBody.dataset.page) scrollPositions.set(location.pathname + location.search, oldScroll);
    document.body.replaceWith(parsed.body);
    document.title = parsed.title || '喂养本';
    body = document.body;
    CSRF = body.dataset.csrf || '';
    if (push) {
      history.pushState({ feeding: true }, '', url.pathname + url.search);
      window.scrollTo(0, 0);
    } else {
      const y = scrollPositions.get(url.pathname + url.search) || 0;
      window.scrollTo(0, y);
    }
    initApp();
    // body 被替换后 toast 节点也没了；若新页面没有自己的 flash 提示，则恢复刚才的反馈。
    if (previousToast && lastToast === previousToast) showToast(previousToast.msg, previousToast.opts);
  }

  function cacheablePage(html, url) {
    if (url.pathname === '/login' || url.pathname === '/setup' || url.searchParams.has('open')) return false;
    const doc = new DOMParser().parseFromString(html, 'text/html');
    return !doc.querySelector('#flashHolder, .field-error-data');
  }

  async function fetchPage(url, signal) {
    const res = await fetch(url.pathname + url.search, {
      method: 'GET',
      credentials: 'same-origin',
      headers: { 'X-Requested-With': 'fetch', 'Accept': 'text/html' },
      signal,
    });
    if (res.status === 401) throw new Error('登录已过期，请重新进入');
    if (res.redirected && new URL(res.url, location.origin).pathname === '/login') {
      location.href = '/login';
      throw new Error('登录已过期，请重新进入');
    }
    const html = await res.text();
    if (!res.ok) throw new Error('页面加载失败，请再点一次');
    return html;
  }

  async function navigate(input, options = {}) {
    const url = new URL(input, location.origin);
    if (url.origin !== location.origin) { location.href = url.href; return; }
    const push = options.push !== false;
    const force = options.force === true;
    const key = url.pathname + url.search;
    const cached = pageCache.get(key);
    const seq = ++navSeq;
    if (navAbort) navAbort.abort();
    const controller = new AbortController();
    navAbort = controller;

    if (!force && cached && Date.now() - cached.time < PAGE_CACHE_MS) {
      navProgress(false);
      applyPage(cached.html, url, push);
      // 先展示缓存，后台 quietly 更新；用户马上再切走时由 seq/abort 防止旧响应覆盖。
      try {
        const html = await fetchPage(url, controller.signal);
        if (seq !== navSeq || !cacheablePage(html, url)) return;
        pageCache.set(key, { html, time: Date.now() });
      } catch (e) { /* 后台刷新失败保留下一次重试 */ }
      return;
    }

    navProgress(true);
    try {
      const html = await fetchPage(url, controller.signal);
      if (seq !== navSeq) return;
      if (cacheablePage(html, url)) pageCache.set(key, { html, time: Date.now() });
      navProgress(false);
      applyPage(html, url, push);
    } catch (err) {
      if (err.name === 'AbortError' || seq !== navSeq) return;
      navProgress(false);
      showToast(err.message || '网络不太稳，请再点一次');
    }
  }

  function isPartialLink(a) {
    return !!(a && a.matches('.tabbar a, #healthSeg a, #chartSeg a, .lchip[data-list-id], .hist-bar a, .rem-main'));
  }

  function initApp() {
    if (cleanupApp) cleanupApp();
    if (appAbort) appAbort.abort();
    appAbort = new AbortController();
    const signal = appAbort.signal;
    const timers = new Set();
    if (toastTimer) { clearTimeout(toastTimer); toastTimer = null; }
    body = document.body;
    CSRF = body.dataset.csrf || '';
    toastEl = $('#toast');
    toastMsg = $('#toastMsg');
    toastAct = $('#toastAct');

  /* ---------------- 本地存储 ---------------- */
  const safeGet = (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } };
  const safeSet = (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* 隐私模式忽略 */ } };

  /* ---------------- Toast ---------------- */
  if (toastAct) {
    toastAct.addEventListener('click', () => {
      if (toastAction) toastAction();
      hideToast();
    });
  }
  // 服务端 flash 消息 → toast；若带撤销入口，toast 显示「撤销」按钮
  const flashHolder = $('#flashHolder');
  const undoData = $('#undoData');
  if (flashHolder && flashHolder.dataset.msg) {
    if (undoData) {
      showToast(flashHolder.dataset.msg, {
        duration: 4500,
        act: '撤销',
        onAct: async () => {
          try {
            await fetch('/records/undo', {
              method: 'POST',
              headers: { 'X-CSRF-Token': CSRF, 'X-Requested-With': 'fetch' },
              credentials: 'same-origin',
            });
          } catch (e) { /* 网络失败也刷新，以服务端为准 */ }
          location.reload();
        },
      });
    } else {
      showToast(flashHolder.dataset.msg, { duration: 3000 });
    }
  }

  /* ---------------- 主题（跟随系统 / 浅色 / 深夜） ---------------- */
  const THEME_KEY = 'feeding-theme';
  const mqDark = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : { matches: false };
  function currentPref() {
    const p = safeGet(THEME_KEY) || 'auto';
    return ['auto', 'light', 'dark'].includes(p) ? p : 'auto';
  }
  function applyTheme() {
    const pref = currentPref();
    const dark = pref === 'dark' || (pref === 'auto' && mqDark.matches);
    document.documentElement.dataset.theme = dark ? 'dark' : 'light';
    const themeMeta = $('#themeColorMeta');
    if (themeMeta) themeMeta.setAttribute('content', dark ? '#1C1511' : '#FBF3E4');
    $$('#themeSeg button').forEach((b) => {
      const on = b.dataset.pref === pref;
      b.classList.toggle('on', on);
      b.setAttribute('aria-selected', String(on));
    });
  }
  function setThemePref(pref) {
    safeSet(THEME_KEY, pref);
    applyTheme();
  }
  $$('#themeSeg button').forEach((b) => b.addEventListener('click', () => setThemePref(b.dataset.pref)));
  if (mqDark.addEventListener) mqDark.addEventListener('change', () => { if (currentPref() === 'auto') applyTheme(); }, { signal });
  applyTheme();

  /* ---------------- 记录人选择（本机记住上次选择） ---------------- */
  const CG_KEY = 'feeding-caregiver';
  function caregiverNames() {
    return $$('#cgList .cg-row').map((r) => r.dataset.cg).filter(Boolean);
  }
  function currentCaregiver() {
    const names = caregiverNames();
    if (!names.length) return '爸爸';
    const saved = safeGet(CG_KEY);
    return names.includes(saved) ? saved : names[0];
  }
  function renderCaregiver() {
    const name = currentCaregiver();
    const whoName = $('#whoName');
    const whoDot = $('#whoDot');
    const setWho = $('#setWho');
    if (whoName) whoName.textContent = name;
    if (whoDot) whoDot.textContent = name.slice(0, 1);
    if (setWho) setWho.textContent = name;
    $$('#cgList .cg-row').forEach((r) => r.classList.toggle('on', r.dataset.cg === name));
    $$('#cgList [data-pick-cg]').forEach((b) => {
      b.setAttribute('role', 'radio');
      b.setAttribute('aria-checked', String(b.dataset.pickCg === name));
    });
  }
  function setCaregiver(name) {
    if (!caregiverNames().includes(name)) return;
    safeSet(CG_KEY, name);
    renderCaregiver();
  }
  $$('#cgList [data-pick-cg]').forEach((b) => {
    b.addEventListener('click', () => {
      const name = b.dataset.pickCg;
      setCaregiver(name);
      const dlg = b.closest('dialog');
      if (dlg) dlg.close();
      showToast(`记录人切换为 ${name}`, { duration: 2500 });
    });
  });
  renderCaregiver();

  /* ---------------- 弹层（原生 dialog） ---------------- */
  function openDialog(el) {
    if (!el) return;
    if (typeof el.showModal === 'function') {
      if (!el.open) el.showModal();
    } else {
      el.setAttribute('open', '');
    }
  }
  function closeDialog(el) { if (el && el.open) el.close(); }
  $$('dialog.sheet, dialog.card').forEach((dlg) => {
    $$('[data-close]', dlg).forEach((b) => b.addEventListener('click', () => closeDialog(dlg)));
    dlg.addEventListener('click', (e) => {
      if (e.target !== dlg) return;
      const r = dlg.getBoundingClientRect();
      if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) closeDialog(dlg);
    });
    dlg.addEventListener('close', () => {
      if (dlg.classList.contains('typing') || dlg.classList.contains('kb')) {
        dlg.classList.remove('typing');
        dlg.classList.remove('kb');
        stopKeyboardWatch();
        syncViewport();
      }
    });
  });

  /* ---------------- 输入法避让 ----------------
     手机打字时，让带输入框的弹层落在「键盘上方真正看得见的那块区域」内：
     * 居中卡片（dialog.card）：在可见区中间并限高；
     * 底部弹层（dialog.sheet）：底边抬到键盘上沿、限高在可见区，内部滚动；
     * 浏览器会缩可视视口（visualViewport / 布局视口）→ 用实测的 [上沿, 下沿] 计算；
     * 少数内核完全不报键盘高度 → 退化为按窗口高度估算上方可用区；
     * 键盘收起（视口恢复整屏）→ 自动去掉 .kb 恢复默认布局，即使输入框仍带着焦点。
     桌面（精确指针）不处理。 */
  const COARSE_POINTER = !!(window.matchMedia && window.matchMedia('(pointer: coarse)').matches);
  const EDITABLE_SEL = 'input:not([type="hidden"]),textarea,select';
  let maxViewH = window.innerHeight;
  let kbKnown = false; // 是否见过浏览器上报键盘占位（之后以实际是否占位为准）
  // 键盘诊断（排查 PWA 与浏览器差异用；点弹窗标题 6 下或 URL 加 ?kbdebug=1 打开）
  const evCount = { winR: 0, vvR: 0, vvS: 0, vkG: 0, inC: 0, outC: 0, poll: 0, kd: 0, comp: 0, sel: 0, wblur: 0, touch: 0 };
  let kbDebugOn = /(?:\?|&)kbdebug=1(?:&|$)/.test(location.search);

  /* 支持 VirtualKeyboard API 的浏览器（Chrome Android 94+）：接管键盘区域，
     直接读键盘实际高度和 geometrychange，键盘收起（即使输入框还聚焦）也能第一时间知道。 */
  const vk = navigator.virtualKeyboard || null;
  let vkActive = false;
  let kbiProbe = null;
  function vkCssHeight() {
    if (!vkActive) return 0;
    if (!kbiProbe) {
      kbiProbe = document.createElement('div');
      kbiProbe.style.cssText = 'position:fixed;left:0;top:0;width:0;height:env(keyboard-inset-height,0px);visibility:hidden;pointer-events:none';
      document.body.appendChild(kbiProbe);
    }
    return Math.max(0, Math.round(kbiProbe.getBoundingClientRect().height || 0));
  }
  function vkHeight() {
    if (!vkActive) return 0;
    const rectH = vk.boundingRect ? Math.round(vk.boundingRect.height || 0) : 0;
    return Math.max(0, rectH, vkCssHeight());
  }
  if (vk && COARSE_POINTER) {
    try {
      vk.overlaysContent = true;
      vkActive = vk.overlaysContent === true;
      if (vkActive && vk.addEventListener) vk.addEventListener('geometrychange', () => { evCount.vkG += 1; syncViewport(); }, { signal });
    } catch (e) { vkActive = false; }
  }

  function readSafeTop() {
    const probe = document.createElement('div');
    probe.style.cssText = 'position:fixed;left:0;top:0;width:0;height:env(safe-area-inset-top);visibility:hidden;pointer-events:none';
    document.body.appendChild(probe);
    const h = probe.getBoundingClientRect().height || 0;
    probe.remove();
    return h;
  }
  let safeTop = readSafeTop();

  function viewportInfo() {
    const innerH = window.innerHeight;
    if (innerH > maxViewH) maxViewH = innerH;
    const vkH = vkHeight();
    const vv = window.visualViewport;
    const vvTop = vv ? Math.max(0, vv.offsetTop || 0) : 0;
    const vvH = vv ? Math.min(innerH, vv.height || innerH) : innerH;
    const vvCovered = innerH - (vvTop + vvH); // 可视视口被键盘压掉的高度
    const layoutShrunk = maxViewH - innerH;   // 布局视口被键盘缩小的高度
    const kbVk = vkH > 80;
    const kbVv = !kbVk && vvCovered > 80;
    // 阈值调高，避免地址栏/工具栏显隐误判
    const kbLayout = !kbVk && !kbVv && layoutShrunk > 140;
    if (kbVk || kbVv || kbLayout) kbKnown = true;
    let visTop;
    let visBottom;
    if (kbVk) {
      visTop = 0;
      visBottom = innerH - vkH;
    } else if (kbVv) {
      visTop = vvTop;
      visBottom = vvTop + vvH;
    } else if (kbLayout) {
      visTop = 0;
      visBottom = innerH;
    } else if (!kbKnown) {
      visTop = 0;
      visBottom = Math.round(Math.min(maxViewH, innerH) * 0.86); // 探测不到键盘的内核：取折中位置（键盘开时按钮仍露在上方，收起时只比正中略偏上）
    } else {
      visTop = 0;
      visBottom = innerH;
    }
    return { vvTop, vvH, kbVisible: kbVk || kbVv || kbLayout, visTop, visBottom, kbVk, kbVv, kbLayout, innerH, vkH, vvCovered, layoutShrunk };
  }

  function renderKbDebug(info) {
    if (!kbDebugOn) return;
    const dlg = $('dialog.card[open], dialog.sheet[open]');
    if (!dlg) return;
    let el = $('.kb-debug', dlg);
    if (!el) {
      el = document.createElement('pre');
      el.className = 'kb-debug';
      const head = $('.sheet-head', dlg);
      if (head) head.insertAdjacentElement('afterend', el); else dlg.prepend(el);
    }
    const dm = (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) ? 'standalone' : 'browser';
    el.textContent = [
      `dm=${dm} coarse=${COARSE_POINTER ? 1 : 0} ih=${info.innerH} ihMax=${maxViewH} vv=${Math.round(info.vvH)}/t${Math.round(info.vvTop)} vvcov=${Math.round(info.vvCovered)} lay=${Math.round(info.layoutShrunk)}`,
      `vk=${vk ? 1 : 0} vkAct=${vkActive ? 1 : 0} vkH=${info.vkH} kkVk=${info.kbVk ? 1 : 0} kbVv=${info.kbVv ? 1 : 0} kbLay=${info.kbLayout ? 1 : 0} kbKnown=${kbKnown ? 1 : 0}`,
      `cls="${dlg.className}" top=${document.documentElement.style.getPropertyValue('--card-top') || '-'} maxH=${document.documentElement.style.getPropertyValue('--card-max-h') || '-'} sheetB=${document.documentElement.style.getPropertyValue('--sheet-bottom') || '-'} sheetMaxH=${document.documentElement.style.getPropertyValue('--sheet-max-h') || '-'} safeTop=${Math.round(safeTop)}`,
      `ev: winR=${evCount.winR} vvR=${evCount.vvR} vvS=${evCount.vvS} vkG=${evCount.vkG} in=${evCount.inC} out=${evCount.outC} poll=${evCount.poll}`,
      `ev2: kd=${evCount.kd} comp=${evCount.comp} sel=${evCount.sel} wblur=${evCount.wblur} touch=${evCount.touch} kbi=${vkCssHeight()}`,
      `ua=${(navigator.userAgent || '').slice(0, 110)}`,
    ].join('\n');
  }

  function syncViewport() {
    const info = viewportInfo();
    const rootStyle = document.documentElement.style;
    rootStyle.setProperty('--vv-h', `${Math.round(info.vvH)}px`);
    rootStyle.setProperty('--vv-cy', `${Math.round(info.vvTop + info.vvH / 2)}px`);
    renderKbDebug(info);
    const typingCards = $$('dialog.card.typing[open]');
    const typingSheets = $$('dialog.sheet.typing[open]');
    if (!typingCards.length && !typingSheets.length) {
      rootStyle.removeProperty('--sheet-bottom');
      rootStyle.removeProperty('--sheet-max-h');
      return;
    }
    // 已知会上报键盘的浏览器：以键盘实际在不在为准；完全不报的：打字期间沿用估算
    const kbOn = info.kbVisible || !kbKnown;
    if (!kbOn) {
      typingCards.concat(typingSheets).forEach((dlg) => { if (dlg.classList.contains('kb')) dlg.classList.remove('kb'); });
      rootStyle.removeProperty('--sheet-bottom');
      rootStyle.removeProperty('--sheet-max-h');
      return;
    }
    const top = Math.max(info.visTop, safeTop);
    const bottom = Math.max(top + 160, info.visBottom);
    if (typingCards.length) {
      rootStyle.setProperty('--card-top', `${Math.round((top + bottom) / 2)}px`);
      rootStyle.setProperty('--card-max-h', `${Math.max(150, Math.round(bottom - top - 20))}px`);
    }
    if (typingSheets.length) {
      // 布局视口缩小的内核 bottom=0 已自动贴键盘；覆盖式键盘则按被遮挡高度抬起弹层
      const sheetBottom = `${Math.max(0, Math.round(info.innerH - bottom))}px`;
      const sheetMaxH = `${Math.max(160, Math.round(bottom - top - 8))}px`;
      const changed = rootStyle.getPropertyValue('--sheet-bottom') !== sheetBottom
        || rootStyle.getPropertyValue('--sheet-max-h') !== sheetMaxH;
      rootStyle.setProperty('--sheet-bottom', sheetBottom);
      rootStyle.setProperty('--sheet-max-h', sheetMaxH);
      // 键盘弹出或高度变化后（过渡结束），重新把聚焦输入框滚到可见区偏上，保证下方按钮露出
      if (changed) {
        clearTimeout(sheetRevealTimer);
        sheetRevealTimer = setTimeout(() => {
          const active = document.activeElement;
          const dlg = active && active.closest && active.closest('dialog.sheet.typing[open]');
          if (dlg) revealSheetInput(dlg, active);
        }, 240);
      }
    }
    typingCards.concat(typingSheets).forEach((dlg) => { if (!dlg.classList.contains('kb')) dlg.classList.add('kb'); });
  }

  /* 底部弹层内部滚动：只做最小滚动，把被遮住的输入框刚好露出来。
     不把输入框强行滚到上方，避免顶部的母乳/奶粉切换等选项被滚出视野。 */
  function revealSheetInput(dlg, el) {
    const maxScroll = dlg.scrollHeight - dlg.clientHeight;
    if (maxScroll <= 0) return;
    const dr = dlg.getBoundingClientRect();
    const er = el.getBoundingClientRect();
    const pad = 8;
    let delta = 0;
    if (er.bottom > dr.bottom - pad) delta = er.bottom - (dr.bottom - pad);
    else if (er.top < dr.top + pad) delta = er.top - (dr.top + pad);
    if (!delta) return;
    dlg.scrollTop = Math.max(0, Math.min(maxScroll, dlg.scrollTop + delta));
  }

  /* 部分手机浏览器键盘弹出/收起时不派发 resize 事件，或输入框保持焦点时收起键盘。
     打字期间每 250ms 主动读一次可视视口：键盘收起（视口恢复）立即去掉 .kb 恢复默认布局。 */
  let kbPoll = null;
  let sheetRevealTimer = null;
  function startKeyboardWatch() {
    if (kbPoll) return;
    kbPoll = setInterval(() => {
      evCount.poll += 1;
      if (!$$('dialog.typing[open]').length) {
        stopKeyboardWatch();
        syncViewport();
        return;
      }
      syncViewport();
    }, 250);
  }
  function stopKeyboardWatch() {
    if (!kbPoll) return;
    clearInterval(kbPoll);
    kbPoll = null;
  }
  syncViewport();
  window.addEventListener('resize', () => { evCount.winR += 1; syncViewport(); }, { signal });
  window.addEventListener('orientationchange', () => setTimeout(() => {
    safeTop = readSafeTop();
    syncViewport();
  }, 200), { signal });
  if (window.visualViewport) {
    window.visualViewport.addEventListener('resize', () => { evCount.vvR += 1; syncViewport(); }, { signal });
    window.visualViewport.addEventListener('scroll', () => { evCount.vvS += 1; syncViewport(); }, { signal });
  }

  document.addEventListener('keydown', () => { evCount.kd += 1; }, { capture: true, signal });
  document.addEventListener('compositionstart', () => { evCount.comp += 1; }, { signal });
  document.addEventListener('compositionend', () => { evCount.comp += 1; }, { signal });
  document.addEventListener('selectionchange', () => { evCount.sel += 1; }, { signal });
  window.addEventListener('blur', () => { evCount.wblur += 1; }, { signal });
  document.addEventListener('touchstart', () => { evCount.touch += 1; }, { passive: true, signal });

  document.addEventListener('focusin', (e) => {
    evCount.inC += 1;
    const el = e.target;
    if (!COARSE_POINTER || !el || !el.matches || !el.matches(EDITABLE_SEL)) return;
    const dlg = el.closest && el.closest('dialog.card, dialog.sheet');
    if (!dlg) return;
    dlg.classList.add('typing');
    startKeyboardWatch();
    syncViewport();
    // 输入法弹出有动画：结束后再对齐几次，并把当前输入框滚进可视区
    [140, 320, 520].forEach((ms) => setTimeout(() => {
      if (!dlg.open || document.activeElement !== el) return;
      syncViewport();
      if (dlg.matches('dialog.sheet')) revealSheetInput(dlg, el);
      else el.scrollIntoView({ block: 'nearest' });
    }, ms));
  }, { signal });
  document.addEventListener('focusout', () => {
    evCount.outC += 1;
    // 稍等：可能只是在同一弹窗的两个输入框之间切换（键盘不收起）
    setTimeout(() => {
      let changed = false;
      const active = document.activeElement;
      const editable = !!(active && active.matches && active.matches(EDITABLE_SEL));
      $$('dialog.typing').forEach((dlg) => {
        if (dlg.open && editable && dlg.contains(active)) return;
        dlg.classList.remove('typing');
        dlg.classList.remove('kb');
        changed = true;
      });
      if (changed) {
        stopKeyboardWatch();
        syncViewport();
      }
    }, 140);
  }, { signal });

  const caregiverDialog = $('#caregiverDialog');
  const settingsDialog = $('#settingsDialog');
  const passDialog = $('#passDialog');

  const caregiverBtn = $('#caregiverBtn');
  if (caregiverBtn) caregiverBtn.addEventListener('click', () => openDialog(caregiverDialog));
  const settingsBtn = $('#settingsBtn');
  if (settingsBtn) settingsBtn.addEventListener('click', () => openDialog(settingsDialog));
  const setCaregiverBtn = $('#setCaregiver');
  if (setCaregiverBtn) {
    setCaregiverBtn.addEventListener('click', () => {
      closeDialog(settingsDialog);
      openDialog(caregiverDialog);
    });
  }
  const openPassBtn = $('#openPass');
  if (openPassBtn) {
    openPassBtn.addEventListener('click', () => {
      closeDialog(settingsDialog);
      if (passDialog) {
        const form = $('#passForm', passDialog);
        if (form) form.reset();
        openDialog(passDialog);
        const old = $('#oldPass', passDialog);
        if (old) setTimeout(() => old.focus(), 60);
      }
    });
  }
  if (passDialog) {
    passDialog.addEventListener('close', () => {
      const form = $('#passForm', passDialog);
      if (form) form.reset();
    });
  }

  /* ---------------- 首页模块设置（顺序 + 显隐） ---------------- */
  const homeActionsDialog = $('#homeActionsDialog');
  const setHomeActionsBtn = $('#setHomeActions');
  if (homeActionsDialog && setHomeActionsBtn) {
    const HA_LABELS = { feed: '喂奶', nursing: '母乳亲喂', sleep: '睡眠', diaper: '尿布', activity: '活动' };
    const haList = $('#haList', homeActionsDialog);
    const haOrderInput = $('#haOrder', homeActionsDialog);
    const haHiddenInput = $('#haHidden', homeActionsDialog);
    let haOrder = [];
    let haHidden = [];
    try { haOrder = JSON.parse(homeActionsDialog.dataset.order || '[]'); } catch (e) { haOrder = []; }
    try { haHidden = JSON.parse(homeActionsDialog.dataset.hidden || '[]'); } catch (e) { haHidden = []; }

    const haRender = () => {
      haOrderInput.value = haOrder.join(',');
      haHiddenInput.value = haHidden.join(',');
      haList.innerHTML = haOrder.map((key, i) => {
        const off = haHidden.includes(key);
        return `
        <div class="ha-row${off ? ' off' : ''}" data-key="${key}">
          <span class="ha-name">${HA_LABELS[key] || key}</span>
          <span class="ha-ops">
            <button type="button" class="ha-btn" data-ha-up aria-label="上移"${i === 0 ? ' disabled' : ''}>↑</button>
            <button type="button" class="ha-btn" data-ha-down aria-label="下移"${i === haOrder.length - 1 ? ' disabled' : ''}>↓</button>
            <button type="button" class="ha-toggle" data-ha-toggle>${off ? '已隐藏' : '显示中'}</button>
          </span>
        </div>`;
      }).join('');
    };
    haList.addEventListener('click', (e) => {
      const row = e.target.closest('.ha-row');
      if (!row) return;
      const key = row.dataset.key;
      const i = haOrder.indexOf(key);
      if (e.target.closest('[data-ha-up]') && i > 0) {
        [haOrder[i - 1], haOrder[i]] = [haOrder[i], haOrder[i - 1]];
        haRender();
      } else if (e.target.closest('[data-ha-down]') && i >= 0 && i < haOrder.length - 1) {
        [haOrder[i + 1], haOrder[i]] = [haOrder[i], haOrder[i + 1]];
        haRender();
      } else if (e.target.closest('[data-ha-toggle]')) {
        haHidden = haHidden.includes(key) ? haHidden.filter((k) => k !== key) : haHidden.concat(key);
        haRender();
      }
    });
    setHomeActionsBtn.addEventListener('click', () => {
      closeDialog(settingsDialog);
      haRender();
      openDialog(homeActionsDialog);
    });
  }

  /* 添加记录人：从记录人弹层打开居中弹窗（避免输入法遮挡底部输入框） */
  const addCaregiverDialog = $('#addCaregiverDialog');
  const btnAddCaregiver = $('#btnAddCaregiver');
  if (btnAddCaregiver && addCaregiverDialog) {
    btnAddCaregiver.addEventListener('click', () => {
      const input = $('#cgNew', addCaregiverDialog);
      const form = input && input.form;
      if (form) form.reset();
      closeDialog(caregiverDialog);
      openDialog(addCaregiverDialog);
      if (input) setTimeout(() => input.focus(), 60);
    });
  }

  /* ---------------- 清单页 ---------------- */
  const todoList = $('#todoList');
  const newListDialog = $('#newListDialog');
  const itemDialog = $('#itemDialog');
  const itemForm = $('#itemForm');
  const itemDeleteBtn = $('#itemDeleteBtn');
  const deleteItemDialog = $('#deleteItemDialog');
  const deleteItemForm = $('#deleteItemForm');
  const delItemTitle = $('#delItemTitle');
  const itemDialogTitle = $('#itemDialogTitle');
  const itemSaveBtn = $('#itemSaveBtn');
  const itTitle = $('#itTitle');
  const itQty = $('#itQty');
  const itUnit = $('#itUnit');
  const itNote = $('#itNote');
  const itBrand = $('#itBrand');
  const itPrice = $('#itPrice');
  const itSubtotal = $('#itSubtotal');
  const itCategory = $('#itCategory');
  const itCatPick = $('#itCatPick');
  const totalLine = $('#totalLine');
  const amtTotalEl = $('#amtTotal');
  const amtDoneEl = $('#amtDone');

  /* 分 → 元文本（去掉多余的 0）：12800 → 128，1250 → 12.5 */
  function fmtYuan(cents) {
    return (Number(cents) / 100).toFixed(2).replace(/\.?0+$/, '') || '0';
  }

  /* 分组胶囊单选：写隐藏字段并切换高亮 */
  function setCategory(value) {
    if (itCategory) itCategory.value = value || '';
    $$('#itCatPick .cat-pill').forEach((b) => {
      const on = (b.dataset.cat || '') === (value || '');
      b.classList.toggle('on', on);
      b.setAttribute('aria-checked', String(on));
    });
  }
  if (itCatPick) {
    $$('#itCatPick .cat-pill').forEach((b) => {
      b.addEventListener('click', () => setCategory(b.dataset.cat || ''));
    });
  }

  /* 单价 × 数量 小计预览 */
  function updateSubtotal() {
    if (!itSubtotal) return;
    const rawPrice = itPrice ? itPrice.value.trim() : '';
    const rawQty = itQty ? itQty.value.trim() : '';
    const pv = Number(rawPrice);
    const qv = rawQty === '' ? 1 : Number(rawQty);
    if (rawPrice !== '' && isFinite(pv) && pv >= 0 && isFinite(qv) && qv > 0) {
      itSubtotal.textContent = `小计 ¥${fmtYuan(Math.round(pv * 100 * qv))}`;
    } else {
      itSubtotal.textContent = '';
    }
  }
  [itPrice, itQty].forEach((el) => {
    if (el) el.addEventListener('input', updateSubtotal);
  });

  const nlKind = $('#nlKind');
  function setNewListKind(kind) {
    if (nlKind) nlKind.value = kind || 'todo';
    $$('#nlKindSeg button').forEach((b) => {
      const on = (b.dataset.kind || 'todo') === (kind || 'todo');
      b.classList.toggle('on', on);
      b.setAttribute('aria-selected', String(on));
    });
  }
  $$('#nlKindSeg button').forEach((b) => {
    b.addEventListener('click', () => setNewListKind(b.dataset.kind || 'todo'));
  });

  function openNewListDialog() {
    if (!newListDialog) return;
    const name = $('#nlName', newListDialog);
    if (name) name.value = '';
    setNewListKind('todo');
    openDialog(newListDialog);
    if (name) setTimeout(() => name.focus(), 60);
  }
  const btnNewList = $('#btnNewList');
  if (btnNewList) btnNewList.addEventListener('click', openNewListDialog);
  const btnNewListEmpty = $('#btnNewListEmpty');
  if (btnNewListEmpty) btnNewListEmpty.addEventListener('click', openNewListDialog);

  const deleteListDialog = $('#deleteListDialog');
  const btnDeleteList = $('#btnDeleteList');
  if (btnDeleteList && deleteListDialog) {
    btnDeleteList.addEventListener('click', () => openDialog(deleteListDialog));
  }

  /* 删除条目：统一走弹窗确认，防误触 */
  function openDeleteItem(li) {
    if (!li || !deleteItemDialog || !deleteItemForm) return;
    deleteItemForm.action = `/items/${li.dataset.id}/delete`;
    if (delItemTitle) delItemTitle.textContent = li.dataset.title || '';
    openDialog(deleteItemDialog);
  }

  if (todoList && itemDialog) {
    const listId = todoList.dataset.listId;

    function openAddItem() {
      itemForm.action = `/lists/${listId}/items`;
      itemDialogTitle.textContent = '添加条目';
      itemSaveBtn.textContent = '添加';
      itTitle.value = '';
      if (itBrand) itBrand.value = '';
      if (itQty) itQty.value = '';
      if (itUnit) itUnit.value = '';
      if (itPrice) itPrice.value = '';
      itNote.value = '';
      setCategory('');
      updateSubtotal();
      if (itemDeleteBtn) itemDeleteBtn.hidden = true;
      openDialog(itemDialog);
      setTimeout(() => itTitle.focus(), 60);
    }

    function openEditItem(li) {
      itemForm.action = `/items/${li.dataset.id}`;
      itemDialogTitle.textContent = '编辑条目';
      itemSaveBtn.textContent = '保存修改';
      itTitle.value = li.dataset.title || '';
      if (itBrand) itBrand.value = li.dataset.brand || '';
      if (itQty) itQty.value = li.dataset.qty || '';
      if (itUnit) itUnit.value = li.dataset.unit || '';
      if (itPrice) itPrice.value = li.dataset.price ? fmtYuan(li.dataset.price) : '';
      itNote.value = li.dataset.note || '';
      setCategory(li.dataset.category || '');
      updateSubtotal();
      if (itemDeleteBtn) itemDeleteBtn.hidden = false;
      openDialog(itemDialog);
    }

    // 编辑弹层里的「删除这个条目」：先关编辑弹层，再弹确认弹窗
    if (itemDeleteBtn) {
      itemDeleteBtn.addEventListener('click', () => {
        const id = itemForm.action.split('/').filter(Boolean)[1];
        const li = id ? todoList.querySelector(`.todo[data-id="${id}"]`) : null;
        closeDialog(itemDialog);
        if (li) openDeleteItem(li);
      });
    }

    const btnAddItem = $('#btnAddItem');
    if (btnAddItem) btnAddItem.addEventListener('click', openAddItem);
    const btnFabAdd = $('#btnFabAdd');
    if (btnFabAdd) btnFabAdd.addEventListener('click', openAddItem);

    $$('#todoList [data-edit]').forEach((b) => {
      b.addEventListener('click', () => {
        const li = b.closest('.todo');
        if (li) openEditItem(li);
      });
    });

    // 条目行右侧垃圾桶 → 弹窗确认删除
    $$('#todoList [data-del]').forEach((b) => {
      b.addEventListener('click', () => openDeleteItem(b.closest('.todo')));
    });

    /* 勾选：fetch 即时更新，不整页刷新 */
    function updateProgress(done, total) {
      const bar = $('#pbarFill');
      const text = $('#pbarText');
      if (bar) bar.style.width = total ? `${Math.floor((done / total) * 100)}%` : '0%';
      if (text) {
        if (total) {
          text.innerHTML = '';
          text.append('已备齐 ');
          const b = document.createElement('b');
          b.textContent = String(done);
          text.append(b, ` / ${total}`);
        } else {
          text.textContent = '清单还是空的';
        }
      }
      const chipCount = $('.lchip.on small');
      if (chipCount) chipCount.textContent = `${done}/${total}`;
    }

    function setMetaText(li, checked, by, whenText) {
      const bodyBtn = $('.todo-body', li);
      if (!bodyBtn) return;
      let meta = $('.todo-meta', bodyBtn);
      const moneyMeta = li.dataset.moneyMeta || '';
      const note = li.dataset.note || '';
      const extra = [moneyMeta, note].filter(Boolean).join(' · ');
      let text = '';
      if (checked) {
        text = `${by} · ${whenText} 勾选${extra ? ' · ' + extra : ''}`;
      } else {
        text = extra;
      }
      if (!text) {
        if (meta) meta.remove();
        return;
      }
      if (!meta) {
        meta = document.createElement('span');
        meta.className = 'todo-meta';
        bodyBtn.append(meta);
      }
      meta.textContent = text;
    }

    /* 顶部合计 / 已备金额（整份清单没有任何单价时不渲染这两行） */
    function updateTotals(data) {
      if (!totalLine) return;
      if (amtTotalEl && data.amount_total_cents !== null && data.amount_total_cents !== undefined) {
        amtTotalEl.textContent = `¥${fmtYuan(data.amount_total_cents)}`;
      }
      if (amtDoneEl && data.amount_done_cents !== null && data.amount_done_cents !== undefined) {
        amtDoneEl.textContent = `¥${fmtYuan(data.amount_done_cents)}`;
      }
    }

    /* 分组头：已备 x/y 与组内合计金额 */
    function updateGroupHead(group) {
      if (!group || group.key === undefined) return;
      const heads = $$('#todoList .group-head');
      const head = heads.find((h) => (h.dataset.groupHead || '') === (group.key || ''));
      if (!head) return;
      const d = $('[data-g-done]', head);
      const t = $('[data-g-total]', head);
      const a = $('[data-g-amt]', head);
      if (d) d.textContent = String(group.done);
      if (t) t.textContent = String(group.total);
      if (a && group.amount_total !== null && group.amount_total !== undefined) {
        a.textContent = `¥${fmtYuan(group.amount_total)}`;
      }
    }

    async function toggleItem(btn) {
      const li = btn.closest('.todo');
      if (!li || li.classList.contains('pending')) return;
      const wasChecked = li.dataset.checked === '1';
      const next = !wasChecked;
      const by = currentCaregiver();
      li.classList.add('pending');
      try {
        const res = await fetch(`/api/items/${li.dataset.id}/toggle`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRF-Token': CSRF,
            'X-Requested-With': 'fetch',
          },
          credentials: 'same-origin',
          body: JSON.stringify({ checked: next, by }),
        });
        if (res.status === 401) { window.location.href = '/login'; return; }
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || '没保存上，再点一次');
        li.dataset.checked = data.checked ? '1' : '0';
        li.dataset.checkedBy = data.checked_by || '';
        li.classList.toggle('done', data.checked);
        btn.setAttribute('aria-checked', String(data.checked));
        setMetaText(li, data.checked, data.checked_by, data.checked_at_text);
        // 未勾选在前、已勾选沉底（分组视图里只在所属分组的列表内移动）
        const itemList = li.closest('.tl') || todoList;
        if (data.checked) {
          itemList.append(li);
        } else {
          const firstDone = itemList.querySelector('.todo.done');
          itemList.insertBefore(li, firstDone);
        }
        updateProgress(data.done, data.total);
        updateTotals(data);
        updateGroupHead(data.group);
        pageCache.clear();
      } catch (err) {
        showToast(err.message || '网络不太稳，再点一次');
      } finally {
        li.classList.remove('pending');
      }
    }

    $$('#todoList [data-check]').forEach((b) => {
      b.addEventListener('click', () => toggleItem(b));
    });
  }

  /* ---------------- 弹窗内点空白/标题：收起输入法并恢复居中 ---------------- */
  document.addEventListener('pointerdown', (e) => {
    const t = e.target;
    const card = t && t.closest ? t.closest('dialog.card') : null;
    if (!card) return;
    if (t.closest('input,textarea,select,button,label,a,pre')) return;
    const active = document.activeElement;
    if (active && active.matches && active.matches(EDITABLE_SEL)) active.blur();
  }, { signal });
  // 诊断开关：2 秒内连点弹窗标题 6 下（PWA 无地址栏时用）
  let dbgTaps = 0;
  let dbgTapTimer = null;
  document.addEventListener('click', (e) => {
    const h = e.target && e.target.closest ? e.target.closest('.sheet-head h3') : null;
    if (!h) return;
    dbgTaps += 1;
    clearTimeout(dbgTapTimer);
    dbgTapTimer = setTimeout(() => { dbgTaps = 0; }, 2000);
    if (dbgTaps >= 6) {
      dbgTaps = 0;
      kbDebugOn = !kbDebugOn;
      if (!kbDebugOn) $$('.kb-debug').forEach((n) => n.remove());
      syncViewport();
    }
  }, { signal });

  document.addEventListener('click', (e) => {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const a = e.target.closest && e.target.closest('a');
    if (!isPartialLink(a) || a.target || a.hasAttribute('download')) return;
    e.preventDefault();
    navigate(a.href);
  }, { signal });
  window.addEventListener('popstate', () => navigate(location.href, { push: false }), { signal });

  /* ---------------- 表单校验：用页面内提示替代浏览器原生气泡 ---------------- */
  function fieldLabel(input) {
    const row = input.closest('.field-row');
    const labInRow = row && row.querySelector('.f-label');
    if (labInRow) return labInRow.textContent.trim();
    if (input.id) {
      const lab = document.querySelector(`label[for="${input.id}"]`);
      if (lab && lab.textContent.trim()) return lab.textContent.trim();
    }
    return input.getAttribute('aria-label') || input.placeholder || '这一项';
  }
  function fieldMessage(input) {
    const v = input.validity || {};
    const label = fieldLabel(input);
    if (v.valueMissing) return `${label}不能为空`;
    if (v.tooShort) return `${label}至少 ${input.minLength} 位`;
    if (v.tooLong) return `${label}最多 ${input.maxLength} 个字`;
    if (v.typeMismatch || v.badInput) return `${label}格式不对`;
    if (v.patternMismatch) return `${label}格式不对`;
    return `${label}填写有误`;
  }
  function clearFieldError(input) {
    const row = input.closest('.field-row');
    if (row) row.classList.remove('invalid');
    input.classList.remove('invalid');
    input.removeAttribute('aria-invalid');
    if (input._errEl) { input._errEl.remove(); input._errEl = null; }
  }
  function showFieldError(input, msg) {
    const row = input.closest('.field-row');
    const target = row || input;
    if (row) row.classList.add('invalid');
    if (!row) { input.classList.add('invalid'); input.setAttribute('aria-invalid', 'true'); }
    let err = input._errEl;
    if (!err || !err.isConnected) {
      err = document.createElement('p');
      err.className = 'field-error';
      err.setAttribute('role', 'alert');
      target.insertAdjacentElement('afterend', err);
      input._errEl = err;
    }
    err.textContent = msg;
  }
  function checkField(input) {
    if (input.disabled || input.type === 'hidden') { clearFieldError(input); return true; }
    if (!input.checkValidity()) { showFieldError(input, fieldMessage(input)); return false; }
    // 跨字段一致性校验（如两次口令不一致），用 data-match="选择器" 声明
    const matchSel = input.dataset && input.dataset.match;
    if (matchSel) {
      const other = document.querySelector(matchSel);
      if (other && other.value !== input.value) {
        showFieldError(input, input.dataset.matchMsg || '两次输入不一致');
        return false;
      }
    }
    clearFieldError(input);
    return true;
  }
  function attachFormValidation(form) {
    if (!form || form._validated) return;
    form._validated = true;
    form.noValidate = true; // 关闭原生校验气泡，统一走页面内提示
    const fields = $$('input,textarea,select', form);
    fields.forEach((f) => {
      // 服务端已渲染的行内错误（<p class="field-error" data-for="字段id">）接管为当前错误，输入后可自动清掉
      if (f.id) {
        const pre = form.querySelector(`.field-error[data-for="${f.id}"]`);
        if (pre) {
          f._errEl = pre;
          const preRow = f.closest('.field-row');
          if (preRow) preRow.classList.add('invalid');
          else { f.classList.add('invalid'); f.setAttribute('aria-invalid', 'true'); }
        }
      }
      f.addEventListener('input', () => {
        const row = f.closest('.field-row');
        const hadError = !!f._errEl || (row && row.classList.contains('invalid'));
        if (hadError) checkField(f); // 改了就重新校验，修好即消失
        // 依赖此字段的匹配字段也一起复检（改了第一个口令，第二个口令的错误跟着更新）
        if (f.id) {
          $$('[data-match]', form).forEach((m) => {
            if (m.dataset.match === `#${f.id}` && m._errEl) checkField(m);
          });
        }
      });
    });
    form.addEventListener('submit', (e) => {
      let firstBad = null;
      fields.forEach((f) => { if (!checkField(f) && !firstBad) firstBad = f; });
      if (!firstBad) return;
      e.preventDefault();
      firstBad.focus();
      const row = firstBad.closest('.field-row');
      if (row && row.scrollIntoView) row.scrollIntoView({ block: 'nearest' });
    });
    const dlg = form.closest('dialog');
    if (dlg) dlg.addEventListener('close', () => fields.forEach(clearFieldError));
  }
  $$('form').forEach(attachFormValidation);

  /* ---------------- 异步表单：POST 一次拿 JSON 结果，再局部刷新目标页 ---------------- */
  function isAjaxForm(form) {
    return !!form.matches('form[data-need-by], form[data-ajax], #itemForm, #newListDialog form, #deleteItemForm, #deleteListDialog form, #addCaregiverDialog form, #cgList form, #passForm, #birthdayForm, #confirmDeleteForm');
  }
  function setFormPending(form, pending) {
    form.classList.toggle('is-submitting', pending);
    form.setAttribute('aria-busy', String(pending));
    $$('button[type="submit"], input[type="submit"]', form).forEach((btn) => {
      const simple = !btn.querySelector('svg, span');
      if (pending) {
        if (simple) btn.dataset.oldText = btn.textContent;
        btn.disabled = true;
        if (simple) btn.textContent = '保存中…';
      } else {
        if (btn.dataset.oldText !== undefined) {
          btn.textContent = btn.dataset.oldText;
          delete btn.dataset.oldText;
        }
        btn.disabled = false;
      }
    });
  }
  function showAjaxFieldErrors(errors) {
    (errors || []).forEach((item) => {
      const dlg = item.dialog ? document.getElementById(item.dialog) : null;
      const input = dlg && item.field ? dlg.querySelector(`#${item.field}`) : null;
      if (!dlg || !input) return;
      if (item.value) input.value = item.value;
      openDialog(dlg);
      showFieldError(input, item.msg || '请检查这一项');
      setTimeout(() => { if (dlg.open) input.focus(); }, 60);
    });
  }
  async function submitAjaxForm(form, e) {
    if (e.defaultPrevented || form.classList.contains('is-submitting')) return;
    const url = new URL(form.action || location.href, location.origin);
    if (url.origin !== location.origin) return;
    e.preventDefault();
    setFormPending(form, true);
    const fd = new FormData(form);
    if (e.submitter && e.submitter.name) fd.set(e.submitter.name, e.submitter.value);
    const by = fd.get('record_by');
    if (by === '') fd.set('record_by', currentCaregiver());
    const token = form.querySelector('input[name="csrf_token"]')?.value || CSRF;
    try {
      const res = await fetch(url.pathname + url.search, {
        method: 'POST',
        body: fd,
        credentials: 'same-origin',
        headers: { 'X-Requested-With': 'fetch', 'X-CSRF-Token': token, 'Accept': 'application/json' },
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.ok === false) {
        showAjaxFieldErrors(data.field_errors);
        showToast(data.error || data.message || '没保存上，请检查后再试');
        setFormPending(form, false);
        return;
      }
      pageCache.clear();
      const dlg = form.closest('dialog');
      if (dlg) closeDialog(dlg);
      if (data.message) {
        const opts = { duration: data.undo ? 4500 : 3000 };
        if (data.undo) {
          opts.act = '撤销';
          opts.onAct = async () => {
            try {
              await fetch('/records/undo', {
                method: 'POST',
                headers: { 'X-CSRF-Token': CSRF, 'X-Requested-With': 'fetch' },
                credentials: 'same-origin',
              });
            } catch (err) { /* 下面仍会刷新，以服务端为准 */ }
            pageCache.clear();
            navigate(location.href, { force: true });
          };
        }
        showToast(data.message, opts);
      }
      const target = data.redirect || location.pathname + location.search;
      if (target.startsWith('/login')) { location.href = target; return; }
      await navigate(target, { force: true });
    } catch (err) {
      showToast(err.message || '网络不太稳，请再点一次');
      setFormPending(form, false);
    }
  }
  $$('form').forEach((form) => {
    if (!isAjaxForm(form)) return;
    form.addEventListener('submit', (e) => submitAjaxForm(form, e));
  });

  // 服务端字段级校验错误（重定向后）：重新打开对应弹窗，把提示显示在对应输入框下方
  $$('.field-error-data').forEach((node) => {
    const d = node.dataset;
    const dlg = d.dialog ? document.getElementById(d.dialog) : null;
    const input = dlg && d.field ? dlg.querySelector(`#${d.field}`) : null;
    if (!dlg || !input) return;
    if (d.value) input.value = d.value;
    openDialog(dlg);
    showFieldError(input, d.msg || '请检查这一项');
    setTimeout(() => { if (dlg.open) input.focus(); }, 80);
  });

  /* ============================================================
     M2 · 记录 / 健康：滚轮时间日期选择、记录弹层、提醒、睡眠计时
     ============================================================ */
  const pad2 = (n) => String(n).padStart(2, '0');
  const WD = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
  const ymd = (d) => `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
  const hhmm = (d) => `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  const startOfDay = (d = new Date()) => { const x = new Date(d); x.setHours(0, 0, 0, 0); return x; };
  const parseYMD = (s) => {
    const m = String(s || '').match(/^(\d{4})-(\d{2})-(\d{2})/);
    return m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])) : new Date();
  };
  const parseLocal = (s) => {
    const m = String(s || '').match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/);
    return m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5])) : new Date();
  };
  const durText = (ms) => {
    const m = Math.max(1, Math.round(ms / 60000));
    if (m < 60) return `${m} 分钟`;
    const h = Math.floor(m / 60), r = m % 60;
    return r ? `${h} 小时 ${r} 分` : `${h} 小时`;
  };
  const tpDayOffset = (d) => Math.round((startOfDay(d) - startOfDay()) / 86400000);
  const TP_DAY_LABEL = { '-2': '前天', '-1': '昨天', 0: '今天', 1: '明天' };
  const tpLabel = (d) => {
    const off = tpDayOffset(d);
    const day = off === 0 ? '今天' : off === -1 ? '昨天' : off === 1 ? '明天' : `${d.getMonth() + 1}月${d.getDate()}日`;
    return `${day} ${hhmm(d)}`;
  };
  const dpLabel = (d, full = false) => {
    const off = tpDayOffset(d);
    const md = `${d.getMonth() + 1}月${d.getDate()}日`;
    if (full) return `${d.getFullYear()}年${md}`;
    if (off === 0) return `今天 · ${md}`;
    if (off === -1) return `昨天 · ${md}`;
    if (off === -2) return `前天 · ${md}`;
    const sameY = d.getFullYear() === new Date().getFullYear();
    return `${sameY ? '' : d.getFullYear() + '年'}${md} · ${WD[d.getDay()]}`;
  };

  /* ---------------- 自研时间选择器（今天/昨天 + 快捷 + 时、分滚轮） ---------------- */
  const TP_ITEM = 40;
  const TP_HOURS = Array.from({ length: 24 }, (_, i) => pad2(i));
  const TP_MINS = Array.from({ length: 60 }, (_, i) => pad2(i));
  const tpCtrls = {};

  function timeRowHtml(key, label, days, nullable) {
    return `
      <button type="button" class="time-field" data-tp-field="${key}" aria-expanded="false">
        <span class="f-label" style="width:46px">${label}</span>
        <span class="time-val" data-tp-val="${key}"></span>
        <span class="time-caret" aria-hidden="true">▾</span>
      </button>
      <div class="time-pick" data-tp-panel="${key}" hidden>
        <div class="tp-top">
          <div class="seg tp-day" data-tp-day>
            ${days.map((d) => `<button type="button" data-day="${d}">${TP_DAY_LABEL[d] || d}</button>`).join('')}
          </div>
          <button type="button" class="tp-done" data-tp-done>完成</button>
        </div>
        <div class="tp-quick" data-tp-quick>
          ${nullable ? '<button type="button" class="pill" data-tp-clear>未记录</button>' : ''}
          <button type="button" class="pill" data-ago="0">现在</button>
          <button type="button" class="pill" data-ago="15">15 分钟前</button>
          <button type="button" class="pill" data-ago="30">30 分钟前</button>
          <button type="button" class="pill" data-ago="60">1 小时前</button>
        </div>
        <div class="wheel-wrap">
          <div class="wheel-band"></div>
          <div class="wheel" data-wheel="h" aria-label="小时"></div>
          <div class="wheel-colon">:</div>
          <div class="wheel" data-wheel="m" aria-label="分钟"></div>
        </div>
      </div>`;
  }

  function mountTimePicker(row, key, initial, onChange, nullable = false) {
    const field = $(`[data-tp-field="${key}"]`, row);
    const panel = $(`[data-tp-panel="${key}"]`, row);
    const valEl = $(`[data-tp-val="${key}"]`, row);
    const wH = $('[data-wheel="h"]', panel), wM = $('[data-wheel="m"]', panel);
    let wheelsReady = false;
    const ensureWheels = () => {
      if (wheelsReady) return;
      wH.innerHTML = TP_HOURS.map((v) => `<div class="wheel-item">${v}</div>`).join('');
      wM.innerHTML = TP_MINS.map((v) => `<div class="wheel-item">${v}</div>`).join('');
      wheelsReady = true;
    };
    let val = (nullable && !initial) ? null : new Date(initial || new Date());
    if (val) val.setSeconds(0, 0);
    const mark = () => {
      if (!val) return;
      [wH, wM].forEach((w, wi) => {
        const idx = wi === 0 ? val.getHours() : val.getMinutes();
        Array.prototype.forEach.call(w.children, (el, i) => el.classList.toggle('on', i === idx));
      });
    };
    const paint = (notify = true) => {
      if (!val) {
        valEl.textContent = '未记录';
        $$('[data-tp-day] button', panel).forEach((b) => b.classList.remove('on'));
        if (notify && onChange) onChange(null);
        return;
      }
      valEl.textContent = tpLabel(val);
      $$('[data-tp-day] button', panel).forEach((b) => b.classList.toggle('on', Number(b.dataset.day) === tpDayOffset(val)));
      if (notify && onChange) onChange(new Date(val));
    };
    const syncScroll = () => {
      if (!val) return;
      wH.scrollTop = val.getHours() * TP_ITEM;
      wM.scrollTop = val.getMinutes() * TP_ITEM;
      mark();
    };
    const readWheels = () => {
      if (panel.hidden) return;
      const h = Math.max(0, Math.min(23, Math.round(wH.scrollTop / TP_ITEM)));
      const m = Math.max(0, Math.min(59, Math.round(wM.scrollTop / TP_ITEM)));
      const next = val ? new Date(val) : new Date();
      next.setHours(h, m, 0, 0);
      if (val && next.getTime() === val.getTime()) return;
      val = next;
      paint();
      mark();
    };
    wH.addEventListener('scroll', readWheels);
    wM.addEventListener('scroll', readWheels);
    field.addEventListener('click', () => {
      const willShow = panel.hidden;
      const scope = row.closest('dialog') || document;
      $$('.time-pick', scope).forEach((p) => { if (p !== panel) p.hidden = true; });
      $$('.time-field', scope).forEach((f) => {
        if (f !== field) { f.classList.remove('open'); f.setAttribute('aria-expanded', 'false'); }
      });
      panel.hidden = !willShow;
      field.classList.toggle('open', willShow);
      field.setAttribute('aria-expanded', String(willShow));
      if (willShow) { ensureWheels(); syncScroll(); panel.scrollIntoView({ block: 'nearest' }); }
    });
    $$('[data-tp-day] button', panel).forEach((b) => b.addEventListener('click', () => {
      const next = val ? new Date(val) : new Date();
      next.setDate(next.getDate() + (Number(b.dataset.day) - (val ? tpDayOffset(val) : 0)));
      val = next;
      paint();
      syncScroll();
    }));
    $$('[data-tp-quick] [data-ago]', panel).forEach((b) => b.addEventListener('click', () => {
      const d = new Date(Date.now() - Number(b.dataset.ago) * 60000);
      d.setSeconds(0, 0);
      val = d;
      paint();
      syncScroll();
    }));
    const clearBtn = $('[data-tp-clear]', panel);
    if (clearBtn) clearBtn.addEventListener('click', () => {
      val = null;
      paint();
      panel.hidden = true;
      field.classList.remove('open');
      field.setAttribute('aria-expanded', 'false');
    });
    [wH, wM].forEach((w) => w.addEventListener('click', (e) => {
      const item = e.target.closest('.wheel-item');
      if (!item) return;
      const idx = Array.prototype.indexOf.call(w.children, item);
      w.scrollTo({ top: idx * TP_ITEM, behavior: 'smooth' });
    }));
    $('[data-tp-done]', panel).addEventListener('click', () => {
      panel.hidden = true;
      field.classList.remove('open');
      field.setAttribute('aria-expanded', 'false');
    });
    paint(false);
    return {
      get: () => (val ? new Date(val) : null),
      set: (d) => {
        if (nullable && !d) { val = null; }
        else { val = new Date(d || new Date()); val.setSeconds(0, 0); }
        paint();
      },
    };
  }

  const tpHooks = {};

  function wireTimeRow(row) {
    const key = row.dataset.tpRow;
    const name = row.dataset.name || key;
    const label = row.dataset.label || '';
    const days = (row.dataset.days || '-1,0').split(',').map(Number).filter((n) => !isNaN(n));
    const nullable = row.dataset.tpNullable === '1';
    row.classList.add('time-row');
    row.innerHTML = timeRowHtml(key, label, days.length ? days : [-1, 0], nullable);
    const hidden = document.createElement('input');
    hidden.type = 'hidden';
    hidden.name = name;
    row.appendChild(hidden);
    const hintEl = row.dataset.tpHint ? document.getElementById(row.dataset.tpHint) : null;
    const syncHint = (d) => { if (hintEl) hintEl.hidden = !(d && d.getHours() < 6); };
    const now = new Date();
    const ctrl = mountTimePicker(row, key, now, (d) => {
      hidden.value = d ? `${ymd(d)}T${hhmm(d)}` : '';
      syncHint(d);
      if (tpHooks[key]) tpHooks[key](d);
    }, nullable);
    hidden.value = `${ymd(now)}T${hhmm(now)}`;
    syncHint(now);
    tpCtrls[key] = {
      get: () => ctrl.get(),
      set: (d) => { ctrl.set(d || null); },
    };
  }
  $$('[data-tp-row]').forEach(wireTimeRow);

  /* ---------------- 自研日期选择器（年 / 月 / 日滚轮） ---------------- */
  const DP_ITEM = 40;

  function datePanelBody(opts) {
    opts = opts || {};
    const quick = opts.quick !== false;
    const done = opts.done !== false;
    const cy = new Date().getFullYear();
    const y0 = opts.minYear != null ? opts.minYear : cy - 6;
    const y1 = opts.maxYear != null ? opts.maxYear : cy;
    const years = [];
    for (let y = y0; y <= y1; y++) years.push(y);
    return `
      <div class="tp-top">
        ${quick ? `<div class="tp-quick dp-quick" data-dp-quick>
          <button type="button" class="pill" data-dp-ago="0">今天</button>
          <button type="button" class="pill" data-dp-ago="-1">昨天</button>
          <button type="button" class="pill" data-dp-ago="-2">前天</button>
        </div>` : '<span></span>'}
        ${done ? '<button type="button" class="tp-done" data-dp-done>完成</button>' : ''}
      </div>
      <div class="wheel-wrap dp-wrap">
        <div class="wheel-band"></div>
        <div class="wheel dp-w-y" data-dwheel="y" aria-label="年">${years.map((y) => `<div class="wheel-item">${y}</div>`).join('')}</div>
        <span class="wheel-colon wc-unit">年</span>
        <div class="wheel dp-w-m" data-dwheel="m" aria-label="月">${Array.from({ length: 12 }, (_, i) => `<div class="wheel-item">${pad2(i + 1)}</div>`).join('')}</div>
        <span class="wheel-colon wc-unit">月</span>
        <div class="wheel dp-w-d" data-dwheel="d" aria-label="日"></div>
        <span class="wheel-colon wc-unit">日</span>
      </div>`;
  }

  function wireDatePanel(panel, initial, opts) {
    opts = opts || {};
    const cy = new Date().getFullYear();
    const y0 = opts.minYear != null ? opts.minYear : cy - 6;
    const y1 = opts.maxYear != null ? opts.maxYear : cy;
    const years = [];
    for (let y = y0; y <= y1; y++) years.push(y);
    const wY = $('[data-dwheel="y"]', panel), wM = $('[data-dwheel="m"]', panel), wD = $('[data-dwheel="d"]', panel);
    let val = startOfDay(initial || new Date());
    if (val.getFullYear() < y0) val = new Date(y0, val.getMonth(), Math.min(val.getDate(), 28));
    if (val.getFullYear() > y1) val = new Date(y1, val.getMonth(), Math.min(val.getDate(), 28));
    let syncing = false;
    const daysIn = (y, m) => new Date(y, m + 1, 0).getDate();
    const buildDays = () => {
      const n = daysIn(val.getFullYear(), val.getMonth());
      if (wD.children.length !== n) {
        wD.innerHTML = Array.from({ length: n }, (_, i) => `<div class="wheel-item">${pad2(i + 1)}</div>`).join('');
      }
      if (val.getDate() > n) val = new Date(val.getFullYear(), val.getMonth(), n);
    };
    const mark = () => {
      const idxs = [[wY, years.indexOf(val.getFullYear())], [wM, val.getMonth()], [wD, val.getDate() - 1]];
      idxs.forEach(([w, idx]) => {
        Array.prototype.forEach.call(w.children, (el, i) => el.classList.toggle('on', i === idx));
      });
    };
    const paintQuick = () => {
      $$('[data-dp-ago]', panel).forEach((b) => b.classList.toggle('on', tpDayOffset(val) === Number(b.dataset.dpAgo)));
    };
    const sync = () => {
      syncing = true;
      wY.scrollTop = Math.max(0, years.indexOf(val.getFullYear())) * DP_ITEM;
      wM.scrollTop = val.getMonth() * DP_ITEM;
      wD.scrollTop = (val.getDate() - 1) * DP_ITEM;
      mark();
      paintQuick();
      requestAnimationFrame(() => { syncing = false; });
    };
    const notify = () => { if (opts.onChange) opts.onChange(new Date(val)); };
    const read = () => {
      if (syncing) return;
      const yi = Math.max(0, Math.min(years.length - 1, Math.round(wY.scrollTop / DP_ITEM)));
      const mi = Math.max(0, Math.min(11, Math.round(wM.scrollTop / DP_ITEM)));
      const n = daysIn(years[yi], mi);
      const di = Math.max(0, Math.min(n - 1, Math.round(wD.scrollTop / DP_ITEM)));
      const ny = years[yi], nm = mi, nd = di + 1;
      if (ny === val.getFullYear() && nm === val.getMonth() && nd === val.getDate()) return;
      val = new Date(ny, nm, nd);
      if (wD.children.length !== n) {
        syncing = true;
        wD.innerHTML = Array.from({ length: n }, (_, i) => `<div class="wheel-item">${pad2(i + 1)}</div>`).join('');
        wD.scrollTop = di * DP_ITEM;
        mark();
        paintQuick();
        requestAnimationFrame(() => { syncing = false; });
      } else {
        mark();
        paintQuick();
      }
      notify();
    };
    [wY, wM, wD].forEach((w) => w.addEventListener('scroll', read));
    [wY, wM, wD].forEach((w) => w.addEventListener('click', (e) => {
      const item = e.target.closest('.wheel-item');
      if (!item) return;
      const idx = Array.prototype.indexOf.call(w.children, item);
      w.scrollTo({ top: idx * DP_ITEM, behavior: 'smooth' });
    }));
    $$('[data-dp-ago]', panel).forEach((b) => b.addEventListener('click', () => {
      const d = startOfDay();
      d.setDate(d.getDate() + Number(b.dataset.dpAgo));
      val = d;
      buildDays();
      sync();
      notify();
    }));
    const setDate = (d) => { val = startOfDay(d || new Date()); buildDays(); sync(); };
    buildDays();
    sync();
    return { getDate: () => new Date(val), getYMD: () => ymd(val), setDate, sync };
  }

  const dpCtrls = {};

  function wireDateRow(row) {
    const key = row.dataset.dpRow;
    const name = row.dataset.name || key;
    const label = row.dataset.label || '';
    const quick = row.dataset.quick !== '0';
    const labelFull = row.dataset.labelFull === '1';
    row.classList.add('time-row');
    row.innerHTML = `
      <button type="button" class="time-field" data-dp-field="${key}" aria-expanded="false">
        <span class="f-label" style="width:46px">${label}</span>
        <span class="time-val" data-dp-val="${key}"></span>
        <span class="time-caret" aria-hidden="true">▾</span>
      </button>
      <div class="time-pick date-pick" data-dp-panel="${key}" hidden></div>`;
    const hidden = document.createElement('input');
    hidden.type = 'hidden';
    hidden.name = name;
    row.appendChild(hidden);
    const field = $(`[data-dp-field="${key}"]`, row);
    const panel = $(`[data-dp-panel="${key}"]`, row);
    const valEl = $(`[data-dp-val="${key}"]`, row);
    let picker = null;
    let current = parseYMD(row.dataset.initial || ymd(new Date()));
    const syncLabel = () => {
      valEl.textContent = dpLabel(current, labelFull);
      hidden.value = ymd(current);
    };
    const ensurePicker = () => {
      if (picker) return picker;
      panel.innerHTML = datePanelBody({ quick, done: true });
      picker = wireDatePanel(panel, current, { onChange: (d) => { current = d; syncLabel(); }, minYear: new Date().getFullYear() - 6, maxYear: new Date().getFullYear() });
      const done = $('[data-dp-done]', panel);
      if (done) done.addEventListener('click', () => {
        panel.hidden = true;
        field.classList.remove('open');
        field.setAttribute('aria-expanded', 'false');
      });
      return picker;
    };
    syncLabel();
    field.addEventListener('click', () => {
      const willShow = panel.hidden;
      const scope = row.closest('dialog') || document;
      $$('.time-pick', scope).forEach((p) => { if (p !== panel) p.hidden = true; });
      $$('.time-field', scope).forEach((f) => {
        if (f !== field) { f.classList.remove('open'); f.setAttribute('aria-expanded', 'false'); }
      });
      panel.hidden = !willShow;
      field.classList.toggle('open', willShow);
      field.setAttribute('aria-expanded', String(willShow));
      if (willShow) { ensurePicker().sync(); panel.scrollIntoView({ block: 'nearest' }); }
    });
    dpCtrls[key] = {
      get: () => new Date(current),
      getYMD: () => ymd(current),
      set: (d) => {
        current = startOfDay(d || new Date());
        if (picker) picker.setDate(current);
        syncLabel();
      },
    };
  }
  $$('[data-dp-row]').forEach(wireDateRow);

  /* ---------------- 删除确认（共用弹层） ---------------- */
  const confirmDeleteDialog = $('#confirmDeleteDialog');
  const confirmDeleteForm = $('#confirmDeleteForm');
  function askDelete(url, label) {
    if (!confirmDeleteDialog || !confirmDeleteForm) return;
    confirmDeleteForm.action = url;
    const text = $('#confirmDeleteText');
    if (text) text.textContent = `${label || '这条记录'}删除后无法恢复。`;
    openDialog(confirmDeleteDialog);
  }
  function bindDelBtn(btn) {
    if (!btn) return;
    btn.addEventListener('click', () => {
      if (btn._del) askDelete(btn._del.url, btn._del.label);
    });
  }
  ['#feedDelBtn', '#sleepDelBtn', '#dpDelBtn', '#medDelBtn', '#growthDelBtn', '#vaxDelBtn', '#tempDelBtn', '#actDelBtn', '#nurDelBtn'].forEach((sel) => bindDelBtn($(sel)));

  /* ---------------- 喂奶弹层 ---------------- */
  const feedDialog = $('#feedDialog');
  const feedForm = $('#feedForm');
  const feedType = $('#feedType');
  const feedAmount = $('#feedAmount');
  let feedAmt = 90;
  let feedEditingId = null;
  let feedMilkPid = '';
  function feedMilkBlock() { return $('#feedMilkBlock'); }
  function syncFeedMilk() {
    const block = feedMilkBlock();
    const inp = $('#feedMilkId');
    if (!block || !inp) return;
    const transition = feedForm && feedForm.dataset.milkTransition === '1';
    const show = transition && feedType && feedType.value === 'formula';
    block.hidden = !show;
    inp.value = show ? (feedMilkPid || '') : '';
    $$('#feedMilkRow .pill').forEach((p) => p.classList.toggle('on', show && String(p.dataset.milkId) === String(feedMilkPid)));
  }
  function setFeedType(v) {
    if (!feedType) return;
    feedType.value = v;
    $$('#feedSeg button').forEach((b) => b.classList.toggle('on', b.dataset.val === v));
    syncFeedMilk();
  }
  function refreshFeed() {
    feedAmt = Math.max(10, Math.min(400, feedAmt));
    $('#feedAmountNum').textContent = feedAmt;
    feedAmount.value = feedAmt;
    $$('#feedQuick .pill').forEach((p) => p.classList.toggle('on', Number(p.dataset.amt) === feedAmt));
    syncFeedMilk();
    const save = $('#feedSave');
    if (save) save.textContent = `${feedEditingId ? '保存修改' : '保存'} · ${feedType.value === 'formula' ? '奶粉' : '母乳'} ${feedAmt} ml`;
  }
  function openFeedDialog(rec) {
    if (!feedDialog) return;
    feedEditingId = rec ? Number(rec.id) : null;
    let prefs = { type: 'breast_milk', amount: 90 };
    try { prefs = Object.assign(prefs, JSON.parse(safeGet('feeding-feed-pref') || '{}') || {}); } catch (e) { /* 忽略损坏的偏好 */ }
    feedForm.action = rec ? `/records/feed/${rec.id}` : '/records/feed';
    $('#feedDialogTitle').textContent = rec ? '编辑喂奶' : '记录喂奶';
    feedMilkPid = rec && rec.milk ? String(rec.milk) : (feedForm.dataset.defaultMilk || '');
    setFeedType(rec ? rec.type : (prefs.type === 'formula' ? 'formula' : 'breast_milk'));
    feedAmt = rec ? Number(rec.amount) : Number(prefs.amount) || 90;
    $('#feedNote').value = rec ? (rec.note || '') : '';
    refreshFeed();
    if (tpCtrls.feed) tpCtrls.feed.set(rec ? parseLocal(rec.time) : new Date());
    const del = $('#feedDelBtn');
    if (del) {
      del.hidden = !rec;
      if (rec) del._del = { url: `/records/feed/${rec.id}/delete`, label: `喂奶「${rec.type === 'formula' ? '奶粉' : '母乳'} ${rec.amount} ml」` };
    }
    openDialog(feedDialog);
  }
  if (feedDialog) {
    const btnFeed = $('#btnFeed');
    if (btnFeed) btnFeed.addEventListener('click', () => openFeedDialog(null));
    $$('#feedSeg button').forEach((b) => b.addEventListener('click', () => { setFeedType(b.dataset.val); refreshFeed(); }));
    $('#feedMinus').addEventListener('click', () => { feedAmt -= 10; refreshFeed(); });
    $('#feedPlus').addEventListener('click', () => { feedAmt += 10; refreshFeed(); });
    $$('#feedQuick .pill').forEach((p) => p.addEventListener('click', () => { feedAmt = Number(p.dataset.amt); refreshFeed(); }));
    $$('#feedMilkRow .pill').forEach((p) => p.addEventListener('click', () => { feedMilkPid = p.dataset.milkId; syncFeedMilk(); }));
    feedForm.addEventListener('submit', () => {
      try { safeSet('feeding-feed-pref', JSON.stringify({ type: feedType.value, amount: feedAmt })); } catch (e) { /* 忽略 */ }
    });
  }

  /* ---------------- 睡眠弹层 ---------------- */
  const sleepDialog = $('#sleepDialog');
  const sleepForm = $('#sleepForm');
  let sleepEditingId = null;
  function openSleepDialog(rec) {
    if (!sleepDialog) return;
    sleepEditingId = rec ? Number(rec.id) : null;
    sleepForm.action = rec ? `/records/sleep/${rec.id}` : '/records/sleep';
    $('#sleepDialogTitle').textContent = rec ? '编辑睡眠' : '补录睡眠';
    $('#sleepNote').value = rec ? (rec.note || '') : '';
    const now = new Date();
    const start = rec ? parseLocal(rec.start) : new Date(now.getTime() - 3600000);
    const end = rec ? (rec.end ? parseLocal(rec.end) : new Date()) : now;
    if (tpCtrls.slStart) tpCtrls.slStart.set(start);
    if (tpCtrls.slEnd) tpCtrls.slEnd.set(end);
    const del = $('#sleepDelBtn');
    if (del) {
      del.hidden = !rec;
      if (rec) del._del = { url: `/records/sleep/${rec.id}/delete`, label: '这条睡眠记录' };
    }
    openDialog(sleepDialog);
  }

  /* ---------------- 尿布弹层（2027-01-01 改版：湿 / 脏 / 混合 + 是否使用尿布 + 事件） ---------------- */
  const diaperDialog = $('#diaperDialog');
  const diaperForm = $('#diaperForm');
  const DP_STATUS_LABEL = { wet: '小便 · 湿', dirty: '大便 · 脏', mixed: '小便+大便 · 混合' };
  let dpEditingId = null;
  const dpDefaultSku = ($('#dpSku') && $('#dpSku').value) || '';
  let dpState = { status: 'wet', color: 'normal', consistency: 'soft_strip', contents: [], events: [], used: true, skuId: dpDefaultSku };
  function dpSync() {
    const wet = dpState.status === 'wet';
    const statusInp = $('#dpStatus');
    if (statusInp) statusInp.value = dpState.status;
    $$('#dpStatusSeg button').forEach((b) => b.classList.toggle('on', b.dataset.val === dpState.status));
    // 颜色：湿用尿色 5 选，脏 / 混合用便色 10 选
    const urine = $('#dpColorUrine'), stool = $('#dpColorStool');
    if (urine) urine.hidden = !wet;
    if (stool) stool.hidden = wet;
    $$('#dpColorUrine .pill').forEach((p) => p.classList.toggle('on', wet && p.dataset.color === dpState.color));
    $$('#dpColorStool .pill').forEach((p) => p.classList.toggle('on', !wet && p.dataset.color === dpState.color));
    const colorInp = $('#dpColor');
    if (colorInp) colorInp.value = dpState.color;
    // 性状 / 内容物：只在脏 / 混合时显示
    const stoolBlock = $('#dpStoolBlock');
    if (stoolBlock) stoolBlock.hidden = wet;
    $$('#dpConsistRow .pill').forEach((p) => p.classList.toggle('on', p.dataset.consistency === dpState.consistency));
    $$('#dpContentsRow .pill').forEach((p) => p.classList.toggle('on', dpState.contents.includes(p.dataset.content)));
    const consInp = $('#dpConsistency'), contInp = $('#dpContents');
    if (consInp) consInp.value = wet ? '' : dpState.consistency;
    if (contInp) contInp.value = wet ? '' : dpState.contents.join(',');
    // 是否使用尿布：未使用时隐藏纸尿裤选择与事件，且不提交
    $$('#dpUsedSeg button').forEach((b) => b.classList.toggle('on', (b.dataset.used === '1') === dpState.used));
    const usedInp = $('#dpUsed');
    if (usedInp) usedInp.value = dpState.used ? '1' : '0';
    const skuBlock = $('#dpSkuBlock');
    if (skuBlock) skuBlock.hidden = !dpState.used;
    $$('#dpSkuRow .pill').forEach((p) => p.classList.toggle('on', dpState.used && String(p.dataset.skuId) === String(dpState.skuId)));
    const skuInp = $('#dpSku');
    if (skuInp) skuInp.value = dpState.used ? (dpState.skuId || '') : '';
    const evBlock = $('#dpEventsBlock');
    if (evBlock) evBlock.hidden = !dpState.used;
    $$('#dpEventsRow .pill').forEach((p) => p.classList.toggle('on', dpState.used && dpState.events.includes(p.dataset.event)));
    const evInp = $('#dpEvents');
    if (evInp) evInp.value = dpState.used ? dpState.events.join(',') : '';
    const save = $('#dpSave');
    if (save) save.textContent = `${dpEditingId ? '保存修改' : '保存'} · ${DP_STATUS_LABEL[dpState.status]}`;
  }
  function openDiaperDialog(rec, statusPreset) {
    if (!diaperDialog) return;
    dpEditingId = rec ? Number(rec.id) : null;
    diaperForm.action = rec ? `/records/diaper/${rec.id}` : '/records/diaper';
    $('#diaperDialogTitle').textContent = rec ? '编辑尿布' : '新增尿布';
    const status = rec ? (rec.dstatus || 'wet') : (statusPreset || 'wet');
    const wet = status === 'wet';
    dpState = {
      status,
      color: rec ? (rec.dcolor || (wet ? 'normal' : 'golden')) : (wet ? 'normal' : 'golden'),
      consistency: rec ? (rec.dconsistency || 'soft_strip') : 'soft_strip',
      contents: rec && rec.dcontents ? String(rec.dcontents).split(',').filter(Boolean) : [],
      events: rec && rec.devents ? String(rec.devents).split(',').filter(Boolean) : [],
      used: rec ? rec.dused !== '0' : true,
      skuId: rec && rec.dsku ? String(rec.dsku) : dpDefaultSku,
    };
    $('#dpNote').value = rec ? (rec.note || '') : '';
    if (tpCtrls.dp) tpCtrls.dp.set(rec ? parseLocal(rec.time) : new Date());
    const del = $('#dpDelBtn');
    if (del) {
      del.hidden = !rec;
      if (rec) del._del = { url: `/records/diaper/${rec.id}/delete`, label: '这条尿布记录' };
    }
    dpSync();
    openDialog(diaperDialog);
  }
  if (diaperDialog) {
    $$('#dpStatusSeg button').forEach((b) => b.addEventListener('click', () => {
      const prev = dpState.status;
      dpState.status = b.dataset.val;
      if (dpState.status === 'wet' && prev !== 'wet') dpState.color = 'normal';
      if (dpState.status !== 'wet' && prev === 'wet') dpState.color = 'golden';
      dpSync();
    }));
    $$('#dpColorUrine .pill').forEach((p) => p.addEventListener('click', () => { dpState.color = p.dataset.color; dpSync(); }));
    $$('#dpColorStool .pill').forEach((p) => p.addEventListener('click', () => { dpState.color = p.dataset.color; dpSync(); }));
    $$('#dpConsistRow .pill').forEach((p) => p.addEventListener('click', () => { dpState.consistency = p.dataset.consistency; dpSync(); }));
    $$('#dpContentsRow .pill').forEach((p) => p.addEventListener('click', () => {
      const v = p.dataset.content;
      dpState.contents = dpState.contents.includes(v) ? dpState.contents.filter((x) => x !== v) : dpState.contents.concat(v);
      dpSync();
    }));
    $$('#dpUsedSeg button').forEach((b) => b.addEventListener('click', () => { dpState.used = b.dataset.used === '1'; dpSync(); }));
    $$('#dpEventsRow .pill').forEach((p) => p.addEventListener('click', () => {
      const v = p.dataset.event;
      dpState.events = dpState.events.includes(v) ? dpState.events.filter((x) => x !== v) : dpState.events.concat(v);
      dpSync();
    }));
    $$('#dpSkuRow .pill').forEach((p) => p.addEventListener('click', () => { dpState.skuId = p.dataset.skuId; dpSync(); }));
  }
  const btnDiaper = $('#btnDiaper');
  if (btnDiaper) btnDiaper.addEventListener('click', () => openDiaperDialog(null));

  /* ---------------- 活动模块（卡片正计时 + 补录/编辑完整表单 + 自定义常用项目） ---------------- */
  let openActivityDialog = null;
  const activityPickDialog = $('#activityPickDialog');
  const activityDialog = $('#activityDialog');
  if (activityPickDialog) {
    const safeJsonArr = (s) => { try { const v = JSON.parse(s || '[]'); return Array.isArray(v) ? v : []; } catch (e) { return []; } };
    const presets = safeJsonArr(activityPickDialog.dataset.presets).map(String);
    let customItems = safeJsonArr(activityPickDialog.dataset.custom).map(String);
    const pickSelected = new Set();
    let formSelected = new Set();

    const scopeSelected = (scope) => (scope === 'pick' ? pickSelected : formSelected);
    const scopeHidden = (scope) => $(scope === 'pick' ? '#actStartItemsJson' : '#actFormItemsJson');

    function renderActScope(scope) {
      const dlg = scope === 'pick' ? activityPickDialog : activityDialog;
      if (!dlg) return;
      const box = $('[data-act-pills]', dlg);
      const sel = scopeSelected(scope);
      const all = presets.concat(customItems.filter((c) => presets.indexOf(c) === -1));
      if (box) {
        box.innerHTML = all.map((name) => {
          const on = sel.has(name) ? ' on' : '';
          return `<button type="button" class="pill${on}" data-act-name="${name.replace(/"/g, '&quot;')}">${name.replace(/</g, '&lt;')}</button>`;
        }).join('');
      }
      const hid = scopeHidden(scope);
      if (hid) hid.value = JSON.stringify(Array.from(sel));
      renderCustomList(dlg);
      if (scope === 'pick') {
        const startBtn = $('#actStartBtn');
        if (startBtn) {
          startBtn.disabled = sel.size === 0;
          startBtn.textContent = sel.size ? `开始活动（已选 ${sel.size} 项）` : '开始活动（先选项目）';
        }
      }
    }

    function renderCustomList(dlg) {
      const list = $('[data-act-custom-list]', dlg);
      if (!list) return;
      list.innerHTML = customItems.map((name) => {
        const esc = name.replace(/</g, '&lt;');
        return `<span class="act-custom-chip">${esc}<button type="button" data-act-del-custom="${name.replace(/"/g, '&quot;')}" aria-label="删除常用项目 ${esc}">×</button></span>`;
      }).join('');
    }

    async function postCustomItem(action, name) {
      try {
        const fd = new FormData();
        fd.set('action', action);
        fd.set('name', name);
        const token = $('#activityForm input[name="csrf_token"]')?.value || CSRF;
        const res = await fetch('/records/activity/custom-items', {
          method: 'POST', body: fd, credentials: 'same-origin',
          headers: { 'X-Requested-With': 'fetch', 'X-CSRF-Token': token, 'Accept': 'application/json' },
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || !data.ok) { showToast(data.error || '操作失败，请重试'); return null; }
        customItems = Array.isArray(data.custom) ? data.custom : customItems;
        return data;
      } catch (err) {
        showToast('网络不太稳，请再试一次');
        return null;
      }
    }

    [['pick', activityPickDialog], ['form', activityDialog]].forEach(([scope, dlg]) => {
      if (!dlg) return;
      // 项目 chip 多选切换（事件委托）
      dlg.addEventListener('click', (e) => {
        const pill = e.target.closest('[data-act-name]');
        if (pill) {
          const name = pill.dataset.actName;
          const sel = scopeSelected(scope);
          if (sel.has(name)) sel.delete(name); else sel.add(name);
          renderActScope(scope);
          return;
        }
        const delCustom = e.target.closest('[data-act-del-custom]');
        if (delCustom) {
          const name = delCustom.dataset.actDelCustom;
          postCustomItem('remove', name).then((data) => {
            if (!data) return;
            scopeSelected('pick').delete(name);
            formSelected.delete(name);
            renderActScope('pick');
            renderActScope('form');
            showToast(`已移除常用项目「${name}」`);
          });
          return;
        }
        if (e.target.closest('[data-act-custom-toggle]')) {
          const panel = $('[data-act-custom-panel]', dlg);
          if (!panel) return;
          panel.hidden = !panel.hidden;
          const tog = $('[data-act-custom-toggle]', dlg);
          if (tog) tog.setAttribute('aria-expanded', String(!panel.hidden));
          if (!panel.hidden) {
            renderCustomList(dlg);
            const inp = $('[data-act-custom-input]', dlg);
            if (inp) inp.focus();
          }
          return;
        }
        if (e.target.closest('[data-act-custom-add]')) {
          const inp = $('[data-act-custom-input]', dlg);
          const name = (inp && inp.value || '').trim();
          if (!name) { showToast('请先输入项目名称'); return; }
          postCustomItem('add', name).then((data) => {
            if (!data) return;
            const added = data.name || name;
            if (inp) inp.value = '';
            scopeSelected(scope).add(added);
            renderActScope('pick');
            renderActScope('form');
            if (inp) inp.focus();
            showToast(`已加入常用项目「${added}」`);
          });
        }
      });
      const customInput = $('[data-act-custom-input]', dlg);
      if (customInput) customInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          const addBtn = $('[data-act-custom-add]', dlg);
          if (addBtn) addBtn.click();
        }
      });
    });

    // 空闲态卡片：打开选择项目弹层
    const btnActivity = $('#btnActivity');
    if (btnActivity && activityPickDialog) {
      btnActivity.addEventListener('click', () => {
        pickSelected.clear();
        const panel = $('[data-act-custom-panel]', activityPickDialog);
        if (panel) panel.hidden = true;
        renderActScope('pick');
        openDialog(activityPickDialog);
      });
    }

    // 「开始活动」按钮：至少选 1 项后走 data-need-by 表单 AJAX 提交
    const startForm = $('#activityStartForm');
    const startBtn = $('#actStartBtn');
    if (startForm && startBtn) {
      startBtn.addEventListener('click', () => {
        if (pickSelected.size === 0) { showToast('请先选择至少一项活动项目'); return; }
        const hid = $('#actStartItemsJson');
        if (hid) hid.value = JSON.stringify(Array.from(pickSelected));
        if (typeof startForm.requestSubmit === 'function') startForm.requestSubmit();
        else startForm.dispatchEvent(new Event('submit', { cancelable: true }));
      });
    }

    // 进行中卡片：每秒刷新已计时长度（计时状态在数据库，刷新页面自动恢复）
    const actStopBtn = $('#btnActivityStop');
    if (actStopBtn && actStopBtn.dataset.since) {
      const since = new Date(actStopBtn.dataset.since).getTime();
      const itemsLabel = actStopBtn.dataset.items || '';
      const subEl = $('#activityRunSub');
      const fmtElapsed = (ms) => {
        const s = Math.max(0, Math.floor(ms / 1000));
        const m = Math.floor(s / 60), sec = s % 60, h = Math.floor(m / 60);
        return h > 0 ? `${h}:${pad2(m % 60)}:${pad2(sec)}` : `${pad2(m)}:${pad2(sec)}`;
      };
      const tick = () => {
        if (!subEl) return;
        subEl.textContent = `${fmtElapsed(Date.now() - since)}${itemsLabel ? ' · ' + itemsLabel : ''}`;
      };
      tick();
      timers.add(setInterval(tick, 1000));
    }

    // 补录 / 编辑弹层：时长自动联动与步进
    const activityForm = $('#activityForm');
    const durInput = $('#actDuration');
    const autoDurFromTimes = () => {
      if (!activityDialog || !activityDialog.open || !durInput) return;
      const s = tpCtrls.actStart ? tpCtrls.actStart.get() : null;
      const e = tpCtrls.actEnd ? tpCtrls.actEnd.get() : null;
      if (!s || !e) return;
      const mins = Math.round((e.getTime() - s.getTime()) / 60000);
      if (mins <= 0) return;
      durInput.value = Math.min(1440, mins);
    };
    tpHooks.actStart = autoDurFromTimes;
    tpHooks.actEnd = autoDurFromTimes;
    const stepDur = (delta) => {
      if (!durInput) return;
      const cur = Number(durInput.value) || 0;
      durInput.value = Math.max(1, Math.min(1440, cur + delta));
    };
    const dm = $('#actDurMinus'), dp = $('#actDurPlus');
    if (dm) dm.addEventListener('click', () => stepDur(-5));
    if (dp) dp.addEventListener('click', () => stepDur(5));

    openActivityDialog = function (rec) {
      if (!activityDialog || !activityForm) return;
      activityForm.action = rec ? `/records/activity/${rec.id}` : '/records/activity';
      const title = $('#activityDialogTitle');
      if (title) title.textContent = rec ? '编辑活动' : '补录活动';
      if (tpCtrls.actStart) tpCtrls.actStart.set(rec ? parseLocal(rec.start) : new Date());
      if (tpCtrls.actEnd) tpCtrls.actEnd.set(rec && rec.end ? parseLocal(rec.end) : null);
      if (durInput) {
        if (rec && Number(rec.duration) > 0) durInput.value = rec.duration;
        else if (rec && rec.end) autoDurFromTimes();
        else durInput.value = 30;
      }
      formSelected = new Set(rec && Array.isArray(rec.items) ? rec.items : []);
      const noteEl = $('#actNote');
      if (noteEl) noteEl.value = rec ? (rec.note || '') : '';
      const saveBtn = $('#actSave');
      if (saveBtn) saveBtn.textContent = rec ? '保存修改' : '保存活动';
      const del = $('#actDelBtn');
      if (del) {
        del.hidden = !rec;
        if (rec) del._del = { url: `/records/activity/${rec.id}/delete`, label: '这条活动记录' };
      }
      const panel = $('[data-act-custom-panel]', activityDialog);
      if (panel) panel.hidden = true;
      renderActScope('form');
      openDialog(activityDialog);
    };
  }

  /* ---------------- 母乳亲喂（选侧实时正计时 + 补录/编辑表单） ---------------- */
  let openNursingDialog = null;
  const nursingPickDialog = $('#nursingPickDialog');
  const nursingDialog = $('#nursingDialog');
  const nursingForm = $('#nursingForm');

  function setNursingSide(side) {
    const hid = $('#nursingSide');
    if (hid) hid.value = side;
    $$('#nursingSeg button').forEach((b) => b.classList.toggle('on', b.dataset.val === side));
  }
  $$('#nursingSeg button').forEach((b) => b.addEventListener('click', () => setNursingSide(b.dataset.val)));

  // 空闲态卡片 → 打开选侧弹层；点左胸/右胸 → 提交开始正计时
  const btnNursing = $('#btnNursing');
  if (btnNursing && nursingPickDialog) {
    btnNursing.addEventListener('click', () => openDialog(nursingPickDialog));
    $$('[data-nursing-pick]', nursingPickDialog).forEach((b) => b.addEventListener('click', () => {
      const hid = $('#nursingStartSide');
      const startForm = $('#nursingStartForm');
      if (hid) hid.value = b.dataset.nursingPick;
      if (startForm && typeof startForm.requestSubmit === 'function') startForm.requestSubmit();
      else if (startForm) startForm.dispatchEvent(new Event('submit', { cancelable: true }));
    }));
  }

  // 计时中卡片：每秒刷新已喂时长（存 settings，刷新或换设备自动恢复）
  const nurStopBtn = $('#btnNursingStop');
  if (nurStopBtn && nurStopBtn.dataset.since) {
    const since = new Date(nurStopBtn.dataset.since).getTime();
    const sideLabel = nurStopBtn.dataset.side === 'right' ? '右侧' : '左侧';
    const subEl = $('#nursingRunSub');
    const fmtElapsed = (ms) => {
      const s = Math.max(0, Math.floor(ms / 1000));
      const m = Math.floor(s / 60), sec = s % 60, h = Math.floor(m / 60);
      return h > 0 ? `${h}:${pad2(m % 60)}:${pad2(sec)}` : `${pad2(m)}:${pad2(sec)}`;
    };
    const tick = () => {
      if (subEl) subEl.textContent = `${fmtElapsed(Date.now() - since)} · 点一下结束`;
    };
    tick();
    timers.add(setInterval(tick, 1000));
  }

  // 时长步进器（±5 分钟）
  const nurDurInput = $('#nurDuration');
  const stepNurDur = (delta) => {
    if (!nurDurInput) return;
    const cur = Number(nurDurInput.value) || 0;
    nurDurInput.value = Math.max(1, Math.min(1440, cur + delta));
  };
  const nm = $('#nurDurMinus'), np = $('#nurDurPlus');
  if (nm) nm.addEventListener('click', () => stepNurDur(-5));
  if (np) np.addEventListener('click', () => stepNurDur(5));

  openNursingDialog = function (rec) {
    if (!nursingDialog || !nursingForm) return;
    nursingForm.action = rec ? `/records/nursing/${rec.id}` : '/records/nursing';
    const title = $('#nursingDialogTitle');
    if (title) title.textContent = rec ? '编辑亲喂' : '补录亲喂';
    if (tpCtrls.nursingStart) tpCtrls.nursingStart.set(rec && rec.time ? parseLocal(rec.time) : new Date());
    setNursingSide(rec && rec.side ? rec.side : 'left');
    if (nurDurInput) nurDurInput.value = rec && Number(rec.duration) > 0 ? rec.duration : 15;
    const noteEl = $('#nurNote');
    if (noteEl) noteEl.value = rec ? (rec.note || '') : '';
    const saveBtn = $('#nurSave');
    if (saveBtn) saveBtn.textContent = rec ? '保存修改' : '保存亲喂';
    const del = $('#nurDelBtn');
    if (del) {
      del.hidden = !rec;
      if (rec) del._del = { url: `/records/nursing/${rec.id}/delete`, label: '这条亲喂记录' };
    }
    openDialog(nursingDialog);
  };

  /* ---------------- 用药弹层（记录页 / 健康页共用） ---------------- */
  const medDialog = $('#medDialog');
  const medForm = $('#medForm');
  let medEditingId = null;
  function setMedRem(on) {
    const toggle = $('#medRemToggle'), opts = $('#medRemOpts'), inp = $('#medReminder');
    if (!toggle) return;
    toggle.classList.toggle('on', on);
    toggle.setAttribute('aria-checked', String(on));
    if (opts) opts.hidden = !on;
    if (inp) inp.value = on ? '1' : '0';
  }
  function setMedInt(v) {
    const inp = $('#medInterval');
    if (inp) inp.value = v;
    $$('#medRemOpts .pill[data-int]').forEach((p) => p.classList.toggle('on', Number(p.dataset.int) === v));
  }
  function openMedDialog(rec) {
    if (!medDialog) return;
    medEditingId = rec ? Number(rec.id) : null;
    medForm.action = rec ? `/records/med/${rec.id}` : '/records/med';
    $('#medDialogTitle').textContent = rec ? '编辑用药/补剂' : '记录用药/补剂';
    const quick = $('#medQuick'), box = $('#medRemBox');
    if (quick) quick.hidden = !!rec;
    if (box) box.hidden = !!rec;
    $('#medDrug').value = rec ? rec.drug : '';
    $('#medDose').value = rec ? (rec.dose || '') : '';
    $('#medNote').value = rec ? (rec.note || '') : '';
    $$('[data-quick-drug]').forEach((b) => b.classList.remove('on'));
    setMedRem(false);
    setMedInt(6);
    if (tpCtrls.med) tpCtrls.med.set(rec ? parseLocal(rec.time) : new Date());
    const del = $('#medDelBtn');
    if (del) {
      del.hidden = !rec;
      if (rec) del._del = { url: `/records/med/${rec.id}/delete`, label: `用药/补剂「${rec.drug}」` };
    }
    const save = $('#medSave');
    if (save) save.textContent = rec ? '保存修改' : '保存';
    openDialog(medDialog);
  }
  if (medDialog) {
    $$('[data-quick-drug]').forEach((b) => b.addEventListener('click', () => {
      $('#medDrug').value = b.dataset.quickDrug;
      $$('[data-quick-drug]').forEach((x) => x.classList.toggle('on', x === b));
    }));
    const toggle = $('#medRemToggle');
    if (toggle) {
      let remOn = false;
      toggle.addEventListener('click', () => { remOn = !remOn; setMedRem(remOn); });
      $$('#medRemOpts .pill[data-int]').forEach((p) => p.addEventListener('click', () => setMedInt(Number(p.dataset.int))));
    }
    const btnBackfillMed = $('#btnBackfill');
    if (btnBackfillMed) { /* 由补录弹层绑定 */ }
  }

  /* ---------------- 补录弹层 ---------------- */
  const backfillDialog = $('#backfillDialog');
  const btnBackfill = $('#btnBackfill');
  if (backfillDialog) {
    if (btnBackfill) btnBackfill.addEventListener('click', () => openDialog(backfillDialog));
    $$('.bf-row', backfillDialog).forEach((b) => b.addEventListener('click', () => {
      closeDialog(backfillDialog);
      const k = b.dataset.bf;
      if (k === 'feed') openFeedDialog(null);
      else if (k === 'sleep') openSleepDialog(null);
      else if (k === 'nursing' && openNursingDialog) openNursingDialog(null);
      else if (k === 'diaper') openDiaperDialog(null);
      else if (k === 'activity' && openActivityDialog) openActivityDialog(null);
      else if (k === 'med') openMedDialog(null);
    }));
  }

  /* ---------------- 记录页：时间线类型筛选（全部 / 喂养 / 睡眠 / 尿布 / 用药 / 体温 / 生长 / 疫苗） ---------------- */
  const tlFilters = $('#tlFilters');
  if (tlFilters) {
    const chips = $$('.tl-chip', tlFilters);
    const rows = $$('#timeline > li[data-tl-kind]');
    const countEl = $('#tlCount');
    const emptyEl = $('#tlEmpty');
    const filterEmptyEl = $('#tlFilterEmpty');
    const applyFilter = (kind) => {
      chips.forEach((c) => {
        const on = c.dataset.filter === kind;
        c.classList.toggle('on', on);
        c.setAttribute('aria-selected', on ? 'true' : 'false');
      });
      let visible = 0;
      rows.forEach((li) => {
        const show = kind === 'all' || li.dataset.tlKind === kind;
        li.hidden = !show;
        if (show) visible += 1;
      });
      if (countEl) countEl.textContent = `${visible} 项`;
      if (emptyEl) emptyEl.hidden = rows.length > 0;
      if (filterEmptyEl) filterEmptyEl.hidden = !(rows.length > 0 && visible === 0);
    };
    chips.forEach((c) => c.addEventListener('click', () => applyFilter(c.dataset.filter)));
    applyFilter('all');
  }

  /* ---------------- 记录页：时间线行点击 → 打开对应编辑弹层（含健康模块，不跳页） ---------------- */
  let openGrowthDialog = null;
  let openTempDialog = null;
  let openVaxDialog = null;
  $$('#timeline [data-kind]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const d = btn.dataset;
      const rec = { id: d.id, note: d.note, by: d.by };
      if (d.kind === 'feed') {
        if (d.feedMode === 'nursing') {
          if (openNursingDialog) openNursingDialog({ id: d.id, time: d.time, side: d.side, duration: Number(d.duration || 0), note: d.note });
        } else {
          openFeedDialog(Object.assign(rec, { time: d.time, type: d.type, amount: d.amount, milk: d.milk }));
        }
      }
      else if (d.kind === 'sleep') openSleepDialog(Object.assign(rec, { start: d.start, end: d.end }));
      else if (d.kind === 'diaper') {
        openDiaperDialog(Object.assign(rec, {
          time: d.time, dstatus: d.dstatus, dcolor: d.dcolor, dconsistency: d.dconsistency,
          dcontents: d.dcontents, dused: d.dused, dsku: d.dsku, devents: d.devents,
        }));
      } else if (d.kind === 'activity' && openActivityDialog) {
        let actItems = [];
        try { actItems = JSON.parse(d.items || '[]'); } catch (err) { actItems = []; }
        openActivityDialog(Object.assign(rec, {
          start: d.start, end: d.end, duration: Number(d.duration || 0), items: Array.isArray(actItems) ? actItems : [],
        }));
      } else if (d.kind === 'med') {
        openMedDialog(Object.assign(rec, { time: d.time, drug: d.drug, dose: d.dose }));
      } else if (d.kind === 'temp' && openTempDialog) {
        openTempDialog({ id: d.id, time: d.time, temp: d.temp, method: d.method, note: d.note });
      } else if (d.kind === 'growth' && openGrowthDialog) {
        openGrowthDialog({ id: d.id, date: d.date, weight: d.weight, height: d.height, head: d.head, note: d.note, by: d.by });
      } else if (d.kind === 'vax' && openVaxDialog) {
        openVaxDialog({ itemId: d.itemId || '', recorded: true, id: d.id, name: d.name, dose: d.dose, age: d.age, date: d.date, site: d.site, note: d.note });
      }
    });
  });

  /* ---------------- 查看历史日期 ---------------- */
  const viewDateDialog = $('#viewDateDialog');
  const dateBtn = $('#dateBtn');
  let histPicker = null;
  if (viewDateDialog && dateBtn) {
    const histGo = $('#histGo');
    dateBtn.addEventListener('click', () => {
      const cur = $('#viewDate') ? parseYMD($('#viewDate').value) : new Date();
      const container = $('#histPick');
      // 历史日期范围与年轮一致：早期这里只给 wireDatePanel 传了 minYear/maxYear，
      // 而 datePanelBody 用了默认的 7 年范围，导致选中的年份整体偏移（2026 被读成 2027）。
      const histMinYear = new Date().getFullYear() - 2;
      const histMaxYear = new Date().getFullYear();
      container.innerHTML = datePanelBody({ quick: true, done: false, minYear: histMinYear, maxYear: histMaxYear });
      const syncGo = () => {
        const d = histPicker.getDate();
        const sameY = d.getFullYear() === new Date().getFullYear();
        histGo.textContent = `查看 ${sameY ? '' : d.getFullYear() + '年'}${d.getMonth() + 1}月${d.getDate()}日`;
      };
      histPicker = wireDatePanel(container, cur, { onChange: syncGo, minYear: histMinYear, maxYear: histMaxYear });
      syncGo();
      openDialog(viewDateDialog);
      // 弹层打开前 dialog 为 display:none，滚轮没有布局，wireDatePanel 里的 scrollTop
      // 设置会全部无效（滚轮停在最小值 2025/01/01）；打开拿到布局后再同步一次位置。
      requestAnimationFrame(() => { if (histPicker) histPicker.sync(); });
    });
    histGo.addEventListener('click', () => {
      if (!histPicker) return;
      closeDialog(viewDateDialog);
      navigate(`/?date=${histPicker.getYMD()}`);
    });
  }

  /* ---------------- 宝宝出生日期弹层（全站可开） ---------------- */
  const birthdayDialog = $('#birthdayDialog');
  const birthRow = birthdayDialog ? $('[data-dp-row="bd"]', birthdayDialog) : null;
  const birthInitial = birthRow ? (birthRow.dataset.initial || '') : '';
  function openBirthdayDialog() {
    if (!birthdayDialog) return;
    if (settingsDialog && settingsDialog.open) closeDialog(settingsDialog);
    if (dpCtrls.bd) dpCtrls.bd.set(birthInitial ? parseYMD(birthInitial) : new Date());
    openDialog(birthdayDialog);
  }
  ['#btnBirth', '#meBaby'].forEach((sel) => {
    const el = $(sel);
    if (el) el.addEventListener('click', openBirthdayDialog);
  });

  /* ---------------- 我的页：设置入口打开设置弹层 ---------------- */
  const meSettingsBtn = $('#meSettings');
  if (meSettingsBtn) meSettingsBtn.addEventListener('click', () => openDialog(settingsDialog));

  /* ---------------- 睡眠进行中计时（每 30 秒刷新） ---------------- */
  const sleepBtn = $('#btnSleep');
  if (sleepBtn && sleepBtn.dataset.since) {
    const since = new Date(sleepBtn.dataset.since);
    const lbl = $('#sleepLabel');
    const sub = $('#ongoingSub');
    const tick = () => {
      const ms = Date.now() - since.getTime();
      if (lbl) lbl.textContent = `正在睡 · ${durText(ms)}`;
      if (sub) sub.textContent = `从 ${hhmm(since)} 开始 · 已睡 ${durText(ms)}`;
    };
    tick();
    timers.add(setInterval(tick, 30000));
  }

  /* ---------------- 健康页：生长弹层 ---------------- */
  const growthDialog = $('#growthDialog');
  if (growthDialog) {
    const growthForm = $('#growthForm');
    let growthEditingId = null;
    openGrowthDialog = function (rec) {
      growthEditingId = rec ? Number(rec.id) : null;
      growthForm.action = rec ? `/records/growth/${rec.id}` : '/records/growth';
      $('#growthDialogTitle').textContent = rec ? '编辑测量' : '记录测量';
      if (dpCtrls.g) dpCtrls.g.set(rec ? parseYMD(rec.date) : new Date());
      $('#gWeight').value = rec ? (rec.weight || '') : '';
      $('#gHeight').value = rec ? (rec.height || '') : '';
      $('#gHead').value = rec ? (rec.head || '') : '';
      $('#gNote').value = rec ? (rec.note || '') : '';
      $('#growthSave').textContent = rec ? '保存修改' : '保存';
      const del = $('#growthDelBtn');
      del.hidden = !rec;
      if (rec) del._del = { url: `/records/growth/${rec.id}/delete`, label: `「${rec.date} 测量」` };
      openDialog(growthDialog);
    };
    const btnAdd = $('#btnAddGrowth');
    if (btnAdd) btnAdd.addEventListener('click', () => openGrowthDialog(null));
    $$('#growthList [data-kind="growth"]').forEach((btn) => {
      btn.addEventListener('click', () => openGrowthDialog(Object.assign({ id: btn.dataset.id, note: btn.dataset.note, by: btn.dataset.by }, {
        date: btn.dataset.date, weight: btn.dataset.weight, height: btn.dataset.height, head: btn.dataset.head,
      })));
    });
  }

  /* ---------------- 健康页：体温弹层 ---------------- */
  const tempDialog = $('#tempDialog');
  if (tempDialog) {
    const tempForm = $('#tempForm');
    const methodInp = $('#tMethod');
    const setTempMethod = (v) => {
      methodInp.value = v || '';
      $$('#tMethodPills .pill').forEach((p) => p.classList.toggle('on', p.dataset.method === methodInp.value));
    };
    $$('#tMethodPills .pill').forEach((p) => p.addEventListener('click', () => setTempMethod(p.dataset.method)));

    openTempDialog = function (rec) {
      tempForm.action = rec ? `/records/temp/${rec.id}` : '/records/temp';
      $('#tempDialogTitle').textContent = rec ? '编辑体温' : '记录体温';
      if (tpCtrls.tp) tpCtrls.tp.set(rec && rec.time ? parseLocal(rec.time) : new Date());
      $('#tTemp').value = rec ? (rec.temp || '') : '';
      setTempMethod(rec && rec.method ? rec.method : '耳温');
      $('#tNote').value = rec ? (rec.note || '') : '';
      $('#tempSave').textContent = rec ? '保存修改' : '保存';
      const del = $('#tempDelBtn');
      del.hidden = !rec;
      if (rec) del._del = { url: `/records/temp/${rec.id}/delete`, label: `「${rec.temp}℃ 体温」` };
      openDialog(tempDialog);
    };
    const btnAddTemp = $('#btnAddTemp');
    if (btnAddTemp) btnAddTemp.addEventListener('click', () => openTempDialog(null));
    $$('#tempList [data-kind="temp"]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const d = btn.dataset;
        openTempDialog({ id: d.id, time: d.time, temp: d.temp, method: d.method, note: d.note });
      });
    });
  }

  /* ---------------- 健康页：疫苗弹层 ---------------- */
  const vaxDialog = $('#vaxDialog');
  if (vaxDialog) {
    const vaxForm = $('#vaxForm');
    openVaxDialog = function (d) {
      const locked = !!d.itemId;
      $('#vaxItemId').value = d.itemId || '';
      $('#vaxLocked').hidden = !locked;
      $('#vaxCustomFields').hidden = locked;
      if (locked) {
        $('#vaxLockedName').innerHTML = `${String(d.name || '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))}<small>第 ${Number(d.dose) || 1} 剂 · ${d.age || ''}</small>`;
        $('#vaxName').value = d.name || '';
        $('#vaxDose').value = d.dose || 1;
      } else {
        $('#vaxName').value = d.name || '';
        $('#vaxDose').value = d.dose || 1;
      }
      vaxForm.action = d.recorded ? `/records/vaccine/${d.id}` : '/records/vaccine';
      $('#vaxDialogTitle').textContent = d.recorded ? '接种记录' : (locked ? '记录接种' : '添加疫苗记录');
      const dt = d.date ? parseYMD(d.date) : new Date();
      if (dpCtrls.vx) dpCtrls.vx.set(dt);
      $('#vaxSite').value = d.site || '';
      $('#vaxNote').value = d.note || '';
      $('#vaxSave').textContent = d.recorded ? '保存修改' : (locked ? `记录接种 · ${d.name}` : '保存');
      const del = $('#vaxDelBtn');
      del.hidden = !d.recorded;
      if (d.recorded) del._del = { url: `/records/vaccine/${d.id}/delete`, label: `「${d.name} 第 ${d.dose} 剂」接种记录` };
      openDialog(vaxDialog);
    };
    const btnAddVax = $('#btnAddVax');
    if (btnAddVax) btnAddVax.addEventListener('click', () => openVaxDialog({ itemId: '', recorded: false, name: '', dose: 1, date: '', site: '', note: '' }));
    $$('#vaxList [data-kind="vax"]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const d = btn.dataset;
        openVaxDialog({
          itemId: d.itemId || '',
          recorded: d.recorded === '1',
          id: d.id || '',
          name: d.name || '',
          dose: d.dose || 1,
          age: d.age || '',
          date: d.date || '',
          site: d.site || '',
          note: d.note || '',
        });
      });
    });
    const auto = $('#vaxList [data-auto-open="1"]');
    if (auto) {
      const d = auto.dataset;
      openVaxDialog({
        itemId: d.itemId || '',
        recorded: d.recorded === '1',
        id: d.id || '',
        name: d.name || '',
        dose: d.dose || 1,
        age: d.age || '',
        date: d.date || '',
        site: d.site || '',
        note: d.note || '',
      });
    }
  }

  /* ---------------- 健康页：用药弹层入口 ---------------- */
  const btnAddMed = $('#btnAddMed');
  if (btnAddMed) btnAddMed.addEventListener('click', () => openMedDialog(null));
  $$('#medList [data-kind="med"]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const d = btn.dataset;
      openMedDialog({ id: d.id, time: d.time, drug: d.drug, dose: d.dose, note: d.note, by: d.by });
    });
  });

  /* ---------------- 统计页：资产库弹层（多商品通用） ---------------- */
  // 段位单选胶囊：点已选中的可取消（段位可不选）
  $$('.stage-pick').forEach((row) => {
    const inp = document.getElementById(row.dataset.target);
    const sync = () => $$('.pill', row).forEach((p) => p.classList.toggle('on', !!inp && p.dataset.stage === inp.value));
    $$('.pill', row).forEach((p) => p.addEventListener('click', () => {
      if (!inp) return;
      inp.value = inp.value === p.dataset.stage ? '' : p.dataset.stage;
      sync();
    }));
    sync();
  });
  $$('[data-open-dialog]').forEach((btn) => {
    btn.addEventListener('click', () => openDialog(document.getElementById(btn.dataset.openDialog)));
  });
  $$('.dp-intake-dialog').forEach((dlg) => {
    const packsInp = $('.js-dp-packs', dlg);
    const packPiecesInp = $('.js-dp-packpieces', dlg);
    const priceInp = $('.js-dp-price', dlg);
    const preview = $('.js-dp-preview', dlg);
    const updatePreview = () => {
      if (!preview) return;
      const packs = Number(packsInp && packsInp.value) || 0;
      const perPack = Number(packPiecesInp && packPiecesInp.value) || 0;
      const total = packs * perPack;
      let text = total > 0 ? `共 ${total} 片` : '填写包数和每包片数后自动算总片数。';
      const priceRaw = priceInp ? String(priceInp.value).trim() : '';
      if (total > 0 && priceRaw !== '' && Number(priceRaw) >= 0) text += ` · 约 ¥${(Number(priceRaw) / perPack).toFixed(2)}/片`;
      preview.textContent = text;
    };
    [packsInp, packPiecesInp, priceInp].forEach((el) => { if (el) el.addEventListener('input', updatePreview); });
    $$('.js-dp-quick', dlg).forEach((p) => p.addEventListener('click', () => {
      if (packsInp) packsInp.value = p.dataset.set;
      $$('.js-dp-quick', dlg).forEach((x) => x.classList.toggle('on', x === p));
      updatePreview();
    }));
    updatePreview();
  });

  /* ---------------- 表单提交时写入当前记录人 ---------------- */
  $$('form[data-need-by]').forEach((form) => {
    form.addEventListener('submit', () => {
      const inp = form.querySelector('input[name="record_by"]');
      if (inp) inp.value = currentCaregiver();
    });
  });

  /* ---------------- PWA：注册 Service Worker ---------------- */
  if ('serviceWorker' in navigator) {
    window.addEventListener('load', () => {
      navigator.serviceWorker.register('/sw.js').catch(() => { /* 非 HTTPS 或文件协议忽略 */ });
    }, { signal });
  }

  cleanupApp = () => {
    timers.forEach((id) => clearInterval(id));
    if (kbPoll) { clearInterval(kbPoll); kbPoll = null; }
    if (sheetRevealTimer) { clearTimeout(sheetRevealTimer); sheetRevealTimer = null; }
    navProgress(false);
  };
  }

  initApp();
})();
