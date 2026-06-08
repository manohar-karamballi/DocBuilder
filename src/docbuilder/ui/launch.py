"""Launch the Streamlit app (default http://127.0.0.1:8501)."""

from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path


def main() -> None:
    # Resolve via the package so it works for editable installs, wheels, and odd cwd — not `__file__`/sibling.
    mod = importlib.import_module("docbuilder.ui.streamlit_app")
    app = Path(mod.__file__).resolve()
    if not app.is_file():
        raise SystemExit(f"Streamlit app not found at {app}")
    cmd = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(app),
        "--server.address=127.0.0.1",
        "--server.port=8501",
        # Must match the URL you open: default "localhost" breaks XSRF/upload when using 127.0.0.1.
        "--browser.serverAddress=127.0.0.1",
        "--browser.gatherUsageStats=false",
        # Local-only bind; avoids rare file_uploader PUT failures when XSRF cookies misalign.
        "--server.enableXsrfProtection=false",
        # Keep same-origin checks relaxed for local-only use to avoid browser upload (Axios) 400s.
        "--server.enableCORS=false",
        # Ensure larger .docx templates do not fail due to message/file limits.
        "--server.maxUploadSize=200",
        "--server.maxMessageSize=200",
    ]
    raise SystemExit(subprocess.call(cmd))
