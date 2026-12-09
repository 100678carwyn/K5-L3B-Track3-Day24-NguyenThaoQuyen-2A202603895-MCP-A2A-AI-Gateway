# Tải bộ case của bài Day 26 và giải nén vào thư mục gốc repo (Windows PowerShell).
#   powershell -ExecutionPolicy Bypass -File scripts\download_data.ps1
$ErrorActionPreference = "Stop"

$DataVersion = "v1"
$Asset = "day26-cases-$DataVersion.zip"
$Sha256 = "54b45e7e675fba883af270170caa22aff14a77978fe78c6da02ec2ce8523277b"
$Url = "https://github.com/VinUni-AI20k/K5-L3-Track3-Day26-MCP-A2A-AI-Gateway/releases/download/data-$DataVersion/$Asset"

$Root = Split-Path -Parent $PSScriptRoot
$Tmp = Join-Path ([System.IO.Path]::GetTempPath()) $Asset

Write-Host "Tải $Asset ..."
Invoke-WebRequest -Uri $Url -OutFile $Tmp -UseBasicParsing
$Actual = (Get-FileHash -Algorithm SHA256 $Tmp).Hash.ToLower()
if ($Actual -ne $Sha256) {
    Remove-Item $Tmp
    throw "Sai mã kiểm tra SHA-256 (tệp hỏng hoặc không đúng phiên bản): $Actual"
}
Expand-Archive -Path $Tmp -DestinationPath $Root -Force
Remove-Item $Tmp
Write-Host "Đã giải nén vào ${Root}: case-set.json, inputs\, mock-data\world.json"
Write-Host "Tiếp theo: .\.venv\Scripts\day09.exe validate-inputs"
