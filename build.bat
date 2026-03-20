@echo off
setlocal
title ImageScraper - Build OFFLINE

cd /d "%~dp0"
echo Dossier courant: %cd%
echo.

REM Activer venv
if not exist venv (
  python -m venv venv
)
call venv\Scripts\activate

echo 🔧 Upgrade pip + deps...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install pyinstaller

echo.
echo 🧹 Nettoyage dist/build...
taskkill /f /im ImageScraper.exe >nul 2>&1
rmdir /s /q dist 2>nul
rmdir /s /q build 2>nul
del /q ImageScraper.spec 2>nul

echo.
echo ✅ ms-playwright present ?
dir ms-playwright >nul 2>&1
if errorlevel 1 (
  echo ❌ ms-playwright introuvable a la racine du projet.
  echo    Relance d'abord: python -m playwright install chromium
  pause
  exit /b 1
)

echo.
echo 🔨 Build PyInstaller avec icone + Chromium embarque...
pyinstaller --noconfirm --clean --onedir ^
  --name ImageScraper ^
  --icon icon.ico ^
  --windowed ^
  --add-data "%cd%\ms-playwright;ms-playwright" ^
  --collect-all gradio ^
  --collect-all safehttpx ^
  --collect-all groovy ^
  --collect-all httpx ^
  --collect-all anyio ^
  --collect-all openpyxl ^
  --collect-all deep_translator ^
  app.py

echo.
echo ✅ Verification : dist\ImageScraper\ms-playwright
if exist "dist\ImageScraper\ms-playwright" (
  echo ✅ OK : ms-playwright copie dans dist.
) else (
  echo ❌ ERREUR : ms-playwright PAS copie dans dist.
  echo    Copie manuelle en secours...
  xcopy /e /i /h /y "ms-playwright" "dist\ImageScraper\ms-playwright"
)

echo.
echo ✅ BUILD TERMINE
echo 👉 dist\ImageScraper\ImageScraper.exe
pause
