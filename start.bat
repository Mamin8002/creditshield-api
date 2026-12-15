@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference='Stop'; Set-Location -LiteralPath '%~dp0'; " ^
  "$pythonCommand=$null; $pythonArgs=@(); " ^
  "if (Get-Command py -ErrorAction SilentlyContinue) { foreach ($version in @('3.13','3.12','3.11','3.10')) { try { & py ('-' + $version) -c 'import sys; assert (3,10) <= sys.version_info[:2] <= (3,13)' 2>$null; if ($LASTEXITCODE -eq 0) { $pythonCommand=(Get-Command py).Source; $pythonArgs=@('-' + $version); break } } catch {} } }; " ^
  "if (-not $pythonCommand -and (Get-Command python -ErrorAction SilentlyContinue)) { try { python -c 'import sys; assert (3,10) <= sys.version_info[:2] <= (3,13)' 2>$null; if ($LASTEXITCODE -eq 0) { $pythonCommand=(Get-Command python).Source } } catch {} }; " ^
  "if (-not $pythonCommand) { " ^
  "  if ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64') { throw ('Automatic Python setup supports Windows x64 only; detected ' + $env:PROCESSOR_ARCHITECTURE) }; " ^
  "  $installer=Join-Path $env:TEMP 'python-3.13.17-amd64.exe'; " ^
  "  Invoke-WebRequest 'https://www.python.org/ftp/python/3.13.17/python-3.13.17-amd64.exe' -OutFile $installer; " ^
  "  $expected='5da012101ba2e17113a9a1cd901e9ce1441086f2b7ecb5de06ec94163899a190'; $actual=(Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant(); " ^
  "  if ($actual -ne $expected) { Remove-Item -LiteralPath $installer -Force; throw ('Python installer SHA256 mismatch: ' + $actual) }; " ^
  "  $target=Join-Path (Get-Location) '.runtime\python313'; " ^
  "  $process=Start-Process -FilePath $installer -ArgumentList @('/quiet','InstallAllUsers=0','Include_pip=1','Include_launcher=0','PrependPath=0','Include_test=0',('TargetDir=' + $target)) -PassThru -Wait; " ^
  "  if ($process.ExitCode -ne 0) { throw ('Python installer returned exit code ' + $process.ExitCode) }; " ^
  "  $pythonCommand=Join-Path $target 'python.exe'; if (-not (Test-Path $pythonCommand)) { throw 'Python installation failed' }; " ^
  "}; " ^
  "$venv=Join-Path (Get-Location) '.venv\Scripts\python.exe'; " ^
  "if (-not (Test-Path $venv)) { & $pythonCommand @pythonArgs -m venv .venv; if ($LASTEXITCODE -ne 0) { throw 'Virtual environment creation failed' } }; " ^
  "& $venv -c 'import fastapi, uvicorn, pydantic, numpy, pandas, sklearn, catboost, joblib' 2>$null; " ^
  "if ($LASTEXITCODE -ne 0) { & $venv -m pip install --upgrade pip; if ($LASTEXITCODE -ne 0) { throw 'pip upgrade failed' }; & $venv -m pip install --only-binary=:all: -r requirements.txt; if ($LASTEXITCODE -ne 0) { throw 'Binary dependency installation failed (no compiler is used)' } }; " ^
  "& $venv -c 'import llama_cpp' 2>$null; " ^
  "if ($LASTEXITCODE -ne 0) { & $venv -m pip install --only-binary=:all: --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu -r requirements-qwen.txt; if ($LASTEXITCODE -ne 0) { throw 'CPU-only Qwen3 runtime installation failed' } }; " ^
  "if (-not (Test-Path 'models\model_bundle.joblib')) { if (-not (Test-Path 'datasets\training.csv')) { throw 'No trained model bundle or datasets\training.csv found' }; & $venv train.py; if ($LASTEXITCODE -ne 0) { throw 'ML training failed' } }; " ^
  "& $venv download_qwen.py; if ($LASTEXITCODE -ne 0) { throw 'Qwen3 download or checksum verification failed' }; " ^
  "Write-Host 'CreditShield API: http://127.0.0.1:8000'; Write-Host 'Swagger: http://127.0.0.1:8000/docs'; & $venv main.py; if ($LASTEXITCODE -ne 0) { throw 'API startup failed' }"
if errorlevel 1 (
  echo.
  echo CreditShield startup failed. See the error above.
  pause
  exit /b 1
)
endlocal
