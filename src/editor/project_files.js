/* Incremental root-source changes. The bundle supplies only its file-store hook;
 * unchanged records, Monaco models, undo stacks and DOM tabs remain owned there.
 */
(() => {
  'use strict';
  let pending = Promise.resolve();
  let project = '';
  let revision = 0;
  const renderer = new URLSearchParams(window.location.search).get('renderer') || '';

  window.invalidateProjectFileOperations = (generation, root, expectedRenderer = renderer) => {
    if (expectedRenderer !== renderer) return false;
    window.__mcuProjectFilesGeneration = generation;
    project = root || '';
    revision = 0;
    return true;
  };

  function tabFor(store, file) {
    return document.getElementById(store.tabId(file.path));
  }

  function mapTab(store, file) {
    const tab = tabFor(store, file);
    if (!tab) throw new Error('The changed file has no source tab.');
    tab._filePath = file.path;
    tab.setAttribute('data-file-path', file.path);
    tab.setAttribute('draggable', 'true');
    return tab;
  }

  function addSourceTab(store, path, content) {
    const name = path.replaceAll('\\', '/').split('/').pop();
    const model = monaco.editor.createModel(content, 'plaintext');
    window.configureProjectModelLanguage(model, name);
    const file = {name, path, model, isDirty:false};
    model.onDidChangeContent(() => {
      if (!file.isDirty) {
        file.isDirty = true;
        store.refresh(file);
        window.pywebview?.api?.mark_modified(file.path, true);
      }
    });
    store.add(file);
    mapTab(store, file);
    return file;
  }

  async function apply(change) {
    const store = window.__mcuProjectFileStore;
    const api = window.pywebview?.api;
    const editor = window.editorInstance;
    if (!store || !api || !editor || !change?.file) return false;
    const key = window.projectPathKey;
    const current = () => change.renderer === renderer &&
      change.generation === (window.__mcuProjectFilesGeneration || 0) &&
      (!project || key(project) === key(change.path));
    // Native replies and queued events may finish after a same-page project
    // switch. A discarded event succeeds silently without touching its successor.
    if (!current() || change.revision <= revision) return true;
    await window.waitForProjectLoad?.();
    if (!current()) return true;
    const root = await api.get_project_dir();
    await window.waitForProjectLoad?.();
    if (!current() || key(root) !== key(change.path)) return true;
    project = change.path;
    const files = store.list();
    const target = files.find(file => key(file.path) === key(change.file));
    const original = files.find(file => key(file.path) === key(change.old_file));

    if (change.operation === 'add') {
      // A renderer may have completed its initial load after the disk change.
      if (!target) {
        const reply = typeof change.content === 'string'
          ? {success:true, content:change.content} : await api.read_file(change.file);
        await window.waitForProjectLoad?.();
        if (!current()) return true;
        if (typeof change.content !== 'string') {
          const rootAfterRead = await api.get_project_dir();
          if (!current() || key(rootAfterRead) !== key(change.path)) return true;
        }
        if (reply?.success !== true || typeof reply.content !== 'string') return false;
        const file = addSourceTab(store, change.file, reply.content);
        if (!store.active() || change.activate === true) store.activate(file);
      } else if (change.activate === true) {
        store.activate(target);
      }
    } else if (change.operation === 'change') {
      // Saved in MCU Simulator. Undo steps, cursor and scroll position stay.
      if (!target || target.isDirty) return false;
      const model = target.model;
      const old = model.getValue();
      const text = change.content.replace(/\r\n/g, '\n').replaceAll('\n', model.getEOL());
      if (old !== text) {
        // Replace only what differs, so a cursor outside it does not move.
        let start = 0, oldEnd = old.length, textEnd = text.length;
        while (start < oldEnd && start < textEnd && old[start] === text[start]) start++;
        while (oldEnd > start && textEnd > start && old[oldEnd - 1] === text[textEnd - 1]) { oldEnd--; textEnd--; }
        const range = monaco.Range.fromPositions(model.getPositionAt(start), model.getPositionAt(oldEnd));
        window._applyingAiReviewModelUpdate = true;  // no recovery copy: this text is on the disk
        try {
          model.pushStackElement();
          model.pushEditOperations([], [{range, text: text.slice(start, textEnd)}], () => null);
          model.pushStackElement();
        } finally {
          window._applyingAiReviewModelUpdate = false;
        }
        target.isDirty = false;
        store.refresh(target);
        await api.mark_modified?.(target.path, false);
        if (!current()) return true;
      }
    } else if (change.operation === 'rename') {
      if (original && original !== target) {
        if (original.isDirty) return false;
        const tab = tabFor(store, original);
        if (!tab) return false;
        if (target) {
          // Initial project loading can already contain the final name while
          // the queued Add still refers to the earlier name. Keep that loaded
          // model instead of materializing a second tab for the same path.
          const active = store.active() === original;
          tab.remove();
          store.remove(original);
          if (active) store.activate(target);
          original.model.dispose();
        } else {
          original.path = change.file;
          original.name = change.file.replaceAll('\\', '/').split('/').pop();
          window.configureProjectModelLanguage(original.model, original.name);
          tab.id = store.tabId(original.path);
          tab.querySelector('span:first-child').textContent = original.name;
          mapTab(store, original);
        }
      } else if (!target) {
        return false;
      }
    } else if (change.operation === 'delete') {
      if (target) {
        if (target.isDirty) return false;
        const tab = tabFor(store, target);
        const tabs = Array.from(document.querySelectorAll('#tab-bar .tab'));
        const index = tabs.indexOf(tab);
        const nextTab = tabs[index + 1] || tabs[index - 1];
        const next = files.find(file => tabFor(store, file) === nextTab);
        const active = store.active() === target;
        tab?.remove();
        store.remove(target);
        if (active) {
          if (next) store.activate(next);
          else editor.setModel(null);
        }
        target.model.dispose();
      }
    } else {
      return false;
    }

    // Consumers such as cross-file symbols see the new root immediately; the
    // existing tab mapper also refreshes its authoritative metadata snapshot.
    // Invalidate earlier listings before publishing or awaiting persistence:
    // their replies may still arrive within this same project generation.
    window.__mcuProjectFileListRevision = (window.__mcuProjectFileListRevision || 0) + 1;
    window.projectFileList = store.list().filter(file => !file.preview).map(file => ({name:file.name, path:file.path}));
    const paths = Array.from(document.querySelectorAll('#tab-bar .tab:not([data-preview])'), tab => tab._filePath)
      .filter(Boolean);
    if (api.save_project_tab_order) {
      await api.save_project_tab_order(renderer, change.path, paths);
    }
    if (!current()) return true;
    if (window.syncTabPaths) await window.syncTabPaths();
    if (!current()) return true;
    revision = change.revision;
    window.syncModelLanguageForActiveTab?.();
    return true;
  }

  window.reconcileProjectFiles = change => {
    const operation = pending.then(() => apply(change));
    pending = operation.catch(() => false);
    return operation;
  };

  async function promote(change) {
    const store = window.__mcuProjectFileStore;
    const api = window.pywebview?.api;
    const key = window.projectPathKey;
    const mapping = change?.path_mapping;
    const current = () => change.renderer === renderer &&
      change.generation === (window.__mcuProjectFilesGeneration || 0) &&
      key(project) === key(change.path);
    if (!store || !api || !mapping || !current()) return false;
    await window.waitForProjectLoad?.();
    if (!current()) return false;
    const root = await api.get_project_dir();
    if (!current() || key(root) !== key(change.path)) return false;
    const paths = new Map(Object.entries(mapping).map(([oldPath, newPath]) => [key(oldPath), newPath]));
    const destinations = new Set(Array.from(paths.values(), key));
    if (!paths.size || destinations.size !== paths.size) return false;
    const files = store.list().filter(file => !file.preview);
    const moves = files.map(file => ({file, tab:tabFor(store, file), oldPath:file.path,
      newPath:paths.get(key(file.path)) || (destinations.has(key(file.path)) ? file.path : '')}));
    // Validate the whole loaded set before changing any path. An incomplete
    // acknowledgement must never strand a mixture of cache and saved tabs.
    if (moves.some(move => !move.newPath || !move.tab || move.file.model.isDisposed())) return false;
    const loadedPaths = new Set(moves.map(move => key(move.newPath)));
    if (loadedPaths.size !== moves.length) return false;
    // A saved project can contain a source that had not opened as a Ghost tab.
    // Read it from the saved folder before acknowledging the complete handoff.
    const missing = [];
    for (const path of paths.values()) {
      if (loadedPaths.has(key(path))) continue;
      const reply = await api.read_file(path);
      if (!current() || reply?.success !== true || typeof reply.content !== 'string') return false;
      missing.push({path, content:reply.content});
    }
    const openFiles = new Set(store.list().filter(file => !file.preview));
    if (openFiles.size !== files.length || files.some(file => !openFiles.has(file) || file.model.isDisposed())) return false;
    window.closeAllSourcePreviews?.();
    const published = window.lastKnownFileContents;
    for (const {file, tab, oldPath, newPath} of moves) {
      file.path = newPath;
      file.name = newPath.replaceAll('\\', '/').split('/').pop();
      tab.id = store.tabId(newPath);
      tab.querySelector('span:first-child').textContent = file.name;
      mapTab(store, file);
      store.refresh(file);
      if (published && Object.hasOwn(published, key(oldPath))) {
        published[key(newPath)] = published[key(oldPath)];
        if (key(oldPath) !== key(newPath)) delete published[key(oldPath)];
      }
    }
    for (const {path, content} of missing) files.push(addSourceTab(store, path, content));
    if (!store.active()) {
      const selected = files.find(file => key(file.path) === key(change.active_file));
      store.activate(selected || files[0]);
    }
    window.__mcuProjectFileListRevision = (window.__mcuProjectFileListRevision || 0) + 1;
    window.projectFileList = files.map(file => ({name:file.name, path:file.path}));
    // A user edit can arrive between the disk flush and the relocation reply.
    // Re-publish its current bytes under the saved path without replacing any
    // Monaco model, clearing a dirty flag or touching its undo/selection state.
    for (const file of files) {
      if (!file.isDirty) continue;
      if (api.update_editor_buffer) await api.update_editor_buffer(file.path, file.model.getValue());
      else {
        await api.mark_modified?.(file.path, true);
        await api.snapshot_buffer?.(file.path, file.model.getValue());
      }
      if (!current()) return false;
    }
    const active = store.active();
    if (active) await api.set_active_file?.(active.path);
    const order = Array.from(document.querySelectorAll('#tab-bar .tab'), tab => tab._filePath).filter(Boolean);
    if (api.save_project_tab_order && (await api.save_project_tab_order(renderer, change.path, order)) === false) return false;
    if (!current()) return false;
    if (window.syncTabPaths) await window.syncTabPaths();
    if (!current()) return false;
    revision = 0;
    window.syncModelLanguageForActiveTab?.();
    return true;
  }

  window.promoteGhostProject = change => {
    const operation = pending.then(() => promote(change));
    pending = operation.catch(() => false);
    return operation;
  };
})();
