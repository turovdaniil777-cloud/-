@echo off
echo Завершаем старые процессы бота...
taskkill /f /im python.exe >nul 2>&1
taskkill /f /im pythonw.exe >nul 2>&1
timeout /t 3 /nobreak >nul
cd /d "%~dp0"
echo Запуск бота...
python bot.py
pause