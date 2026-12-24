@echo off
cd /d "%~dp0"
echo [1/2] 正在构建推荐版（onedir，启动快）…
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean NovelReader.spec
if errorlevel 1 pause & exit /b 1
echo [2/2] 正在构建单文件便携版…
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean NovelReader-Portable.spec
if errorlevel 1 pause & exit /b 1
echo 完成：
echo   dist\NovelReader\NovelReader.exe         （推荐，启动快）
echo   dist\NovelReader-Portable.exe           （单文件便携版）
pause
