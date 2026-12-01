#!/usr/bin/env bash
set -Eeuo pipefail

script_directory=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
repository_root=$(cd -- "${script_directory}/.." && pwd)
cd "${repository_root}"

unset LANGSMITH_API_KEY LANGCHAIN_API_KEY LANGSMITH_ENDPOINT LANGCHAIN_ENDPOINT
export LANGSMITH_TRACING=false
export LANGSMITH_TRACING_V2=false
export LANGCHAIN_TRACING=false
export LANGCHAIN_TRACING_V2=false

if [[ "${ATLASRAG_WPB1_APPROVED:-}" != "1" || "${ATLASRAG_WPB1_ALLOW_PAID_DEEPSEEK:-}" != "1" ]]; then
    printf '%s\n' "WP-B1 live execution is blocked: explicit owner authorization env flags missing." >&2
    exit 2
fi
for required_var in \
    ATLASRAG_WPB1_APPROVAL_REFERENCE \
    ATLASRAG_WPB1_APPROVAL_PROVENANCE \
    ATLASRAG_WPB1_QUALIFIED_COMMIT \
    ATLASRAG_WPB1_EXPECTED_MANIFEST_DIGEST \
    ATLASRAG_WPB1_OFFLINE_QUALIFICATION_ID \
    ATLASRAG_WPB1_PRICING_CONFIRMED_AT \
    DEEPSEEK_API_KEY
do
    if [[ -z "${!required_var:-}" ]]; then
        printf '%s\n' "WP-B1 live execution requires non-empty ${required_var}." >&2
        exit 2
    fi
done

wpb_python=${WPB_PYTHON:-/home/melon/.cache/atlasrag-wpb-venv/bin/python}
if [[ ! -x "${wpb_python}" ]]; then
    printf '%s\n' "Missing isolated WP-B CUDA Python environment at ${wpb_python}" >&2
    exit 2
fi

COMPOSE_FILE=${COMPOSE_FILE:-deploy/local/compose.yaml}
runtime_dir=$(mktemp -d "${TMPDIR:-/tmp}/atlasrag-stage12-wpb1.XXXXXX")
meta_file=""
cleanup_armed=0
lock_pid=""

cleanup() {
    exit_code=$?
    trap - EXIT INT TERM
    if ((cleanup_armed)) && [[ -n "${meta_file}" && -f "${meta_file}" ]]; then
        cleanup_exit_code=0
        if ((exit_code != 0)); then
            "${wpb_python}" scripts/stage10_isolation.py cleanup --meta "${meta_file}" --show-logs || cleanup_exit_code=$?
        else
            "${wpb_python}" scripts/stage10_isolation.py cleanup --meta "${meta_file}" || cleanup_exit_code=$?
        fi
        if ((exit_code == 0 && cleanup_exit_code != 0)); then
            exit_code=${cleanup_exit_code}
        fi
    fi
    if [[ -n "${lock_pid}" ]]; then
        exec {LOCK_WRITE_FD}>&- || true
        wait "${lock_pid}" 2>/dev/null || true
    fi
    rm -rf "${runtime_dir}"
    exit "${exit_code}"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

meta_file=$("${wpb_python}" scripts/stage10_isolation.py prepare \
    --runtime-dir "${runtime_dir}" \
    --repository-root "${repository_root}" \
    --include-searxng \
    --project-name "${COMPOSE_PROJECT_NAME:-}" \
    --run-id "${STAGE10_RUN_ID:-}")

eval "$("${wpb_python}" -c '
import json, shlex, sys
m = json.load(open(sys.argv[1]))
for k in ("project_name", "run_id", "owner_token", "env_file", "override_file"):
    print(f"meta_{k}={shlex.quote(m[k])}")
' "${meta_file}")"

lock_in_fifo="${runtime_dir}/lock.in"
lock_out_fifo="${runtime_dir}/lock.out"
mkfifo -m 600 "${lock_in_fifo}" "${lock_out_fifo}"
"${wpb_python}" scripts/stage10_isolation.py hold-locks --meta "${meta_file}" <"${lock_in_fifo}" >"${lock_out_fifo}" &
lock_pid=$!
exec {LOCK_WRITE_FD}>"${lock_in_fifo}"
exec {LOCK_READ_FD}<"${lock_out_fifo}"
lock_status=""
if ! IFS= read -r -u "${LOCK_READ_FD}" lock_status || [[ "${lock_status}" != "LOCKED" ]]; then
    exec {LOCK_READ_FD}<&- || true
    printf '%s\n' "WP-B1 failed to acquire exclusive project/run lock" >&2
    exit 2
fi
exec {LOCK_READ_FD}<&- || true

COMPOSE_PROJECT_NAME="${meta_project_name}" \
    "${wpb_python}" scripts/stage10_isolation.py preflight \
    --meta "${meta_file}" \
    --compose-file "${COMPOSE_FILE}"

export COMPOSE_PROJECT_NAME="${meta_project_name}"
export ATLASRAG_ENV_FILE="${meta_env_file}"
compose=(
    docker compose
    -p "${meta_project_name}"
    --env-file "${meta_env_file}"
    -f "${COMPOSE_FILE}"
    -f "${meta_override_file}"
)

cleanup_armed=1
"${compose[@]}" up -d --wait --wait-timeout 300 postgres redis etcd minio milvus searxng

containers_json=$("${wpb_python}" scripts/stage10_isolation.py verify-containers \
    --meta "${meta_file}" \
    --compose-file "${COMPOSE_FILE}")
eval "$("${wpb_python}" -c '
import json, shlex, sys
c = json.loads(sys.argv[1])
mapping = {
    "postgres": "cid_pg",
    "redis": "cid_redis",
    "milvus": "cid_milvus",
    "etcd": "cid_etcd",
    "minio": "cid_minio",
}
for svc, var in mapping.items():
    print(f"{var}={shlex.quote(c[svc])}")
' "${containers_json}")"

alembic_bin="$(dirname "${wpb_python}")/alembic"
(
    set -a
    # shellcheck source=/dev/null
    source "${meta_env_file}"
    set +a
    "${wpb_python}" scripts/wait_for_postgres.py
    "${wpb_python}" scripts/stage10_isolation.py establish --meta "${meta_file}"
    "${alembic_bin}" upgrade head

    ATLASRAG_RUN_INTEGRATION=1 \
    ATLASRAG_WPB1_LIVE_ACCEPTANCE=1 \
    ATLASRAG_STAGE10B_ISOLATED=1 \
    ATLASRAG_STAGE10B_RUN_ID="${meta_run_id}" \
    ATLASRAG_STAGE10B_OWNER_TOKEN="${meta_owner_token}" \
    ATLASRAG_STAGE10B_COMPOSE_PROJECT="${meta_project_name}" \
    ATLASRAG_STAGE10B_PG_CONTAINER="${cid_pg}" \
    ATLASRAG_STAGE10B_REDIS_CONTAINER="${cid_redis}" \
    ATLASRAG_STAGE10B_MILVUS_CONTAINER="${cid_milvus}" \
    ATLASRAG_STAGE10B_ETCD_CONTAINER="${cid_etcd}" \
    ATLASRAG_STAGE10B_MINIO_CONTAINER="${cid_minio}" \
    ATLASRAG_STAGE10B_ENV_FILE="${meta_env_file}" \
    "${wpb_python}" -m pytest \
        tests/integration/test_stage12_wpb1_acceptance.py \
        -m integration \
        -v \
        -s
)
