"""桌面拖拽导出文件模块。

六个核心入口对应六个待修缺陷：

- drx_content_write    导出按内容写入——文件字节必须等于报表内容，不再产生空文件
- drx_file_icon        图标按文件类型——按扩展名返回类型图标与 MIME
- drx_fail_keep_source 失败按不删源——导出失败时源文件/源内容保持原样
- drx_batch_each       批量按逐个导出——逐项独立导出，单项失败不阻断其余项
- drx_cancel_cleanup   取消按临时清理——拖拽取消后临时文件/目录必须回收
- drx_target_path      路径按目标解析——以实际放置目标目录解析落盘路径

其余 load/build/render/validate/metrics/audit/fallback/determinism/replay
为围绕导出流程的生命周期辅助入口。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

__all__ = [
    "drx_content_write",
    "drx_file_icon",
    "drx_fail_keep_source",
    "drx_batch_each",
    "drx_cancel_cleanup",
    "drx_target_path",
    "load_dragexport",
    "build_dragexport",
    "render_dragexport",
    "validate_dragexport",
    "metrics_dragexport",
    "audit_dragexport",
    "fallback_dragexport",
    "determinism_dragexport",
    "replay_dragexport",
]

# 扩展名 -> (图标类型, MIME)。未命中的扩展名回退到通用图标。
ICON_BY_EXT = {
    ".pdf": ("pdf", "application/pdf"),
    ".xlsx": ("excel", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ".xls": ("excel", "application/vnd.ms-excel"),
    ".docx": ("word", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ".doc": ("word", "application/msword"),
    ".pptx": ("ppt", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
    ".ppt": ("ppt", "application/vnd.ms-powerpoint"),
    ".csv": ("csv", "text/csv"),
    ".txt": ("text", "text/plain"),
    ".html": ("html", "text/html"),
    ".htm": ("html", "text/html"),
    ".json": ("code", "application/json"),
    ".png": ("image", "image/png"),
    ".jpg": ("image", "image/jpeg"),
    ".jpeg": ("image", "image/jpeg"),
    ".zip": ("archive", "application/zip"),
}
GENERIC_ICON = ("generic", "application/octet-stream")


# --------------------------------------------------------------------------- #
# 内部工具
# --------------------------------------------------------------------------- #

def _ext_of(name) -> str:
    return Path(str(name or "")).suffix.lower()


def _safe_filename(name) -> str:
    """去掉路径分隔符与控制字符，保证结果是一个纯文件名。"""
    raw = str(name if name not in (None, "") else "report.bin")
    raw = raw.replace("\\", "/").split("/")[-1]
    raw = "".join(ch for ch in raw if ord(ch) >= 32).strip()
    return raw or "report.bin"


def _as_bytes(content) -> bytes:
    if content is None:
        return b""
    if isinstance(content, bytes):
        return content
    if isinstance(content, bytearray):
        return bytes(content)
    if isinstance(content, str):
        return content.encode("utf-8")
    return str(content).encode("utf-8")


def _report_payload(report):
    """从 dict / 简单对象中取出 (文件名, 内容)。"""
    if isinstance(report, dict):
        name = report.get("name") or report.get("filename") or "report"
        ext = report.get("ext") or report.get("extension")
        if ext and not str(name).lower().endswith(str(ext).lower()):
            name = f"{name}.{str(ext).lstrip('.')}"
        content = report.get("content", report.get("data", b""))
        return _safe_filename(name), content
    name = _safe_filename(getattr(report, "name", "report.bin"))
    content = getattr(report, "content", b"")
    return name, content


def _unique_destination(path: Path) -> Path:
    """路径已存在时追加 -1/-2/... 序号，避免覆盖已有文件。"""
    if not path.exists():
        return path
    for index in range(1, 10_000):
        candidate = path.parent / f"{path.stem}-{index}{path.suffix}"
        if not candidate.exists():
            return candidate
    raise FileExistsError(f"no free file name near {path}")


def _is_within_tmp(path: Path) -> bool:
    tmp_root = Path(tempfile.gettempdir()).resolve()
    try:
        path.resolve().relative_to(tmp_root)
    except (ValueError, OSError):
        return False
    return True


def _is_ok(item) -> bool:
    if isinstance(item, dict):
        return bool(item.get("ok", True)) and not item.get("error")
    return bool(item)


# --------------------------------------------------------------------------- #
# 核心入口 1：导出按内容写入
# --------------------------------------------------------------------------- #

def drx_content_write(report, destination=None):
    """按报表内容把文件写出，返回写入结果。

    - destination 为目录或无后缀路径：在其中按报表文件名落盘
    - destination 为带后缀的文件路径：直接写到该路径
    - destination 缺省：写到系统临时目录（拖拽期间的暂存文件）
    同名文件自动追加序号，绝不覆盖；写入失败会清理半成品。
    """
    name, content = _report_payload(report)
    data = _as_bytes(content)

    if destination is None:
        fd, tmp_path = tempfile.mkstemp(prefix="drx_", suffix="_" + name)
        path = Path(tmp_path)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    else:
        dest = Path(destination)
        if dest.is_dir() or dest.suffix == "":
            dest.mkdir(parents=True, exist_ok=True)
            path = dest / name
            if path.exists():
                path = _unique_destination(path)
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            path = _unique_destination(dest) if dest.exists() else dest
        with open(path, "wb") as handle:
            handle.write(data)

    icon_info = drx_file_icon(path.name)
    return {
        "ok": True,
        "path": str(path),
        "name": path.name,
        "bytes": len(data),
        "icon": icon_info["icon"],
        "mime": icon_info["mime"],
        "source_kept": True,
    }


# --------------------------------------------------------------------------- #
# 核心入口 2：图标按文件类型
# --------------------------------------------------------------------------- #

def drx_file_icon(name_or_ext):
    """按文件名/扩展名返回类型图标，未知类型回退通用图标。"""
    raw = str(name_or_ext or "")
    base = raw.replace("\\", "/").split("/")[-1]
    ext = Path(base).suffix.lower()
    if not ext and raw.isalpha():
        ext = "." + raw.lower()
    kind, mime = ICON_BY_EXT.get(ext, GENERIC_ICON)
    return {
        "icon": kind,
        "mime": mime,
        "ext": ext,
        "generic": kind == "generic",
    }


# --------------------------------------------------------------------------- #
# 核心入口 3：失败按不删源
# --------------------------------------------------------------------------- #

def drx_fail_keep_source(report, destination=None):
    """尝试导出，任何失败都不得删除或截断源。

    report 既可以是报表 dict/对象，也可以是一个已存在的源文件路径；
    失败时统一返回 ok=False 的结果对象而不是抛异常，源保持原样。
    """
    source_path = None
    source_snapshot = None
    if isinstance(report, (str, os.PathLike)):
        candidate = Path(report)
        if candidate.is_file():
            source_path = candidate
            source_snapshot = candidate.read_bytes()

    try:
        result = drx_content_write(report, destination)
        result["ok"] = True
        result["source_kept"] = True
        if source_path is not None:
            result["source"] = str(source_path)
        return result
    except Exception as exc:  # 边界入口：把失败转成结果，绝不上抛破坏源
        if source_path is not None:
            # 后置校验：源文件仍然存在且字节未变
            assert source_path.is_file()
            assert source_path.read_bytes() == source_snapshot
        return {
            "ok": False,
            "error": type(exc).__name__,
            "message": str(exc),
            "source_kept": True,
            "source": str(source_path) if source_path else None,
            "path": None,
            "name": None,
            "bytes": 0,
        }


# --------------------------------------------------------------------------- #
# 核心入口 4：批量按逐个导出
# --------------------------------------------------------------------------- #

def drx_batch_each(reports, destination=None):
    """逐项独立导出：每个报表单独 try，单项失败不阻断其余项。"""
    if isinstance(reports, (dict, str, bytes, bytearray)) or not isinstance(reports, (list, tuple)):
        reports = [reports]

    results = []
    succeeded = 0
    for index, report in enumerate(reports):
        try:
            item = drx_content_write(report, destination)
            item["ok"] = True
            item["index"] = index
            succeeded += 1
        except Exception as exc:  # 单项失败隔离在本项之内
            item = {
                "ok": False,
                "index": index,
                "error": type(exc).__name__,
                "message": str(exc),
                "path": None,
                "name": None,
                "bytes": 0,
            }
        results.append(item)

    return {
        "total": len(reports),
        "succeeded": succeeded,
        "failed": len(reports) - succeeded,
        "results": results,
    }


# --------------------------------------------------------------------------- #
# 核心入口 5：取消按临时清理
# --------------------------------------------------------------------------- #

def drx_cancel_cleanup(temp_paths):
    """拖拽取消后清理临时文件/目录。

    只清理系统临时目录内的路径；临时目录之外的路径一律保留，避免误删
    用户文件。已不存在的路径计入 missing，不视为错误。
    """
    if temp_paths is None:
        return {"ok": True, "cleaned": [], "missing": [], "kept": []}
    if isinstance(temp_paths, (str, os.PathLike)):
        temp_paths = [temp_paths]
    if not isinstance(temp_paths, (list, tuple)):
        temp_paths = [temp_paths]

    cleaned, missing, kept = [], [], []
    ok = True
    for raw in temp_paths:
        if raw is None:
            continue
        try:
            path = Path(raw)
        except TypeError:
            missing.append(str(raw))
            continue
        if not path.exists() and not path.is_symlink():
            missing.append(str(path))
            continue
        if not _is_within_tmp(path):
            kept.append(str(path))
            ok = False
            continue
        try:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
            cleaned.append(str(path))
        except OSError as exc:
            ok = False
            kept.append({"path": str(path), "error": str(exc)})

    return {"ok": ok, "cleaned": cleaned, "missing": missing, "kept": kept}


# --------------------------------------------------------------------------- #
# 核心入口 6：路径按目标解析
# --------------------------------------------------------------------------- #

def drx_target_path(target_dir=None, filename=None, unique=True):
    """以实际放置目标目录解析最终落盘路径。

    - target_dir 缺省或不是有效路径值时，落到专用临时拖放目录
    - target_dir 指向一个已有文件时，取其所在目录
    - 同名冲突时追加序号（unique=False 时允许返回已存在路径）
    """
    if filename is None:
        filename = "report.bin"
    if not isinstance(target_dir, (str, os.PathLike)):
        target_dir = tempfile.mkdtemp(prefix="drx_drop_")
    target = Path(target_dir)
    if target.is_file():
        target = target.parent
    target.mkdir(parents=True, exist_ok=True)

    path = target / _safe_filename(filename)
    if unique and path.exists():
        path = _unique_destination(path)
    return str(path.resolve())


# --------------------------------------------------------------------------- #
# 生命周期辅助入口
# --------------------------------------------------------------------------- #

def load_dragexport(source):
    """把多种来源（dict、文件路径、字节、文本、列表、其他对象）归一化为报表 dict。"""
    if isinstance(source, dict):
        data = dict(source)
    elif isinstance(source, (bytes, bytearray)):
        data = {"name": "report.bin", "content": bytes(source)}
    elif isinstance(source, str):
        path = Path(source)
        if path.is_file():
            data = {"name": path.name, "content": path.read_bytes(), "source_path": str(path)}
        else:
            data = {"name": "report.txt", "content": source}
    elif isinstance(source, (list, tuple)):
        data = {
            "name": "report.json",
            "content": json.dumps(list(source), ensure_ascii=False, default=str),
        }
    else:
        data = {"name": "report.txt", "content": str(source)}

    data.setdefault("name", "report.bin")
    data.setdefault("content", b"")
    data["loaded"] = True
    return data


def build_dragexport(report, name=None, ext=None):
    """构造导出载荷：规范化文件名、内容字节、图标与 MIME。"""
    payload = dict(report) if isinstance(report, dict) else {"content": report}
    if name:
        payload["name"] = name
    if ext:
        payload["ext"] = ext

    file_name, content = _report_payload(payload)
    data = _as_bytes(content)
    icon_info = drx_file_icon(file_name)
    return {
        "name": file_name,
        "ext": _ext_of(file_name),
        "content": data,
        "bytes": len(data),
        "icon": icon_info["icon"],
        "mime": icon_info["mime"],
    }


def render_dragexport(report, destination=None):
    """渲染阶段：把报表实际写成可供拖拽的暂存文件。"""
    result = drx_content_write(report, destination)
    result["rendered"] = True
    return result


def validate_dragexport(result):
    """校验导出结果：文件存在、大小与声明一致、有内容时不得为空文件、图标齐全。"""
    if not isinstance(result, dict):
        return {"ok": False, "errors": ["result-not-dict"], "path": None}

    errors = []
    path = result.get("path")
    if not path:
        errors.append("missing-path")
    else:
        candidate = Path(path)
        if not candidate.exists():
            errors.append("file-missing")
        elif not candidate.is_file():
            errors.append("not-a-file")
        else:
            actual_size = candidate.stat().st_size
            if result.get("bytes") is not None and actual_size != result["bytes"]:
                errors.append("size-mismatch")
            if actual_size == 0 and _as_bytes(result.get("content", b"")) != b"":
                errors.append("empty-file-with-content")

    if not result.get("icon"):
        errors.append("missing-icon")

    return {"ok": not errors, "errors": errors, "path": path}


def metrics_dragexport(batch):
    """汇总一次或一批导出的计数、成功率、字节数与格式分布。"""
    if isinstance(batch, dict) and "results" in batch:
        results = list(batch["results"])
    elif isinstance(batch, (list, tuple)):
        results = list(batch)
    else:
        results = [batch]

    total = len(results)
    succeeded = sum(1 for item in results if _is_ok(item))
    total_bytes = 0
    formats: dict[str, int] = {}
    for item in results:
        if not isinstance(item, dict):
            continue
        total_bytes += int(item.get("bytes") or 0)
        ext = item.get("ext") or _ext_of(item.get("name") or item.get("path") or "")
        if ext:
            formats[ext] = formats.get(ext, 0) + 1

    return {
        "total": total,
        "succeeded": succeeded,
        "failed": total - succeeded,
        "success_rate": (succeeded / total) if total else 0.0,
        "bytes": total_bytes,
        "formats": formats,
    }


def audit_dragexport(event, sink=None):
    """生成一条审计记录；sink 给定时按 JSON Lines 追加落盘。"""
    if not isinstance(event, dict):
        event = {"event": str(event)}

    reserved = {"event", "ok", "name", "path", "bytes", "icon"}
    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "event": event.get("event", "export"),
        "ok": bool(event.get("ok", True)),
        "name": event.get("name"),
        "path": event.get("path"),
        "bytes": event.get("bytes"),
        "icon": event.get("icon"),
        "detail": {key: value for key, value in event.items() if key not in reserved},
    }

    if sink:
        sink_path = Path(sink)
        sink_path.parent.mkdir(parents=True, exist_ok=True)
        with open(sink_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        record["sink"] = str(sink_path)

    return record


def fallback_dragexport(report, preferred_ext=None, destination=None):
    """首选类型不受支持时回退到 .bin 通用二进制导出，并标记 fallback。"""
    if isinstance(report, dict):
        name = report.get("name") or report.get("filename") or "report"
        content = report.get("content", report.get("data", b""))
    else:
        name, content = "report", report

    requested = (preferred_ext or _ext_of(name) or ".bin").lower()
    if not requested.startswith("."):
        requested = "." + requested
    supported = requested in ICON_BY_EXT
    ext = requested if supported else ".bin"

    safe_name = _safe_filename(name)
    stem = safe_name.rsplit(".", 1)[0] if "." in safe_name else safe_name
    result = drx_content_write({"name": stem + ext, "content": content}, destination)
    result["fallback"] = not supported
    result["requested_ext"] = requested
    return result


def determinism_dragexport(report, rounds=2):
    """同一份报表重复导出，校验字节指纹一致；临时文件随即清理。"""
    try:
        rounds = max(1, int(rounds))
    except (TypeError, ValueError):
        rounds = 2

    payload = build_dragexport(report)
    fingerprints, temp_paths = [], []
    for _ in range(rounds):
        rendered = drx_content_write({"name": payload["name"], "content": payload["content"]})
        temp_paths.append(rendered["path"])
        fingerprints.append(hashlib.sha256(Path(rendered["path"]).read_bytes()).hexdigest())

    drx_cancel_cleanup(temp_paths)
    return {
        "deterministic": len(set(fingerprints)) == 1,
        "fingerprint": fingerprints[0],
        "rounds": rounds,
    }


def replay_dragexport(events, destination=None):
    """按审计事件重放导出，走批量逐个通道，返回每项的重放结果。"""
    if isinstance(events, dict):
        events = [events]
    if not isinstance(events, (list, tuple)):
        events = [{"name": "replay.txt", "content": str(events)}]

    reports = []
    for event in events:
        if isinstance(event, dict) and ("content" in event or "data" in event or "name" in event):
            reports.append(event)
        else:
            reports.append({
                "name": "replay.json",
                "content": json.dumps(event, ensure_ascii=False, default=str),
            })
    return drx_batch_each(reports, destination)
