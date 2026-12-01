# Stage 12 WP-B Handoff & Readiness Checklist

Status: **WP-A Complete / WP-B Not Authorized**

## Prerequisites Before Authorizing WP-B

1. **Owner Authorization Gate**
   - Explicit owner approval for real local GPU model downloads/execution, real synthetic fixture ingestion (`OD12-02` corpus/query closure), and bounded DeepSeek API spend (`OD12-03` budget decision).
2. **Python Environment & Local Model Cache**
   - Install `indexing-embedding` extras (`torch`, `transformers`, `huggingface_hub`) into the dedicated runtime environment and pre-populate pinned `Qwen3-Embedding-0.6B` and `bge-reranker-v2-m3` snapshots into `~/.cache/huggingface/hub/` cleanly without mutating frozen WP-A contracts.
3. **Host Resource Budget & Staged Validation**
   - Observed local baseline at Stage 12 WP-A inspection: NVIDIA RTX 3070 Laptop GPU (`8,192 MiB` total VRAM; ~`4,599 MiB` free) and WSL2 memory (~`7.6 GiB` total; ~`4.4 GiB` available).
   - Verify whether FP16 concurrent `Qwen3-Embedding-0.6B` + `bge-reranker-v2-m3` residency + local PostgreSQL/Milvus/Redis/SearXNG fits safely without OOM/WSL2 swap exhaustion; stage or cap concurrency before live browser tests if needed.
4. **Live Stack Services**
   - Prepare isolated or clean local `postgres`, `redis`, `etcd`, `minio`, `milvus`, and `searxng` instances (`deploy/local/compose.yaml`), plus real `DEEPSEEK_API_KEY` only after owner budget approval.
5. **Corpus & Acceptance Execution Scope**
   - Finalize the four-file synthetic Markdown/TXT corpus (`OD12-02` hashes & registered query matrix), capture 5+ real-model screenshots + WP-C `Stage 12` closeout audit (`14/14` acceptance items) before proceeding to Stage 13 MCP.
