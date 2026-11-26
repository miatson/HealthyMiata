@echo off
rem Builds HealthyMiata.exe into the "dist" folder.
rem Double-click this file after changing the code to get an updated .exe.

cd /d "%~dp0"
py -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --name HealthyMiata ^
    --icon assets\icon.ico ^
    --add-data "assets\icon.ico;assets" ^
    --collect-data customtkinter ^
    app.py

echo.
echo Done! Your app is at: %~dp0dist\HealthyMiata.exe
pause
