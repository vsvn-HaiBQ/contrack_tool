@echo off
setlocal EnableExtensions EnableDelayedExpansion

cd /d "%~dp0"

set "PAUSE_ON_EXIT=1"
if /i "%~1"=="--no-pause" set "PAUSE_ON_EXIT=0"
if /i "%~2"=="--no-pause" set "PAUSE_ON_EXIT=0"
if /i "%~3"=="--no-pause" set "PAUSE_ON_EXIT=0"

if /i "%~1"=="help" goto usage
if /i "%~1"=="--help" goto usage
if /i "%~1"=="-h" goto usage

set "VERSION_ARG=%~1"
set "DEPLOY_CHOICE=%~2"
if /i "%VERSION_ARG%"=="--no-pause" set "VERSION_ARG="
if /i "%DEPLOY_CHOICE%"=="--no-pause" set "DEPLOY_CHOICE="
if /i "%VERSION_ARG%"=="--deploy" (
  set "DEPLOY_CHOICE=--deploy"
  set "VERSION_ARG="
)
if /i "%VERSION_ARG%"=="deploy" (
  set "DEPLOY_CHOICE=deploy"
  set "VERSION_ARG="
)
if /i "%VERSION_ARG%"=="--no-deploy" (
  set "DEPLOY_CHOICE=--no-deploy"
  set "VERSION_ARG="
)
if /i "%VERSION_ARG%"=="no-deploy" (
  set "DEPLOY_CHOICE=no-deploy"
  set "VERSION_ARG="
)

echo.
echo Contrack local server release
echo =============================

where npm >nul 2>nul
if errorlevel 1 (
  echo ERROR: npm was not found in PATH.
  goto failed
)

set "CURRENT_VERSION="
for /f "usebackq tokens=1-4" %%v in (`node -e "const v = require('./package.json').version; const m = /^(\d+)\.(\d+)\.(\d+)(-[\w.-]+)?(?:\+[\w.-]+)?$/.exec(v); if (m) { const [major, minor, patch] = m.slice(1, 4).map(BigInt); const pre = Boolean(m[4]); console.log(v, [major, minor, pre ? patch : patch + 1n].join('.'), [major, pre && patch === 0n ? minor : minor + 1n, 0].join('.'), [pre && minor === 0n && patch === 0n ? major : major + 1n, 0, 0].join('.')); }"`) do (
  set "CURRENT_VERSION=%%v"
  set "PATCH_TARGET=%%w"
  set "MINOR_TARGET=%%x"
  set "MAJOR_TARGET=%%y"
)
if not defined CURRENT_VERSION (
  echo ERROR: Could not read a valid package.json version.
  goto failed
)
echo Current version: %CURRENT_VERSION%

if not defined VERSION_ARG (
  echo.
  echo Choose a bump type or enter an explicit version:
  echo   1. patch -^> %PATCH_TARGET%
  echo   2. minor -^> %MINOR_TARGET%
  echo   3. major -^> %MAJOR_TARGET%
  echo Press Enter to rebuild the current version without changing package.json.
  set /p "VERSION_ARG=Version [rebuild current]: "
)

if "!VERSION_ARG!"=="1" set "VERSION_ARG=patch"
if "!VERSION_ARG!"=="2" set "VERSION_ARG=minor"
if "!VERSION_ARG!"=="3" set "VERSION_ARG=major"

echo.
if not defined VERSION_ARG (
  set "NEW_VERSION=%CURRENT_VERSION%"
  echo Skipping package version update...
) else (
  echo Version argument: !VERSION_ARG!
  echo Updating package version...
  call npm version !VERSION_ARG! --no-git-tag-version
  if errorlevel 1 goto failed
  set "NEW_VERSION="
  for /f "usebackq delims=" %%v in (`node -p "require('./package.json').version"`) do set "NEW_VERSION=%%v"
)

if not defined NEW_VERSION (
  echo ERROR: Could not read package.json version.
  goto failed
)

echo.
echo Building web and local server release for version %NEW_VERSION%...
call npm run build
if errorlevel 1 goto failed

echo.
echo Release artifacts created:
echo   build_output\web
echo   build_output\local-server
echo   build_output\releases\local-server\latest.json
echo   build_output\releases\local-server\contrack-local-server-%NEW_VERSION%.bundle.json.gz
echo.

if /i "%DEPLOY_CHOICE%"=="--deploy" goto deploy
if /i "%DEPLOY_CHOICE%"=="deploy" goto deploy
if /i "%DEPLOY_CHOICE%"=="--no-deploy" goto done
if /i "%DEPLOY_CHOICE%"=="no-deploy" goto done

set /p "ANSWER=Deploy Docker now with docker compose up --build -d? [y/N]: "
if /i "%ANSWER%"=="y" goto deploy
if /i "%ANSWER%"=="yes" goto deploy
goto done

:deploy
where docker >nul 2>nul
if errorlevel 1 (
  echo ERROR: docker was not found in PATH.
  goto failed
)
echo.
echo Deploying Docker services...
docker compose up --build -d
if errorlevel 1 goto failed

:done
echo.
echo Done. Current release version: %NEW_VERSION%
goto success

:usage
echo Usage:
echo   create-version.bat [--deploy^|--no-deploy]
echo   create-version.bat patch [--deploy^|--no-deploy]
echo   create-version.bat minor [--deploy^|--no-deploy]
echo   create-version.bat major [--deploy^|--no-deploy]
echo   create-version.bat 0.1.1 [--deploy^|--no-deploy]
echo.
echo The version prompt shows the current version and target versions for 1 ^(patch^), 2 ^(minor^), and 3 ^(major^).
echo Press Enter at the version prompt to rebuild the current version without bumping it.
echo.
echo Examples:
echo   create-version.bat
echo   create-version.bat patch
echo   create-version.bat 0.2.0 --deploy
goto success

:failed
echo.
echo ERROR: Release creation failed.
if "%PAUSE_ON_EXIT%"=="1" pause
exit /b 1

:success
if "%PAUSE_ON_EXIT%"=="1" pause
exit /b 0
