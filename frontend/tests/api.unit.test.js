import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const apiSource = readFileSync(new URL("../static/js/api.js", import.meta.url), "utf8");

function response(status, payload) {
  return {
    status,
    ok: status >= 200 && status < 300,
    text: async () => JSON.stringify(payload),
  };
}

function loadApi(fetchImpl) {
  const context = {
    AbortController,
    DOMException,
    FormData,
    JSON,
    Map,
    Promise,
    URL,
    URLSearchParams,
    console,
    document: { cookie: "saturn_csrf=csrf-token" },
    fetch: fetchImpl,
    globalThis: null,
    localStorage: { removeItem() {} },
    setTimeout,
    window: {
      addEventListener() {},
      location: { href: "", origin: "http://testserver" },
      scrollY: 0,
    },
  };
  context.globalThis = context;
  vm.runInNewContext(`${apiSource}\n;globalThis.__API = API;`, context, { filename: "api.js" });
  return context.__API;
}

test("parallel 401 responses share one refresh request", async () => {
  let feedRequests = 0;
  let refreshRequests = 0;
  const api = loadApi(async (url) => {
    if (url === "/api/auth/refresh") {
      refreshRequests += 1;
      return response(200, { user: { id: 1, username: "user" } });
    }
    if (url.startsWith("/api/posts/")) {
      feedRequests += 1;
      if (feedRequests <= 2) return response(401, { error: { message: "expired" } });
      return response(200, { items: [], next_cursor: null });
    }
    throw new Error(`Unexpected URL: ${url}`);
  });

  await Promise.all([api.getFeed(), api.getFeed()]);

  assert.equal(refreshRequests, 1);
  assert.equal(feedRequests, 4);
});

test("search forwards AbortSignal and rejects an aborted request", async () => {
  let receivedSignal = null;
  const api = loadApi((_url, options) => {
    receivedSignal = options.signal;
    return new Promise((_resolve, reject) => {
      options.signal.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
    });
  });
  const controller = new AbortController();
  const pending = api.search("saturn", 5, controller.signal);

  controller.abort();

  await assert.rejects(pending, (error) => error.name === "AbortError");
  assert.equal(receivedSignal, controller.signal);
});

test("account deletion confirms the password and clears cached identity", async () => {
  let requestOptions = null;
  const api = loadApi(async (url, options) => {
    assert.equal(url, "/api/auth/me/deletion");
    requestOptions = options;
    return response(204, null);
  });
  api.setUser({ id: 1, username: "user" });

  await api.deleteAccount("correct horse battery staple");

  assert.equal(requestOptions.method, "POST");
  assert.deepEqual(JSON.parse(requestOptions.body), { password: "correct horse battery staple" });
  assert.equal(api.getUser(), null);
});

test("room tasks and editor discussion send explicit structured payloads", async () => {
  const calls = [];
  const api = loadApi(async (url, options) => {
    calls.push({ url, options });
    return response(200, {});
  });

  await api.createRoomTasks(7, [{ title: "Проверить релиз", description: "", priority: "high" }]);
  await api.promptAI(3, "Разбери идею", 4, "discuss");

  assert.equal(calls[0].url, "/api/chat/rooms/7/tasks");
  assert.deepEqual(JSON.parse(calls[0].options.body), {
    tasks: [{ title: "Проверить релиз", description: "", priority: "high" }],
  });
  assert.equal(calls[1].url, "/api/collab/sessions/3/prompt");
  assert.deepEqual(JSON.parse(calls[1].options.body), {
    prompt: "Разбери идею",
    base_revision: 4,
    mode: "discuss",
  });
});
