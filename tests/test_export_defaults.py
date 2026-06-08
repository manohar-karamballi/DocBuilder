"""export_defaults in docbuilder.json drive final file stems."""

from __future__ import annotations

import json

from docbuilder.config import (
    DocBuilderConfig,
    ExportDefaultsConfig,
    clear_config_cache,
    default_cover_letter_export_stem,
    default_resume_export_stem,
    load_config_with_source,
)
from docbuilder.storage.cover_letter_paths import default_cover_letter_stem


def test_export_defaults_from_config_file(tmp_path, monkeypatch) -> None:
    cfg_path = tmp_path / "docbuilder.json"
    cfg_path.write_text(
        json.dumps(
            {
                "export_defaults": {
                    "resume_stem": "Custom_Resume_Stem",
                    "cover_letter_stem": "Custom_Cover_Stem",
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    clear_config_cache()
    assert default_resume_export_stem() == "Custom_Resume_Stem"
    assert default_cover_letter_export_stem() == "Custom_Cover_Stem"
    assert default_cover_letter_stem("Acme") == "Custom_Cover_Stem"
    clear_config_cache()


def test_export_defaults_model_defaults() -> None:
    cfg = DocBuilderConfig()
    assert cfg.export_defaults.resume_stem == "Manohar_Karamballi_Engineering_Leader"
    assert cfg.export_defaults.cover_letter_stem == "Manohar_Karamballi_Cover_Letter"
