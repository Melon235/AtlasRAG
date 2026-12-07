# AtlasRAG Knowledge Workbench

[简体中文](workbench.md) | English | [Documentation](README.en.md)

![AtlasRAG Knowledge Workbench in English](assets/workbench/08-workbench-en.png)

## Use the workbench

1. Start the local runtime and index your documents using the [launch guide](web-demo-launch.md). The header shows runtime readiness.
2. Ask a question and optionally scope it by filename, file format, or sheet name. Submit with the button or `Ctrl/⌘+Enter`. You can cancel a running query and submit another.
3. Select a citation marker to focus its returned source. The evidence panel shows canonical anchors when available.
4. Expand the inspector for SSE progress, cache status, elapsed time, and trace ID. Runtime and session details show dependency health, session ID, and a refresh action.
5. Start a new session for a fresh cache scope. Recent queries stay in the page and run independently. The header switches the interface between English and Chinese.

## Gallery

| Screenshot | What it shows |
| --- | --- |
| [01 · Workbench overview](assets/workbench/01-workbench-overview.png) | Question, reviewed answer, evidence, and execution inspector |
| [02 · Grounded answer](assets/workbench/02-grounded-answer.png) | Reviewed answer with inline citations |
| [03 · Cross-document retrieval](assets/workbench/03-cross-document-retrieval.png) | Parent-text evidence from Aurora TXT and Helios Markdown |
| [04 · Table citation](assets/workbench/04-table-citations.png) | Active filters and the canonical `Telemetry & Ports` anchor |
| [05 · Session cache](assets/workbench/05-session-cache.png) | Exact HIT returning the cached reviewed answer |
| [06 · Retrieval trace](assets/workbench/06-retrieval-trace.png) | Timeline based on observed SSE events |
| [07 · Cancellation recovery](assets/workbench/07-cancellation-recovery.png) | Successful follow-up with the cancelled query in page history |
| [English desktop](assets/workbench/08-workbench-en.png) · [Chinese mobile](assets/workbench/09-workbench-mobile.png) | Language switching and responsive stacking |

## Capture provenance

Captured on 2026-12-03 with Playwright 1.60.0 and Chromium 148.0.7778.96 against the same-origin FastAPI workbench. The run reused the `OD12-02` synthetic corpus and seven local-first cases with isolated PostgreSQL, Milvus, Redis and CUDA Qwen3/BGE. A deterministic local MockTransport handled query construction and generation. The screenshots record that run's queries, identifiers, and elapsed times. See the [original captures](assets/screenshots/PROVENANCE.md) and [experiment report](experiments/EXPERIMENT_REPORT.en.md) for historical real-model results.

The existing [zero-paid Chromium qualification](../tests/integration/test_stage12_wpb1_diagnostics.py) ran `test_s12_wpb1_zero_paid_production_chromium_qualification`. The selected states were captured after changing the viewport, language, or disclosure state. The main desktop view is 1600×1000. The standard desktop capture uses 1280×800, and the full-page mobile view uses a 390×844 viewport. Additional checks used 1024×768, 768×1024, and 320×800 viewports. [Screenshot SHA-256](assets/workbench/SHA256SUMS)
