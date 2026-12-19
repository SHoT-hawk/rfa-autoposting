@echo off
cd /d "%~dp0"
echo ============================================
echo  РФА Автопостинг — веб-интерфейс
echo  http://127.0.0.1:5701
echo  Логин: admin / пароль: admin
echo ============================================
echo.
python -m rfa_poster
pause
