param(
    [switch]$SkipInstall,
    [switch]$SkipPackage
)

$ErrorActionPreference = "Stop"
$project = Split-Path -Parent $MyInvocation.MyCommand.Path
$assets = Join-Path $project "assets"
$python = Join-Path $project ".venv\Scripts\python.exe"
$mihomo = Join-Path $assets "mihomo.exe"
$appIcon = Join-Path $assets "nodescope.ico"
$defaultBackground = Join-Path $assets "background-hutao.jpg"
$webAssets = Join-Path $project "web"
$expectedMihomoHash = "C9FD94DDD922BBF0151D046F3B3DB4F4BE02DA9F8BFC32CF288ACDE0CD507F27"
$mihomoVersion = "v1.19.35"

$localTemp = Join-Path $project "build-temp"
$localCache = Join-Path $project ".cache"
New-Item -ItemType Directory -Path $localTemp, $localCache -Force | Out-Null
$env:TMP = $localTemp
$env:TEMP = $localTemp
$env:TMPDIR = $localTemp
$env:PIP_CACHE_DIR = Join-Path $localCache "pip"
$env:PYINSTALLER_CONFIG_DIR = Join-Path $localCache "pyinstaller"

if (-not (Test-Path -LiteralPath $python)) {
    $basePython = $env:NODESCOPE_PYTHON
    if (-not $basePython) {
        $basePython = (Get-Command python -ErrorAction SilentlyContinue).Source
    }
    if (-not $basePython) {
        throw "需要 Python 3.12。请设置 NODESCOPE_PYTHON 指向 python.exe。"
    }
    & $basePython -m venv (Join-Path $project ".venv")
}

if (-not $SkipInstall) {
    & $python -m pip install --disable-pip-version-check -r (Join-Path $project "requirements.txt")
}

$pythonPrefix = (& $python -c "import sys; print(sys.base_prefix)").Trim()
$tclSource = Join-Path $pythonPrefix "tcl"
$tclRuntime = Join-Path $localTemp "tcl-runtime"
if (-not (Test-Path -LiteralPath (Join-Path $tclRuntime "tcl8.6\init.tcl"))) {
    New-Item -ItemType Directory -Path $tclRuntime -Force | Out-Null
    Copy-Item -LiteralPath (Join-Path $tclSource "tcl8.6") -Destination $tclRuntime -Recurse -Force
    Copy-Item -LiteralPath (Join-Path $tclSource "tk8.6") -Destination $tclRuntime -Recurse -Force
}
$env:TCL_LIBRARY = Join-Path $tclRuntime "tcl8.6"
$env:TK_LIBRARY = Join-Path $tclRuntime "tk8.6"

if (-not (Test-Path -LiteralPath $mihomo)) {
    $download = Join-Path $assets "mihomo.zip"
    $extract = Join-Path $assets "mihomo_extract"
    $url = "https://github.com/MetaCubeX/mihomo/releases/download/$mihomoVersion/mihomo-windows-amd64-compatible-$mihomoVersion.zip"
    Invoke-WebRequest -Uri $url -OutFile $download -Headers @{"User-Agent" = "NodeScope-build"}
    Expand-Archive -LiteralPath $download -DestinationPath $extract -Force
    Copy-Item -LiteralPath (Join-Path $extract "mihomo-windows-amd64-compatible.exe") -Destination $mihomo
}
if (-not (Test-Path -LiteralPath $appIcon)) {
    throw "缺少应用图标：$appIcon"
}
if (-not (Test-Path -LiteralPath $defaultBackground)) {
    throw "缺少默认背景图：$defaultBackground"
}
if (-not (Test-Path -LiteralPath (Join-Path $webAssets "index.html"))) {
    throw "缺少 Web UI 资源：$webAssets"
}

$actualHash = (Get-FileHash -LiteralPath $mihomo -Algorithm SHA256).Hash
if ($actualHash -ne $expectedMihomoHash) {
    throw "Mihomo SHA-256 校验失败。期望 $expectedMihomoHash，实际 $actualHash"
}

& $python -m unittest discover -s (Join-Path $project "tests") -v
if ($LASTEXITCODE -ne 0) {
    throw "测试失败，已停止构建。"
}

$dist = Join-Path $project "dist"
$build = Join-Path $project "build"
& $python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name "NodeScope" `
    --icon "$appIcon" `
    --collect-all tkinterdnd2 `
    --collect-all PIL `
    --collect-all webview `
    --distpath $dist `
    --workpath $build `
    --specpath $build `
    --add-binary "$mihomo;nodescope/assets" `
    --add-data "$appIcon;nodescope/assets" `
    --add-data "$defaultBackground;nodescope/assets" `
    --add-data "$webAssets;nodescope/web" `
    --add-data "$(Join-Path $assets 'LICENSE-mihomo.txt');nodescope/assets" `
    (Join-Path $project "main.py")
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller 构建失败。"
}

if ($SkipPackage) {
    Write-Host "EXE: $(Join-Path $dist 'NodeScope.exe')"
    exit 0
}

$releaseRoot = Join-Path $project "release"
$releaseDir = Join-Path $releaseRoot "NodeScope-1.3.1-win-x64"
if (Test-Path -LiteralPath $releaseDir) {
    $resolved = (Resolve-Path -LiteralPath $releaseDir).Path
    if (-not $resolved.StartsWith((Resolve-Path -LiteralPath $project).Path, [StringComparison]::OrdinalIgnoreCase)) {
        throw "拒绝清理项目目录之外的路径：$resolved"
    }
    Remove-Item -LiteralPath $resolved -Recurse -Force
}
New-Item -ItemType Directory -Path $releaseDir -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $dist "NodeScope.exe") -Destination $releaseDir
Copy-Item -LiteralPath (Join-Path $project "README.md") -Destination $releaseDir
Copy-Item -LiteralPath (Join-Path $project "LICENSE") -Destination $releaseDir
Copy-Item -LiteralPath (Join-Path $assets "LICENSE-mihomo.txt") -Destination $releaseDir
$pillowLicense = Get-ChildItem -Path (Join-Path $project ".venv\Lib\site-packages\pillow-*.dist-info\licenses\LICENSE") | Select-Object -First 1
if (-not $pillowLicense) {
    throw "未找到 Pillow 许可证文件。"
}
Copy-Item -LiteralPath $pillowLicense.FullName -Destination (Join-Path $releaseDir "LICENSE-pillow.txt")
$pywebviewLicense = Get-ChildItem -Path (Join-Path $project ".venv\Lib\site-packages\pywebview-*.dist-info\licenses\LICENSE") | Select-Object -First 1
if (-not $pywebviewLicense) {
    throw "未找到 pywebview 许可证文件。"
}
Copy-Item -LiteralPath $pywebviewLicense.FullName -Destination (Join-Path $releaseDir "LICENSE-pywebview.txt")
Copy-Item -LiteralPath (Join-Path $project "THIRD-PARTY-NOTICES.txt") -Destination $releaseDir
Copy-Item -LiteralPath (Join-Path $project "MIHOMO-BUILD-INFO.txt") -Destination $releaseDir

$exeHash = (Get-FileHash -LiteralPath (Join-Path $releaseDir "NodeScope.exe") -Algorithm SHA256).Hash
"$exeHash  NodeScope.exe" | Set-Content -LiteralPath (Join-Path $releaseDir "SHA256SUMS.txt") -Encoding ascii

$zip = Join-Path $releaseRoot "NodeScope-1.3.1-win-x64.zip"
if (Test-Path -LiteralPath $zip) {
    Remove-Item -LiteralPath $zip -Force
}
Compress-Archive -LiteralPath $releaseDir -DestinationPath $zip -CompressionLevel Optimal
Write-Host "便携包: $zip"
