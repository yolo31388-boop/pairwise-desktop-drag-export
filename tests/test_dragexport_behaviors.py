"""六个拖拽导出缺陷的端到端行为测试。

对应关系：
1. drx_content_write    —— 导出按内容写入，不再生成空文件
2. drx_file_icon        —— 图标按文件类型，不再一律通用图标
3. drx_fail_keep_source —— 失败按不删源，不支持的位置也不能删掉源文件
4. drx_batch_each       —— 批量按逐个导出，十个文件互不阻断
5. drx_cancel_cleanup   —— 取消按临时清理，临时目录不留残渣
6. drx_target_path      —— 路径按目标解析，落点以放置目标为准
"""

import tempfile
from pathlib import Path

import pytest

from desktop.dragexport import (
    drx_batch_each,
    drx_cancel_cleanup,
    drx_content_write,
    drx_fail_keep_source,
    drx_file_icon,
    drx_target_path,
    fallback_dragexport,
    validate_dragexport,
)


def test_content_write_writes_actual_bytes(tmp_path):
    payload = b"monthly revenue: 42,424"
    result = drx_content_write({"name": "report.pdf", "content": payload}, tmp_path)

    written = Path(result["path"]).read_bytes()
    assert written == payload                      # 文件内容等于报表内容
    assert result["bytes"] == len(payload)
    assert written != b""                          # 不再是空文件
    assert validate_dragexport({**result, "content": payload})["ok"] is True


def test_content_write_never_overwrites(tmp_path):
    first = drx_content_write({"name": "r.csv", "content": "a"}, tmp_path)
    second = drx_content_write({"name": "r.csv", "content": "bb"}, tmp_path)
    assert first["path"] != second["path"]
    assert Path(first["path"]).read_text() == "a"
    assert Path(second["path"]).read_text() == "bb"


def test_icon_follows_file_type():
    assert drx_file_icon("report.pdf")["icon"] == "pdf"
    assert drx_file_icon("report.xlsx")["icon"] == "excel"
    assert drx_file_icon("report.csv")["icon"] == "csv"
    assert drx_file_icon("report.unknown-xyz")["generic"] is True   # 未知类型才用通用图标
    info = drx_content_write({"name": "report.docx", "content": b"x"},
                             tempfile.mkdtemp())
    assert info["icon"] == "word"                  # 拖拽时文件图标随类型走


def test_fail_keeps_source_file(tmp_path):
    source = tmp_path / "source_report.xlsx"
    source.write_bytes(b"original workbook bytes")

    # 目标是一个不可写/非法的“位置”（文件路径同时被当成目录使用会失败）
    blocker = tmp_path / "blocker"
    blocker.write_text("i am a file, not a directory")

    result = drx_fail_keep_source(str(source), blocker)

    assert result["ok"] is False                   # 失败被转成结果而非抛出
    assert result["source_kept"] is True
    assert source.is_file()                        # 源文件仍然存在
    assert source.read_bytes() == b"original workbook bytes"


def test_batch_exports_ten_files_independently(tmp_path):
    reports = [
        {"name": f"report_{i}.csv", "content": f"row-{i}"}
        for i in range(10)
    ]
    # 让第 4 项成为坏数据（无法序列化的文件名路径场景由 try 隔离）
    reports[3] = {"name": None, "content": "still exportable"}

    batch = drx_batch_each(reports, tmp_path)

    assert batch["total"] == 10
    assert batch["succeeded"] == 10
    assert batch["failed"] == 0
    paths = [item["path"] for item in batch["results"]]
    assert len(set(paths)) == 10                   # 十个文件各自落盘，不再只有第一个
    for item in batch["results"]:
        assert Path(item["path"]).read_bytes() != b""


def test_batch_one_failure_does_not_block_others(tmp_path):
    reports = [
        {"name": "ok1.txt", "content": "1"},
        {"name": "ok2.txt", "content": "2"},
        {"name": "ok3.txt", "content": "3"},
    ]
    # 用一个已存在的文件冒充目标目录，中间项写入必然失败
    blocker = tmp_path / "blocker_file"
    blocker.write_text("x")

    def fake_write(report, destination=None):
        if report["name"] == "ok2.txt":
            raise OSError("unsupported drop target")
        return drx_content_write(report, tmp_path)

    import desktop.dragexport as mod
    original = mod.drx_content_write
    mod.drx_content_write = fake_write
    try:
        batch = drx_batch_each(reports, tmp_path)
    finally:
        mod.drx_content_write = original

    assert batch["succeeded"] == 2
    assert batch["failed"] == 1
    assert batch["results"][1]["ok"] is False
    assert [item["ok"] for item in batch["results"]] == [True, False, True]


def test_cancel_cleans_temp_files_and_dirs():
    tmp_root = Path(tempfile.mkdtemp(prefix="drx_test_"))
    file_a = tmp_root / "a.csv"
    file_a.write_text("a")
    nested = tmp_root / "folder"
    nested.mkdir()
    (nested / "b.txt").write_text("b")

    result = drx_cancel_cleanup([str(file_a), str(nested)])

    assert result["ok"] is True
    assert not file_a.exists()                     # 临时文件被回收
    assert not nested.exists()                     # 临时目录被回收


def test_cancel_never_deletes_outside_tmp():
    # 必须落在系统临时目录之外（pytest 的 tmp_path 本身在临时目录内，不能用于此用例）
    outside_dir = Path(__file__).parent / "_cancel_probe"
    outside_dir.mkdir(exist_ok=True)
    outside = outside_dir / "user_file.txt"
    outside.write_text("must survive")
    try:
        result = drx_cancel_cleanup([str(outside)])

        assert result["ok"] is False
        assert outside.read_text() == "must survive"   # 临时目录之外的路径受保护
        assert result["kept"] == [str(outside)]
    finally:
        outside.unlink(missing_ok=True)
        outside_dir.rmdir()


def test_cancel_missing_path_is_not_an_error():
    result = drx_cancel_cleanup(["/tmp/drx_does_not_exist_12345"])
    assert result["ok"] is True
    assert len(result["missing"]) == 1


def test_target_path_resolves_against_drop_target(tmp_path):
    resolved = drx_target_path(tmp_path, "report.pdf")
    assert Path(resolved).parent == tmp_path.resolve()
    assert Path(resolved).name == "report.pdf"


def test_target_path_collision_gets_unique_name(tmp_path):
    first = drx_target_path(tmp_path, "report.pdf")
    Path(first).write_bytes(b"x")
    second = drx_target_path(tmp_path, "report.pdf")
    assert second != first                         # 同名冲突自动避让
    assert Path(second).name.startswith("report-1")


def test_target_path_file_target_uses_its_parent(tmp_path):
    existing = tmp_path / "anchor.txt"
    existing.write_text("x")
    resolved = drx_target_path(existing, "report.csv")
    assert Path(resolved).parent == tmp_path.resolve()


def test_fallback_export_when_type_unsupported(tmp_path):
    result = fallback_dragexport(
        {"name": "report.zzz", "content": b"data"},
        preferred_ext=".zzz",
        destination=tmp_path,
    )
    assert result["fallback"] is True
    assert Path(result["path"]).suffix == ".bin"
    assert Path(result["path"]).read_bytes() == b"data"
