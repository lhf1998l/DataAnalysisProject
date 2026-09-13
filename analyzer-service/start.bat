@echo off
rem 启动独立分析服务（单期 Top5 / 6期追号策略），默认 http://127.0.0.1:8765
cd /d "%~dp0"
python app.py
pause
