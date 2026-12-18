@echo off
rem GM's Screen from source, for fast testing: gets the latest code, installs the Blender add-on, Painter plugin
rem and Unreal bridge from it, then starts GM's Screen. Double-click it again after every fix.
setlocal
cd /d "%~dp0..\.."
set BRANCH=claude/project-thread-iqmmif
set PY=%CD%\.venv\Scripts\python.exe

echo == 1/5 Getting the latest code (%BRANCH%)
git fetch origin %BRANCH% || goto :fail
rem local edits in this copy would stop the update: set them aside (git stash list / git stash pop gets them back)
git diff --quiet && git diff --cached --quiet || (
  echo    Local edits found in this copy: setting them aside with git stash
  git -c user.name=dev_update -c user.email=dev_update@localhost stash push -u -m "dev_update: local edits" || goto :fail
)
git checkout %BRANCH% || goto :fail
git pull --ff-only origin %BRANCH% || goto :fail
git log -1 --format="   now at %%h  %%s"

if not exist "%PY%" (
  echo == 2/5 Making the Python environment ^(first time only, takes a minute^)
  rem any Python 3.10 - 3.15 works (Qt's wheels cover them all); 3.13 is what the installer ships
  py -3.13 -m venv .venv 2>nul || py -3 -m venv .venv 2>nul || python -m venv .venv || goto :fail
) else (
  echo == 2/5 Python environment is ready
)
"%PY%" -m pip install -q --disable-pip-version-check -r requirements.txt || goto :fail

echo == 3/5 Building GM's Screen from the code
"%PY%" tools\vendor.py --app .dev\app >nul || goto :fail

echo == 4/5 Installing the Blender add-on, Painter plugin, Unreal bridge and the GM's Screen tools for Claude
pushd .dev\app
"%PY%" -m gmscreen.core.integrations install --blender --painter --unreal --claude
set RC=%ERRORLEVEL%
popd
if not "%RC%"=="0" echo    Some integrations were not installed: see above. Close Blender / Painter / Unreal and run this again.

echo == 5/5 Starting GM's Screen (this window stays open while it runs; errors show here)
"%PY%" .dev\app\gm_screen.py
exit /b 0

:fail
echo.
echo FAILED. Select everything in this window, copy it and send it to Claude.
pause
exit /b 1
