@echo off
chcp 65001 >nul
cd /d "E:\РФА\Автопостинг"
title Бот РФА — не закрывайте это окно
:loop
python -m rfa collect
echo %date% %time% бот остановился, перезапуск через 15 секунд >> data\restarts.log
timeout /t 15 /nobreak >nul
goto loop
