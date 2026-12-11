"""context-judge 公共层：路径探测、容错读文件、逐字比对、result.json 写出。

设计原则：
- 不猜平台的目录契约；输入/输出根先探测，再把实际路径打印出来。
- 读不到就如实报 failed，不编造数据。
- 输出字段沿用本题统一契约：case_id / result / evidence / status / uncertainties。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil

INPUT_CANDIDATES = [
    "/input",
    "/app/input",
    "/app/work",
    "/app/data",
    "/workspace/input",
    "/workspace",
    "/mnt/data",
    "/data",
]
OUTPUT_CANDIDATES = ["/app/output", "/app/outputs", "/workspace/outputs"]


def _non_empty_dir(path: str) -> bool:
    try:
        with os.scandir(path) as it:
            return any(True for _ in it)
    except OSError:
        return False


def find_input_root(explicit: str | None = None) -> str:
    if explicit and os.path.isdir(explicit):
        return os.path.abspath(explicit)
    for cand in INPUT_CANDIDATES:
        if os.path.isdir(cand) and _non_empty_dir(cand):
            return os.path.abspath(cand)
    return os.path.abspath(".")


def find_output_root(explicit: str | None = None) -> str:
    if explicit:
        os.makedirs(explicit, exist_ok=True)
        return os.path.abspath(explicit)
    for cand in OUTPUT_CANDIDATES:
        parent = os.path.dirname(cand) or "/"
        if os.path.isdir(parent):
            try:
                os.makedirs(cand, exist_ok=True)
                return os.path.abspath(cand)
            except OSError:
                continue
    out = os.path.abspath("out")
    os.makedirs(out, exist_ok=True)
    return out


def mirror_outputs(out_root: str, produced: list[str] | None = None) -> list[str]:
    """把交付物复制到其余存在的候选输出根；父目录不存在就跳过。"""
    copied: list[str] = []
    out_root = os.path.abspath(out_root)
    if produced is None:
        produced = [
            os.path.join(out_root, n)
            for n in os.listdir(out_root)
            if os.path.isfile(os.path.join(out_root, n))
        ]
    for cand in OUTPUT_CANDIDATES:
        target = os.path.abspath(cand)
        if target == out_root:
            continue
        parent = os.path.dirname(target)
        if not os.path.isdir(parent):
            continue
        try:
            os.makedirs(target, exist_ok=True)
            for src in produced:
                if os.path.isfile(src):
                    shutil.copy2(src, os.path.join(target, os.path.basename(src)))
                    copied.append(os.path.join(target, os.path.basename(src)))
        except OSError:
            continue
    return copied


def read_json(path: str):
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return json.load(fh)
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    raise ValueError("读不了 JSON：%s" % path)


def load_case(input_root: str) -> dict:
    for name in ("case.json", "input.json", "request.json"):
        path = os.path.join(input_root, name)
        if os.path.isfile(path):
            try:
                data = read_json(path)
                if isinstance(data, dict):
                    data.setdefault("_case_path", path)
                    return data
            except ValueError:
                pass
    return {}


def read_text(path: str) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read()
        except UnicodeDecodeError:
            continue
    return ""


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_ws(text: str) -> str:
    """去掉所有空白，用于逐字引文比对（只比字符，不比排版）。"""
    return re.sub(r"\s+", "", str(text))


def split_sentences(text: str) -> list[str]:
    parts = re.findall(r"[^。！？!?]+[。！？!?]?", str(text))
    return [p.strip() for p in parts if p.strip()]


def write_result(
    out_root: str,
    case: dict,
    status: str,
    outputs: list[str],
    result: dict | None = None,
    evidence: list | None = None,
    uncertainties: list[str] | None = None,
    extra: dict | None = None,
) -> str:
    """按平台约定写 result.json：case_id + output_contract 全字段 + 诚实状态。"""
    contract = case.get("output_contract") if isinstance(case, dict) else None
    payload: dict = {}
    if isinstance(contract, dict):
        for key, spec in contract.items():
            payload[key] = spec.get("default") if isinstance(spec, dict) else None
    payload.update(
        {
            "case_id": case.get("case_id") or case.get("id") or "unknown",
            "result": result if result is not None else {},
            "evidence": evidence or [],
            "status": status,
            "uncertainties": uncertainties or [],
            "outputs": outputs,
        }
    )
    if isinstance(extra, dict):
        payload.update(extra)
    path = os.path.join(out_root, "result.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    return path


def log(msg: str) -> None:
    print("[context-judge] %s" % msg, flush=True)


def fail(out_root: str, case: dict, reason: str, uncertainties: list[str] | None = None) -> int:
    write_result(
        out_root,
        case,
        "failed",
        [],
        uncertainties=[reason] + (uncertainties or []),
    )
    log("failed: %s" % reason)
    return 1
