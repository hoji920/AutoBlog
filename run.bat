@echo off
rem Local run: only this PC can connect
cd /d "%~dp0"
.venv\Scripts\streamlit run app.py --server.address localhost
