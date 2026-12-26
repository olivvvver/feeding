/* ============================================================
   喂养本 · 前端交互脚本（无构建链，原生 JS）
   负责：主题、记录人选择、弹层、清单勾选与条目编辑、toast、PWA 注册
   ============================================================ */
'use strict';

(function () {
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const body = document.body;
  const CSRF = body.dataset.csrf || '';

  /* ---------------- 本地存储 ---------------- */
  const safeGet = (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } };
  const safeSet = (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* 隐私模式忽略 */ } };

  /* ---------------- Toast ---------------- */
  const toastEl = $('#toast');
  const toastMsg = $('#toastMsg');
  const toastAct = $('#toastAct');
  let toastTimer = null;
  let toastAction = null;
  function hideToast() { if (toastEl) toastEl.classList.remove('show'); }
  function showToast(msg, opts = {}) {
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
    toastTimer = setTimeout(hideToast, opts.duration || 5000);
  }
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
        duration: 7000,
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
      showToast(flashHolder.dataset.msg, { duration: 4500 });
    }
  }

  /* ---------------- 主题（跟随系统 / 浅色 / 深夜） ---------------- */
  const THEME_KEY = 'feeding-theme';
  const themeMeta = $('#themeColorMeta');
  const mqDark = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : { matches: false };
  function currentPref() {
    const p = safeGet(THEME_KEY) || 'auto';
    return ['auto', 'light', 'dark'].includes(p) ? p : 'auto';
  }
  function applyTheme() {
    const pref = currentPref();
    const dark = pref === 'dark' || (pref === 'auto' && mqDark.matches);
    document.documentElement.dataset.theme = dark ? 'dark' : 'light';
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
  if (mqDark.addEventListener) mqDark.addEventListener('change', () => { if (currentPref() === 'auto') applyTheme(); });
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
     手机打字时，让居中输入弹窗落在「键盘上方真正看得见的那块区域」中间：
     * 浏览器会缩可视视口（visualViewport / 布局视口）→ 用实测的 [上沿, 下沿] 居中并限高；
     * 少数内核完全不报键盘高度 → 退化为按窗口高度约 60% 估算上方可用区；
     * 键盘收起（视口恢复整屏）→ 自动去掉 .kb 回到整屏居中，即使输入框仍带着焦点。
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
      if (vkActive && vk.addEventListener) vk.addEventListener('geometrychange', () => { evCount.vkG += 1; syncViewport(); });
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
    const dlg = $('dialog.card[open]');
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
      `cls="${dlg.className}" top=${document.documentElement.style.getPropertyValue('--card-top') || '-'} maxH=${document.documentElement.style.getPropertyValue('--card-max-h') || '-'} safeTop=${Math.round(safeTop)}`,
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
    const typing = $$('dialog.card.typing[open]');
    if (!typing.length) return;
    // 已知会上报键盘的浏览器：以键盘实际在不在为准；完全不报的：打字期间沿用估算
    const kbOn = info.kbVisible || !kbKnown;
    if (!kbOn) {
      typing.forEach((dlg) => { if (dlg.classList.contains('kb')) dlg.classList.remove('kb'); });
      return;
    }
    const top = Math.max(info.visTop, safeTop);
    const bottom = Math.max(top + 160, info.visBottom);
    rootStyle.setProperty('--card-top', `${Math.round((top + bottom) / 2)}px`);
    rootStyle.setProperty('--card-max-h', `${Math.max(150, Math.round(bottom - top - 20))}px`);
    typing.forEach((dlg) => { if (!dlg.classList.contains('kb')) dlg.classList.add('kb'); });
  }

  /* 部分手机浏览器键盘弹出/收起时不派发 resize 事件，或输入框保持焦点时收起键盘。
     打字期间每 250ms 主动读一次可视视口：键盘收起（视口恢复）立即去掉 .kb 回到整屏居中。 */
  let kbPoll = null;
  function startKeyboardWatch() {
    if (kbPoll) return;
    kbPoll = setInterval(() => {
      evCount.poll += 1;
      if (!$$('dialog.card.typing[open]').length) {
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
  window.addEventListener('resize', () => { evCount.winR += 1; syncViewport(); });
  window.addEventListener('orientationchange', () => setTimeout(() => {
    safeTop = readSafeTop();
    syncViewport();
  }, 200));
  if (window.visualViewport) {
    window.visualViewport.addEventListener('resize', () => { evCount.vvR += 1; syncViewport(); });
    window.visualViewport.addEventListener('scroll', () => { evCount.vvS += 1; syncViewport(); });
  }

  document.addEventListener('keydown', () => { evCount.kd += 1; }, true);
  document.addEventListener('compositionstart', () => { evCount.comp += 1; });
  document.addEventListener('compositionend', () => { evCount.comp += 1; });
  document.addEventListener('selectionchange', () => { evCount.sel += 1; });
  window.addEventListener('blur', () => { evCount.wblur += 1; });
  document.addEventListener('touchstart', () => { evCount.touch += 1; }, { passive: true });

  document.addEventListener('focusin', (e) => {
    evCount.inC += 1;
    const el = e.target;
    if (!COARSE_POINTER || !el || !el.matches || !el.matches(EDITABLE_SEL)) return;
    const dlg = el.closest && el.closest('dialog.card');
    if (!dlg) return;
    dlg.classList.add('typing');
    startKeyboardWatch();
    syncViewport();
    // 输入法弹出有动画：结束后再对齐几次，并把当前输入框滚进可视区
    [140, 320, 520].forEach((ms) => setTimeout(() => {
      if (!dlg.open) return;
      syncViewport();
      if (document.activeElement === el) el.scrollIntoView({ block: 'nearest' });
    }, ms));
  });
  document.addEventListener('focusout', () => {
    evCount.outC += 1;
    // 稍等：可能只是在同一弹窗的两个输入框之间切换（键盘不收起）
    setTimeout(() => {
      let changed = false;
      const active = document.activeElement;
      const editable = !!(active && active.matches && active.matches(EDITABLE_SEL));
      $$('dialog.card.typing').forEach((dlg) => {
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
  });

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
  });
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
  });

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

  function timeRowHtml(key, label, days) {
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
          <button type="button" class="pill" data-ago="0">现在</button>
          <button type="button" class="pill" data-ago="15">15 分钟前</button>
          <button type="button" class="pill" data-ago="30">30 分钟前</button>
          <button type="button" class="pill" data-ago="60">1 小时前</button>
        </div>
        <div class="wheel-wrap">
          <div class="wheel-band"></div>
          <div class="wheel" data-wheel="h" aria-label="小时">${TP_HOURS.map((v) => `<div class="wheel-item">${v}</div>`).join('')}</div>
          <div class="wheel-colon">:</div>
          <div class="wheel" data-wheel="m" aria-label="分钟">${TP_MINS.map((v) => `<div class="wheel-item">${v}</div>`).join('')}</div>
        </div>
      </div>`;
  }

  function mountTimePicker(row, key, initial, onChange) {
    const field = $(`[data-tp-field="${key}"]`, row);
    const panel = $(`[data-tp-panel="${key}"]`, row);
    const valEl = $(`[data-tp-val="${key}"]`, row);
    const wH = $('[data-wheel="h"]', panel), wM = $('[data-wheel="m"]', panel);
    let val = new Date(initial || new Date());
    val.setSeconds(0, 0);
    const mark = () => {
      [wH, wM].forEach((w, wi) => {
        const idx = wi === 0 ? val.getHours() : val.getMinutes();
        Array.prototype.forEach.call(w.children, (el, i) => el.classList.toggle('on', i === idx));
      });
    };
    const paint = (notify = true) => {
      valEl.textContent = tpLabel(val);
      $$('[data-tp-day] button', panel).forEach((b) => b.classList.toggle('on', Number(b.dataset.day) === tpDayOffset(val)));
      if (notify && onChange) onChange(new Date(val));
    };
    const syncScroll = () => {
      wH.scrollTop = val.getHours() * TP_ITEM;
      wM.scrollTop = val.getMinutes() * TP_ITEM;
      mark();
    };
    const readWheels = () => {
      if (panel.hidden) return;
      const h = Math.max(0, Math.min(23, Math.round(wH.scrollTop / TP_ITEM)));
      const m = Math.max(0, Math.min(59, Math.round(wM.scrollTop / TP_ITEM)));
      const next = new Date(val);
      next.setHours(h, m, 0, 0);
      if (next.getTime() === val.getTime()) return;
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
      if (willShow) { syncScroll(); panel.scrollIntoView({ block: 'nearest' }); }
    });
    $$('[data-tp-day] button', panel).forEach((b) => b.addEventListener('click', () => {
      const next = new Date(val);
      next.setDate(next.getDate() + (Number(b.dataset.day) - tpDayOffset(val)));
      val = next;
      paint();
      syncScroll();
    }));
    $$('[data-tp-quick] .pill', panel).forEach((b) => b.addEventListener('click', () => {
      const d = new Date(Date.now() - Number(b.dataset.ago) * 60000);
      d.setSeconds(0, 0);
      val = d;
      paint();
      syncScroll();
    }));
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
      get: () => new Date(val),
      set: (d) => { val = new Date(d || new Date()); val.setSeconds(0, 0); paint(); },
    };
  }

  function wireTimeRow(row) {
    const key = row.dataset.tpRow;
    const name = row.dataset.name || key;
    const label = row.dataset.label || '';
    const days = (row.dataset.days || '-1,0').split(',').map(Number).filter((n) => !isNaN(n));
    row.classList.add('time-row');
    row.innerHTML = timeRowHtml(key, label, days.length ? days : [-1, 0]);
    const hidden = document.createElement('input');
    hidden.type = 'hidden';
    hidden.name = name;
    row.appendChild(hidden);
    const now = new Date();
    const ctrl = mountTimePicker(row, key, now, (d) => { hidden.value = `${ymd(d)}T${hhmm(d)}`; });
    hidden.value = `${ymd(now)}T${hhmm(now)}`;
    tpCtrls[key] = {
      get: () => ctrl.get(),
      set: (d) => { ctrl.set(d); hidden.value = `${ymd(d)}T${hhmm(d)}`; },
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
    panel.innerHTML = datePanelBody({ quick, done: true });
    let picker = null;
    const syncLabel = () => {
      valEl.textContent = dpLabel(picker.getDate(), labelFull);
      hidden.value = picker.getYMD();
    };
    picker = wireDatePanel(panel, parseYMD(row.dataset.initial || ymd(new Date())), { onChange: syncLabel, minYear: new Date().getFullYear() - 6, maxYear: new Date().getFullYear() });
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
      if (willShow) { picker.sync(); panel.scrollIntoView({ block: 'nearest' }); }
    });
    const done = $('[data-dp-done]', panel);
    if (done) done.addEventListener('click', () => {
      panel.hidden = true;
      field.classList.remove('open');
      field.setAttribute('aria-expanded', 'false');
    });
    dpCtrls[key] = {
      get: () => picker.getDate(),
      getYMD: () => picker.getYMD(),
      set: (d) => { picker.setDate(d); syncLabel(); },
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
  ['#feedDelBtn', '#sleepDelBtn', '#dpDelBtn', '#medDelBtn', '#growthDelBtn', '#vaxDelBtn'].forEach((sel) => bindDelBtn($(sel)));

  /* ---------------- 喂奶弹层 ---------------- */
  const feedDialog = $('#feedDialog');
  const feedForm = $('#feedForm');
  const feedType = $('#feedType');
  const feedAmount = $('#feedAmount');
  let feedAmt = 90;
  let feedEditingId = null;
  function setFeedType(v) {
    if (!feedType) return;
    feedType.value = v;
    $$('#feedSeg button').forEach((b) => b.classList.toggle('on', b.dataset.val === v));
  }
  function refreshFeed() {
    feedAmt = Math.max(10, Math.min(400, feedAmt));
    $('#feedAmountNum').textContent = feedAmt;
    feedAmount.value = feedAmt;
    $$('#feedQuick .pill').forEach((p) => p.classList.toggle('on', Number(p.dataset.amt) === feedAmt));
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

  /* ---------------- 排泄弹层 ---------------- */
  const diaperDialog = $('#diaperDialog');
  const diaperForm = $('#diaperForm');
  let dpEditingId = null;
  let dpSel = { amount: '', consistency: '', color: '' };
  function setDpKind(k) {
    const inp = $('#dpKind');
    if (inp) inp.value = k;
    $$('#dpSeg button').forEach((b) => b.classList.toggle('on', b.dataset.val === k));
    const rows = $('#dpPoopRows');
    if (rows) rows.style.display = k === 'piss' ? 'none' : '';
    const save = $('#dpSave');
    if (save) save.textContent = `${dpEditingId ? '保存修改' : '保存'} · ${k === 'poop' ? '大便' : k === 'piss' ? '小便' : '都有'}`;
  }
  function syncDpPills() {
    [['amount', '#dpAmount'], ['consistency', '#dpConsistency'], ['color', '#dpColor']].forEach(([f, sel]) => {
      const inp = $(sel);
      if (inp) inp.value = dpSel[f] || '';
      $$(`#dpOpts .pill[data-field="${f}"]`).forEach((p) => p.classList.toggle('on', p.dataset.val === dpSel[f]));
    });
  }
  function openDiaperDialog(rec, kindPreset) {
    if (!diaperDialog) return;
    dpEditingId = rec ? Number(rec.id) : null;
    diaperForm.action = rec ? `/records/diaper/${rec.id}` : '/records/diaper';
    $('#diaperDialogTitle').textContent = rec ? '编辑排泄' : '记录排泄';
    dpSel = {
      amount: rec ? (rec.amount || '') : '',
      consistency: rec ? (rec.consistency || '') : '',
      color: rec ? (rec.color || '') : '',
    };
    setDpKind(rec ? rec.dkind : (kindPreset || 'poop'));
    syncDpPills();
    $('#dpNote').value = rec ? (rec.note || '') : '';
    if (tpCtrls.dp) tpCtrls.dp.set(rec ? parseLocal(rec.time) : new Date());
    const del = $('#dpDelBtn');
    if (del) {
      del.hidden = !rec;
      if (rec) del._del = { url: `/records/diaper/${rec.id}/delete`, label: '这条排泄记录' };
    }
    openDialog(diaperDialog);
  }
  if (diaperDialog) {
    $$('#dpSeg button').forEach((b) => b.addEventListener('click', () => setDpKind(b.dataset.val)));
    $$('#dpOpts .pill').forEach((p) => p.addEventListener('click', () => {
      const f = p.dataset.field;
      dpSel[f] = dpSel[f] === p.dataset.val ? '' : p.dataset.val;
      syncDpPills();
    }));
  }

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
      else if (k === 'diaper') openDiaperDialog(null);
      else if (k === 'med') openMedDialog(null);
    }));
  }

  /* ---------------- 记录页：时间线行点击 → 打开对应编辑弹层 ---------------- */
  $$('#timeline [data-kind]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const d = btn.dataset;
      const rec = { id: d.id, note: d.note, by: d.by };
      if (d.kind === 'feed') openFeedDialog(Object.assign(rec, { time: d.time, type: d.type, amount: d.amount }));
      else if (d.kind === 'sleep') openSleepDialog(Object.assign(rec, { start: d.start, end: d.end }));
      else if (d.kind === 'diaper') {
        openDiaperDialog(Object.assign(rec, { time: d.time, dkind: d.dkind, amount: d.amount, consistency: d.consistency, color: d.color }));
      } else if (d.kind === 'med') {
        openMedDialog(Object.assign(rec, { time: d.time, drug: d.drug, dose: d.dose }));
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
      container.innerHTML = datePanelBody({ quick: true, done: false });
      const syncGo = () => {
        const d = histPicker.getDate();
        const sameY = d.getFullYear() === new Date().getFullYear();
        histGo.textContent = `查看 ${sameY ? '' : d.getFullYear() + '年'}${d.getMonth() + 1}月${d.getDate()}日`;
      };
      histPicker = wireDatePanel(container, cur, { onChange: syncGo, minYear: new Date().getFullYear() - 2, maxYear: new Date().getFullYear() });
      syncGo();
      openDialog(viewDateDialog);
    });
    histGo.addEventListener('click', () => {
      if (!histPicker) return;
      location.href = `/?date=${histPicker.getYMD()}`;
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
  ['#ageLine', '#setBirth', '#btnBirth'].forEach((sel) => {
    const el = $(sel);
    if (el) el.addEventListener('click', openBirthdayDialog);
  });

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
    setInterval(tick, 30000);
  }

  /* ---------------- 健康页：生长弹层 ---------------- */
  const growthDialog = $('#growthDialog');
  if (growthDialog) {
    const growthForm = $('#growthForm');
    let growthEditingId = null;
    function openGrowthDialog(rec) {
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
    }
    const btnAdd = $('#btnAddGrowth');
    if (btnAdd) btnAdd.addEventListener('click', () => openGrowthDialog(null));
    $$('#growthList [data-kind="growth"]').forEach((btn) => {
      btn.addEventListener('click', () => openGrowthDialog(Object.assign({ id: btn.dataset.id, note: btn.dataset.note, by: btn.dataset.by }, {
        date: btn.dataset.date, weight: btn.dataset.weight, height: btn.dataset.height, head: btn.dataset.head,
      })));
    });
  }

  /* ---------------- 健康页：疫苗弹层 ---------------- */
  const vaxDialog = $('#vaxDialog');
  if (vaxDialog) {
    const vaxForm = $('#vaxForm');
    function openVaxDialog(d) {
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
    }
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
    });
  }
})();
