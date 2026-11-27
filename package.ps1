# Builds the frontend and packs a zip installable from Decky (Settings > Developer > Install plugin from ZIP).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
npm install; if ($LASTEXITCODE) { throw "npm install failed" }
npm run build; if ($LASTEXITCODE) { throw "build failed" }
$out = Join-Path $PSScriptRoot "out\deck-notch"
Remove-Item -Recurse -Force (Join-Path $PSScriptRoot "out") -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force "$out\dist" | Out-Null
Copy-Item dist\index.js "$out\dist\"
Copy-Item main.py, plugin.json, package.json, LICENSE, defaults\notch_overlay.py $out
Compress-Archive -Path $out -DestinationPath (Join-Path $PSScriptRoot "out\deck-notch.zip") -Force
Write-Host "Gotowe: out\deck-notch.zip"
