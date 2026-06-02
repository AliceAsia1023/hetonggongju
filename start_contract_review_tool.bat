@echo off
setlocal
set PORT=8790
start "" /B python "%~dp0contract_review_tool.py"
timeout /t 2 /nobreak >nul
start "" "http://127.0.0.1:%PORT%/"
