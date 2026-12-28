(function () {
  "use strict";
  var PROJ = document.body.dataset.project || "notes";
  var PAGE = document.body.dataset.page || "page";
  if (PAGE === "index") return;

  var MK = "mtsn-marks-page:" + PROJ + ":" + PAGE;      // 每页一份,由页面主脚本维护
  var dock = document.getElementById("recordFileDock");
  var button = document.getElementById("recordFileBtn");
  var status = document.getElementById("recordFileStatus");
  if (!dock || !button || !status) return;

  var handle = null, connected = false, handlePersistent = true, fileName = "";
  var writeQueue = Promise.resolve(), changeTimer = 0, dockTimer = 0;
  var pendingEvents = [], pendingNotes = {}, observed = clone(readMarks());

  function clone(value) {
    try { return JSON.parse(JSON.stringify(value || {})); } catch (e) { return {}; }
  }
  function readMarks() {
    try { return JSON.parse(localStorage.getItem(MK)) || {}; } catch (e) { return {}; }
  }
  function elementFor(key) {
    var found = null;
    document.querySelectorAll("[data-mk]").forEach(function (e) { if (!found && e.dataset.mk === key) found = e; });
    return found;
  }
  function sectionOf(e) { var s = e && e.closest("section.block"); return s ? s.id : ""; }
  function sectionTitle(e) {
    var s = e && e.closest("section.block"); if (!s) return "";
    var h = s.querySelector("details.sec > summary .sec-head > span") || s.querySelector(".co-head") || s.querySelector("h2, h3");
    return h ? (h.textContent || "").trim() : s.id;
  }
  function snippet(text) {
    text = (text || "").replace(/\s+/g, " ").trim();
    return text.length > 42 ? text.slice(0, 42) + "…" : text;
  }
  function blockType(e) {
    if (!e) return "unknown";
    if (e.matches(".math-block")) return "formula";
    if (e.matches(".table-wrap")) return "table";
    if (e.matches("figure")) return "figure";
    if (e.matches(".callout")) return "callout";
    if (e.matches("blockquote")) return "quote";
    if (e.matches(".quiz > details")) return "quiz";
    if (e.matches("li")) return "list_item";
    if (e.matches("dl.glossary > div")) return "glossary";
    if (e.matches("h4")) return "subheading";
    return "paragraph";
  }
  function sourceRefs(e) {
    var refs = [], seen = {}, text = (e && e.textContent) || "", match, re = /〔([^〕]+)〕/g;
    while ((match = re.exec(text))) if (!seen[match[1]]) { seen[match[1]] = 1; refs.push(match[1]); }
    return refs;
  }
  function eventFor(action, key, note) {
    var e = key ? elementFor(key) : null, out = { action: action };
    if (key) {
      out.block_key = key; out.section_id = sectionOf(e); out.section_title = sectionTitle(e);
      out.block_type = blockType(e); out.snippet = snippet((e && e.textContent) || ""); out.source_refs = sourceRefs(e);
    }
    if (typeof note === "string" && note.trim()) out.note = note.trim();
    return out;
  }
  function noteOf(marks, key) { return (((marks || {})[key] || {}).n || "").trim(); }
  function highlightsOf(marks, key, field) {
    var h = ((marks || {})[key] || {})[field || "h"]; return Array.isArray(h) ? h : [];
  }
  function highlightEvent(action, key, field, h) {
    var out = eventFor(action, key);
    out.surface = field === "nh" ? "note" : "content";
    out.highlight_id = h.id; out.color = h.color; out.quote = h.quote;
    out.start = h.start; out.end = h.end;
    if (h.anchor_version) out.anchor_version = h.anchor_version;
    return out;
  }

  function updateMemoLabels() {
    document.querySelectorAll(".memo .mh2 span").forEach(function (e) {
      e.textContent = connected ? "自动同步到记录文件" : "自动保存在本机";
    });
  }
  function setStatus(text, kind) {
    status.textContent = text;
    status.className = "record-file-status" + (kind ? " " + kind : "");
    dock.classList.remove("state-ok", "state-saving", "state-err");
    if (kind) dock.classList.add("state-" + kind);
    clearTimeout(dockTimer);
    if (kind === "ok" && connected) {
      dockTimer = setTimeout(function () { dock.classList.add("compact"); }, 1800);
    } else if (kind === "err" || !connected) dock.classList.remove("compact");
  }

  function captureChanges() {
    var next = clone(readMarks()), keys = {}, urgent = false;
    Object.keys(observed).forEach(function (key) { keys[key] = 1; });
    Object.keys(next).forEach(function (key) { keys[key] = 1; });
    if (!connected) { observed = next; return; }
    Object.keys(keys).forEach(function (key) {
      var oldC = !!((observed[key] || {}).c), newC = !!((next[key] || {}).c);
      if (oldC !== newC) { pendingEvents.push(eventFor(newC ? "confusion_marked" : "confusion_resolved", key)); urgent = true; }
      var oldN = noteOf(observed, key), newN = noteOf(next, key);
      if (oldN !== newN) {
        if (!pendingNotes[key]) pendingNotes[key] = { start: oldN, end: newN };
        else pendingNotes[key].end = newN;
        if (pendingNotes[key].start === pendingNotes[key].end) delete pendingNotes[key];
      }
      ["h", "nh"].forEach(function (field) {
        var oldH = highlightsOf(observed, key, field), newH = highlightsOf(next, key, field), oldBy = {}, newBy = {};
        oldH.forEach(function (h) { oldBy[h.id] = h; }); newH.forEach(function (h) { newBy[h.id] = h; });
        Object.keys(newBy).forEach(function (id) {
          if (!oldBy[id]) { pendingEvents.push(highlightEvent("highlight_added", key, field, newBy[id])); urgent = true; }
        });
        Object.keys(oldBy).forEach(function (id) {
          if (!newBy[id]) { pendingEvents.push(highlightEvent("highlight_removed", key, field, oldBy[id])); urgent = true; }
        });
      });
    });
    observed = next;
    clearTimeout(changeTimer);
    if (urgent) flushChanges(); else changeTimer = setTimeout(flushChanges, 650);
  }
  function flushChanges() {
    clearTimeout(changeTimer); changeTimer = 0;
    if (!connected) return;
    var events = pendingEvents.splice(0);
    Object.keys(pendingNotes).forEach(function (key) {
      var change = pendingNotes[key];
      var action = !change.start && change.end ? "note_created" : change.start && !change.end ? "note_deleted" : "note_updated";
      events.push(eventFor(action, key, change.end));
    });
    pendingNotes = {};
    if (events.length) writeFile(events);
  }
  function snapshot(now, oldBlocks) {
    var marks = readMarks(), out = {};
    Object.keys(marks).forEach(function (key) {
      var r = marks[key] || {}, e = elementFor(key), note = (r.n || "").trim();
      var highlights = highlightsOf(marks, key, "h"), noteHighlights = highlightsOf(marks, key, "nh");
      if (!e || (!r.c && !note && !highlights.length && !noteHighlights.length)) return;
      var block = { section_id: sectionOf(e), section_title: sectionTitle(e), block_type: blockType(e),
        snippet: snippet(e.textContent), source_refs: sourceRefs(e), confused: !!r.c, note: note,
        highlights: highlights.map(function (h) {
          return { id: h.id, color: h.color, quote: h.quote, start: h.start, end: h.end, created_at: h.created_at || "" };
        }),
        note_highlights: noteHighlights.map(function (h) {
          return { id: h.id, color: h.color, quote: h.quote, start: h.start, end: h.end,
            created_at: h.created_at || "", anchor_version: h.anchor_version || "visible-v1" };
        }) };
      var old = (oldBlocks || {})[key], same = old && old.confused === block.confused && old.note === block.note &&
        old.snippet === block.snippet && JSON.stringify(old.highlights || []) === JSON.stringify(block.highlights) &&
        JSON.stringify(old.note_highlights || []) === JSON.stringify(block.note_highlights);
      block.first_seen_at = old && old.first_seen_at || now;
      block.updated_at = same && old.updated_at || now;
      out[key] = block;
    });
    return out;
  }
  function emptyRecord(now) {
    return { schema: 1, project: PROJ, created_at: now, updated_at: now, pages: {}, events: [] };
  }
  function parseRecord(text, now) {
    var data = text.trim() ? JSON.parse(text) : emptyRecord(now);
    if (!data || Array.isArray(data) || typeof data !== "object") throw new Error("记录文件必须是 JSON 对象");
    if (data.project && data.project !== PROJ) throw new Error("该文件属于另一个学习项目");
    data.schema = data.schema || 1; data.project = PROJ; data.created_at = data.created_at || now;
    data.pages = data.pages && typeof data.pages === "object" ? data.pages : {};
    data.events = Array.isArray(data.events) ? data.events : [];
    return data;
  }
  function validateHandle(candidate) {
    return candidate.getFile().then(function (file) { return file.text(); })
      .then(function (text) { return parseRecord(text, new Date().toISOString()); });
  }
  function pageAliases() {
    return (document.body.dataset.pageRestoreAliases || "").split(",")
      .map(function (name) { return name.trim(); }).filter(function (name) { return name && name !== PAGE; });
  }
  function restoreHighlights(data) {
    if (!window.mtsnRestorePageHighlights) return 0;
    var snapshots = [], marks = readMarks();
    /* 同页快照只在本地桶为空时回灌；别把用户刚清掉的本地标记又复活。 */
    var lost = {}; try { lost = (JSON.parse(localStorage.getItem("mtsn-marks-lost:" + PROJ)) || {})[PAGE] || {}; } catch (e) {}
    /* 本地桶空、但有旧标记:是原文改了,不是换了浏览器;回灌会把旧荧光贴到不相干的段落 */
    if (!Object.keys(marks).length && !Object.keys(lost).length && data.pages[PAGE]) snapshots.push(data.pages[PAGE]);
    pageAliases().forEach(function (alias) { if (data.pages[alias]) snapshots.push(data.pages[alias]); });
    return window.mtsnRestorePageHighlights(snapshots);
  }
  function doWrite(events) {
    var now = new Date().toISOString();
    setStatus("正在保存…", "saving");
    return handle.getFile().then(function (file) { return file.text(); }).then(function (text) {
      var data = parseRecord(text, now), oldPage = data.pages[PAGE] || {};
      data.pages[PAGE] = { title: document.title, source_url: location.href.split("#")[0], synced_at: now,
        blocks: snapshot(now, oldPage.blocks || {}) };
      /* 原文改过、对不上位置的旧标记不在 blocks 里,单独带上,别从记录文件里消失 */
      try { var lost = (JSON.parse(localStorage.getItem("mtsn-marks-lost:" + PROJ)) || {})[PAGE]; if (lost) data.pages[PAGE].lost_marks = lost; } catch (e) {}
      (events || []).forEach(function (event) {
        event.id = window.crypto && crypto.randomUUID ? crypto.randomUUID() : now + "-" + Math.random().toString(36).slice(2);
        event.at = now; event.page = PAGE; event.title = document.title; data.events.push(event);
      });
      data.updated_at = now;
      return handle.createWritable().then(function (writer) {
        return writer.write(JSON.stringify(data, null, 2) + "\n").then(function () { return writer.close(); });
      });
    }).then(function () {
      setStatus("已保存 " + new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }) +
        (fileName ? " · " + fileName : "") + (handlePersistent ? "" : " · 关闭页面后需重连"), "ok");
      button.blur();
    });
  }
  function writeFile(events) {
    if (!connected || !handle) return Promise.resolve();
    writeQueue = writeQueue.then(function () {
      var task = function () { return doWrite(events); };
      return navigator.locks ? navigator.locks.request("mtsn-learning-record:" + PROJ, task) : task();
    }).catch(function (err) {
      connected = false; button.textContent = "恢复学习记录文件"; button.dataset.restore = "1";
      updateMemoLabels(); setStatus("保存失败：" + (err && err.message || err), "err");
    });
    return writeQueue;
  }

  function openHandleDB() {
    return new Promise(function (resolve, reject) {
      var request = indexedDB.open("mtsn-learning-files", 1);
      request.onupgradeneeded = function () { if (!request.result.objectStoreNames.contains("handles")) request.result.createObjectStore("handles"); };
      request.onsuccess = function () { resolve(request.result); }; request.onerror = function () { reject(request.error); };
    });
  }
  function storedHandle(get, value) {
    return openHandleDB().then(function (db) { return new Promise(function (resolve, reject) {
      var tx = db.transaction("handles", get ? "readonly" : "readwrite"), store = tx.objectStore("handles"), result;
      var request = get ? store.get(PROJ) : store.put(value, PROJ);
      request.onsuccess = function () { result = request.result; };
      tx.oncomplete = function () { db.close(); resolve(result); };
      tx.onerror = tx.onabort = function () { var err = tx.error || request.error; db.close(); reject(err); };
    }); });
  }
  function permissionFor(candidate, ask) {
    if (!candidate.queryPermission) return Promise.resolve("granted");
    return candidate.queryPermission({ mode: "readwrite" }).then(function (permission) {
      return permission === "granted" || !ask ? permission : candidate.requestPermission({ mode: "readwrite" });
    });
  }
  function connect(candidate, ask) {
    return permissionFor(candidate, ask).then(function (permission) {
      if (permission !== "granted") throw new Error("需要允许读写这个记录文件");
      return validateHandle(candidate);
    }).then(function (data) {
      var restored = restoreHighlights(data);
      handle = candidate; connected = true; handlePersistent = true; fileName = candidate.name || "";
      pendingEvents = []; pendingNotes = {}; observed = clone(readMarks());
      button.textContent = "更换学习记录文件"; button.dataset.restore = ""; updateMemoLabels();
      return storedHandle(false, candidate).catch(function () { handlePersistent = false; }).then(function () {
        return writeFile([eventFor(restored ? "page_snapshot_restored" : "page_snapshot_synced")]);
      });
    });
  }

  window.addEventListener("mtsn:marks-changed", captureChanges);
  document.addEventListener("focusout", function (event) {
    if (event.target && event.target.matches && event.target.matches(".memo textarea")) flushChanges();
  });
  new MutationObserver(function (changes) {
    if (!connected) return;
    var addedMemo = changes.some(function (change) {
      return [].slice.call(change.addedNodes || []).some(function (node) {
        return node.nodeType === 1 && (node.matches(".memo") || node.querySelector(".memo"));
      });
    });
    if (addedMemo) updateMemoLabels();
  }).observe(document.body, { childList: true, subtree: true });

  if (!("showSaveFilePicker" in window)) {
    button.disabled = true; setStatus("当前浏览器不支持文件自动保存", "err"); return;
  }
  button.addEventListener("click", function () {
    if (handle && button.dataset.restore === "1") {
      connect(handle, true).catch(function (err) { setStatus(err.message || String(err), "err"); }); return;
    }
    window.showSaveFilePicker({ suggestedName: "learning-records.json",
      types: [{ description: "学习记录 JSON", accept: { "application/json": [".json"] } }] })
      .then(function (candidate) { return connect(candidate, true); })
      .catch(function (err) { if (err && err.name !== "AbortError") setStatus(err.message || String(err), "err"); });
  });
  storedHandle(true).then(function (candidate) {
    if (!candidate) return;
    handle = candidate; connected = false; fileName = candidate.name || ""; updateMemoLabels();
    return permissionFor(candidate, false).then(function (permission) {
      if (permission === "granted") return connect(candidate, false);
      button.textContent = "恢复学习记录文件"; button.dataset.restore = "1"; setStatus("点击恢复文件权限", "");
    });
  }).catch(function (err) {
    if (handle) { connected = false; setStatus("恢复失败：" + (err && err.message || err), "err"); }
  });
})();
