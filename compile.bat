@echo off
echo ============================================
echo  ClickPlayer - Standalone Build (PyInstaller)
echo ============================================
echo.

echo Closing any running ClickPlayer instances...
taskkill /f /im ClickPlayer.exe 2>nul

echo Cleaning old build folders...
del /f /q dist\ClickPlayer.exe 2>nul

echo Starting PyInstaller compilation...
pyinstaller --noconfirm --onefile --windowed ^
  --icon="assets\icon_taskBar.ico" ^
  --paths=src ^
  --add-data="assets;assets" ^
  --add-data="index.txt;." ^
  --hidden-import="webview" ^
  --hidden-import="core.security" ^
  --name="ClickPlayer" ^
  src\main.py

echo.
echo Compilation finished! Check the 'dist' folder for ClickPlayer.exe.
pause