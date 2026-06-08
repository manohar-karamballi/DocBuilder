"""Guardrails for Streamlit widget session-state rules."""

from __future__ import annotations

import ast
from pathlib import Path


def _streamlit_app_ast() -> ast.AST:
    root = Path(__file__).resolve().parents[1]
    return ast.parse((root / "src/docbuilder/ui/streamlit_app.py").read_text(encoding="utf-8"))


def test_feedback_widgets_are_not_directly_assigned_after_instantiation() -> None:
    """Streamlit forbids assigning widget keys after the widget exists in a run."""

    forbidden_keys = {"unified_feedback_area"}
    offenders: list[str] = []
    tree = _streamlit_app_ast()

    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Subscript):
                value = target.value
                if not (
                    isinstance(value, ast.Attribute)
                    and value.attr == "session_state"
                    and isinstance(value.value, ast.Name)
                    and value.value.id == "st"
                ):
                    continue
                sl = target.slice
                if isinstance(sl, ast.Constant) and sl.value in forbidden_keys:
                    offenders.append(str(sl.value))
            elif (
                isinstance(target, ast.Attribute)
                and target.attr in forbidden_keys
                and isinstance(target.value, ast.Attribute)
                and target.value.attr == "session_state"
                and isinstance(target.value.value, ast.Name)
                and target.value.value.id == "st"
            ):
                offenders.append(target.attr)

    assert offenders == []


def test_feedback_widgets_use_deferred_clear_flags() -> None:
    root = Path(__file__).resolve().parents[1]
    src = (root / "src/docbuilder/ui/streamlit_app.py").read_text(encoding="utf-8")

    assert '_clear_unified_feedback_area", False' in src
    assert "_unified_feedback_key(_cov_job, jobs)" in src


def test_unified_feedback_does_not_retrigger_full_generate_pipeline() -> None:
    root = Path(__file__).resolve().parents[1]
    src = (root / "src/docbuilder/ui/streamlit_app.py").read_text(encoding="utf-8")

    start = src.index("def _apply_resume_feedback(")
    end = src.index("def _apply_cover_feedback(", start)
    resume_feedback_block = src[start:end]

    assert "revise_template_regions_from_user_feedback" in resume_feedback_block
    assert "_trigger_generate_resume" not in resume_feedback_block


def test_streamlit_review_exposes_and_persists_change_log() -> None:
    root = Path(__file__).resolve().parents[1]
    src = (root / "src/docbuilder/ui/streamlit_app.py").read_text(encoding="utf-8")

    assert "def _resume_change_log_markdown(" in src
    assert "def _write_resume_change_log(" in src
    assert 'with st.expander("Changes by review step"' in src
    assert "def _render_draft_resume_body(" in src
    assert "_write_resume_change_log(" in src
    assert "change_log.md" in src
    assert ".change_log.md" in src


def test_streamlit_review_exposes_reference_links_and_word_preview() -> None:
    root = Path(__file__).resolve().parents[1]
    src = (root / "src/docbuilder/ui/streamlit_app.py").read_text(encoding="utf-8")

    assert "def _file_uri(" in src
    assert "def _docx_preview_markdown(" in src
    assert "def _ensure_current_draft_docx(" in src
    assert "Preview resume (Word)" in src
    assert "Preview cover letter (Word)" in src
    assert "def _render_review_pane(" in src
    assert "Download current draft Word file" in src


def test_workflow_mode_radio_and_batch_ui_gate() -> None:
    root = Path(__file__).resolve().parents[1]
    src = (root / "src/docbuilder/ui/streamlit_app.py").read_text(encoding="utf-8")

    assert "def _batch_workflow_busy(" in src
    assert "def _show_batch_multi_job_ui(" in src
    assert 'key="workflow_mode"' in src
    assert "def _render_draft_workspace(" in src
    assert '_key="workflow_mode"' in src or 'key="workflow_mode"' in src
    assert "_show_batch_multi_job_ui(root, jobs)" in src


def test_batch_review_job_switch_helpers() -> None:
    root = Path(__file__).resolve().parents[1]
    src = (root / "src/docbuilder/ui/streamlit_app.py").read_text(encoding="utf-8")

    assert "def _activate_batch_review_job(" in src
    assert "def _review_feedback_key(" in src
    assert "def _activate_review_job(" in src
    assert "_activate_review_job(root, picked, jobs)" in src
    assert "_unified_feedback_key(" in src
    assert "def _batch_draft_ready_indices(" in src
    assert '("draft", "review", "controls")' in src


def test_generate_sets_cover_letter_flag_for_resume_and_batch() -> None:
    root = Path(__file__).resolve().parents[1]
    src = (root / "src/docbuilder/ui/streamlit_app.py").read_text(encoding="utf-8")

    assert 'st.session_state["_also_generate_cover_letter"] = True' in src
    assert 'st.session_state["_trigger_generate_resume"] = True' in src
    assert "if also_cover:" in src
    assert "_generate_cover_letter_core(" in src
    assert "def _generation_triggers_armed()" in src
    assert "def _run_pending_generation(" in src
    assert "def _execute_pending_generation(" in src
    assert "def _maybe_start_batch_on_workflow_switch(" in src
    assert "jd = st.session_state.get(\"jd\")" in src
    assert "_on_batch_workflow_selected(root, jobs, key)" in src
    assert "_render_draft_workspace(root, jobs, key)" in src
    # Batch must start before draft UI renders (generation runs first in main).
    assert src.index("_execute_pending_generation") < src.index("_render_draft_workspace(root, jobs, key)")
    assert "if _recover_stuck_batch_generation(root, jobs, key):\n            st.rerun()" not in src


def test_streamlit_unified_review_section() -> None:
    root = Path(__file__).resolve().parents[1]
    src = (root / "src/docbuilder/ui/streamlit_app.py").read_text(encoding="utf-8")

    assert "def _render_unified_review_finish_section(" in src
    assert "_render_unified_review_finish_section(root, jobs, review_idx, key)" in src
    assert "_clear_unified_feedback_area" in src
    assert "_feedback_applied_confirmation" in src
    assert 'key="final_cover_letter_save_stem"' in src
    assert "_should_show_review_finish_section(" in src
    assert "Finalize resume" in src
    assert "Finalize resume & cover letter" in src
    assert "Apply feedback to resume & cover letter" in src
    assert "write_final_cover_letter_files(" in src


def test_finalize_save_stem_widget_and_default() -> None:
    root = Path(__file__).resolve().parents[1]
    src = (root / "src/docbuilder/ui/streamlit_app.py").read_text(encoding="utf-8")

    assert "_configured_resume_save_stem" in src
    assert "Manohar_Karamballi_Engineering_Leader" in src
    assert "Manohar_Karamballi_Cover_Letter" in src
    assert "_also_generate_cover_letter" in src
    assert 'key="final_resume_save_stem"' in src
    assert "_finalize_resume_core(" in src


def test_streamlit_run_recovery_integration() -> None:
    root = Path(__file__).resolve().parents[1]
    src = (root / "src/docbuilder/ui/streamlit_app.py").read_text(encoding="utf-8")

    assert "from docbuilder.ui.run_recovery import" in src
    assert "find_latest_matching_run" in src
    assert "def _render_run_recovery_status(" in src
    assert "def _pause_batch_generation(" in src
    assert "def _resume_batch_generation_from_disk(" in src
    assert "persist_jd_json(" in src
    assert "def _hydrate_jd_from_disk(" in src
    assert "spreadsheet_mismatch_error" in src
