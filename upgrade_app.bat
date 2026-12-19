@echo off
cd /d "%~dp0"

echo [upgrade] launching venv
call ./venv/Scripts/activate
if errorlevel 1 (
    echo [upgrade] ERROR: could not activate venv
    pause
    exit /b 1
)

echo [upgrade] installing requirements
pip install -r requirements.txt
if errorlevel 1 (
    echo [upgrade] ERROR: pip install failed
    pause
    exit /b 1
)

rem fail early with a readable message if the migration tree has multiple heads
set HEAD_COUNT=0
for /f %%c in ('flask db heads') do set /a HEAD_COUNT+=1
if not "%HEAD_COUNT%"=="1" (
    echo [upgrade] ERROR: expected exactly one migration head, found %HEAD_COUNT%:
    flask db heads
    echo [upgrade] fix: remove or merge the stray files in migrations\versions, then re-run
    pause
    exit /b 1
)

echo [upgrade] migrating
flask db upgrade
if errorlevel 1 (
    echo [upgrade] ERROR: migrations failed
    pause
    exit /b 1
)

echo [upgrade] done
pause