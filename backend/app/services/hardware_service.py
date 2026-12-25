"""Hardware-aware model manager: reads what this machine actually has
(RAM, CPU cores, GPU/VRAM if detectable) with zero extra dependencies —
just /proc, os, and shutil — then scores installed and pullable models
against it so recommendations are grounded in "will this actually run
well here", not a generic leaderboard.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from typing import Any

from app.core.logging import get_logger

log = get_logger(__name__)

# A small curated cookbook of well-known Ollama models worth recommending,
# not an exhaustive registry mirror — good general/code/vision picks across
# a range of sizes.
COOKBOOK: list[dict[str, Any]] = [
    # small_fast — quick replies, low-latency, minimal footprint
    {"name": "llama3.2:1b", "params_b": 1, "role": "small_fast", "note": "Tiny — runs anywhere, good for quick replies."},
    {"name": "qwen2.5:0.5b", "params_b": 0.5, "role": "small_fast", "note": "Extremely small — near-instant replies, limited depth."},
    {"name": "gemma2:2b", "params_b": 2, "role": "small_fast", "note": "Small Google model, fast and decent quality for its size."},
    # general — well-rounded chat/assistant models
    {"name": "llama3.2:3b", "params_b": 3, "role": "general", "note": "Solid all-rounder on modest hardware."},
    {"name": "qwen2.5:7b", "params_b": 7, "role": "general", "note": "Strong general + code model at 7B."},
    {"name": "mistral:7b", "params_b": 7, "role": "general", "note": "Fast, capable 7B general model."},
    {"name": "llama3.1:8b", "params_b": 8, "role": "general", "note": "Meta's well-rounded 8B."},
    {"name": "gemma2:9b", "params_b": 9, "role": "general", "note": "Strong mid-size general model from Google."},
    # code — dedicated coding models
    {"name": "qwen2.5-coder:7b", "params_b": 7, "role": "code", "note": "Dedicated coding model."},
    {"name": "codellama:13b", "params_b": 13, "role": "code", "note": "Meta's code-focused model, good at completion + explanation."},
    {"name": "deepseek-coder-v2:16b", "params_b": 16, "role": "code", "note": "MoE coding model, strong at code generation for its footprint."},
    # vision — image understanding
    {"name": "llava:7b", "params_b": 7, "role": "vision", "note": "Image understanding at 7B."},
    {"name": "llava:13b", "params_b": 13, "role": "vision", "note": "Larger LLaVA — better image understanding, more RAM/VRAM."},
    {"name": "qwen2.5vl:7b", "params_b": 7, "role": "vision", "note": "Qwen's vision-language model, strong OCR/document understanding."},
    # reasoning — harder problems, math, multi-step
    {"name": "qwen2.5:14b", "params_b": 14, "role": "reasoning", "note": "Noticeably stronger reasoning at 14B."},
    {"name": "phi4:14b", "params_b": 14, "role": "reasoning", "note": "Microsoft's reasoning-tuned model, punches above its size."},
    {"name": "qwen2.5:32b", "params_b": 32, "role": "reasoning", "note": "High-end reasoning/code, needs real RAM/VRAM."},
    {"name": "llama3.1:70b", "params_b": 70, "role": "reasoning", "note": "Frontier-ish local model — serious hardware only."},
]

# Large models that run on Ollama's own hosted servers, not this machine —
# identified by the ":cloud" tag suffix. These exist specifically to cover
# what local hardware can't: huge reasoning/code models a normal machine
# has no chance of running. Requires an ollama.com account; NOT scored for
# hardware fit (fit is irrelevant — nothing here touches local compute).
# Kept strictly separate from COOKBOOK and only surfaced when the user has
# explicitly opted in via show_cloud_model_suggestions.
CLOUD_COOKBOOK = [
    {
        "name": "qwen3-coder-480b:cloud",
        "role": "code",
        "note": "480B-class coding model — runs on Ollama's servers, not this machine, requires an ollama.com account.",
    },
    {
        "name": "deepseek-v3.1:671b-cloud",
        "role": "reasoning",
        "note": "671B-class frontier reasoning/general model — runs on Ollama's servers, not this machine, requires an ollama.com account.",
    },
    {
        "name": "qwen3:235b-cloud",
        "role": "reasoning",
        "note": "235B-class reasoning model — runs on Ollama's servers, not this machine, requires an ollama.com account.",
    },
    {
        "name": "gpt-oss:120b-cloud",
        "role": "general",
        "note": "120B open-weight general model hosted by Ollama — runs on Ollama's servers, not this machine, requires an ollama.com account.",
    },
    {
        "name": "llama3.1:405b-cloud",
        "role": "general",
        "note": "405B-class general model — runs on Ollama's servers, not this machine, requires an ollama.com account.",
    },
]


def _parse_params_b(model_name: str) -> float | None:
    """Best-effort parameter count in billions from an Ollama tag like
    'qwen2.5:7b' or 'mixtral:8x7b'. Returns None if unparseable."""
    tag = model_name.split(":")[-1].lower()
    moe = re.match(r"(\d+)x(\d+(?:\.\d+)?)b", tag)
    if moe:
        experts, each = int(moe.group(1)), float(moe.group(2))
        # Mixture-of-experts: all experts must fit in memory even though only
        # some activate per token, so size by total params, not active params.
        return experts * each
    single = re.search(r"(\d+(?:\.\d+)?)b", tag)
    if single:
        return float(single.group(1))
    return None


def _detect_ram_gb() -> float | None:
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    kb = int(line.split()[1])
                    return round(kb / (1024 * 1024), 1)
    except Exception as exc:
        log.debug("hardware.ram_detect_failed", error=str(exc))
    return None


def _detect_gpu() -> dict | None:
    """Checks for an NVIDIA or AMD GPU via their CLI tools. Returns None
    (not "no GPU" for certain — just "couldn't detect one") if neither
    tool is present, which is the common case in a container without
    GPU passthrough."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=3,
        )
        if out.returncode == 0 and out.stdout.strip():
            name, mem = out.stdout.strip().split(",")
            vram_mb = int(re.sub(r"[^\d]", "", mem))
            return {"vendor": "nvidia", "name": name.strip(), "vram_gb": round(vram_mb / 1024, 1)}
    except Exception:
        pass
    try:
        out = subprocess.run(["rocm-smi", "--showmeminfo", "vram"], capture_output=True, text=True, timeout=3)
        if out.returncode == 0 and out.stdout.strip():
            return {"vendor": "amd", "name": "AMD GPU", "vram_gb": None}
    except Exception:
        pass
    return None


def detect_hardware() -> dict:
    ram_gb = _detect_ram_gb()
    cpu_cores = os.cpu_count()
    gpu = _detect_gpu()
    disk_free_gb = None
    try:
        disk_free_gb = round(shutil.disk_usage("/").free / (1024 ** 3), 1)
    except Exception as exc:
        log.debug("hardware.disk_detect_failed", error=str(exc))
    return {"ram_gb": ram_gb, "cpu_cores": cpu_cores, "gpu": gpu, "disk_free_gb": disk_free_gb}


def _fit(params_b: float | None, budget_gb: float | None) -> str:
    """Rough q4-quantized footprint is ~0.65GB per billion params, plus
    ~1.5GB of runtime/context overhead. This is a heuristic, not a promise —
    actual usage varies by quantization and context length."""
    if params_b is None or budget_gb is None:
        return "unknown"
    est_gb = params_b * 0.65 + 1.5
    if est_gb <= budget_gb * 0.6:
        return "comfortable"
    if est_gb <= budget_gb * 0.9:
        return "tight"
    return "will_struggle"


def embedding_model_installed(installed: list[str]) -> str | None:
    """Returns the first installed model name that looks embedding-capable,
    or None. Mirrors the keyword heuristic in
    rag_service._resolve_embed_model() — duplicated rather than imported to
    avoid a layering inversion (services shouldn't import each other for a
    three-keyword string check)."""
    for name in installed:
        lname = name.lower()
        if "embed" in lname or "nomic-embed" in lname or "mxbai" in lname:
            return name
    return None


def score_models(installed: list[str], include_cloud: bool = False) -> dict:
    hw = detect_hardware()
    budget = (hw["gpu"]["vram_gb"] if hw["gpu"] and hw["gpu"].get("vram_gb") else hw["ram_gb"])
    scored_installed = []
    for name in installed:
        params_b = _parse_params_b(name)
        scored_installed.append({
            "name": name, "params_b": params_b, "fit": _fit(params_b, budget),
        })
    installed_set = {n.split(":")[0] for n in installed}
    recommended = [
        {**m, "fit": _fit(m["params_b"], budget)}
        for m in COOKBOOK
        if m["name"].split(":")[0] not in installed_set
    ]
    # Best fit first, then smaller (cheaper to try) first.
    order = {"comfortable": 0, "tight": 1, "unknown": 2, "will_struggle": 3}
    recommended.sort(key=lambda m: (order[m["fit"]], m["params_b"] or 0))
    # Cap per role, not globally — a flat top-6 across all roles let
    # well-fitting small_fast/general entries crowd out code/vision/
    # reasoning entirely, which defeats the point of the task filter in
    # Settings (it would have nothing to show for most tasks).
    per_role_cap = 4
    seen_per_role: dict[str, int] = {}
    capped_recommended = []
    for m in recommended:
        role = m.get("role", "general")
        if seen_per_role.get(role, 0) >= per_role_cap:
            continue
        seen_per_role[role] = seen_per_role.get(role, 0) + 1
        capped_recommended.append(m)
    result = {
        "hardware": hw,
        "budget_gb": budget,
        "installed": scored_installed,
        "recommended": capped_recommended,
        "embedding_model": embedding_model_installed(installed),
    }
    if include_cloud:
        # No hardware fit scoring here on purpose — these never run locally,
        # so a fit rating against local RAM/VRAM would be meaningless (and
        # misleading, since it could read as "supported locally").
        installed_full = set(installed)
        result["cloud_recommended"] = [
            dict(m) for m in CLOUD_COOKBOOK if m["name"] not in installed_full
        ]
    return result


# ---- "what can this machine run?" --------------------------------------------------

# (label, example, download size in GB at 4-bit, GB read per generated token)
# The two sizes are the same for ordinary models. Mixture-of-experts models
# store many experts but read only a few per token, which is why a "30B" can
# be quick on a machine where a normal 30B crawls.
_SIZES: list[tuple[str, str, float, float]] = [
    ("3B", "llama3.2:3b", 2.0, 2.0),
    ("8B", "llama3.1:8b", 4.9, 4.9),
    ("14B", "qwen3:14b", 9.3, 9.3),
    ("20B mixture-of-experts", "gpt-oss:20b", 13.0, 2.5),
    ("30B mixture-of-experts", "qwen3:30b", 19.0, 2.2),
    ("32B", "qwen3:32b", 20.0, 20.0),
    ("70B", "llama3.3:70b", 43.0, 43.0),
]
_RAM_GB_S = 45.0    # two sticks of ordinary laptop/desktop memory
_VRAM_GB_S = 180.0  # an entry-level graphics card; big ones are 3-5x faster
_EFFICIENCY = 0.6   # share of the theoretical speed llama.cpp reaches
_SYSTEM_GB = 5.0    # left for the OS, a browser and Zenith


def what_fits(ram_gb: float | None = None, vram_gb: float | None = None) -> dict:
    """Which model sizes run here, and roughly how fast. Memory decides
    whether a model runs at all; memory *speed* decides how fast, because
    every generated token reads the whole model (or its active experts)."""
    if ram_gb is None and vram_gb is None:
        hw = detect_hardware()
        ram_gb, vram_gb = hw.get("ram_gb"), (hw.get("gpu") or {}).get("vram_gb")
    ram, vram = ram_gb or 0.0, vram_gb or 0.0
    usable_vram = max(0.0, vram * 0.9 - 0.8) if vram else 0.0
    usable_ram = max(0.0, ram - _SYSTEM_GB)
    rows = []
    for label, example, size, read in _SIZES:
        on_gpu = min(1.0, usable_vram / size)
        fits = size <= usable_vram + usable_ram
        seconds = read * (on_gpu / _VRAM_GB_S + (1 - on_gpu) / _RAM_GB_S) / _EFFICIENCY
        tps = 1 / seconds
        if not fits:
            verdict = "no"
        elif tps >= 12:
            verdict = "good"
        elif tps >= 4:
            verdict = "slow"
        else:
            verdict = "crawl"
        rows.append({"label": label, "example": example, "size_gb": size, "verdict": verdict,
                     "where": "" if not fits else "graphics card" if on_gpu >= 1 else "split between card and RAM" if on_gpu > 0 else "RAM",
                     "tokens_per_second": round(tps) if fits and tps >= 1 else round(tps, 1) if fits else None})
    return {"ram_gb": ram_gb, "vram_gb": vram_gb, "usable_gb": round(usable_ram + usable_vram, 1), "models": rows}
