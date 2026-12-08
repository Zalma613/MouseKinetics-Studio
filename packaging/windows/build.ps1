# MouseKinetics Studio installer for Windows (x64), with its own Python.
#   powershell -File packaging\windows\build.ps1 <output folder>
# Needs Inno Setup 6 (iscc on PATH or in its default folder).
param([string]$Out = "dist")
$ErrorActionPreference = "Stop"
$Root = (Resolve-Path "$PSScriptRoot\..\..").Path
New-Item -ItemType Directory -Force -Path $Out | Out-Null
$Out = (Resolve-Path $Out).Path
$Stage = Join-Path $Out "stage"
if (Test-Path $Stage) { Remove-Item -Recurse -Force $Stage }
New-Item -ItemType Directory -Force -Path $Stage | Out-Null
$Version = (Select-String -Path "$Root\mousekinetics\__init__.py" -Pattern '__version__ = "(.+)"').Matches[0].Groups[1].Value

python "$Root\packaging\fetch_python.py" x86_64-pc-windows-msvc $Stage
$Py = Join-Path $Stage "python\python.exe"
& $Py -m pip install --upgrade pip --quiet
& $Py -m pip install $Root --quiet
& $Py -c "import mousekinetics, fastapi, cv2, tkinter; print('studio', mousekinetics.__version__, 'ok')"
Get-ChildItem -Path (Join-Path $Stage "python") -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
# pip records where it installed from (the build folder); a public download must not carry such paths
Get-ChildItem -Path (Join-Path $Stage "python") -Recurse -File -Filter "direct_url.json" | Remove-Item -Force
Copy-Item "$Root\mousekinetics\assets\icon.ico" (Join-Path $Stage "icon.ico")

$Iscc = (Get-Command iscc -ErrorAction SilentlyContinue).Source
if (-not $Iscc) { $Iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" }
& $Iscc "/DAppVersion=$Version" "/DStage=$Stage" "/DOutDir=$Out" "$PSScriptRoot\MouseKinetics.iss"
if ($LASTEXITCODE -ne 0) { throw "Inno Setup hiba" }
Write-Host "kész: $Out\MouseKinetics-Studio-$Version-Windows-Setup.exe"
