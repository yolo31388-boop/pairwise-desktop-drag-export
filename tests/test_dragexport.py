import pytest
import desktop.dragexport as mod

CASES = [
    ("drx_content_write", (1,)),
    ("drx_file_icon", (1,)),
    ("drx_fail_keep_source", (1,)),
    ("drx_batch_each", (1,)),
    ("drx_cancel_cleanup", (1,)),
    ("drx_target_path", (1,)),
    ("load_dragexport", (1,)),
    ("build_dragexport", (1,)),
    ("render_dragexport", (1,)),
    ("validate_dragexport", (1,)),
    ("metrics_dragexport", (1,)),
    ("audit_dragexport", (1,)),
    ("fallback_dragexport", (1,)),
    ("determinism_dragexport", (1,)),
    ("replay_dragexport", (1,)),
]

@pytest.mark.parametrize("fn_name,args", CASES)
def test_contract(fn_name, args):
    fn = getattr(mod, fn_name)
    assert fn(*args) is not None
