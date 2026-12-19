@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
title Бот РФА — не закрывайте это окно
:loop
.venv\Scripts\python.exe -m rfa collect
echo %date% %time% бот остановился, перезапуск через 15 секунд >> dataestarts.log
timeout /t 15 /nobreak >nul
goto loop
