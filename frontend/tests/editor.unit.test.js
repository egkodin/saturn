import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const editorSource = readFileSync(new URL("../static/js/pages/pages-editor.js", import.meta.url), "utf8");
const editorHtml = readFileSync(new URL("../pages/editor.html", import.meta.url), "utf8");

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

test("editor save queue serializes snapshots and advances revisions", async () => {
  const start = editorSource.indexOf("function enqueueSave()");
  const end = editorSource.indexOf("\nfunction scheduleSave()", start);
  assert.ok(start >= 0 && end > start, "enqueueSave implementation must remain discoverable");
  const enqueueSaveSource = editorSource.slice(start, end);

  const fields = {
    "editor-title": { value: "Title A" },
    "editor-content": { value: "Content A" },
  };
  const gates = [deferred(), deferred()];
  const calls = [];
  let active = 0;
  let maxActive = 0;
  const context = {
    API: {
      async updateSession(sessionId, payload) {
        const index = calls.length;
        calls.push({ sessionId, payload });
        active += 1;
        maxActive = Math.max(maxActive, active);
        await gates[index].promise;
        active -= 1;
        return { id: sessionId, revision: payload.base_revision + 1 };
      },
    },
    Promise,
    document: { getElementById: (id) => fields[id] },
    loadSessions: async () => {},
    loadVersions: async () => {},
    setSaveStatus() {},
    toast() {},
    updateContrib() {},
  };
  context.globalThis = context;
  vm.runInNewContext(`
    let currentSession = { id: 7, revision: 1 };
    let dirty = true;
    let isStreaming = false;
    let savePromise = Promise.resolve();
    ${enqueueSaveSource}
    globalThis.enqueue = enqueueSave;
    globalThis.markDirty = () => { dirty = true; };
    globalThis.session = () => currentSession;
  `, context, { filename: "pages-editor.js" });

  const first = context.enqueue();
  await new Promise(setImmediate);
  fields["editor-title"].value = "Title B";
  fields["editor-content"].value = "Content B";
  context.markDirty();
  const second = context.enqueue();

  assert.equal(calls.length, 1);
  gates[0].resolve();
  await first;
  await new Promise(setImmediate);

  assert.equal(calls.length, 2);
  assert.equal(calls[1].payload.title, "Title B");
  assert.equal(calls[1].payload.content, "Content B");
  assert.equal(calls[1].payload.base_revision, 2);
  gates[1].resolve();
  await second;

  assert.equal(maxActive, 1);
  assert.equal(context.session().revision, 3);
});

test("editor exposes the complete restrained rewrite toolkit and embedded team chat", () => {
  for (const label of [
    "Убрать воду",
    "Сделать короче",
    "Сделать понятнее",
    "Более разговорно",
    "Убрать пафос",
    "Сохранить стиль",
    "Не менять смысл",
    "Улучшить структуру",
  ]) {
    assert.match(editorHtml, new RegExp(`>${label}<`));
  }
  assert.match(editorHtml, /id="editor-team-panel"/);
  assert.match(editorHtml, /data-editor-start="discuss"/);
  assert.match(editorSource, /API\.promptAI\(currentSession\.id, prompt, baseRevision, mode\)/);
});
