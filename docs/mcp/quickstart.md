# Connect a local MCP client

Use a checkout of `stage/13-enterprise-mcp`, Python 3.11 and the locked environment (`uv sync --frozen`). Configure the trusted issuer and audience for both modes. For the built-in HS256 verifier, supply the issuer's strong random signing secret through the server environment. Clients receive only short-lived signed tokens.

```bash
export ATLASRAG_MCP_ENABLED=true
export ATLASRAG_MCP_AUTH_MODE=HS256_SHARED_SECRET
export ATLASRAG_MCP_ISSUER=atlas-control-plane
export ATLASRAG_MCP_AUDIENCE=atlas-rag-mcp
export ATLASRAG_MCP_MAX_TOKEN_TTL_SECONDS=300
: "${ATLASRAG_MCP_HS256_SECRET:?Inject the issuer signing secret into the server environment}"
```

With the default claim names the issuer supplies `iss`, `aud`, `sub`, integer `iat` and `exp`, `atlasrag_domains` (array), `security_clearance` and optional `roles` (array). For the following publication authorize domain `finance`, clearance `INTERNAL` and role `policy-reader`. The principal ID defaults to `sub`.

## Local Directory Mode

Prepare an isolated published directory, then start the loopback service.

```bash
corpus=$(mktemp -d)
printf 'Finance policy requires two reviewers.\n' > "$corpus/policy.md"
cat > "$corpus/.atlasrag-mcp.json" <<'JSON'
{"documents":[{"path":"policy.md","domain_id":"finance","classification":"INTERNAL","acl_principals":["policy-reader"],"document_version":"business-1"}]}
JSON
uv run --frozen atlasrag mcp-serve --host 127.0.0.1 --port 8102 --knowledge-dir "$corpus"
```

The publisher controls the manifest (override with `--manifest`). The service checks regular files and file identity, scans Markdown and TXT, splits long text and scores passages locally. Its epochs and cache live in this process.

## Shared Runtime Mode

Prepare the existing [runtime installation](../web-demo-launch.md). Apply both Stage 13 migrations (`make migrate` against the intended database), initialize each domain through the control plane, assign document ACLs, and build and verify the `schema-v2-acl` index. Set `part_i.milvus_schema_version` in RuntimeConfig and `ATLASRAG_MILVUS_SCHEMA_VERSION` for readiness checks. Supply a JSON publication manifest whose `documents` array maps each published `document_id` and `revision_id` to its `document_version`.

```bash
export ATLASRAG_MCP_PUBLICATION_MANIFEST_PATH=/srv/atlasrag/publication-versions.json
uv run --no-sync atlasrag serve --config /srv/atlasrag/runtime.json
```

The default factory loads business versions on host startup. Restart after changing the map or inject a maintained version provider through a custom service. Both retrieval paths use the host's admission, maintenance and cancellation coordination. Configure access to the legacy application routes before serving protected corpora. [Deployment boundaries](security-model.md)

## Call the tool

In a client shell, set `MCP_TOKEN` to a token issued for this caller. Use the configured host port for Shared Runtime Mode. The default MCP mount is `/mcp`.

```bash
endpoint=http://127.0.0.1:8102/mcp
rpc() {
  curl -sS -H "Authorization: Bearer $MCP_TOKEN" -H 'Content-Type: application/json' --data "$1" "$endpoint"
}
rpc '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}'
rpc '{"jsonrpc":"2.0","method":"notifications/initialized"}'
rpc '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
rpc '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"search_domain_docs","arguments":{"query":"policy","requested_domains":["finance"]}}}'
```

Configuration precedence is JSON file (`ATLASRAG_MCP_CONFIG` or directory CLI `--mcp-config`), then `ATLASRAG_MCP_CONFIG_JSON`, then per-field `ATLASRAG_MCP_*` values. [Configuration schema](../../src/atlasrag/mcp/config.py)
