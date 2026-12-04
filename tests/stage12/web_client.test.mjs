import assert from "node:assert/strict";
import test from "node:test";

import {
  ALLOWED_PROGRESS_STATUSES,
  DEFAULT_MAX_QUERY_CHARS,
  DEFAULT_MAX_REQUEST_BYTES,
  buildQueryPayload,
  classifyRuntimeState,
  createDemoController,
  createInvocationStreamValidator,
  formatSourceAnchorParts,
  parseApiErrorPayload,
  parseSseStream,
  renderCitationsInto,
  renderMarkdownInto,
  validateWebUrl,
} from "../../src/atlasrag/server/web/app.js";

function streamFromChunks(chunks) {
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(
          chunk instanceof Uint8Array ? chunk : new TextEncoder().encode(chunk)
        );
      }
      controller.close();
    },
  });
}

function makeFakeDoc() {
  class FakeNode {
    constructor(nodeType, tagName = null) {
      this.nodeType = nodeType;
      this.tagName = tagName;
      this.children = [];
      this.attributes = {};
      this.className = "";
      this.id = "";
      this.hidden = false;
      this.disabled = false;
      this.value = "";
      this.listeners = {};
      this._text = "";
    }
    appendChild(child) {
      this.children.push(child);
      return child;
    }
    removeChild(child) {
      this.children = this.children.filter((c) => c !== child);
    }
    get firstElementChild() {
      return this.children[0] ?? null;
    }
    setAttribute(k, v) {
      this.attributes[k] = String(v);
    }
    getAttribute(k) {
      return this.attributes[k] ?? null;
    }
    addEventListener(name, fn) {
      this.listeners[name] = this.listeners[name] || [];
      this.listeners[name].push(fn);
    }
    set textContent(val) {
      this._text = String(val ?? "");
      this.children = [];
    }
    get textContent() {
      if (this.children.length === 0) {
        return this._text;
      }
      return this.children.map((c) => c.textContent).join("");
    }
    set innerHTML(_val) {
      throw new Error("innerHTML must never be used");
    }
    set outerHTML(_val) {
      throw new Error("outerHTML must never be used");
    }
  }

  return {
    visibilityState: "visible",
    createElement(tag) {
      return new FakeNode("element", tag.toUpperCase());
    },
    createTextNode(text) {
      const node = new FakeNode("text");
      node._text = String(text);
      return node;
    },
    getElementById() {
      return null;
    },
    querySelectorAll() {
      return [];
    },
    addEventListener() {},
  };
}

function collectNodes(root, predicate, out = []) {
  if (predicate(root)) {
    out.push(root);
  }
  for (const child of root.children || []) {
    collectNodes(child, predicate, out);
  }
  return out;
}

test("buildQueryPayload preserves verbatim query and optional QueryFilters", () => {
  const rawQuery = "  line1\nline2  ";
  const built = buildQueryPayload("web_abc", rawQuery, {
    file_name: "01_helios.md",
    source_type: "md",
    sheet_name: "   ",
  });
  assert.deepEqual(built.payload, {
    session_id: "web_abc",
    query: rawQuery,
    filters: {
      file_name: "01_helios.md",
      source_type: "MD",
    },
  });

  const noFilters = buildQueryPayload("web_abc", "hello", {
    file_name: "",
    source_type: "",
    sheet_name: "",
  });
  assert.deepEqual(noFilters.payload, {
    session_id: "web_abc",
    query: "hello",
  });

  assert.throws(() => buildQueryPayload("web_abc", "   \n\t  "), /non-empty/);
  assert.throws(
    () => buildQueryPayload("web_abc", "x".repeat(DEFAULT_MAX_QUERY_CHARS + 1)),
    /characters/
  );
  assert.throws(
    () =>
      buildQueryPayload("web_abc", "中".repeat(3000), null, {
        maxQueryChars: 10000,
        maxRequestBytes: 4000,
      }),
    /UTF-8 bytes/
  );
  assert.throws(
    () => buildQueryPayload("web_abc", "q", { source_type: "EXE" }),
    /source_type/
  );
  assert.ok(DEFAULT_MAX_REQUEST_BYTES === 65536);
});

test("validateWebUrl allows clean http/https and blocks unsafe schemes/userinfo", () => {
  assert.equal(validateWebUrl("https://example.com/a?x=1"), "https://example.com/a?x=1");
  assert.equal(validateWebUrl("http://localhost:8080/doc"), "http://localhost:8080/doc");
  assert.equal(validateWebUrl("javascript:alert(1)"), null);
  assert.equal(validateWebUrl("data:text/html,<script>alert(1)</script>"), null);
  assert.equal(validateWebUrl("file:///etc/passwd"), null);
  assert.equal(validateWebUrl("vbscript:msgbox(1)"), null);
  assert.equal(validateWebUrl("https://user:pass@example.com/"), null);
  assert.equal(validateWebUrl("not a url"), null);
});

test("parseSseStream handles split UTF-8, split CRLF, multi-events, heartbeats, unknown fields, and cleanup", async () => {
  const utf8Msg = new TextEncoder().encode("你好🚀");
  // Split multi-byte UTF-8 sequence and CRLF across arbitrary chunks.
  const part1 = new TextEncoder().encode("event: accepted\r\ndata: {\"trace_id\":\"t1\",\"session_id\":\"web_1\"}\r");
  const part2 = new Uint8Array([
    ...new TextEncoder().encode("\n\r\n: heartbeat\n\nid: 7\nretry: 1000\nevent: final\ndata: {\"trace_id\":\"t1\",\"session_id\":\"web_1\",\"cache_status\":\"HIT\",\"elapsed_ms\":1.5,\"response\":{\"answer_text\":\""),
    ...utf8Msg.slice(0, 2),
  ]);
  const part3 = new Uint8Array([
    ...utf8Msg.slice(2),
    ...new TextEncoder().encode("\",\r\ndata: \"citations\":[]}}\r\n\r\n"),
  ]);

  let cancelled = false;
  let released = false;
  const rawStream = new ReadableStream({
    start(ctrl) {
      ctrl.enqueue(part1);
      ctrl.enqueue(part2);
      ctrl.enqueue(part3);
      ctrl.close();
    },
    cancel() {
      cancelled = true;
    },
  });
  const origGetReader = rawStream.getReader.bind(rawStream);
  rawStream.getReader = () => {
    const reader = origGetReader();
    const origRelease = reader.releaseLock.bind(reader);
    reader.releaseLock = () => {
      released = true;
      return origRelease();
    };
    const origCancel = reader.cancel.bind(reader);
    reader.cancel = () => {
      cancelled = true;
      return origCancel();
    };
    return reader;
  };

  const events = [];
  await parseSseStream(rawStream, (name, data) => {
    events.push({ name, data });
  });
  assert.equal(events.length, 2);
  assert.equal(events[0].name, "accepted");
  assert.equal(events[1].name, "final");
  assert.equal(JSON.parse(events[1].data).response.answer_text, "你好🚀");
  assert.equal(cancelled, true);
  assert.equal(released, true);
});

test("parseSseStream handles standalone CR and invalid UTF-8 and bounded buffer", async () => {
  const crEvents = [];
  await parseSseStream(
    streamFromChunks(["event: accepted\rdata: {\"trace_id\":\"t1\",\"session_id\":\"web_1\"}\r\r"]),
    (name, data) => crEvents.push({ name, data })
  );
  assert.equal(crEvents.length, 1);

  await assert.rejects(
    () =>
      parseSseStream(
        streamFromChunks([new Uint8Array([0xff, 0xfe, 0xfd])]),
        () => {}
      ),
    /invalid UTF-8/
  );

  await assert.rejects(
    () =>
      parseSseStream(
        streamFromChunks([`data: ${"a".repeat(200)}\n\n`]),
        () => {},
        { maxEventBytes: 100 }
      ),
    /maximum allowed buffer/
  );
});

test("createInvocationStreamValidator enforces SSE ordering, trace/session consistency, and SseErrorEvent", () => {
  const v = createInvocationStreamValidator("web_s1");
  assert.throws(
    () => v.acceptEvent("progress", '{"trace_id":"t1","stage":"DENSE","status":"OK","attempt":1,"degraded":false}'),
    /before 'accepted'/
  );
  v.acceptEvent("accepted", '{"trace_id":"t1","session_id":"web_s1"}');
  assert.throws(
    () => v.acceptEvent("accepted", '{"trace_id":"t1","session_id":"web_s1"}'),
    /Duplicate/
  );
  assert.throws(
    () => v.acceptEvent("progress", '{"trace_id":"other","stage":"DENSE","status":"OK","attempt":1,"degraded":false}'),
    /trace_id mismatch/
  );
  assert.throws(
    () => v.acceptEvent("progress", '{"trace_id":"t1","stage":"DENSE","status":"FABRICATED","attempt":1,"degraded":false}'),
    /allowlist/
  );
  assert.ok(ALLOWED_PROGRESS_STATUSES.ROUTING.has("WEB"));
  v.acceptEvent("progress", '{"trace_id":"t1","stage":"DENSE","status":"OK","attempt":1,"degraded":false}');
  v.acceptEvent(
    "final",
    JSON.stringify({
      trace_id: "t1",
      session_id: "web_s1",
      cache_status: "MISS",
      elapsed_ms: 12.3,
      response: { answer_text: "ok [L1]", citations: [] },
    })
  );
  assert.equal(v.hasTerminal, true);
  assert.throws(
    () => v.acceptEvent("progress", '{"trace_id":"t1","stage":"ANSWER","status":"SUCCESS","attempt":1,"degraded":false}'),
    /after terminal/
  );

  const vErr = createInvocationStreamValidator("web_s2");
  vErr.acceptEvent("accepted", '{"trace_id":"t2","session_id":"web_s2"}');
  assert.throws(
    () => vErr.acceptEvent("error", '{"trace_id":"t2","error_code":"INTERNAL_ERROR","message":"x","details":[]}'),
    /SseErrorEvent/
  );
  const errEv = vErr.acceptEvent("error", '{"trace_id":"t2","error_code":"DEPENDENCY_TIMEOUT","message":"timeout"}');
  assert.equal(errEv.kind, "error");
  assert.equal(errEv.payload.error_code, "DEPENDENCY_TIMEOUT");

  const apiErr = parseApiErrorPayload({
    error_code: "INVALID_REQUEST",
    message: "bad",
    trace_id: null,
    details: ["query: missing"],
  });
  assert.deepEqual(apiErr.details, ["query: missing"]);
});

test("renderMarkdownInto & renderCitationsInto neutralize XSS, unsafe URLs, and missing anchors", () => {
  const doc = makeFakeDoc();
  const body = doc.createElement("div");
  const citations = [
    {
      citation_id: "L1",
      source_kind: "LOCAL",
      file_name: "<script>alert(1)</script>.md",
      relative_source_path: "sub/doc.md",
      evidence_type: "TEXT_PARENT",
      source_anchor: { page_number: null, heading: "<b>Sec</b>", sheet_name: null, cell_range: null },
    },
    {
      citation_id: "W1",
      source_kind: "WEB",
      title: "<img src=x onerror=alert(1)>",
      url: "https://example.org/rfc",
      domain: "example.org",
    },
    {
      citation_id: "W2",
      source_kind: "WEB",
      title: "Bad link",
      url: "javascript:alert(1)",
      domain: "bad.example",
    },
  ];

  const md = [
    "# Heading",
    "",
    "Text with <script>alert(1)</script> and [click](javascript:alert(1)) and `code` **bold** *em* [L1] [L99].",
    "",
    "- item 1",
    "- item 2",
    "",
    "```python",
    "print('<img onerror=alert(1)>')",
    "```",
  ].join("\n");

  renderMarkdownInto(body, md, citations, doc);
  const anchorsInAnswer = collectNodes(body, (n) => n.tagName === "A");
  assert.equal(anchorsInAnswer.length, 1);
  assert.equal(anchorsInAnswer[0].getAttribute("href"), "#cite-L1");
  assert.equal(collectNodes(body, (n) => n.tagName === "SCRIPT").length, 0);
  assert.equal(collectNodes(body, (n) => n.tagName === "IMG").length, 0);
  assert.ok(body.textContent.includes("<script>alert(1)</script>"));
  assert.ok(body.textContent.includes("[click](javascript:alert(1))"));

  const localEl = doc.createElement("ul");
  const webEl = doc.createElement("ul");
  renderCitationsInto(localEl, webEl, citations, doc);
  const allCitationLinks = [
    ...collectNodes(localEl, (n) => n.tagName === "A"),
    ...collectNodes(webEl, (n) => n.tagName === "A"),
  ];
  assert.equal(allCitationLinks.length, 1);
  assert.equal(allCitationLinks[0].getAttribute("href"), "https://example.org/rfc");
  assert.equal(allCitationLinks[0].getAttribute("rel"), "noopener noreferrer");
  assert.equal(allCitationLinks[0].getAttribute("target"), "_blank");
  assert.ok(webEl.textContent.includes("[unsafe URL blocked]"));
  assert.equal(localEl.textContent.includes("file://"), false);
  assert.deepEqual(formatSourceAnchorParts({ page_number: null, heading: "H1", sheet_name: null, cell_range: null }), ["Heading: H1"]);
});

test("createDemoController enforces page-local sessions, ownership against stale cancel callbacks, and runtime modes", async () => {
  const doc = makeFakeDoc();
  const makeEl = () => doc.createElement("div");
  const elements = {
    runtimeBadge: makeEl(),
    runtimeDetail: makeEl(),
    dependenciesRow: makeEl(),
    sessionIdDisplay: makeEl(),
    newSessionBtn: makeEl(),
    refreshStatusBtn: makeEl(),
    queryForm: makeEl(),
    queryInput: makeEl(),
    charCount: makeEl(),
    filterFileName: makeEl(),
    filterSourceType: makeEl(),
    filterSheetName: makeEl(),
    clearFiltersBtn: makeEl(),
    submitBtn: makeEl(),
    cancelBtn: makeEl(),
    formHint: makeEl(),
    queryStateBadge: makeEl(),
    traceIdDisplay: makeEl(),
    cacheStatusDisplay: makeEl(),
    elapsedMsDisplay: makeEl(),
    cacheNote: makeEl(),
    invocationBanner: makeEl(),
    progressList: makeEl(),
    answerBody: makeEl(),
    localCitationsList: makeEl(),
    webCitationsList: makeEl(),
    recentTurnsBody: makeEl(),
  };

  let sessionCounter = 0;
  let releaseDelayedStream;
  let now = 10000;

  const fetchImpl = async (url, init = {}) => {
    if (url.startsWith("./api/v1/status")) {
      return new Response(
        JSON.stringify({
          mode: "SERVING",
          ready: true,
          knowledge_verified: true,
          active_queries: 0,
          dependencies: {
            postgres: "HEALTHY",
            milvus: "HEALTHY",
            redis: "HEALTHY",
            searxng: "HEALTHY",
            embedding: "HEALTHY",
            reranker: "HEALTHY",
          },
          query_cache: "ACTIVE",
          pipeline_fingerprint: "p",
          runtime_fingerprint: "r",
          checked_at: "2026-11-30T00:00:00Z",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    }
    if (url === "./api/v1/sessions" && init.method === "POST") {
      sessionCounter += 1;
      return new Response(
        JSON.stringify({
          session_id: `web_0000000000000000000000000000000${sessionCounter}`,
          client_kind: "web",
          created_at: "2026-11-30T00:00:00Z",
          expires_at: "2026-11-30T01:00:00Z",
        }),
        { status: 201, headers: { "Content-Type": "application/json" } }
      );
    }
    if (url.startsWith("./api/v1/sessions/") && init.method === "DELETE") {
      return new Response(null, { status: 204 });
    }
    if (url === "./api/v1/query/stream") {
      const body = JSON.parse(init.body);
      if (body.query === "slow") {
        // Return a stream that ignores AbortSignal so we simulate delayed chunks after cancel.
        const stream = new ReadableStream({
          start(ctrl) {
            ctrl.enqueue(
              new TextEncoder().encode(
                `event: accepted\ndata: {"trace_id":"t_slow","session_id":"${body.session_id}"}\n\n`
              )
            );
            releaseDelayedStream = () => {
              ctrl.enqueue(
                new TextEncoder().encode(
                  `event: final\ndata: {"trace_id":"t_slow","session_id":"${body.session_id}","cache_status":"MISS","elapsed_ms":5,"response":{"answer_text":"STALE_SHOULD_NOT_WIN","citations":[]}}\n\n`
                )
              );
              ctrl.close();
            };
          },
        });
        return new Response(stream, {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        });
      }
      if (body.query === "truncated") {
        return new Response(
          streamFromChunks([
            `event: accepted\ndata: {"trace_id":"t_trunc","session_id":"${body.session_id}"}\n\n`,
          ]),
          { status: 200, headers: { "Content-Type": "text/event-stream" } }
        );
      }
      return new Response(
        streamFromChunks([
          `event: accepted\ndata: {"trace_id":"t_fast","session_id":"${body.session_id}"}\n\n`,
          `event: final\ndata: {"trace_id":"t_fast","session_id":"${body.session_id}","cache_status":"HIT","elapsed_ms":2.0,"response":{"answer_text":"FAST_OK","citations":[]}}\n\n`,
        ]),
        { status: 200, headers: { "Content-Type": "text/event-stream" } }
      );
    }
    throw new Error(`Unexpected fetch ${url}`);
  };

  const controller = createDemoController({
    document: doc,
    elements,
    fetchImpl,
    nowFn: () => now,
    pollIntervalMs: 60000,
  });
  try {
    await controller.init();
    assert.equal(controller.getState().sessionId, "web_00000000000000000000000000000001");

    // Concurrent ensureSession calls must reuse the existing session without double POST.
    const [s1, s2] = await Promise.all([controller.ensureSession(), controller.ensureSession()]);
    assert.equal(s1, s2);
    assert.equal(sessionCounter, 1);

    // Start slow query, cancel it, then immediately submit a fast query while delayed terminal arrives.
    elements.queryInput.value = "slow";
    const slowPromise = controller.submitQuery();
    await new Promise((r) => setTimeout(r, 15));
    controller.cancelActiveQuery();
    assert.equal(controller.getState().currentQueryState, "Cancelled");
    assert.ok(elements.invocationBanner.textContent.includes("not confirmed settled"));

    elements.queryInput.value = "fast";
    const fastPromise = controller.submitQuery();
    releaseDelayedStream();
    await Promise.all([slowPromise, fastPromise]);
    assert.equal(controller.getState().currentQueryState, "Completed");
    assert.equal(elements.answerBody.textContent, "FAST_OK");

    // Truncated stream must enter Failed, never Completed.
    elements.queryInput.value = "truncated";
    await controller.submitQuery();
    assert.equal(controller.getState().currentQueryState, "Failed");
    assert.ok(elements.invocationBanner.textContent.includes("STREAM_INTERRUPTED"));

    // Allow post-query background status refresh to settle before testing manual refresh cooldown.
    await new Promise((r) => setTimeout(r, 10));

    // Manual refresh cooldown check.
    const r1 = await controller.refreshStatus({ manual: true });
    const r2 = await controller.refreshStatus({ manual: true });
    assert.ok(r1 !== null);
    assert.equal(r2, null);
    now += 2000;
    const r3 = await controller.refreshStatus({ manual: true });
    assert.ok(r3 !== null);

    // New Session replaces session ID.
    await controller.newSession();
    assert.equal(controller.getState().sessionId, "web_00000000000000000000000000000002");

  // SERVING with ready=false must not allow queries.
    assert.equal(classifyRuntimeState({ mode: "SERVING", ready: false, knowledge_verified: false }).canQuery, false);
    assert.equal(classifyRuntimeState({ mode: "BLOCKED", ready: false }).key, "blocked");
    assert.equal(classifyRuntimeState({ mode: "MAINTENANCE", ready: false }).key, "maintenance");
    assert.equal(classifyRuntimeState({ mode: "SHUTTING_DOWN", ready: false }).key, "shutting_down");
  } finally {
    controller.dispose();
  }
});

test("createDemoController handles 404 SESSION_NOT_FOUND without auto-replay and keeps polling isolated", async () => {
  const doc = makeFakeDoc();
  const makeEl = () => doc.createElement("div");
  const elements = {
    runtimeBadge: makeEl(),
    runtimeDetail: makeEl(),
    dependenciesRow: makeEl(),
    sessionIdDisplay: makeEl(),
    newSessionBtn: makeEl(),
    refreshStatusBtn: makeEl(),
    queryForm: makeEl(),
    queryInput: makeEl(),
    charCount: makeEl(),
    filterFileName: makeEl(),
    filterSourceType: makeEl(),
    filterSheetName: makeEl(),
    clearFiltersBtn: makeEl(),
    submitBtn: makeEl(),
    cancelBtn: makeEl(),
    formHint: makeEl(),
    queryStateBadge: makeEl(),
    traceIdDisplay: makeEl(),
    cacheStatusDisplay: makeEl(),
    elapsedMsDisplay: makeEl(),
    cacheNote: makeEl(),
    invocationBanner: makeEl(),
    progressList: makeEl(),
    answerBody: makeEl(),
    localCitationsList: makeEl(),
    webCitationsList: makeEl(),
    recentTurnsBody: makeEl(),
  };

  let sessionsCreated = 0;
  let queryCalls = 0;
  const fetchImpl = async (url, init = {}) => {
    if (url.startsWith("./api/v1/status")) {
      return new Response(
        JSON.stringify({
          mode: "SERVING",
          ready: true,
          knowledge_verified: true,
          active_queries: 0,
          dependencies: {
            postgres: "HEALTHY",
            milvus: "HEALTHY",
            redis: "HEALTHY",
            searxng: "HEALTHY",
            embedding: "HEALTHY",
            reranker: "HEALTHY",
          },
          query_cache: "ACTIVE",
          pipeline_fingerprint: "p",
          runtime_fingerprint: "r",
          checked_at: "2026-11-30T00:00:00Z",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    }
    if (url === "./api/v1/sessions" && init.method === "POST") {
      sessionsCreated += 1;
      return new Response(
        JSON.stringify({
          session_id: `web_0000000000000000000000000000001${sessionsCreated}`,
          client_kind: "web",
          created_at: "2026-11-30T00:00:00Z",
          expires_at: "2026-11-30T01:00:00Z",
        }),
        { status: 201, headers: { "Content-Type": "application/json" } }
      );
    }
    if (url === "./api/v1/query/stream") {
      queryCalls += 1;
      if (queryCalls === 1) {
        return new Response(
          JSON.stringify({
            error_code: "SESSION_NOT_FOUND",
            message: "Session expired.",
            trace_id: null,
            details: [],
          }),
          { status: 404, headers: { "Content-Type": "application/json" } }
        );
      }
      const body = JSON.parse(init.body);
      return new Response(
        streamFromChunks([
          `event: accepted\ndata: {"trace_id":"t_retry","session_id":"${body.session_id}"}\n\n`,
          `event: final\ndata: {"trace_id":"t_retry","session_id":"${body.session_id}","cache_status":"MISS","elapsed_ms":3.0,"response":{"answer_text":"RECOVERED_OK","citations":[]}}\n\n`,
        ]),
        { status: 200, headers: { "Content-Type": "text/event-stream" } }
      );
    }
    throw new Error(`Unexpected ${url}`);
  };

  const controller = createDemoController({
    document: doc,
    elements,
    fetchImpl,
    pollIntervalMs: 60000,
  });
  try {
    await controller.init();
    elements.queryInput.value = "after restart";
    await controller.submitQuery();
    // Must fail without auto-replaying queryCalls === 1.
    assert.equal(queryCalls, 1);
    assert.equal(controller.getState().currentQueryState, "Failed");
    assert.equal(controller.getState().sessionId, null);
    assert.ok(elements.invocationBanner.textContent.includes("SESSION_NOT_FOUND"));

    // Explicit subsequent user submit acquires fresh session and succeeds.
    await controller.submitQuery();
    assert.equal(queryCalls, 2);
    assert.equal(sessionsCreated, 2);
    assert.equal(controller.getState().currentQueryState, "Completed");
    assert.equal(elements.answerBody.textContent, "RECOVERED_OK");
  } finally {
    controller.dispose();
  }
});

function makeTestControllerHarness(fetchImpl, options = {}) {
  const doc = makeFakeDoc();
  const makeEl = () => doc.createElement("div");
  const elements = {
    runtimeBadge: makeEl(),
    runtimeDetail: makeEl(),
    dependenciesRow: makeEl(),
    sessionIdDisplay: makeEl(),
    newSessionBtn: makeEl(),
    refreshStatusBtn: makeEl(),
    queryForm: makeEl(),
    queryInput: makeEl(),
    charCount: makeEl(),
    filterFileName: makeEl(),
    filterSourceType: makeEl(),
    filterSheetName: makeEl(),
    clearFiltersBtn: makeEl(),
    submitBtn: makeEl(),
    cancelBtn: makeEl(),
    formHint: makeEl(),
    queryStateBadge: makeEl(),
    traceIdDisplay: makeEl(),
    cacheStatusDisplay: makeEl(),
    elapsedMsDisplay: makeEl(),
    cacheNote: makeEl(),
    invocationBanner: makeEl(),
    progressList: makeEl(),
    answerBody: makeEl(),
    localCitationsList: makeEl(),
    webCitationsList: makeEl(),
    recentTurnsBody: makeEl(),
  };
  const controller = createDemoController({
    document: doc,
    elements,
    fetchImpl,
    pollIntervalMs: 60000,
    sessionTimeoutMs: options.sessionTimeoutMs ?? 500,
  });
  return { doc, elements, controller };
}

function okStatusResponse() {
  return new Response(
    JSON.stringify({
      mode: "SERVING",
      ready: true,
      knowledge_verified: true,
      active_queries: 0,
      dependencies: {
        postgres: "HEALTHY",
        milvus: "HEALTHY",
        redis: "HEALTHY",
        searxng: "HEALTHY",
        embedding: "HEALTHY",
        reranker: "HEALTHY",
      },
      query_cache: "ACTIVE",
      pipeline_fingerprint: "p",
      runtime_fingerprint: "r",
      checked_at: "2026-11-30T00:00:00Z",
    }),
    { status: 200, headers: { "Content-Type": "application/json" } }
  );
}

test("WPA-F02: strict SSE parser & terminal commit regressions (cases 1-10)", async () => {
  // 1-6 direct parser + validator protocol cases.
  const validEvents = [];
  await parseSseStream(
    streamFromChunks([
      'event: accepted\ndata: {"trace_id":"t1","session_id":"web_1"}\n\n',
      'event: final\ndata: {"trace_id":"t1","session_id":"web_1","cache_status":"HIT","elapsed_ms":1.0,"response":{"answer_text":"OK","citations":[]}}\n\n',
    ]),
    (n, d) => validEvents.push({ n, d })
  );
  assert.equal(validEvents.length, 2);

  // Case 2: valid JSON on final line, missing terminating blank line -> NOT dispatched and rejected.
  const missingBlankEvents = [];
  await assert.rejects(
    () =>
      parseSseStream(
        streamFromChunks([
          'event: accepted\ndata: {"trace_id":"t1","session_id":"web_1"}\n\n',
          'event: final\ndata: {"trace_id":"t1","session_id":"web_1","cache_status":"HIT","elapsed_ms":1.0,"response":{"answer_text":"OK","citations":[]}}\n',
        ]),
        (n, d) => missingBlankEvents.push({ n, d })
      ),
    /unterminated/i
  );
  assert.equal(missingBlankEvents.length, 1);

  // Case 3: EOF during final JSON payload.
  const midJsonEvents = [];
  await assert.rejects(
    () =>
      parseSseStream(
        streamFromChunks([
          'event: accepted\ndata: {"trace_id":"t1","session_id":"web_1"}\n\n',
          'event: final\ndata: {"trace_id":"t1"',
        ]),
        (n, d) => midJsonEvents.push({ n, d })
      ),
    /unterminated/i
  );
  assert.equal(midJsonEvents.length, 1);

  // Controller-level regressions across cases 2, 3, 4, 5, 6, 7, 8, 9, 10.
  let mode = "hit";
  let releaseCancelDuringTerminal;
  const { elements, controller } = makeTestControllerHarness(async (url, init = {}) => {
    if (url.startsWith("./api/v1/status")) {
      return okStatusResponse();
    }
    if (url === "./api/v1/sessions" && init.method === "POST") {
      return new Response(
        JSON.stringify({
          session_id: "web_000000000000000000000000000000aa",
          client_kind: "web",
          created_at: "2026-11-30T00:00:00Z",
          expires_at: "2026-11-30T01:00:00Z",
        }),
        { status: 201, headers: { "Content-Type": "application/json" } }
      );
    }
    if (url === "./api/v1/query/stream") {
      const sid = JSON.parse(init.body).session_id;
      const accepted = `event: accepted\ndata: {"trace_id":"t_${mode}","session_id":"${sid}"}\n\n`;
      const finalOk = `event: final\ndata: {"trace_id":"t_${mode}","session_id":"${sid}","cache_status":"MISS","elapsed_ms":5.0,"response":{"answer_text":"SHOULD_NOT_COMMIT","citations":[]}}\n\n`;
      if (mode === "missing_blank") {
        return new Response(
          streamFromChunks([
            accepted,
            `event: final\ndata: {"trace_id":"t_${mode}","session_id":"${sid}","cache_status":"MISS","elapsed_ms":5.0,"response":{"answer_text":"NO_BLANK","citations":[]}}\n`,
          ]),
          { status: 200, headers: { "Content-Type": "text/event-stream" } }
        );
      }
      if (mode === "eof_mid_json") {
        return new Response(
          streamFromChunks([accepted, `event: final\ndata: {"trace_id":"t_${mode}`]),
          { status: 200, headers: { "Content-Type": "text/event-stream" } }
        );
      }
      if (mode === "dup_final") {
        return new Response(streamFromChunks([accepted, finalOk, finalOk]), {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        });
      }
      if (mode === "progress_after_final") {
        return new Response(
          streamFromChunks([
            accepted,
            finalOk,
            `event: progress\ndata: {"trace_id":"t_${mode}","stage":"ANSWER","status":"SUCCESS","attempt":1,"degraded":false}\n\n`,
          ]),
          { status: 200, headers: { "Content-Type": "text/event-stream" } }
        );
      }
      if (mode === "trailing_malformed") {
        return new Response(
          streamFromChunks([accepted, finalOk, `data: {broken trailing`]),
          { status: 200, headers: { "Content-Type": "text/event-stream" } }
        );
      }
      if (mode === "network_after_final") {
        let step = 0;
        const stream = new ReadableStream({
          pull(ctrl) {
            if (step === 0) {
              step = 1;
              ctrl.enqueue(new TextEncoder().encode(accepted + finalOk));
            } else {
              ctrl.error(new Error("TCP connection reset after final"));
            }
          },
        });
        return new Response(stream, {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        });
      }
      if (mode === "cancel_during_terminal") {
        const stream = new ReadableStream({
          start(ctrl) {
            ctrl.enqueue(new TextEncoder().encode(accepted + finalOk));
            releaseCancelDuringTerminal = () => {
              ctrl.close();
            };
          },
        });
        return new Response(stream, {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        });
      }
      if (mode === "hit") {
        return new Response(
          streamFromChunks([
            accepted,
            `event: final\ndata: {"trace_id":"t_hit","session_id":"${sid}","cache_status":"HIT","elapsed_ms":1.5,"response":{"answer_text":"CACHE_HIT_OK","citations":[]}}\n\n`,
          ]),
          { status: 200, headers: { "Content-Type": "text/event-stream" } }
        );
      }
    }
    throw new Error(`Unexpected ${url}`);
  });

  try {
    await controller.init();
    for (const failMode of [
      "missing_blank",
      "eof_mid_json",
      "dup_final",
      "progress_after_final",
      "trailing_malformed",
      "network_after_final",
    ]) {
      mode = failMode;
      elements.queryInput.value = `q_${failMode}`;
      const beforeTurns = controller.getState().recentTurns.length;
      await controller.submitQuery();
      assert.equal(controller.getState().currentQueryState, "Failed", failMode);
      assert.equal(elements.cacheStatusDisplay.textContent, "—", failMode);
      assert.ok(elements.answerBody.textContent === "This query returned no answer.", failMode);
      const turns = controller.getState().recentTurns;
      assert.equal(turns.length, beforeTurns + 1, failMode);
      assert.equal(turns[0].state, "Failed", failMode);
      assert.ok(
        !turns.some((t) => t.queryPreview === `q_${failMode}` && t.state === "Completed"),
        `No false Completed Turn for ${failMode}`
      );
    }

    // Case 8: cancellation after receiving final frame but before EOF keeps Cancelled.
    mode = "cancel_during_terminal";
    elements.queryInput.value = "q_cancel_term";
    const cancelTermPromise = controller.submitQuery();
    await new Promise((r) => setTimeout(r, 15));
    controller.cancelActiveQuery();
    releaseCancelDuringTerminal();
    await cancelTermPromise;
    assert.equal(controller.getState().currentQueryState, "Cancelled");
    assert.equal(controller.getState().recentTurns[0].state, "Cancelled");
    assert.ok(elements.answerBody.textContent === "You can submit another question.");

    // Case 10: normal cache-HIT accepted/final commits cleanly after recovery.
    mode = "hit";
    elements.queryInput.value = "q_hit";
    await controller.submitQuery();
    assert.equal(controller.getState().currentQueryState, "Completed");
    assert.equal(elements.cacheStatusDisplay.textContent, "HIT");
    assert.equal(elements.answerBody.textContent, "CACHE_HIT_OK");
  } finally {
    controller.dispose();
  }
});

test("WPA-F03: bounded session timeouts, New Session coalescing, cancel+New Session, and recovery", async () => {
  let postCount = 0;
  let deleteCount = 0;
  let sessionMode = "normal";
  let releaseDelayedPost;

  const { elements, controller } = makeTestControllerHarness(
    async (url, init = {}) => {
      if (url.startsWith("./api/v1/status")) {
        return okStatusResponse();
      }
      if (url === "./api/v1/sessions" && init.method === "POST") {
        postCount += 1;
        const idNum = postCount;
        if (sessionMode === "timeout_post") {
          return new Promise(() => {});
        }
        if (sessionMode === "delayed_old_post") {
          return new Promise((resolve) => {
            releaseDelayedPost = () =>
              resolve(
                new Response(
                  JSON.stringify({
                    session_id: "web_00000000000000000000000000000bad",
                    client_kind: "web",
                    created_at: "2026-11-30T00:00:00Z",
                    expires_at: "2026-11-30T01:00:00Z",
                  }),
                  { status: 201, headers: { "Content-Type": "application/json" } }
                )
              );
          });
        }
        if (sessionMode === "slow_once") {
          await new Promise((r) => setTimeout(r, 25));
        }
        return new Response(
          JSON.stringify({
            session_id: `web_000000000000000000000000000000s${idNum}`,
            client_kind: "web",
            created_at: "2026-11-30T00:00:00Z",
            expires_at: "2026-11-30T01:00:00Z",
          }),
          { status: 201, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.startsWith("./api/v1/sessions/") && init.method === "DELETE") {
        deleteCount += 1;
        if (sessionMode === "timeout_delete") {
          return new Promise(() => {});
        }
        return new Response(null, { status: 204 });
      }
      if (url === "./api/v1/query/stream") {
        const sid = JSON.parse(init.body).session_id;
        return new Response(
          streamFromChunks([
            `event: accepted\ndata: {"trace_id":"t_rec","session_id":"${sid}"}\n\n`,
            `event: final\ndata: {"trace_id":"t_rec","session_id":"${sid}","cache_status":"MISS","elapsed_ms":2.0,"response":{"answer_text":"SESSION_RECOVERED","citations":[]}}\n\n`,
          ]),
          { status: 200, headers: { "Content-Type": "text/event-stream" } }
        );
      }
      throw new Error(`Unexpected ${url}`);
    },
    { sessionTimeoutMs: 40 }
  );

  try {
    await controller.init();
    assert.equal(controller.getState().sessionId, "web_000000000000000000000000000000s1");

    // 1. Rapid repeated New Session coalesces into single DELETE + POST.
    sessionMode = "slow_once";
    const beforePost = postCount;
    const beforeDelete = deleteCount;
    const p1 = controller.newSession();
    assert.equal(elements.newSessionBtn.disabled, true);
    const p2 = controller.newSession();
    const p3 = controller.newSession();
    await Promise.all([p1, p2, p3]);
    assert.equal(elements.newSessionBtn.disabled, false);
    assert.equal(postCount - beforePost, 1);
    assert.equal(deleteCount - beforeDelete, 1);
    assert.equal(controller.getState().sessionId, "web_000000000000000000000000000000s2");

    // 2. Session DELETE timeout still allows replacement POST to succeed.
    sessionMode = "timeout_delete";
    await controller.newSession();
    assert.equal(controller.getState().sessionId, "web_000000000000000000000000000000s3");

    // 3. Delayed previous-session POST after timeout cannot clobber newer session.
    sessionMode = "delayed_old_post";
    await controller.newSession();
    assert.equal(controller.getState().sessionId, null);
    assert.ok(elements.invocationBanner.textContent.includes("SESSION_REQUEST_TIMEOUT"));

    // 4. Subsequent normal New Session creates s5; late delayed response is ignored cleanly.
    sessionMode = "normal";
    await controller.newSession();
    assert.equal(controller.getState().sessionId, "web_000000000000000000000000000000s5");
    releaseDelayedPost();
    await new Promise((r) => setTimeout(r, 10));
    assert.equal(controller.getState().sessionId, "web_000000000000000000000000000000s5");

    // 5. Cancel active query followed immediately by New Session + subsequent successful query.
    sessionMode = "normal";
    elements.queryInput.value = "recover";
    const qPromise = controller.submitQuery();
    controller.cancelActiveQuery();
    await controller.newSession();
    await qPromise;
    assert.equal(controller.getState().sessionId, "web_000000000000000000000000000000s6");
    elements.queryInput.value = "valid after recovery";
    await controller.submitQuery();
    assert.equal(controller.getState().currentQueryState, "Completed");
    assert.equal(elements.answerBody.textContent, "SESSION_RECOVERED");
  } finally {
    controller.dispose();
  }
});

test("WP-A residual: session response-body parsing timeout covers stalled OK and error bodies and releases state cleanly", async () => {
  let bodyMode = "ok";
  let sessionCounter = 0;
  let releaseStalledBody;
  let stalledBodyCancelled = false;

  const { elements, controller } = makeTestControllerHarness(
    async (url, init = {}) => {
      if (url.startsWith("./api/v1/status")) {
        return okStatusResponse();
      }
      if (url === "./api/v1/sessions" && init.method === "POST") {
        sessionCounter += 1;
        const seq = sessionCounter;
        if (bodyMode === "stalled_ok_body") {
          const stalledResp = new Response(
            new ReadableStream({
              cancel() {
                stalledBodyCancelled = true;
              },
            }),
            { status: 201, headers: { "Content-Type": "application/json" } }
          );
          stalledResp.json = () =>
            new Promise((resolve) => {
              releaseStalledBody = () =>
                resolve({
                  session_id: "web_00000000000000000000000000000bad",
                  client_kind: "web",
                  created_at: "2026-11-30T00:00:00Z",
                  expires_at: "2026-11-30T01:00:00Z",
                });
            });
          return stalledResp;
        }
        if (bodyMode === "stalled_err_body") {
          const stalledErrResp = {
            ok: false,
            status: 503,
            body: { cancel: () => {} },
            json: () => new Promise(() => {}),
          };
          return stalledErrResp;
        }
        return new Response(
          JSON.stringify({
            session_id: `web_000000000000000000000000000000b${seq}`,
            client_kind: "web",
            created_at: "2026-11-30T00:00:00Z",
            expires_at: "2026-11-30T01:00:00Z",
          }),
          { status: 201, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.startsWith("./api/v1/sessions/") && init.method === "DELETE") {
        return new Response(null, { status: 204 });
      }
      if (url === "./api/v1/query/stream") {
        const sid = JSON.parse(init.body).session_id;
        return new Response(
          streamFromChunks([
            `event: accepted\ndata: {"trace_id":"t_body_rec","session_id":"${sid}"}\n\n`,
            `event: final\ndata: {"trace_id":"t_body_rec","session_id":"${sid}","cache_status":"MISS","elapsed_ms":1.5,"response":{"answer_text":"BODY_TIMEOUT_RECOVERED","citations":[]}}\n\n`,
          ]),
          { status: 200, headers: { "Content-Type": "text/event-stream" } }
        );
      }
      throw new Error(`Unexpected ${url}`);
    },
    { sessionTimeoutMs: 40 }
  );

  try {
    await controller.init();
    assert.equal(controller.getState().sessionId, "web_000000000000000000000000000000b1");

    // 1. Headers arrive (201) but res.json() never resolves -> bounded timeout & lock release.
    bodyMode = "stalled_ok_body";
    await controller.newSession();
    assert.equal(controller.getState().sessionId, null);
    assert.equal(elements.newSessionBtn.disabled, false);
    assert.equal(stalledBodyCancelled, true);
    assert.ok(elements.invocationBanner.textContent.includes("SESSION_REQUEST_TIMEOUT"));

    // 2. Error headers arrive (503) but error res.json() stalls -> bounded timeout & lock release.
    bodyMode = "stalled_err_body";
    await controller.newSession();
    assert.equal(controller.getState().sessionId, null);
    assert.equal(elements.newSessionBtn.disabled, false);
    assert.ok(elements.invocationBanner.textContent.includes("SESSION_REQUEST_TIMEOUT"));

    // 3. Delayed stale response resolving after timeout cannot overwrite current session, and next query succeeds.
    bodyMode = "ok";
    await controller.newSession();
    const freshSid = controller.getState().sessionId;
    assert.equal(freshSid, "web_000000000000000000000000000000b4");

    releaseStalledBody();
    await new Promise((r) => setTimeout(r, 15));
    assert.equal(controller.getState().sessionId, freshSid);

    elements.queryInput.value = "verify post-body-timeout recovery";
    await controller.submitQuery();
    assert.equal(controller.getState().currentQueryState, "Completed");
    assert.equal(elements.answerBody.textContent, "BODY_TIMEOUT_RECOVERED");
  } finally {
    controller.dispose();
  }
});
