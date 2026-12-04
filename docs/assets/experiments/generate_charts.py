#!/usr/bin/env python3
"""Generate reproducible experimental charts for AtlasRAG v1.0.0 documentation.

Every figure in this script is derived strictly from verified experimental artifacts:
- Stage 12 Controlled CUDA BGE A/B Experiment (`bge_ab_results.json`)
- Stage 12 Live Acceptance Run 3 (`wpb1-ee7f3c8848cd-63d92b35e08c/report.json`)
- Stage 9 Retrieval Diagnostic (`docs/stages/stage-09-diagnostic-50/results_final_50.json`)
- Stage 9 DeepEval 20-Query Partial Panel (`docs/stages/stage-09-closeout/final_scorecard.json`)
"""

from __future__ import annotations

from pathlib import Path

import matplotlib
import matplotlib.pyplot as plt
import numpy as np
from matplotlib import font_manager

matplotlib.use("Agg")

OUTPUT_DIR = Path(__file__).resolve().parent


def configure_fonts() -> None:
    """Register CJK-capable system fonts when available without failing on minimal hosts."""
    candidate_fonts = (
        Path("/mnt/c/Windows/Fonts/msyh.ttc"),
        Path("/mnt/c/Windows/Fonts/msyhbd.ttc"),
        Path("/mnt/c/Windows/Fonts/Deng.ttf"),
        Path("/mnt/c/Windows/Fonts/simhei.ttf"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
    )
    loaded_names: list[str] = []
    for font_path in candidate_fonts:
        if font_path.is_file():
            font_manager.fontManager.addfont(str(font_path))
            prop = font_manager.FontProperties(fname=str(font_path))
            if prop.get_name() not in loaded_names:
                loaded_names.append(prop.get_name())
    plt.rcParams["font.sans-serif"] = [
        *loaded_names,
        "Microsoft YaHei",
        "DengXian",
        "SimHei",
        "DejaVu Sans",
        "sans-serif",
    ]
    plt.rcParams["axes.unicode_minus"] = False
    plt.rcParams["figure.dpi"] = 180
    plt.rcParams["savefig.dpi"] = 220


def save_both(fig: plt.Figure, stem: str) -> None:
    png_path = OUTPUT_DIR / f"{stem}.png"
    svg_path = OUTPUT_DIR / f"{stem}.svg"
    fig.savefig(png_path, bbox_inches="tight", facecolor="white")
    fig.savefig(svg_path, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def chart_bge_ab_experiment() -> None:
    """Render TABLE representation-v1 vs v2 BGE A/B comparison and control checks."""
    fig, (ax1, ax2) = plt.subplots(
        1, 2, figsize=(14.5, 5.8), gridspec_kw={"width_ratios": [1.15, 1.0]}
    )
    fig.patch.set_facecolor("white")

    # Panel 1: 4 variants on primary Sub-1 and diagnostic table queries
    queries = [
        "Sub-1 Registered\n(01_helios_overview.md)",
        "Sub-1 MD Scope\n(MD docs)",
        "Diag: Port Only\n(01_helios_overview.md)",
        "Diag: Maint Only\n(01_helios_overview.md)",
    ]
    scores = {
        "A_raw (representation-v1)": [0.218503, 0.218503, 0.427038, 0.024657],
        "B1_breadcrumb (representation-v2)": [0.959762, 0.959611, 0.952131, 0.727975],
        "B2_headings_newline": [0.951323, 0.951414, 0.936518, 0.662906],
        "B3_leaf_heading": [0.416381, 0.416737, 0.427038, 0.016029],
    }
    colors = ["#94a3b8", "#0f766e", "#0284c7", "#f59e0b"]

    x = np.arange(len(queries))
    width = 0.19
    for idx, (label, vals) in enumerate(scores.items()):
        offset = (idx - 1.5) * width
        bars = ax1.bar(
            x + offset,
            vals,
            width,
            label=label,
            color=colors[idx],
            edgecolor="#1e293b",
            linewidth=0.5,
        )
        if idx in (0, 1):
            for bar, v in zip(bars, vals):
                ax1.text(
                    bar.get_x() + bar.get_width() / 2,
                    v + 0.018,
                    f"{v:.3f}",
                    ha="center",
                    va="bottom",
                    fontsize=7.8,
                    fontweight="bold" if idx == 1 else "normal",
                    color="#0f172a",
                )

    ax1.axhline(
        0.50,
        color="#15803d",
        linestyle="--",
        linewidth=1.3,
        label="SUFFICIENT 阈值 (0.50)",
    )
    ax1.axhline(
        0.20,
        color="#b91c1c",
        linestyle=":",
        linewidth=1.2,
        label="AMBIGUOUS 阈值 (0.20)",
    )
    ax1.set_ylim(0, 1.14)
    ax1.set_xticks(x)
    ax1.set_xticklabels(queries, fontsize=8.8)
    ax1.set_ylabel("BAAI/bge-reranker-v2-m3 归一化分数", fontsize=9.5)
    ax1.set_title(
        "(A) TABLE 表格表示消融对比（threshold 保持冻结不变）",
        fontsize=11,
        fontweight="bold",
        pad=10,
    )
    ax1.grid(axis="y", linestyle="--", alpha=0.35)
    ax1.legend(loc="upper right", fontsize=7.6, frameon=True)

    # Panel 2: Positive vs Negative Controls (A_raw vs B1 representation-v2)
    ctrl_labels = [
        "[+] ext_table (外部表正控)",
        "[+] sub2 (Aurora+Helios)",
        "[+] sub7 (Borealis 存储)",
        "[+] sub8 (Edge Cache)",
        "[-] sub6 (RFC 6585/Web Only)",
        "[-] distractor (同文档缺失 IPv6)",
        "[-] distractor (同文档缺失 On-Call)",
        "[-] ext_unrelated (PG autovacuum)",
    ]
    v1_ctrl = [
        0.918040,
        0.996364,
        0.990514,
        0.998726,
        0.001383,
        0.027169,
        0.043937,
        0.000191,
    ]
    v2_ctrl = [
        0.995719,
        0.996364,
        0.990514,
        0.998726,
        0.000649,
        0.027169,
        0.043937,
        0.000080,
    ]

    y = np.arange(len(ctrl_labels))
    h = 0.36
    ax2.barh(
        y - h / 2,
        v1_ctrl,
        h,
        label="A_raw (v1)",
        color="#94a3b8",
        edgecolor="#1e293b",
        linewidth=0.5,
    )
    bars2 = ax2.barh(
        y + h / 2,
        v2_ctrl,
        h,
        label="B1_breadcrumb (v2)",
        color="#0f766e",
        edgecolor="#1e293b",
        linewidth=0.5,
    )
    for bar, v in zip(bars2, v2_ctrl):
        ax2.text(
            min(v + 0.015, 0.90) if v > 0.8 else v + 0.015,
            bar.get_y() + bar.get_height() / 2,
            f"{v:.4f}" if v < 0.1 else f"{v:.3f}",
            va="center",
            ha="left" if v <= 0.8 else "left",
            fontsize=7.8,
            color="#0f172a",
        )
    ax2.axvline(0.50, color="#15803d", linestyle="--", linewidth=1.2)
    ax2.axvline(0.20, color="#b91c1c", linestyle=":", linewidth=1.1)
    ax2.set_xlim(0, 1.15)
    ax2.set_yticks(y)
    ax2.set_yticklabels(ctrl_labels, fontsize=8.5)
    ax2.invert_yaxis()
    ax2.set_xlabel(
        "BAAI/bge-reranker-v2-m3 分数 (max_repeat_spread = 0.0)", fontsize=9.5
    )
    ax2.set_title(
        "(B) 正向与负向对照验证（无假阳性扩张）", fontsize=11, fontweight="bold", pad=10
    )
    ax2.grid(axis="x", linestyle="--", alpha=0.35)
    ax2.legend(loc="lower right", fontsize=8.0, frameon=True)

    fig.suptitle(
        "Stage 12 CUDA BGE Reranker A/B 实验：representation-v2 (TABLE 面包屑前缀) vs representation-v1",
        fontsize=12.5,
        fontweight="bold",
        y=1.02,
    )
    plt.tight_layout()
    save_both(fig, "bge_ab_representation_comparison")


def chart_latency_and_cache() -> None:
    """Render Run 3 Cache Session A/B Speedup and Stage 9 Pipeline Latency Context."""
    fig, (ax1, ax2) = plt.subplots(
        1, 2, figsize=(14.0, 5.4), gridspec_kw={"width_ratios": [1.25, 1.0]}
    )
    fig.patch.set_facecolor("white")

    scenarios = [
        "Sub-1\nSession A MISS",
        "Sub-2\nCross-Doc MISS",
        "Sub-3\nSession A HIT",
        "Sub-4\nSession B MISS",
        "Sub-5\nSession B HIT",
        "Sub-8\nRecovery MISS",
    ]
    run3_ms = [2712.66, 1472.89, 5.07, 1388.81, 6.75, 1489.32]
    zeropaid_ms = [316.16, 188.69, 12.41, 118.19, 6.50, 177.49]

    x = np.arange(len(scenarios))
    w = 0.36
    b1 = ax1.bar(
        x - w / 2,
        run3_ms,
        w,
        label="Live Run 3 (DeepSeek + CUDA PG/Milvus/Redis)",
        color="#1d4ed8",
        edgecolor="#0f172a",
        linewidth=0.5,
    )
    b2 = ax1.bar(
        x + w / 2,
        zeropaid_ms,
        w,
        label="Supplemental Zero-Paid (Mock LLM + Real CUDA)",
        color="#0d9488",
        edgecolor="#0f172a",
        linewidth=0.5,
    )

    for bar, v in zip(b1, run3_ms):
        ax1.text(
            bar.get_x() + bar.get_width() / 2,
            v * 1.15,
            f"{v:,.1f}" if v >= 100 else f"{v:.2f}",
            ha="center",
            va="bottom",
            fontsize=7.6,
            color="#1e3a8a",
            fontweight="bold",
        )
    for bar, v in zip(b2, zeropaid_ms):
        ax1.text(
            bar.get_x() + bar.get_width() / 2,
            v * 1.15,
            f"{v:.1f}",
            ha="center",
            va="bottom",
            fontsize=7.5,
            color="#115e59",
        )

    ax1.set_yscale("log")
    ax1.set_ylim(2, 6500)
    ax1.set_xticks(x)
    ax1.set_xticklabels(scenarios, fontsize=8.5)
    ax1.set_ylabel("SSE 端到端耗时 (ms，对数刻度)", fontsize=9.5)
    ax1.set_title(
        "(A) Redis Session 隔离缓存加速：Session A ~535x / Session B ~206x",
        fontsize=10.8,
        fontweight="bold",
        pad=10,
    )
    ax1.grid(axis="y", which="both", linestyle="--", alpha=0.3)
    ax1.legend(loc="upper right", fontsize=8.0, frameon=True)

    # Panel 2: Stage 9 50-PDF 30-Query mean stage latencies (Web OFF, Caches OFF)
    stages = [
        "Dense Retrieval\n(Qwen3 + Milvus HNSW)",
        "BM25 Retrieval\n(Milvus Sparse)",
        "Hybrid Fusion\n(RRF k=60)",
        "Cross-Encoder Rerank\n(BGE-v2-m3 CUDA)",
    ]
    mean_ms = [73.79, 18.27, 12.25, 349.72]
    stage_colors = ["#3b82f6", "#6366f1", "#14b8a6", "#f59e0b"]
    y = np.arange(len(stages))
    bars_s = ax2.barh(
        y, mean_ms, height=0.52, color=stage_colors, edgecolor="#1e293b", linewidth=0.5
    )
    for bar, v in zip(bars_s, mean_ms):
        ax2.text(
            v + 8,
            bar.get_y() + bar.get_height() / 2,
            f"{v:.2f} ms",
            va="center",
            ha="left",
            fontsize=9.0,
            fontweight="bold",
            color="#0f172a",
        )
    ax2.set_xlim(0, 440)
    ax2.set_yticks(y)
    ax2.set_yticklabels(stages, fontsize=8.8)
    ax2.invert_yaxis()
    ax2.set_xlabel("Stage 9 诊断平均延迟 (ms，30 查询 / 50 篇真实 PDF)", fontsize=9.2)
    ax2.set_title(
        "(B) Stage 9 本地检索链路各阶段耗时分解（无缓存，Hit@1=1.0）",
        fontsize=10.8,
        fontweight="bold",
        pad=10,
    )
    ax2.grid(axis="x", linestyle="--", alpha=0.35)

    fig.suptitle(
        "AtlasRAG 查询延迟与缓存机制实证（Stage 12 Web E2E + Stage 9 本地检索阶段分解）",
        fontsize=12.5,
        fontweight="bold",
        y=1.02,
    )
    plt.tight_layout()
    save_both(fig, "redis_cache_and_latency_breakdown")


def chart_resources_and_deepeval() -> None:
    """Render Hardware Resource Footprint (Run 3) and Stage 9 Partial DeepEval Panel."""
    fig, (ax1, ax2) = plt.subplots(
        1, 2, figsize=(14.2, 5.4), gridspec_kw={"width_ratios": [1.05, 1.1]}
    )
    fig.patch.set_facecolor("white")

    # Panel 1: VRAM & Host RAM across Baseline -> Pre-Query -> Post-Query (Run 3)
    phases = [
        "Baseline\n(仅基础设施容器)",
        "Pre-Query\n(Qwen+BGE 加载入 CUDA)",
        "Post-Query\n(8 次请求结算后)",
    ]
    vram_mib = [2120, 4894, 4923]
    ram_mib = [2601, 5157, 5233]
    swap_mib = [1303, 1586, 1658]

    x = np.arange(len(phases))
    w = 0.25
    b_vram = ax1.bar(
        x - w,
        vram_mib,
        w,
        label="GPU VRAM (总 8,192 MiB)",
        color="#0284c7",
        edgecolor="#0f172a",
        linewidth=0.5,
    )
    b_ram = ax1.bar(
        x,
        ram_mib,
        w,
        label="Host RAM (总 7,805 MiB)",
        color="#7c3aed",
        edgecolor="#0f172a",
        linewidth=0.5,
    )
    b_swap = ax1.bar(
        x + w,
        swap_mib,
        w,
        label="Swap 使用 (总 2,048 MiB)",
        color="#f97316",
        edgecolor="#0f172a",
        linewidth=0.5,
    )

    for bars in (b_vram, b_ram, b_swap):
        for bar in bars:
            h = bar.get_height()
            ax1.text(
                bar.get_x() + bar.get_width() / 2,
                h + 120,
                f"{h:,}",
                ha="center",
                va="bottom",
                fontsize=7.8,
                color="#0f172a",
            )

    ax1.axhline(
        8192,
        color="#0284c7",
        linestyle="--",
        linewidth=1.1,
        alpha=0.75,
        label="RTX 3070 8GB VRAM 上限 (8,192 MiB)",
    )
    ax1.axhline(
        7805,
        color="#7c3aed",
        linestyle=":",
        linewidth=1.1,
        alpha=0.75,
        label="WSL2 Host RAM 上限 (7,805 MiB)",
    )
    ax1.set_ylim(0, 9200)
    ax1.set_xticks(x)
    ax1.set_xticklabels(phases, fontsize=8.6)
    ax1.set_ylabel("内存占用 (MiB)", fontsize=9.5)
    ax1.set_title(
        "(A) Live Run 3 硬件资源指纹（2,927 Tokens / $0.001132236）",
        fontsize=10.6,
        fontweight="bold",
        pad=10,
    )
    ax1.grid(axis="y", linestyle="--", alpha=0.35)
    ax1.legend(loc="upper left", fontsize=7.3, frameon=True, ncol=2)

    # Panel 2: Stage 9 DeepEval 20-Query Partial Panel (43/100)
    metrics = [
        "Faithfulness\n(20/20 COMPLETE)",
        "Answer Relevancy\n(20/20 COMPLETE)",
        "Contextual Relevancy\n(3/20 PARTIAL*)",
        "Contextual Precision\n(0/20 NOT_EXECUTED)",
        "Contextual Recall\n(0/20 NOT_EXECUTED)",
    ]
    means = [0.9917, 0.9273, 0.2587, 0.0, 0.0]
    m_colors = ["#15803d", "#0284c7", "#d97706", "#cbd5e1", "#cbd5e1"]

    y = np.arange(len(metrics))
    bars_m = ax2.barh(
        y, means, height=0.52, color=m_colors, edgecolor="#1e293b", linewidth=0.5
    )
    annotations = [
        "0.9917 (TEXT 0.9896 / TABLE 1.0000)",
        "0.9273 (TEXT 0.9180 / TABLE 0.9643)",
        "0.2587 (3/20: 0.082, 0.241, 0.452; 预算上限)",
        "NOT_EXECUTED (mean=null，预算硬上限，非 0)",
        "NOT_EXECUTED (mean=null，预算硬上限，非 0)",
    ]
    for bar, v, note in zip(bars_m, means, annotations):
        xpos = v + 0.02 if v < 0.4 else v - 0.02
        ha = "left" if v < 0.4 else "right"
        color = "#0f172a" if v < 0.4 else "white"
        ax2.text(
            xpos,
            bar.get_y() + bar.get_height() / 2,
            note,
            va="center",
            ha=ha,
            fontsize=7.8,
            fontweight="bold" if v > 0 else "normal",
            color=color,
        )

    ax2.set_xlim(0, 1.12)
    ax2.set_yticks(y)
    ax2.set_yticklabels(metrics, fontsize=8.6)
    ax2.invert_yaxis()
    ax2.set_xlabel("DeepEval 4.2.4 指标均值（Judge: deepseek-flash）", fontsize=9.2)
    ax2.set_title(
        "(B) Stage 9 DeepEval 20 题部分评估面板（43/100 指标-用例完成）",
        fontsize=10.6,
        fontweight="bold",
        pad=10,
    )
    ax2.grid(axis="x", linestyle="--", alpha=0.35)

    fig.suptitle(
        "AtlasRAG 硬件足迹、Token 成本与生成质量评估全景（RTX 3070 8GB + DeepEval 4.2.4）",
        fontsize=12.5,
        fontweight="bold",
        y=1.02,
    )
    plt.tight_layout()
    save_both(fig, "resource_footprint_and_deepeval_summary")


def main() -> None:
    configure_fonts()
    chart_bge_ab_experiment()
    chart_latency_and_cache()
    chart_resources_and_deepeval()
    print("Generated charts in:", OUTPUT_DIR)


if __name__ == "__main__":
    main()
