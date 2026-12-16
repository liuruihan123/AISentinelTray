<#
.SYNOPSIS
    用代码签名证书给 AISentinel 的四个 exe 签名、校验并输出 SHA-256。

.DESCRIPTION
    用法（在项目根目录）：
        $env:AISENTINEL_CERT_PASSWORD = "证书密码"
        .\scripts\sign_windows.ps1 -CertPath "D:\certs\aisentinel.pfx"

    需要已安装 Windows SDK（提供 signtool.exe）或把 signtool 加入 PATH。
    私钥文件不要提交到仓库；.gitignore 已忽略 *.pfx / *.p12 / *.key。
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$CertPath,

    [string]$CertPassword = $env:AISENTINEL_CERT_PASSWORD,

    [string]$TimestampUrl = "http://timestamp.digicert.com",

    [string]$DistDir = (Join-Path $PSScriptRoot "..\dist")
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $CertPath)) {
    throw "找不到证书文件：$CertPath"
}
if ([string]::IsNullOrEmpty($CertPassword)) {
    throw "未提供证书密码：请设置环境变量 AISENTINEL_CERT_PASSWORD 或传入 -CertPassword"
}

$signtool = Get-Command "signtool.exe" -ErrorAction SilentlyContinue
if (-not $signtool) {
    $kits = @("${env:ProgramFiles(x86)}\Windows Kits\10\bin", "$env:ProgramFiles\Windows Kits\10\bin") |
        Where-Object { $_ -and (Test-Path $_) }
    $candidate = foreach ($root in $kits) {
        Get-ChildItem -Path $root -Recurse -Filter "signtool.exe" -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match "\\x64\\" } |
            Sort-Object FullName -Descending |
            Select-Object -First 1
    }
    $candidate = $candidate | Select-Object -First 1
    if (-not $candidate) {
        throw "未找到 signtool.exe，请安装 Windows SDK 或将其加入 PATH"
    }
    $signtool = $candidate
}

$signToolPath = if ($signtool.Source) { $signtool.Source } else { $signtool.FullName }
Write-Host "使用 signtool：$signToolPath"

$names = @("AISentinel.exe", "AISentinelw.exe", "AISentinelTray.exe", "AISentinelHook.exe")
$files = foreach ($name in $names) {
    $full = Join-Path $DistDir $name
    if (-not (Test-Path -LiteralPath $full)) {
        throw "找不到待签名文件：$full（请先执行 python -m PyInstaller --noconfirm --clean packaging/aisentinel.spec）"
    }
    $full
}

foreach ($file in $files) {
    Write-Host "签名：$file"
    & $signToolPath sign /fd SHA256 /tr $TimestampUrl /td SHA256 /f $CertPath /p $CertPassword $file
    if ($LASTEXITCODE -ne 0) {
        throw "签名失败：$file（signtool 退出码 $LASTEXITCODE）"
    }
}

foreach ($file in $files) {
    & $signToolPath verify /pa /v $file | Out-Host
    if ($LASTEXITCODE -ne 0) {
        throw "签名校验失败：$file"
    }
}

Write-Host ""
Write-Host "签名完成，SHA-256："
Get-FileHash -Path $files -Algorithm SHA256 |
    Sort-Object Path |
    Format-Table Path, Hash -AutoSize
