param(
    [string]$SdkRoot = '',
    [string]$JavaHome = '',
    [switch]$Install,
    [switch]$LicenseAcceptedByUser
)

# 默认仅显示计划。下载/安装前必须由用户确认SDK许可；不自动接受额外许可、不改系统环境。
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$localRoot = [IO.Path]::GetFullPath((Join-Path $projectRoot '.local'))
if (-not $SdkRoot) { $SdkRoot = Join-Path $localRoot 'android-sdk' }
$resolvedSdkRoot = [IO.Path]::GetFullPath($SdkRoot)
if (-not $resolvedSdkRoot.StartsWith($localRoot + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'This helper only installs into an isolated v2/.local subdirectory. Use check_android_environment.py for an existing SDK.'
}
$archiveName = 'commandlinetools-win-13114758_latest.zip'
$archiveUrl = 'https://dl.google.com/android/repository/' + $archiveName
$expectedSha1 = '54a582f3bf73e04253602f2d1c80bd5868aac115'
$packages = @('platforms;android-35', 'build-tools;34.0.0', 'platform-tools')
[ordered]@{
    sdk_root = $resolvedSdkRoot
    commandline_tools = '19.0 (fixed version, JDK17+)'
    archive = $archiveUrl
    official_manifest = 'https://dl.google.com/android/repository/repository2-3.xml'
    official_archive_sha1 = $expectedSha1
    packages = $packages
    license = 'https://developer.android.com/studio/terms'
    global_environment_changes = $false
    automatic_license_acceptance = $false
    install_requested = [bool]$Install
} | ConvertTo-Json
if (-not $Install) { return }
if (-not $LicenseAcceptedByUser) {
    throw 'User confirmation of the Android SDK License Agreement is required before downloading/installing. No SDK was downloaded.'
}
if (-not $JavaHome) { $JavaHome = $env:JAVA_HOME }
if (-not $JavaHome -or -not (Test-Path -LiteralPath (Join-Path $JavaHome 'bin/java.exe'))) {
    throw 'Pass an existing JDK17+ with -JavaHome. This helper does not install or change the system JDK.'
}

function Assert-IsolatedPath([string]$Path) {
    $absolute = [IO.Path]::GetFullPath($Path)
    if ($absolute -ne $resolvedSdkRoot -and -not $absolute.StartsWith($resolvedSdkRoot + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'SDK target escaped the selected directory.'
    }
    $current = $absolute
    while ($current -and $current.Length -ge $localRoot.Length) {
        if (Test-Path -LiteralPath $current) {
            $item = Get-Item -LiteralPath $current -Force
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Refusing an SDK path containing a junction/symlink.' }
        }
        $parent = Split-Path -Parent $current
        if ($parent -eq $current) { break }
        $current = $parent
    }
    return $absolute
}

$null = Assert-IsolatedPath $resolvedSdkRoot
$marker = Join-Path $resolvedSdkRoot 'eyeguide-sdk-owned.json'
if ((Test-Path -LiteralPath $resolvedSdkRoot) -and -not (Test-Path -LiteralPath $marker)) {
    if (@(Get-ChildItem -LiteralPath $resolvedSdkRoot -Force).Count -gt 0) { throw 'Existing SDK directory is not owned by this helper; leave it unchanged.' }
}
New-Item -ItemType Directory -Path $resolvedSdkRoot -Force | Out-Null
@{ tools='19.0'; license_confirmed_by_user=$true } | ConvertTo-Json | Set-Content -LiteralPath $marker -Encoding utf8
$toolRoot = Assert-IsolatedPath (Join-Path $resolvedSdkRoot 'cmdline-tools/19.0')
$sdkmanager = Join-Path $toolRoot 'bin/sdkmanager.bat'
if (-not (Test-Path -LiteralPath $sdkmanager)) {
    if (Test-Path -LiteralPath $toolRoot) { throw 'Incomplete tool target exists; inspect it manually. No overwrite/delete will be performed.' }
    $downloads = Assert-IsolatedPath (Join-Path $resolvedSdkRoot 'downloads')
    New-Item -ItemType Directory -Path $downloads -Force | Out-Null
    $archive = Assert-IsolatedPath (Join-Path $downloads $archiveName)
    if (-not (Test-Path -LiteralPath $archive)) { Invoke-WebRequest -Uri $archiveUrl -OutFile $archive }
    if ((Get-FileHash -LiteralPath $archive -Algorithm SHA1).Hash.ToLowerInvariant() -ne $expectedSha1) {
        throw 'Official archive checksum mismatch. Do not use this file; it has been left for inspection.'
    }
    $extracted = Assert-IsolatedPath (Join-Path $downloads ('extracted-' + [guid]::NewGuid().ToString('N')))
    Expand-Archive -LiteralPath $archive -DestinationPath $extracted
    $source = Assert-IsolatedPath (Join-Path $extracted 'cmdline-tools')
    $null = Assert-IsolatedPath $toolRoot
    New-Item -ItemType Directory -Path (Split-Path -Parent $toolRoot) -Force | Out-Null
    Move-Item -LiteralPath $source -Destination $toolRoot
    @{ url=$archiveUrl; sha256=(Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant() } |
        ConvertTo-Json | Set-Content -LiteralPath (Join-Path $downloads 'archive-verification.json') -Encoding utf8
}
$previousJavaHome = $env:JAVA_HOME
$previousAndroidUserHome = $env:ANDROID_USER_HOME
try {
    $env:JAVA_HOME = [IO.Path]::GetFullPath($JavaHome)
    $env:ANDROID_USER_HOME = Join-Path $resolvedSdkRoot '.android-user'
    # 保留sdkmanager交互许可；不使用 yes 管道，不接受未请求组件的许可。
    & $sdkmanager "--sdk_root=$resolvedSdkRoot" @packages
    if ($LASTEXITCODE -ne 0) { throw 'SDK components not complete. Resolve the displayed license/install issue; no system settings were changed.' }
} finally { $env:JAVA_HOME = $previousJavaHome; $env:ANDROID_USER_HOME = $previousAndroidUserHome }
$properties = Join-Path $projectRoot 'android/local.properties'
if (-not (Test-Path -LiteralPath $properties)) {
    $propertyPath = $resolvedSdkRoot.Replace([IO.Path]::DirectorySeparatorChar, [char]'/')
    ('sdk.dir=' + $propertyPath) | Set-Content -LiteralPath $properties -Encoding ascii
} else { Write-Output 'Existing local.properties retained; check that sdk.dir selects this SDK.' }
Write-Output 'SDK components prepared. Run the normal App Gradle test/assemble command; no APK success is claimed here.'
