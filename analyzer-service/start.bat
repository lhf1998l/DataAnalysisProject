@echo off
rem 启动分析接口服务（纯接口，无页面），默认 http://127.0.0.1:8765
rem 界面统一在主应用 lottery-frontend（开发 5173），本服务只作为后端接口被主应用调用
rem 健康检查：GET http://127.0.0.1:8765/health
cd /d "%~dp0"
python app.py
pause
