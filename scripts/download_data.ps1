# Tải bộ case của bài Day 26 và giải nén vào thư mục gốc repo (Windows PowerShell).
#   powershell -ExecutionPolicy Bypass -File scripts\download_data.ps1
$ErrorActionPreference = "Stop"

$DataVersion = "v1"
$Asset = "day26-cases-$DataVersion.zip"
$Sha256 = "044202732154a06308149616d6823bb31b37e32ce8597c6d711e118787e441eb"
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
Write-Host "Tiếp theo: .\.venv\Scripts\day26.exe validate-inputs"
