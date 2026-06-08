"""
Run the friendly UI from the repo root (no console script needed):

    pip install -e ".[ui]"
    streamlit run run_streamlit_ui.py

Opens http://127.0.0.1:8501 by default.
"""

from docbuilder.ui.streamlit_app import main

main()
