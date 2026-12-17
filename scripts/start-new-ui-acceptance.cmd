@echo off
setlocal
title AutoMind - Start updated UI

pushd "%~dp0.."
if errorlevel 1 goto location_failed

if not exist ".env" (
  echo ERROR: Project .env file was not found. Existing configuration is required.
  goto failed
)

where docker >nul 2>&1
if errorlevel 1 (
  echo ERROR: Docker CLI was not found. Start Docker Desktop and try again.
  goto failed
)

docker info --format "{{.ServerVersion}}" >nul 2>&1
if errorlevel 1 (
  echo ERROR: Cannot access Docker. Check that Docker Desktop is running and accessible.
  goto failed
)

echo [1/3] Building and starting the updated backend, worker and frontend...
docker compose --env-file .env -f deploy\compose.dev.yml up -d --build --wait --wait-timeout 180 backend worker frontend
if errorlevel 1 goto failed

echo [2/3] Refreshing the frontend connection to the rebuilt backend...
docker compose --env-file .env -f deploy\compose.dev.yml restart frontend
if errorlevel 1 goto failed
docker compose --env-file .env -f deploy\compose.dev.yml up -d --wait --wait-timeout 180 frontend
if errorlevel 1 goto failed

echo [3/3] Services started. Opening the configured development workspace...
echo Address: http://127.0.0.1:28080/workspace
echo Expected updated UI: business KPI cards, pending approvals and common questions.
echo Browser acceptance and model-budget checks are still required.
start "" "http://127.0.0.1:28080/workspace"
popd
pause
exit /b 0

:failed
echo.
echo ERROR: Startup did not finish. Keep this window open to inspect the error above.
popd
pause
exit /b 1

:location_failed
echo ERROR: Could not open the project directory.
pause
exit /b 1
