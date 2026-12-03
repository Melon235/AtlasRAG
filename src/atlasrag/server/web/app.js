/**
 * AtlasRAG Knowledge Workbench (vanilla ES module).
 *
 * Page-local in-memory session ownership only; no sessionStorage/localStorage,
 * no innerHTML/eval, no control-plane access, no history-aware RAG context.
 */

export const DEFAULT_MAX_QUERY_CHARS = 8192;
export const DEFAULT_MAX_REQUEST_BYTES = 65536;
export const MAX_SSE_EVENT_BYTES = 4300000;
export const MAX_PROGRESS_ITEMS = 64;
export const MAX_RECENT_TURNS = 8;
export const STATUS_POLL_INTERVAL_MS = 5000;
export const STATUS_FETCH_TIMEOUT_MS = 3000;
export const SESSION_FETCH_TIMEOUT_MS = 5000;
export const MANUAL_REFRESH_COOLDOWN_MS = 1500;

export const ALLOWED_SOURCE_TYPES = new Set(["PDF", "DOCX", "XLSX", "MD", "TXT"]);
export const ALLOWED_CACHE_STATUSES = new Set(["HIT", "MISS", "BYPASSED", "UNKNOWN"]);
export const ALLOWED_RUNTIME_MODES = new Set([
  "STARTING",
  "SERVING",
  "DRAINING",
  "MAINTENANCE",
  "BLOCKED",
  "SHUTTING_DOWN",
]);

export const ALLOWED_PROGRESS_STATUSES = Object.freeze({
  DENSE: new Set(["OK", "EMPTY", "UNAVAILABLE"]),
  BM25: new Set(["OK", "EMPTY", "UNAVAILABLE"]),
  FUSION: new Set(["OK", "EMPTY"]),
  RERANKER: new Set(["OK", "DEGRADED"]),
  EVIDENCE: new Set(["OK"]),
  SUFFICIENCY: new Set(["SUFFICIENT", "INSUFFICIENT", "AMBIGUOUS", "UNAVAILABLE"]),
  ROUTING: new Set(["ANSWER", "RETRY_LOCAL", "WEB"]),
  ANSWER: new Set(["SUCCESS", "SAFE_FAILURE"]),
});

const ZH = Object.freeze({
  Idle: "待提问",
  "Query in progress": "查询中",
  Completed: "已完成",
  Failed: "查询失败",
  Cancelled: "已取消",
  Ready: "运行就绪",
  "Not Ready": "尚未就绪",
  Disconnected: "连接中断",
  Blocked: "运行受阻",
  Maintenance: "维护中",
  "Shutting down": "正在关闭",
  STARTING: "正在启动",
  UNKNOWN: "状态未知",
  ACCEPTED: "请求已受理",
  DENSE: "向量检索",
  BM25: "BM25 关键词检索",
  FUSION: "融合排序",
  RERANKER: "证据重排序",
  EVIDENCE: "原文证据扩展",
  SUFFICIENCY: "证据充分性",
  ROUTING: "查询路由",
  ANSWER: "回答审阅",
  FINAL: "已返回审阅后的回答",
  CACHE_RETURN: "返回会话缓存",
  ERROR: "执行失败",
  INTERRUPTED: "连接提前结束",
  CANCELLED: "浏览器已取消请求",
  OK: "完成",
  EMPTY: "无结果",
  UNAVAILABLE: "不可用",
  DEGRADED: "降级",
  SUFFICIENT: "充分",
  INSUFFICIENT: "不足",
  AMBIGUOUS: "存在歧义",
  ANSWER_ROUTE: "生成回答",
  RETRY_LOCAL: "补充本地检索",
  WEB: "转入网页检索",
  SUCCESS: "通过",
  SAFE_FAILURE: "安全退出",
  HEALTHY: "正常",
});

const TRACE_LABELS = Object.freeze({
  ACCEPTED: "Query accepted",
  DENSE: "Dense retrieval",
  BM25: "BM25 retrieval",
  FUSION: "Rank fusion",
  RERANKER: "Evidence reranking",
  EVIDENCE: "Canonical evidence expansion",
  SUFFICIENCY: "Evidence sufficiency",
  ROUTING: "Query routing",
  ANSWER: "Answer review",
  FINAL: "Reviewed answer returned",
  CACHE_RETURN: "Returned from session cache",
  ERROR: "Execution failed",
  INTERRUPTED: "Stream closed early",
  CANCELLED: "Browser cancelled the request",
});

const LOCAL_CITATION_RE = /^L[1-9][0-9]*$/;
const WEB_CITATION_RE = /^W[1-9][0-9]*$/;
const TEXT_ENCODER = new TextEncoder();

export function utf8ByteLength(text) {
  return TEXT_ENCODER.encode(String(text)).length;
}

/**
 * Build a strict QueryRequest JSON payload preserving rawQuery verbatim.
 */
export function buildQueryPayload(
  sessionId,
  rawQuery,
  rawFilters = null,
  limits = {}
) {
  const maxChars = limits.maxQueryChars ?? DEFAULT_MAX_QUERY_CHARS;
  const maxBytes = limits.maxRequestBytes ?? DEFAULT_MAX_REQUEST_BYTES;

  if (typeof sessionId !== "string" || !sessionId.trim()) {
    throw new Error("No active server-issued session is available.");
  }
  if (typeof rawQuery !== "string" || !rawQuery.trim()) {
    throw new Error("Please enter a non-empty question before submitting.");
  }
  if (rawQuery.length > maxChars) {
    throw new Error(
      `Query exceeds the default client limit of ${maxChars} characters.`
    );
  }

  let filters = null;
  if (rawFilters && typeof rawFilters === "object") {
    const clean = {};
    if (typeof rawFilters.file_name === "string" && rawFilters.file_name.trim()) {
      clean.file_name = rawFilters.file_name.trim();
    }
    if (typeof rawFilters.source_type === "string" && rawFilters.source_type.trim()) {
      const normalizedType = rawFilters.source_type.trim().toUpperCase();
      if (!ALLOWED_SOURCE_TYPES.has(normalizedType)) {
        throw new Error("Selected source_type filter is invalid.");
      }
      clean.source_type = normalizedType;
    }
    if (typeof rawFilters.sheet_name === "string" && rawFilters.sheet_name.trim()) {
      clean.sheet_name = rawFilters.sheet_name.trim();
    }
    if (Object.keys(clean).length > 0) {
      filters = clean;
    }
  }

  const payload = filters
    ? { session_id: sessionId, query: rawQuery, filters }
    : { session_id: sessionId, query: rawQuery };

  const body = JSON.stringify(payload);
  const byteLength = utf8ByteLength(body);
  if (byteLength > maxBytes) {
    throw new Error(
      `Request payload (${byteLength} UTF-8 bytes) exceeds the default ${maxBytes}-byte limit.`
    );
  }
  return { payload, body, byteLength };
}

/**
 * Validate Web citation URLs strictly: absolute http/https, no userinfo.
 */
export function validateWebUrl(rawUrl) {
  if (typeof rawUrl !== "string" || !rawUrl.trim()) {
    return null;
  }
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return null;
    }
    if (parsed.username || parsed.password || !parsed.hostname) {
      return null;
    }
    return parsed.href;
  } catch {
    return null;
  }
}

function isPlainObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

/**
 * Validate ApiErrorResponse ({error_code, message, trace_id, details}).
 */
export function parseApiErrorPayload(raw) {
  if (!isPlainObject(raw)) {
    return null;
  }
  if (typeof raw.error_code !== "string" || !raw.error_code.trim()) {
    return null;
  }
  if (typeof raw.message !== "string") {
    return null;
  }
  const traceId =
    raw.trace_id === null || raw.trace_id === undefined
      ? null
      : typeof raw.trace_id === "string"
        ? raw.trace_id
        : null;
  const details = Array.isArray(raw.details)
    ? raw.details.filter((item) => typeof item === "string")
    : [];
  return {
    error_code: raw.error_code,
    message: raw.message,
    trace_id: traceId,
    details,
  };
}

function validateCitation(raw) {
  if (!isPlainObject(raw) || typeof raw.citation_id !== "string") {
    return null;
  }
  if (raw.source_kind === "LOCAL") {
    if (
      !LOCAL_CITATION_RE.test(raw.citation_id) ||
      typeof raw.file_name !== "string" ||
      !raw.file_name.trim() ||
      typeof raw.relative_source_path !== "string" ||
      !raw.relative_source_path.trim() ||
      (raw.evidence_type !== "TEXT_PARENT" && raw.evidence_type !== "TABLE")
    ) {
      return null;
    }
    if (raw.source_anchor !== null && raw.source_anchor !== undefined) {
      if (!isPlainObject(raw.source_anchor)) {
        return null;
      }
    }
    return raw;
  }
  if (raw.source_kind === "WEB") {
    if (
      !WEB_CITATION_RE.test(raw.citation_id) ||
      typeof raw.title !== "string" ||
      !raw.title.trim() ||
      typeof raw.url !== "string" ||
      typeof raw.domain !== "string" ||
      !raw.domain.trim()
    ) {
      return null;
    }
    return raw;
  }
  return null;
}

/**
 * Validate FinalResponse and QueryResponse envelope delivered in `event: final`.
 */
export function validateFinalQueryResponse(raw, expectedTraceId, expectedSessionId) {
  if (!isPlainObject(raw)) {
    throw new Error("Final response payload must be a JSON object.");
  }
  if (raw.trace_id !== expectedTraceId) {
    throw new Error("Final response trace_id does not match accepted trace_id.");
  }
  if (raw.session_id !== expectedSessionId) {
    throw new Error("Final response session_id does not match active session.");
  }
  if (!ALLOWED_CACHE_STATUSES.has(raw.cache_status)) {
    throw new Error("Final response cache_status is invalid.");
  }
  if (
    typeof raw.elapsed_ms !== "number" ||
    !Number.isFinite(raw.elapsed_ms) ||
    raw.elapsed_ms < 0
  ) {
    throw new Error("Final response elapsed_ms must be finite and non-negative.");
  }
  const resp = raw.response;
  if (
    !isPlainObject(resp) ||
    typeof resp.answer_text !== "string" ||
    !resp.answer_text.trim() ||
    !Array.isArray(resp.citations)
  ) {
    throw new Error("FinalResponse shape is invalid.");
  }
  const seenIds = new Set();
  for (const item of resp.citations) {
    const valid = validateCitation(item);
    if (!valid || seenIds.has(valid.citation_id)) {
      throw new Error("FinalResponse citations are invalid or duplicated.");
    }
    seenIds.add(valid.citation_id);
  }
  return raw;
}

/**
 * Validate incremental SSE events for one server invocation.
 */
export function createInvocationStreamValidator(expectedSessionId) {
  let acceptedTraceId = null;
  let terminalSeen = false;

  return {
    get traceId() {
      return acceptedTraceId;
    },
    get hasTerminal() {
      return terminalSeen;
    },
    acceptEvent(eventName, dataText) {
      let parsed;
      try {
        parsed = JSON.parse(dataText);
      } catch {
        throw new Error(`Malformed JSON payload in SSE '${eventName}' event.`);
      }

      if (eventName === "accepted") {
        if (acceptedTraceId !== null || terminalSeen) {
          throw new Error("Duplicate or out-of-order SSE 'accepted' event.");
        }
        if (
          !isPlainObject(parsed) ||
          typeof parsed.trace_id !== "string" ||
          !parsed.trace_id.trim() ||
          parsed.session_id !== expectedSessionId
        ) {
          throw new Error("Invalid SSE 'accepted' payload or session mismatch.");
        }
        acceptedTraceId = parsed.trace_id;
        return { kind: "accepted", payload: parsed };
      }

      if (acceptedTraceId === null) {
        throw new Error(`SSE '${eventName}' received before 'accepted'.`);
      }
      if (terminalSeen) {
        throw new Error(`Unexpected SSE '${eventName}' received after terminal event.`);
      }

      if (eventName === "progress") {
        if (!isPlainObject(parsed) || parsed.trace_id !== acceptedTraceId) {
          throw new Error("SSE 'progress' trace_id mismatch.");
        }
        const allowed = ALLOWED_PROGRESS_STATUSES[parsed.stage];
        if (
          !allowed ||
          !allowed.has(parsed.status) ||
          !Number.isInteger(parsed.attempt) ||
          parsed.attempt < 1 ||
          typeof parsed.degraded !== "boolean"
        ) {
          throw new Error("SSE 'progress' payload failed allowlist validation.");
        }
        return { kind: "progress", payload: parsed };
      }

      if (eventName === "final") {
        const validated = validateFinalQueryResponse(
          parsed,
          acceptedTraceId,
          expectedSessionId
        );
        terminalSeen = true;
        return { kind: "final", payload: validated };
      }

      if (eventName === "error") {
        if (
          !isPlainObject(parsed) ||
          typeof parsed.error_code !== "string" ||
          !parsed.error_code.trim() ||
          typeof parsed.message !== "string" ||
          "details" in parsed
        ) {
          throw new Error("SSE 'error' payload failed SseErrorEvent schema validation.");
        }
        if (
          parsed.trace_id !== null &&
          parsed.trace_id !== undefined &&
          parsed.trace_id !== acceptedTraceId
        ) {
          throw new Error("SSE 'error' trace_id does not match accepted trace_id.");
        }
        terminalSeen = true;
        return {
          kind: "error",
          payload: {
            trace_id: parsed.trace_id ?? null,
            error_code: parsed.error_code,
            message: parsed.message,
          },
        };
      }

      throw new Error(`Unsupported SSE event type '${eventName}'.`);
    },
    requireTerminal() {
      if (acceptedTraceId === null || !terminalSeen) {
        throw new Error(
          "Stream closed before a complete terminal final or error event was received."
        );
      }
    },
  };
}

/**
 * Parse an SSE ReadableStream<Uint8Array> incrementally with bounded buffers.
 */
export async function parseSseStream(stream, onEvent, options = {}) {
  const maxEventBytes = options.maxEventBytes ?? MAX_SSE_EVENT_BYTES;
  if (!stream || typeof stream.getReader !== "function") {
    throw new Error("Streaming response body is unavailable.");
  }

  const reader = stream.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true });

  let lineBuffer = "";
  let pendingCr = false;
  let eventName = "";
  let dataLines = [];
  let eventBytes = 0;
  let sawBom = false;

  const dispatchEvent = async () => {
    if (!eventName && dataLines.length === 0) {
      return;
    }
    const resolvedName = eventName || "message";
    const resolvedData = dataLines.join("\n");
    eventName = "";
    dataLines = [];
    eventBytes = 0;
    await onEvent(resolvedName, resolvedData);
  };

  const processLine = async (rawLine) => {
    let line = rawLine;
    if (!sawBom) {
      sawBom = true;
      if (line.startsWith("\ufeff")) {
        line = line.slice(1);
      }
    }
    if (line === "") {
      await dispatchEvent();
      return;
    }
    if (line.startsWith(":")) {
      return;
    }
    const colonIdx = line.indexOf(":");
    let field = line;
    let value = "";
    if (colonIdx !== -1) {
      field = line.slice(0, colonIdx);
      value = line.slice(colonIdx + 1);
      if (value.startsWith(" ")) {
        value = value.slice(1);
      }
    }
    if (field === "event") {
      eventName = value;
      eventBytes += utf8ByteLength(value) + 8;
    } else if (field === "data") {
      dataLines.push(value);
      eventBytes += utf8ByteLength(value) + 6;
    }
    if (eventBytes > maxEventBytes) {
      throw new Error("SSE event exceeds maximum allowed buffer size.");
    }
  };

  const consumeText = async (text, flush = false) => {
    let chunk = text;
    if (pendingCr) {
      pendingCr = false;
      if (chunk.startsWith("\n")) {
        chunk = chunk.slice(1);
      }
      await processLine(lineBuffer);
      lineBuffer = "";
    }

    let start = 0;
    for (let i = 0; i < chunk.length; i += 1) {
      const ch = chunk[i];
      if (ch === "\r") {
        lineBuffer += chunk.slice(start, i);
        if (utf8ByteLength(lineBuffer) > maxEventBytes) {
          throw new Error("SSE line exceeds maximum allowed buffer size.");
        }
        if (i + 1 < chunk.length) {
          if (chunk[i + 1] === "\n") {
            i += 1;
          }
          await processLine(lineBuffer);
          lineBuffer = "";
        } else {
          pendingCr = true;
        }
        start = i + 1;
      } else if (ch === "\n") {
        lineBuffer += chunk.slice(start, i);
        if (utf8ByteLength(lineBuffer) > maxEventBytes) {
          throw new Error("SSE line exceeds maximum allowed buffer size.");
        }
        await processLine(lineBuffer);
        lineBuffer = "";
        start = i + 1;
      }
    }

    if (start < chunk.length) {
      lineBuffer += chunk.slice(start);
      if (utf8ByteLength(lineBuffer) > maxEventBytes) {
        throw new Error("SSE line exceeds maximum allowed buffer size.");
      }
    }

    if (flush) {
      if (pendingCr) {
        pendingCr = false;
        await processLine(lineBuffer);
        lineBuffer = "";
      }
      if (lineBuffer.length > 0 || eventName !== "" || dataLines.length > 0) {
        throw new Error("SSE stream ended with an unterminated event.");
      }
    }
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) {
        let tail = "";
        try {
          tail = decoder.decode();
        } catch {
          throw new Error("Stream ended with invalid UTF-8 byte sequence.");
        }
        await consumeText(tail, true);
        break;
      }
      let decoded = "";
      try {
        decoded = decoder.decode(value, { stream: true });
      } catch {
        throw new Error("Stream contained an invalid UTF-8 byte sequence.");
      }
      await consumeText(decoded, false);
    }
  } finally {
    try {
      await reader.cancel();
    } catch {
      // Ignore already-closed or aborted stream reader cancellation.
    }
    try {
      reader.releaseLock();
    } catch {
      // Ignore already-released reader locks.
    }
  }
}

/**
 * Append inline Markdown (`code`, **bold**, *italic*, and valid [L*]/[W*] chips)
 * strictly using text nodes and DOM elements (never innerHTML).
 */
function appendInlineNodes(parent, text, citationSet, doc, onCitationClick) {
  let index = 0;
  const len = text.length;

  const appendPlain = (slice) => {
    if (slice) {
      parent.appendChild(doc.createTextNode(slice));
    }
  };

  while (index < len) {
    if (text[index] === "`") {
      const close = text.indexOf("`", index + 1);
      if (close !== -1) {
        const codeEl = doc.createElement("code");
        codeEl.textContent = text.slice(index + 1, close);
        parent.appendChild(codeEl);
        index = close + 1;
        continue;
      }
    }

    if (text.startsWith("**", index)) {
      const close = text.indexOf("**", index + 2);
      if (close !== -1 && close > index + 2) {
        const strong = doc.createElement("strong");
        appendInlineNodes(
          strong,
          text.slice(index + 2, close),
          citationSet,
          doc,
          onCitationClick
        );
        parent.appendChild(strong);
        index = close + 2;
        continue;
      }
    }

    if (text[index] === "*" && text[index + 1] !== "*") {
      const close = text.indexOf("*", index + 1);
      if (close !== -1 && close > index + 1) {
        const em = doc.createElement("em");
        appendInlineNodes(
          em,
          text.slice(index + 1, close),
          citationSet,
          doc,
          onCitationClick
        );
        parent.appendChild(em);
        index = close + 1;
        continue;
      }
    }

    if (text[index] === "[") {
      const close = text.indexOf("]", index + 1);
      if (close !== -1) {
        const candidateId = text.slice(index + 1, close);
        // Arbitrary Markdown links `[label](url)` are NOT converted into links;
        // only exact current citation IDs `[L*]`/`[W*]` become in-page jump chips.
        if (citationSet.has(candidateId) && text[close + 1] !== "(") {
          const chip = doc.createElement("a");
          chip.className = "cite-chip";
          chip.setAttribute("href", `#cite-${candidateId}`);
          chip.textContent = `[${candidateId}]`;
          if (typeof onCitationClick === "function") {
            chip.addEventListener("click", (evt) => {
              evt.preventDefault();
              onCitationClick(candidateId);
            });
          }
          parent.appendChild(chip);
          index = close + 1;
          continue;
        }
      }
    }

    let next = len;
    for (const marker of ["`", "**", "*", "["]) {
      const pos = text.indexOf(marker, index + 1);
      if (pos !== -1 && pos < next) {
        next = pos;
      }
    }
    appendPlain(text.slice(index, next));
    index = next;
  }
}

/**
 * Render untrusted answer_text safely as minimal Markdown DOM nodes.
 */
export function renderMarkdownInto(
  container,
  answerText,
  citations = [],
  doc = document,
  onCitationClick = null
) {
  container.textContent = "";
  const citationSet = new Set(
    (Array.isArray(citations) ? citations : [])
      .map((item) => item?.citation_id)
      .filter((id) => typeof id === "string")
  );
  const lines = String(answerText ?? "")
    .replace(/\r\n?/g, "\n")
    .split("\n");

  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i += 1;
      continue;
    }

    const fenceMatch = /^ {0,3}(`{3,}|~{3,})(.*)$/.exec(line);
    if (fenceMatch) {
      const fenceChar = fenceMatch[1][0];
      const fenceLen = fenceMatch[1].length;
      const codeLines = [];
      i += 1;
      while (i < lines.length) {
        const closeLine = lines[i].trim();
        if (
          closeLine.startsWith(fenceChar.repeat(fenceLen)) &&
          closeLine.replaceAll(fenceChar, "").length === 0
        ) {
          i += 1;
          break;
        }
        codeLines.push(lines[i]);
        i += 1;
      }
      const pre = doc.createElement("pre");
      const code = doc.createElement("code");
      code.textContent = codeLines.join("\n");
      pre.appendChild(code);
      container.appendChild(pre);
      continue;
    }

    const headingMatch = /^ {0,3}(#{1,6})\s+(.+?)\s*$/.exec(line);
    if (headingMatch) {
      const level = Math.min(Math.max(headingMatch[1].length + 1, 2), 6);
      const heading = doc.createElement(`h${level}`);
      appendInlineNodes(
        heading,
        headingMatch[2],
        citationSet,
        doc,
        onCitationClick
      );
      container.appendChild(heading);
      i += 1;
      continue;
    }

    if (/^ {0,3}[-*+]\s+/.test(line)) {
      const ul = doc.createElement("ul");
      while (i < lines.length && /^ {0,3}[-*+]\s+/.test(lines[i])) {
        const li = doc.createElement("li");
        const itemText = lines[i].replace(/^ {0,3}[-*+]\s+/, "");
        appendInlineNodes(li, itemText, citationSet, doc, onCitationClick);
        ul.appendChild(li);
        i += 1;
      }
      container.appendChild(ul);
      continue;
    }

    if (/^ {0,3}\d+[.)]\s+/.test(line)) {
      const ol = doc.createElement("ol");
      while (i < lines.length && /^ {0,3}\d+[.)]\s+/.test(lines[i])) {
        const li = doc.createElement("li");
        const itemText = lines[i].replace(/^ {0,3}\d+[.)]\s+/, "");
        appendInlineNodes(li, itemText, citationSet, doc, onCitationClick);
        ol.appendChild(li);
        i += 1;
      }
      container.appendChild(ol);
      continue;
    }

    const paraLines = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^ {0,3}(`{3,}|~{3,})/.test(lines[i]) &&
      !/^ {0,3}#{1,6}\s+/.test(lines[i]) &&
      !/^ {0,3}[-*+]\s+/.test(lines[i]) &&
      !/^ {0,3}\d+[.)]\s+/.test(lines[i])
    ) {
      paraLines.push(lines[i]);
      i += 1;
    }
    const p = doc.createElement("p");
    appendInlineNodes(p, paraLines.join(" "), citationSet, doc, onCitationClick);
    container.appendChild(p);
  }
}

export function formatSourceAnchorParts(anchor, locale = "en") {
  const zh = locale === "zh-CN";
  if (!isPlainObject(anchor)) {
    return [];
  }
  const parts = [];
  if (Number.isInteger(anchor.page_number) && anchor.page_number >= 1) {
    parts.push(zh ? `第 ${anchor.page_number} 页` : `Page ${anchor.page_number}`);
  }
  if (typeof anchor.heading === "string" && anchor.heading.trim()) {
    parts.push(`${zh ? "标题" : "Heading"}: ${anchor.heading}`);
  }
  if (typeof anchor.sheet_name === "string" && anchor.sheet_name.trim()) {
    parts.push(`${zh ? "工作表" : "Sheet"}: ${anchor.sheet_name}`);
  }
  if (typeof anchor.cell_range === "string" && anchor.cell_range.trim()) {
    parts.push(`${zh ? "单元格" : "Range"}: ${anchor.cell_range}`);
  }
  return parts;
}

/**
 * Render Local and Web citation lists safely using DOM nodes & textContent.
 */
export function renderCitationsInto(
  localListEl, webListEl, citations = [], doc = document, locale = "en"
) {
  const zh = locale === "zh-CN";
  localListEl.textContent = "";
  webListEl.textContent = "";

  const localItems = [];
  const webItems = [];
  for (const item of Array.isArray(citations) ? citations : []) {
    if (item?.source_kind === "LOCAL") {
      localItems.push(item);
    } else if (item?.source_kind === "WEB") {
      webItems.push(item);
    }
  }

  const addTitle = (li, citationId, label) => {
    li.setAttribute("tabindex", "-1");
    const title = doc.createElement("div");
    title.className = "citation-title";
    const badge = doc.createElement("code");
    badge.className = "citation-id";
    badge.textContent = citationId;
    title.appendChild(badge);
    const name = doc.createElement("span");
    name.textContent = label;
    title.appendChild(name);
    li.appendChild(title);
  };

  if (localItems.length === 0) {
    const empty = doc.createElement("li");
    empty.className = "muted-meta";
    empty.textContent = zh ? "暂无本地引用。" : "No local citations in this response.";
    localListEl.appendChild(empty);
  } else {
    for (const item of localItems) {
      const li = doc.createElement("li");
      li.className = "citation-item";
      li.id = `cite-${item.citation_id}`;

      addTitle(li, item.citation_id, item.file_name);

      const pathLine = doc.createElement("div");
      pathLine.className = "citation-meta";
      pathLine.textContent = item.evidence_type;
      if (item.relative_source_path !== item.file_name) {
        pathLine.textContent += ` · ${item.relative_source_path}`;
      }
      li.appendChild(pathLine);

      const anchorParts = formatSourceAnchorParts(item.source_anchor, locale);
      if (anchorParts.length > 0) {
        const anchorLine = doc.createElement("div");
        anchorLine.className = "citation-meta";
        anchorLine.textContent = anchorParts.join(" | ");
        li.appendChild(anchorLine);
      }

      localListEl.appendChild(li);
    }
  }

  if (webItems.length === 0) {
    const empty = doc.createElement("li");
    empty.className = "muted-meta";
    empty.textContent = zh ? "暂无网页引用。" : "No Web citations in this response.";
    webListEl.appendChild(empty);
  } else {
    for (const item of webItems) {
      const li = doc.createElement("li");
      li.className = "citation-item";
      li.id = `cite-${item.citation_id}`;

      addTitle(li, item.citation_id, item.title);

      const meta = doc.createElement("div");
      meta.className = "citation-meta";
      const safeUrl = validateWebUrl(item.url);
      if (safeUrl) {
        const domainSpan = doc.createElement("span");
        domainSpan.textContent = `${item.domain} — `;
        meta.appendChild(domainSpan);
        const link = doc.createElement("a");
        link.setAttribute("href", safeUrl);
        link.setAttribute("target", "_blank");
        link.setAttribute("rel", "noopener noreferrer");
        link.textContent = safeUrl;
        meta.appendChild(link);
      } else {
        meta.textContent = `${item.domain} · ${zh ? "已阻止不安全的链接" : "[unsafe URL blocked]"}`;
      }
      li.appendChild(meta);
      webListEl.appendChild(li);
    }
  }
}

export function classifyRuntimeState(statusPayload) {
  if (!statusPayload) {
    return {
      key: "disconnected",
      label: "Disconnected",
      cssClass: "status-disconnected",
      canQuery: false,
      detail: "Disconnected from local AtlasRAG server. Polling for reconnection...",
    };
  }
  const mode = ALLOWED_RUNTIME_MODES.has(statusPayload.mode)
    ? statusPayload.mode
    : "UNKNOWN";
  const ready = statusPayload.ready === true;
  if (mode === "SHUTTING_DOWN") {
    return {
      key: "shutting_down",
      label: "Shutting down",
      cssClass: "status-shutting-down",
      canQuery: false,
      detail: "Server is shutting down. Restart 'atlasrag serve' before querying.",
    };
  }
  if (mode === "BLOCKED") {
    return {
      key: "blocked",
      label: "Blocked",
      cssClass: "status-blocked",
      canQuery: false,
      detail:
        "Runtime is BLOCKED due to unsafe knowledge state. Use CLI 'atlasrag recover'.",
    };
  }
  if (mode === "DRAINING" || mode === "MAINTENANCE") {
    return {
      key: "maintenance",
      label: "Maintenance",
      cssClass: "status-maintenance",
      canQuery: false,
      detail: `Runtime mode is ${mode} via CLI maintenance; queries resume when SERVING.`,
    };
  }
  if (mode === "SERVING" && ready) {
    return {
      key: "ready",
      label: "Ready",
      cssClass: "status-ready",
      canQuery: true,
      detail: `SERVING | query_cache=${statusPayload.query_cache} | active_queries=${statusPayload.active_queries} | knowledge_verified=${statusPayload.knowledge_verified}`,
    };
  }
  if (mode === "SERVING" && !ready) {
    return {
      key: "blocked",
      label: "Not Ready",
      cssClass: "status-blocked",
      canQuery: false,
      detail: `Runtime mode is SERVING but ready=false (knowledge_verified=${statusPayload.knowledge_verified}).`,
    };
  }
  return {
    key: "unknown",
    label: mode,
    cssClass: "status-unknown",
    canQuery: false,
    detail: `Runtime mode is ${mode}.`,
  };
}

/**
 * Page-local controller coordinating serialized sessions, invocation ownership,
 * AbortController cancellation, SSE updates, and bounded health polling.
 */
export function createDemoController(deps = {}) {
  const fetchImpl = deps.fetchImpl ?? ((...args) => fetch(...args));
  const doc = deps.document ?? document;
  const nowFn = deps.nowFn ?? (() => Date.now());
  const pollIntervalMs = deps.pollIntervalMs ?? STATUS_POLL_INTERVAL_MS;
  const sessionTimeoutMs = deps.sessionTimeoutMs ?? SESSION_FETCH_TIMEOUT_MS;
  const refreshCooldownMs = deps.refreshCooldownMs ?? MANUAL_REFRESH_COOLDOWN_MS;
  const elements = deps.elements ?? {};

  // Strictly page-local memory (never sessionStorage/localStorage/cookies).
  let sessionId = null;
  let sessionEpoch = 0;
  let sessionOpSeq = 0;
  let sessionTransitionInFlight = false;
  let pendingNewSessionPromise = null;
  let sessionSerialChain = Promise.resolve();

  let invocationSeq = 0;
  let activeInvocationSeq = 0;
  let activeAbortController = null;
  let queryInFlight = false;
  let runtimeState = classifyRuntimeState(null);
  let lastManualRefreshMs = -Infinity;
  let pollTimer = null;
  let pollInFlight = false;
  let disposed = false;
  let recentTurns = [];
  let currentQueryState = "Idle";
  let queryStateClass = "status-idle";
  let locale = deps.locale ?? "en";
  let statusSnapshot = null;
  let activeQuestion = "";
  let latestCitations = [];
  let progressItems = [];
  let banner = { en: "", zh: "", kind: "info" };
  let currentCacheStatus = null;

  const message = (en, zh) => locale === "zh-CN" ? zh : en;
  const labelFor = (key) =>
    locale === "zh-CN" && Object.hasOwn(ZH, key) ? ZH[key] : key;

  const renderEmptyAnswer = () => {
    if (!elements.answerBody) return;
    const prompts = {
      "Query in progress": [
        "The reviewed answer will appear when execution completes.",
        "执行完成后，此处会显示审阅后的回答。",
      ],
      Failed: ["This query returned no answer.", "本次查询未返回回答。"],
      Cancelled: ["You can submit another question.", "可以继续提交新问题。"],
      Idle: [
        "Submit a question to read the reviewed answer and inspect its citations.",
        "提交问题后，可在此阅读回答并查看引用。",
      ],
    };
    const [en, zh] = prompts[currentQueryState] ?? prompts.Idle;
    elements.answerBody.className = "answer-body empty-state";
    elements.answerBody.textContent = message(en, zh);
  };

  const syncButtons = () => {
    if (!elements.submitBtn || !elements.cancelBtn) {
      return;
    }
    const queryText = elements.queryInput ? elements.queryInput.value : "";
    const hasQuery = typeof queryText === "string" && queryText.trim().length > 0;
    elements.submitBtn.disabled =
      queryInFlight || !runtimeState.canQuery || !hasQuery;
    elements.cancelBtn.disabled = !queryInFlight;
    if (elements.newSessionBtn) {
      elements.newSessionBtn.disabled =
        runtimeState.key === "shutting_down" || sessionTransitionInFlight;
    }
    if (elements.formHint) {
      if (!runtimeState.canQuery) {
        elements.formHint.textContent = runtimeNotice();
      } else if (!sessionId) {
        elements.formHint.textContent =
          message("A session is created when you submit.", "提交问题时会创建会话。");
      } else {
        elements.formHint.textContent = "";
      }
    }
  };

  const renderSessionDisplay = () => {
    if (elements.sessionIdDisplay) {
      elements.sessionIdDisplay.textContent = sessionId ?? "—";
    }
  };

  const setQueryStateBadge = (label, cssClass) => {
    currentQueryState = label;
    queryStateClass = cssClass;
    if (elements.queryStateBadge) {
      elements.queryStateBadge.textContent = labelFor(label);
      elements.queryStateBadge.className = `status-pill ${cssClass}`;
      elements.queryStateBadge.setAttribute("data-state", label);
    }
    if (label !== "Completed") renderEmptyAnswer();
  };

  const showBanner = (en, kind = "info", zh = en) => {
    banner = { en, zh, kind };
    if (!elements.invocationBanner) return;
    const text = message(en, zh);
    elements.invocationBanner.hidden = !text;
    elements.invocationBanner.textContent = text;
    elements.invocationBanner.className = `banner banner-${kind}`;
  };

  const setCacheNote = (cacheStatus) => {
    currentCacheStatus = cacheStatus;
    elements.cacheStatusDisplay?.setAttribute("data-cache", cacheStatus ?? "");
    if (!elements.cacheNote) return;
    const notes = {
      HIT: ["Returned the reviewed answer from this session’s cache.",
        "已从当前会话缓存返回审阅后的回答。"],
      BYPASSED: ["The query ran with the session cache bypassed.", "本次查询绕过了会话缓存。"],
    };
    const note = notes[cacheStatus];
    elements.cacheNote.hidden = !note;
    elements.cacheNote.textContent = note ? message(...note) : "";
  };

  const addTimelineRow = ({ stage, detail, attempt, degraded, tone }) => {
    if (!elements.progressList) return;
    const li = doc.createElement("li");
    li.setAttribute("data-stage", stage);
    if (tone) li.setAttribute("data-tone", tone);
    const title = doc.createElement("strong");
    title.textContent = message(TRACE_LABELS[stage], labelFor(stage));
    li.appendChild(title);
    const status = detail === "ANSWER" ? message("ANSWER", labelFor("ANSWER_ROUTE"))
      : labelFor(detail);
    const parts = [
      status,
      attempt > 1 ? message(`Attempt ${attempt}`, `第 ${attempt} 次`) : null,
      degraded && detail !== "DEGRADED" ? labelFor("DEGRADED") : null,
    ].filter(Boolean);
    if (parts.length) li.appendChild(doc.createTextNode(` · ${parts.join(" · ")}`));
    elements.progressList.appendChild(li);
  };

  const appendProgressItem = (stage, data = {}) => {
    const item = { stage, ...data };
    if (progressItems.length >= MAX_PROGRESS_ITEMS) {
      progressItems.shift();
      if (elements.progressList) {
        elements.progressList.removeChild(elements.progressList.firstElementChild);
      }
    }
    progressItems.push(item);
    addTimelineRow(item);
    if (elements.traceEmpty) elements.traceEmpty.hidden = true;
  };

  const renderHistory = () => {
    if (!elements.recentTurnsBody) return;
    elements.recentTurnsBody.textContent = "";
    if (recentTurns.length === 0) {
      const empty = doc.createElement("li");
      empty.className = "meta";
      empty.textContent = message("No queries on this page yet.", "当前页面暂无查询。");
      elements.recentTurnsBody.appendChild(empty);
    }
    for (const turn of recentTurns) {
      const li = doc.createElement("li");
      const query = doc.createElement("span");
      query.textContent = turn.queryPreview;
      li.appendChild(query);
      const meta = doc.createElement("small");
      meta.textContent = [
        labelFor(turn.state),
        turn.cacheStatus,
        turn.sessionId !== sessionId ? message("Earlier session", "先前会话") : null,
      ].filter(Boolean).join(" · ");
      li.appendChild(meta);
      elements.recentTurnsBody.appendChild(li);
    }
  };

  const recordTurn = (entry) => {
    recentTurns = [entry, ...recentTurns].slice(0, MAX_RECENT_TURNS);
    renderHistory();
  };

  const renderEvidence = (citations) => {
    latestCitations = citations;
    if (!elements.localCitationsList || !elements.webCitationsList) return;
    renderCitationsInto(
      elements.localCitationsList, elements.webCitationsList, citations, doc, locale
    );
    if (elements.webCitationsGroup) {
      elements.webCitationsGroup.hidden = !citations.some((item) => item.source_kind === "WEB");
    }
  };

  const renderDependencies = (depsMap) => {
    if (!elements.dependenciesRow) {
      return;
    }
    elements.dependenciesRow.textContent = "";
    if (!depsMap || typeof depsMap !== "object") {
      return;
    }
    for (const [name, health] of Object.entries(depsMap)) {
      const span = doc.createElement("span");
      const cls =
        health === "HEALTHY"
          ? "dep-healthy"
          : health === "DEGRADED"
            ? "dep-degraded"
            : health === "UNAVAILABLE"
              ? "dep-unavailable"
              : "dep-unknown";
      span.className = `dep-pill ${cls}`;
      span.textContent = `${name} · ${labelFor(health)}`;
      elements.dependenciesRow.appendChild(span);
    }
  };

  const runtimeNotice = () => {
    const notices = {
      Disconnected: "本地服务连接中断，正在定期尝试重连。",
      Blocked: "知识状态需要检查。请使用 CLI 执行 atlasrag recover。",
      "Not Ready": "服务暂不可用，等待知识状态校验。",
      Maintenance: "服务正在维护，恢复就绪后可继续查询。",
      "Shutting down": "服务正在关闭，请重新运行 atlasrag serve 后查询。",
      STARTING: "服务正在启动。",
      UNKNOWN: "暂时无法确认服务状态。",
    };
    return message(runtimeState.detail, notices[runtimeState.label] ?? runtimeState.detail);
  };

  const applyRuntimeStatus = (statusPayload) => {
    statusSnapshot = statusPayload;
    runtimeState = classifyRuntimeState(statusPayload);
    if (elements.runtimeBadge) {
      elements.runtimeBadge.textContent = labelFor(runtimeState.label);
      elements.runtimeBadge.setAttribute("data-state", runtimeState.key);
      elements.runtimeBadge.title = runtimeNotice();
      elements.runtimeBadge.className = `status-pill ${runtimeState.cssClass}`;
    }
    if (elements.runtimeDetail) {
      elements.runtimeDetail.textContent = statusPayload
        ? [
          statusPayload.mode,
          statusPayload.query_cache && message(
            `Cache ${statusPayload.query_cache}`, `查询缓存 ${statusPayload.query_cache}`
          ),
          Number.isInteger(statusPayload.active_queries) && message(
            `Active queries ${statusPayload.active_queries}`, `执行中 ${statusPayload.active_queries}`
          ),
        ].filter((part) => part !== undefined && part !== false).join(" · ")
        : runtimeNotice();
    }
    renderDependencies(statusPayload?.dependencies ?? null);
    syncButtons();
  };

  const resetInvocationView = () => {
    setQueryStateBadge("Idle", "status-idle");
    if (elements.traceIdDisplay) elements.traceIdDisplay.textContent = "—";
    if (elements.cacheStatusDisplay) elements.cacheStatusDisplay.textContent = "—";
    if (elements.elapsedMsDisplay) elements.elapsedMsDisplay.textContent = "—";
    setCacheNote(null);
    showBanner("");
    progressItems = [];
    if (elements.progressList) elements.progressList.textContent = "";
    if (elements.traceEmpty) elements.traceEmpty.hidden = false;
    renderEvidence([]);
  };

  const runSerializedSessionOp = (fn) => {
    const next = sessionSerialChain.then(fn, fn);
    sessionSerialChain = next.catch(() => {});
    return next;
  };

  const executeSessionRequestWithTimeout = async (url, init, operation) => {
    const controller = new AbortController();
    let timerId = null;
    let activeResponse = null;
    const timeoutPromise = new Promise((_, reject) => {
      timerId = setTimeout(() => {
        sessionOpSeq += 1;
        controller.abort();
        try {
          void activeResponse?.body?.cancel?.();
        } catch {
          // Ignore body cancel failures on already-closed or synthetic responses.
        }
        reject(
          new Error(
            `SESSION_REQUEST_TIMEOUT: Session request timed out after ${sessionTimeoutMs} ms.`
          )
        );
      }, sessionTimeoutMs);
    });
    const runAttempt = async () => {
      const res = await fetchImpl(url, { ...init, signal: controller.signal });
      activeResponse = res;
      if (typeof operation === "function") {
        return await operation(res);
      }
      return res;
    };
    try {
      return await Promise.race([runAttempt(), timeoutPromise]);
    } finally {
      if (timerId !== null) {
        clearTimeout(timerId);
      }
    }
  };

  const createServerSessionUnlocked = async () => {
    const myOpSeq = ++sessionOpSeq;
    return await executeSessionRequestWithTimeout(
      "./api/v1/sessions",
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-AtlasRAG-Client": "web",
        },
        body: JSON.stringify({ client_kind: "web" }),
      },
      async (res) => {
        if (disposed || myOpSeq !== sessionOpSeq) {
          throw new Error("SESSION_SUPERSEDED: Session creation was superseded.");
        }
        if (!res.ok) {
          let apiErr = null;
          try {
            apiErr = parseApiErrorPayload(await res.json());
          } catch {
            apiErr = null;
          }
          if (disposed || myOpSeq !== sessionOpSeq) {
            throw new Error("SESSION_SUPERSEDED: Session creation was superseded.");
          }
          throw new Error(
            apiErr ? `${apiErr.error_code}: ${apiErr.message}` : `HTTP ${res.status}`
          );
        }
        const created = await res.json();
        if (disposed || myOpSeq !== sessionOpSeq) {
          throw new Error("SESSION_SUPERSEDED: Session creation was superseded.");
        }
        if (
          !isPlainObject(created) ||
          typeof created.session_id !== "string" ||
          !created.session_id.startsWith("web_")
        ) {
          throw new Error("Server returned an invalid session payload.");
        }
        sessionId = created.session_id;
        sessionEpoch += 1;
        renderSessionDisplay();
        renderHistory();
        syncButtons();
        return sessionId;
      }
    );
  };

  const ensureSession = (expectedInvocationSeq = null) =>
    runSerializedSessionOp(async () => {
      if (
        disposed ||
        (expectedInvocationSeq !== null && expectedInvocationSeq !== invocationSeq)
      ) {
        return null;
      }
      if (sessionId) {
        return sessionId;
      }
      return createServerSessionUnlocked();
    });

  const invalidateSessionIfMatches = (staleId, expectedEpoch) =>
    runSerializedSessionOp(async () => {
      if (sessionEpoch === expectedEpoch && sessionId === staleId) {
        sessionId = null;
        sessionEpoch += 1;
        sessionOpSeq += 1;
        renderSessionDisplay();
        syncButtons();
      }
    });

  const newSession = () => {
    if (pendingNewSessionPromise) {
      return pendingNewSessionPromise;
    }

    // 1 & 2. Cancel active invocation and coalesce rapid New Session actions immediately.
    invocationSeq += 1;
    activeInvocationSeq = 0;
    queryInFlight = false;
    if (activeAbortController) {
      const controller = activeAbortController;
      activeAbortController = null;
      controller.abort();
    }
    sessionTransitionInFlight = true;
    sessionOpSeq += 1;
    const oldId = sessionId;
    sessionId = null;
    sessionEpoch += 1;
    renderSessionDisplay();
    resetInvocationView();
    syncButtons();

    const transitionPromise = runSerializedSessionOp(async () => {
      try {
        // 3. Best-effort close old server session within bounded timeout without touching Redis.
        if (oldId) {
          try {
            await executeSessionRequestWithTimeout(
              `./api/v1/sessions/${encodeURIComponent(oldId)}`,
              {
                method: "DELETE",
                headers: { "X-AtlasRAG-Client": "web" },
              }
            );
          } catch {
            // Best-effort close; server TTL remains authoritative.
          }
        }
        if (disposed) {
          return null;
        }
        // 4 & 5. Obtain a fresh server-issued web_* session.
        return await createServerSessionUnlocked();
      } catch (err) {
        if (!disposed) {
          showBanner(
            `Unable to establish a new session: ${err?.message ?? "unknown error"}`,
            "error"
          );
        }
        return null;
      } finally {
        if (pendingNewSessionPromise === transitionPromise) {
          pendingNewSessionPromise = null;
          sessionTransitionInFlight = false;
          syncButtons();
        }
      }
    });
    pendingNewSessionPromise = transitionPromise;
    return transitionPromise;
  };

  const refreshStatus = async ({ manual = false } = {}) => {
    if (disposed || pollInFlight) {
      return null;
    }
    if (manual) {
      const elapsed = nowFn() - lastManualRefreshMs;
      if (elapsed < refreshCooldownMs) {
        return null;
      }
      lastManualRefreshMs = nowFn();
    }
    pollInFlight = true;
    try {
      const path = manual ? "./api/v1/status?refresh=true" : "./api/v1/status";
      const signal =
        typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function"
          ? AbortSignal.timeout(STATUS_FETCH_TIMEOUT_MS)
          : undefined;
      const res = await fetchImpl(path, {
        method: "GET",
        headers: { Accept: "application/json" },
        signal,
      });
      if (res.status === 503) {
        try {
          const err = parseApiErrorPayload(await res.json());
          if (err?.error_code === "RUNTIME_SHUTTING_DOWN") {
            applyRuntimeStatus({ mode: "SHUTTING_DOWN", ready: false });
            return null;
          }
        } catch {
          // Fall through to live probe if needed.
        }
      }
      if (!res.ok) {
        applyRuntimeStatus(null);
        return null;
      }
      const payload = await res.json();
      applyRuntimeStatus(payload);
      return payload;
    } catch {
      applyRuntimeStatus(null);
      return null;
    } finally {
      pollInFlight = false;
    }
  };

  const scheduleNextPoll = () => {
    if (disposed) {
      return;
    }
    if (pollTimer !== null) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
    if (doc.visibilityState === "hidden") {
      return;
    }
    pollTimer = setTimeout(async () => {
      pollTimer = null;
      if (!disposed && doc.visibilityState !== "hidden") {
        await refreshStatus({ manual: false });
      }
      scheduleNextPoll();
    }, pollIntervalMs);
  };

  const cancelActiveQuery = () => {
    if (!queryInFlight) {
      return;
    }
    // Advance ownership immediately so any delayed completion/error from the
    // aborted invocation is ignored cleanly.
    invocationSeq += 1;
    activeInvocationSeq = 0;
    queryInFlight = false;
    const controller = activeAbortController;
    activeAbortController = null;
    if (controller) {
      controller.abort();
    }
    setQueryStateBadge("Cancelled", "status-cancelled");
    showBanner(
      "Cancelled in the browser. Server resources are not confirmed settled yet.",
      "warn",
      "浏览器已取消请求，服务端仍在确认资源是否已释放。"
    );
    appendProgressItem("CANCELLED", { tone: "warn" });
    recordTurn({
      state: "Cancelled",
      sessionId: sessionId ?? "none",
      cacheStatus: null,
      elapsedMs: null,
      traceId: elements.traceIdDisplay?.textContent || "—",
      queryPreview: activeQuestion.slice(0, 72),
    });
    syncButtons();
  };

  const submitQuery = async () => {
    if (queryInFlight) {
      return;
    }
    const rawQuery = elements.queryInput ? elements.queryInput.value : "";
    const rawFilters = {
      file_name: elements.filterFileName?.value ?? "",
      source_type: elements.filterSourceType?.value ?? "",
      sheet_name: elements.filterSheetName?.value ?? "",
    };

    if (!rawQuery.trim()) {
      setQueryStateBadge("Failed", "status-failed");
      showBanner("Please enter a non-empty question before submitting.", "error");
      return;
    }

    const mySeq = ++invocationSeq;
    activeInvocationSeq = mySeq;
    queryInFlight = true;
    const controller = new AbortController();
    activeAbortController = controller;

    resetInvocationView();
    setQueryStateBadge("Query in progress", "status-progress");
    activeQuestion = rawQuery;
    showBanner("Submitting to the local runtime…", "info", "正在提交至本地服务…");
    syncButtons();

    const isOwner = (expectedEpoch) =>
      !disposed && mySeq === invocationSeq && sessionEpoch === expectedEpoch;

    let activeSessionId = null;
    let activeEpoch = null;
    let validator = null;
    let pendingTerminal = null;

    const commitTerminal = (terminal) => {
      if (terminal.kind === "final") {
        const fin = terminal.payload;
        setQueryStateBadge("Completed", "status-completed");
        showBanner("");
        if (elements.traceIdDisplay) {
          elements.traceIdDisplay.textContent = fin.trace_id;
        }
        if (elements.cacheStatusDisplay) {
          elements.cacheStatusDisplay.textContent = fin.cache_status;
        }
        if (elements.elapsedMsDisplay) {
          elements.elapsedMsDisplay.textContent = `${fin.elapsed_ms.toFixed(1)} ms`;
        }
        setCacheNote(fin.cache_status);
        appendProgressItem(fin.cache_status === "HIT" ? "CACHE_RETURN" : "FINAL", {
          detail: fin.cache_status,
        });
        if (elements.answerBody) {
          elements.answerBody.className = "answer-body";
          renderMarkdownInto(
            elements.answerBody,
            fin.response.answer_text,
            fin.response.citations,
            doc,
            (citationId) => {
              const target = doc.getElementById(`cite-${citationId}`);
              if (target) {
                for (const el of doc.querySelectorAll(".citation-item.highlighted")) {
                  el.classList.remove("highlighted");
                }
                target.classList.add("highlighted");
                target.focus({ preventScroll: true });
                target.scrollIntoView({ block: "nearest" });
              }
            }
          );
        }
        renderEvidence(fin.response.citations);
        recordTurn({
          state: "Completed",
          sessionId: fin.session_id,
          cacheStatus: fin.cache_status,
          elapsedMs: fin.elapsed_ms,
          traceId: fin.trace_id,
          queryPreview: rawQuery.slice(0, 72),
        });
      } else if (terminal.kind === "error") {
        const errEv = terminal.payload;
        if (errEv.trace_id && elements.traceIdDisplay) {
          elements.traceIdDisplay.textContent = errEv.trace_id;
        }
        setQueryStateBadge("Failed", "status-failed");
        showBanner(`${errEv.error_code}: ${errEv.message}`, "error");
        appendProgressItem("ERROR", { detail: errEv.error_code, tone: "error" });
        recordTurn({
          state: "Failed",
          sessionId: activeSessionId,
          cacheStatus: null,
          elapsedMs: null,
          traceId: errEv.trace_id ?? "—",
          queryPreview: rawQuery.slice(0, 72),
        });
      }
    };

    try {
      activeSessionId = await ensureSession(mySeq);
      activeEpoch = sessionEpoch;
      if (!activeSessionId || mySeq !== invocationSeq || activeEpoch !== sessionEpoch) {
        return;
      }

      const { body } = buildQueryPayload(activeSessionId, rawQuery, rawFilters);
      validator = createInvocationStreamValidator(activeSessionId);

      const response = await fetchImpl("./api/v1/query/stream", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "text/event-stream",
          "X-AtlasRAG-Client": "web",
        },
        body,
        signal: controller.signal,
      });

      if (!isOwner(activeEpoch)) {
        return;
      }

      const contentType = (response.headers.get("content-type") || "").toLowerCase();
      if (!response.ok || !contentType.startsWith("text/event-stream")) {
        let errorPayload = null;
        try {
          errorPayload = parseApiErrorPayload(await response.json());
        } catch {
          errorPayload = null;
        }
        if (!isOwner(activeEpoch)) {
          return;
        }
        const code = errorPayload?.error_code ?? `HTTP_${response.status}`;
        const msg =
          errorPayload?.message ??
          `Server rejected request with HTTP ${response.status}.`;
        if (response.status === 404 && code === "SESSION_NOT_FOUND") {
          await invalidateSessionIfMatches(activeSessionId, activeEpoch);
          if (mySeq !== invocationSeq) {
            return;
          }
          setQueryStateBadge("Failed", "status-failed");
          showBanner(
            `SESSION_NOT_FOUND: ${msg} A new session will be issued on your next submit (not auto-replayed).`,
            "error"
          );
          return;
        }
        if (errorPayload?.trace_id && elements.traceIdDisplay) {
          elements.traceIdDisplay.textContent = errorPayload.trace_id;
        }
        setQueryStateBadge("Failed", "status-failed");
        showBanner(`${code}: ${msg}`, "error");
        recordTurn({
          state: "Failed",
          sessionId: activeSessionId,
          cacheStatus: null,
          elapsedMs: null,
          traceId: errorPayload?.trace_id ?? "—",
          queryPreview: rawQuery.slice(0, 72),
        });
        return;
      }

      await parseSseStream(response.body, async (eventName, dataText) => {
        if (!isOwner(activeEpoch)) {
          throw new DOMException("Aborted", "AbortError");
        }
        const checked = validator.acceptEvent(eventName, dataText);
        if (checked.kind === "accepted") {
          if (elements.traceIdDisplay) {
            elements.traceIdDisplay.textContent = checked.payload.trace_id;
          }
          showBanner("Query accepted. Waiting for results…", "info", "已受理，正在等待结果…");
          appendProgressItem("ACCEPTED");
        } else if (checked.kind === "progress") {
          const ev = checked.payload;
          appendProgressItem(ev.stage, {
            detail: ev.status,
            attempt: ev.attempt,
            degraded: ev.degraded,
            tone: ev.degraded || ev.status === "UNAVAILABLE" ? "warn" : undefined,
          });
        } else if (checked.kind === "final" || checked.kind === "error") {
          // Hold terminal outcome until EOF validates cleanly with zero trailing protocol defects.
          pendingTerminal = checked;
        }
      });

      if (!isOwner(activeEpoch)) {
        return;
      }
      if (!pendingTerminal || !validator.hasTerminal) {
        setQueryStateBadge("Failed", "status-failed");
        showBanner(
          "STREAM_INTERRUPTED: Stream closed before a terminal final or error event was received.",
          "error"
        );
        appendProgressItem("INTERRUPTED", { tone: "error" });
        recordTurn({
          state: "Failed",
          sessionId: activeSessionId,
          cacheStatus: null,
          elapsedMs: null,
          traceId: validator.traceId ?? "—",
          queryPreview: rawQuery.slice(0, 72),
        });
        return;
      }
      validator.requireTerminal();
      commitTerminal(pendingTerminal);
    } catch (error) {
      if (
        error?.name === "AbortError" ||
        !isOwner(activeEpoch ?? sessionEpoch)
      ) {
        return;
      }
      setQueryStateBadge("Failed", "status-failed");
      showBanner(
        error?.message || "Query failed due to a network or parsing error.",
        "error"
      );
      recordTurn({
        state: "Failed",
        sessionId: activeSessionId ?? "none",
        cacheStatus: null,
        elapsedMs: null,
        traceId: validator?.traceId ?? "—",
        queryPreview: rawQuery.slice(0, 72),
      });
    } finally {
      if (mySeq === activeInvocationSeq) {
        activeInvocationSeq = 0;
        queryInFlight = false;
        activeAbortController = null;
        syncButtons();
        void refreshStatus({ manual: false });
      }
    }
  };

  const updateCharCount = () => {
    if (!elements.queryInput || !elements.charCount) {
      return;
    }
    const value = elements.queryInput.value;
    const bytes = utf8ByteLength(value);
    elements.charCount.textContent = message(
      `${value.length} chars / ${bytes} bytes`, `${value.length} 字符 / ${bytes} 字节`
    );
    syncButtons();
  };

  const setLocale = (value) => {
    locale = value;
    applyRuntimeStatus(statusSnapshot);
    setQueryStateBadge(currentQueryState, queryStateClass);
    showBanner(banner.en, banner.kind, banner.zh);
    setCacheNote(currentCacheStatus);
    renderEvidence(latestCitations);
    renderHistory();
    if (elements.progressList) elements.progressList.textContent = "";
    for (const item of progressItems) addTimelineRow(item);
    updateCharCount();
  };

  const init = async () => {
    resetInvocationView();
    renderSessionDisplay();
    renderHistory();
    updateCharCount();

    if (elements.queryForm) {
      elements.queryForm.addEventListener("submit", (evt) => {
        evt.preventDefault();
        void submitQuery();
      });
    }
    if (elements.queryInput) {
      elements.queryInput.addEventListener("input", updateCharCount);
      elements.queryInput.addEventListener("keydown", (evt) => {
        if (!evt.isComposing && (evt.ctrlKey || evt.metaKey) && evt.key === "Enter") {
          evt.preventDefault();
          void submitQuery();
        }
      });
    }
    if (elements.cancelBtn) {
      elements.cancelBtn.addEventListener("click", cancelActiveQuery);
    }
    if (elements.newSessionBtn) {
      elements.newSessionBtn.addEventListener("click", () => {
        void newSession();
      });
    }
    if (elements.refreshStatusBtn) {
      elements.refreshStatusBtn.addEventListener("click", () => {
        void refreshStatus({ manual: true });
      });
    }
    if (elements.clearFiltersBtn) {
      elements.clearFiltersBtn.addEventListener("click", () => {
        if (elements.filterFileName) elements.filterFileName.value = "";
        if (elements.filterSourceType) elements.filterSourceType.value = "";
        if (elements.filterSheetName) elements.filterSheetName.value = "";
      });
    }
    if (typeof doc.addEventListener === "function") {
      doc.addEventListener("visibilitychange", () => {
        if (doc.visibilityState === "hidden") {
          if (pollTimer !== null) {
            clearTimeout(pollTimer);
            pollTimer = null;
          }
        } else {
          void refreshStatus({ manual: false });
          scheduleNextPoll();
        }
      });
    }

    await refreshStatus({ manual: false });
    if (runtimeState.key !== "disconnected" && runtimeState.key !== "shutting_down") {
      try {
        await ensureSession();
      } catch {
        // Session will be acquired on explicit New Session or next Submit.
      }
    }
    scheduleNextPoll();
  };

  const dispose = () => {
    disposed = true;
    invocationSeq += 1;
    sessionOpSeq += 1;
    pendingNewSessionPromise = null;
    sessionTransitionInFlight = false;
    if (pollTimer !== null) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
    if (activeAbortController) {
      activeAbortController.abort();
      activeAbortController = null;
    }
  };

  return {
    init,
    dispose,
    submitQuery,
    cancelActiveQuery,
    newSession,
    refreshStatus,
    ensureSession,
    setLocale,
    getState: () => ({
      sessionId,
      sessionEpoch,
      invocationSeq,
      queryInFlight,
      currentQueryState,
      runtimeState,
      recentTurns: [...recentTurns],
    }),
  };
}

if (typeof window !== "undefined" && typeof document !== "undefined") {
  const bootstrap = () => {
    const controller = createDemoController({
      document,
      locale: document.documentElement.lang,
      elements: {
        runtimeBadge: document.getElementById("runtime-badge"),
        runtimeDetail: document.getElementById("runtime-detail"),
        dependenciesRow: document.getElementById("dependencies-row"),
        sessionIdDisplay: document.getElementById("session-id-display"),
        newSessionBtn: document.getElementById("new-session-btn"),
        refreshStatusBtn: document.getElementById("refresh-status-btn"),
        queryForm: document.getElementById("query-form"),
        queryInput: document.getElementById("query-input"),
        charCount: document.getElementById("char-count"),
        filterFileName: document.getElementById("filter-file-name"),
        filterSourceType: document.getElementById("filter-source-type"),
        filterSheetName: document.getElementById("filter-sheet-name"),
        clearFiltersBtn: document.getElementById("clear-filters-btn"),
        submitBtn: document.getElementById("submit-btn"),
        cancelBtn: document.getElementById("cancel-btn"),
        formHint: document.getElementById("form-hint"),
        queryStateBadge: document.getElementById("query-state-badge"),
        traceIdDisplay: document.getElementById("trace-id-display"),
        cacheStatusDisplay: document.getElementById("cache-status-display"),
        elapsedMsDisplay: document.getElementById("elapsed-ms-display"),
        cacheNote: document.getElementById("cache-note"),
        invocationBanner: document.getElementById("invocation-banner"),
        progressList: document.getElementById("progress-list"),
        traceEmpty: document.getElementById("trace-empty"),
        answerBody: document.getElementById("answer-body"),
        localCitationsList: document.getElementById("local-citations-list"),
        webCitationsList: document.getElementById("web-citations-list"),
        webCitationsGroup: document.getElementById("web-citations-group"),
        recentTurnsBody: document.getElementById("recent-turns-body"),
      },
    });
    const languageButton = document.getElementById("language-btn");
    const localizations = [];
    for (const [marker, attribute] of [
      ["data-en", null],
      ["data-en-placeholder", "placeholder"],
      ["data-en-aria-label", "aria-label"],
    ]) {
      for (const el of document.querySelectorAll(`[${marker}]`)) {
        localizations.push({
          el, attribute,
          zh: attribute ? el.getAttribute(attribute) : el.textContent,
          en: el.getAttribute(marker),
        });
      }
    }
    const setLanguageButton = (english) => {
      languageButton.textContent = english ? "中文" : "EN";
      languageButton.lang = english ? "zh-CN" : "en";
      languageButton.setAttribute("aria-label", english ? "切换至中文" : "Switch to English");
    };
    setLanguageButton(false);
    languageButton.addEventListener("click", () => {
      const english = document.documentElement.lang === "zh-CN";
      const locale = english ? "en" : "zh-CN";
      document.documentElement.lang = locale;
      document.title = english ? "AtlasRAG Knowledge Workbench" : "AtlasRAG 知识工作台";
      for (const { el, attribute, en, zh } of localizations) {
        const translated = english ? en : zh;
        if (attribute) el.setAttribute(attribute, translated);
        else el.textContent = translated;
      }
      setLanguageButton(english);
      controller.setLocale(locale);
    });
    document.getElementById("inspection-link").addEventListener("click", () => {
      document.getElementById("trace-panel").open = true;
    });
    void controller.init();
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bootstrap, { once: true });
  } else {
    bootstrap();
  }
}
