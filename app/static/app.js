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
  // 服务端 flash 消息 → toast
  const flashHolder = $('#flashHolder');
  if (flashHolder && flashHolder.dataset.msg) {
    showToast(flashHolder.dataset.msg, { duration: 4500 });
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
    if (themeMeta) themeMeta.setAttribute('content', dark ? '#13110E' : '#F6F0E6');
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
  $$('dialog.sheet').forEach((dlg) => {
    $$('[data-close]', dlg).forEach((b) => b.addEventListener('click', () => closeDialog(dlg)));
    dlg.addEventListener('click', (e) => {
      if (e.target !== dlg) return;
      const r = dlg.getBoundingClientRect();
      if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) closeDialog(dlg);
    });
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
  const itNote = $('#itNote');

  function openNewListDialog() {
    if (!newListDialog) return;
    const name = $('#nlName', newListDialog);
    if (name) name.value = '';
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
      itQty.value = '';
      itNote.value = '';
      if (itemDeleteBtn) itemDeleteBtn.hidden = true;
      openDialog(itemDialog);
      setTimeout(() => itTitle.focus(), 60);
    }

    function openEditItem(li) {
      itemForm.action = `/items/${li.dataset.id}`;
      itemDialogTitle.textContent = '编辑条目';
      itemSaveBtn.textContent = '保存修改';
      itTitle.value = li.dataset.title || '';
      itQty.value = li.dataset.qty || '';
      itNote.value = li.dataset.note || '';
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
      const note = li.dataset.note || '';
      let text = '';
      if (checked) {
        text = `${by} · ${whenText} 勾选${note ? ' · ' + note : ''}`;
      } else if (note) {
        text = note;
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
        // 未勾选在前、已勾选沉底
        if (data.checked) {
          todoList.append(li);
        } else {
          const firstDone = todoList.querySelector('.todo.done');
          todoList.insertBefore(li, firstDone);
        }
        updateProgress(data.done, data.total);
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

  /* ---------------- PWA：注册 Service Worker ---------------- */
  if ('serviceWorker' in navigator) {
    window.addEventListener('load', () => {
      navigator.serviceWorker.register('/sw.js').catch(() => { /* 非 HTTPS 或文件协议忽略 */ });
    });
  }
})();
