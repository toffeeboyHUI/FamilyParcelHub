param(
    [string]$Sdk = 'D:\DevData\Android\Sdk',
    [string]$Jdk = 'C:\Program Files\Eclipse Adoptium\jdk-17.0.20.101-hotspot',
    [string]$OutputName = 'FamilyParcelHub-Android-v0.2.24.apk',
    [int]$VersionCode = 26,
    [string]$VersionName = '0.2.24',
    [string]$Notes = '同一包裹同码来源只展示一组；连接失败、授权、格式、服务、旧清单及缓存分别提示，显示当前清单时间并提供连接入口。',
    [string]$OutputDirectory = '',
    [string]$SigningDirectory = '',
    [switch]$InitializeSigningKey
)
$ErrorActionPreference = 'Stop'
$clientRoot = [System.IO.Path]::GetFullPath($PSScriptRoot)
$projectRoot = [System.IO.Directory]::GetParent($clientRoot).FullName
$buildRoot = Join-Path $projectRoot 'work\android-build'
$signRoot = if ($SigningDirectory) { [System.IO.Path]::GetFullPath($SigningDirectory) } else { Join-Path ($projectRoot + '-private') 'android-signing' }
$outputsRoot = if ($OutputDirectory) { [System.IO.Path]::GetFullPath($OutputDirectory) } else { Join-Path $projectRoot 'outputs' }
$toolsRoot = Join-Path $Sdk 'build-tools\36.1.0'
$platformJar = Join-Path $Sdk 'platforms\android-36.1\android.jar'
$env:JAVA_HOME = $Jdk
foreach ($path in @($platformJar,(Join-Path $toolsRoot 'aapt2.exe'),(Join-Path $Jdk 'bin\javac.exe'))) {
    if (-not (Test-Path -LiteralPath $path)) { throw "Required installed Android build tool missing: $path" }
}
# Only the known project-local build folder is recreated. Never touch SDKs, user devices, or NAS.
if (-not $buildRoot.StartsWith((Join-Path $projectRoot 'work\'),[StringComparison]::OrdinalIgnoreCase)) { throw 'Build path outside project work folder' }
if (Test-Path -LiteralPath $buildRoot) { Remove-Item -LiteralPath $buildRoot -Recurse -Force }
foreach ($path in @($buildRoot,$signRoot,$outputsRoot,(Join-Path $buildRoot 'gen'),(Join-Path $buildRoot 'classes'),(Join-Path $buildRoot 'dex'))) {
    New-Item -ItemType Directory -Force -Path $path | Out-Null
}
function Run-Native([string]$program,[string[]]$arguments) {
    & $program @arguments
    if ($LASTEXITCODE -ne 0) { throw "Build command failed ($LASTEXITCODE): $([System.IO.Path]::GetFileName($program))" }
}
$resources = Join-Path $buildRoot 'resources.zip'
$baseApk = Join-Path $buildRoot 'base.apk'
$manifest = Join-Path $buildRoot 'AndroidManifest.xml'
if ($VersionCode -lt 1 -or $VersionName -notmatch '^[0-9A-Za-z][0-9A-Za-z.+_-]{0,63}$') { throw 'Invalid release version' }
[xml]$manifestXml = Get-Content -LiteralPath (Join-Path $clientRoot 'AndroidManifest.xml') -Raw
$manifestXml.manifest.SetAttribute('versionCode','http://schemas.android.com/apk/res/android',[string]$VersionCode) | Out-Null
$manifestXml.manifest.SetAttribute('versionName','http://schemas.android.com/apk/res/android',$VersionName) | Out-Null
$manifestXml.Save($manifest)
Run-Native (Join-Path $toolsRoot 'aapt2.exe') @('compile','--dir',(Join-Path $clientRoot 'res'),'-o',$resources)
Run-Native (Join-Path $toolsRoot 'aapt2.exe') @('link','-I',$platformJar,'--manifest',$manifest,$resources,'--java',(Join-Path $buildRoot 'gen'),'-o',$baseApk,'--min-sdk-version','26','--target-sdk-version','35')
$sources = @((Get-ChildItem -LiteralPath (Join-Path $clientRoot 'src') -Recurse -Filter '*.java').FullName) + @((Get-ChildItem -LiteralPath (Join-Path $buildRoot 'gen') -Recurse -Filter '*.java').FullName)
$sourceArgs = Join-Path $buildRoot 'sources.args'
($sources | ForEach-Object { '"' + $_.Replace('\','/') + '"' }) | Set-Content -LiteralPath $sourceArgs -Encoding utf8NoBOM
Run-Native (Join-Path $Jdk 'bin\javac.exe') @('-encoding','UTF-8','-source','8','-target','8','-classpath',$platformJar,'-d',(Join-Path $buildRoot 'classes'),('@' + $sourceArgs))
$classesJar = Join-Path $buildRoot 'classes.jar'
Run-Native (Join-Path $Jdk 'bin\jar.exe') @('cf',$classesJar,'-C',(Join-Path $buildRoot 'classes'),'.')
Run-Native (Join-Path $toolsRoot 'd8.bat') @('--release','--min-api','26','--lib',$platformJar,'--output',(Join-Path $buildRoot 'dex'),$classesJar)
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [System.IO.Compression.ZipFile]::Open($baseApk,[System.IO.Compression.ZipArchiveMode]::Update)
try { [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip,(Join-Path $buildRoot 'dex\classes.dex'),'classes.dex',[System.IO.Compression.CompressionLevel]::Optimal) | Out-Null } finally { $zip.Dispose() }
$alignedApk = Join-Path $buildRoot 'aligned.apk'
Run-Native (Join-Path $toolsRoot 'zipalign.exe') @('-f','-p','4',$baseApk,$alignedApk)
$keystore = Join-Path $signRoot 'familyparcel-release.p12'
$passfile = Join-Path $signRoot 'keystore-password.txt'
$protectedPassfile = Join-Path $signRoot 'keystore-password.dpapi'
if (-not (Test-Path -LiteralPath $keystore)) {
    if (-not $InitializeSigningKey) { throw 'Stable release signing key missing. Restore the private key backup; do not create a new key for an existing app.' }
    if (Test-Path -LiteralPath (Join-Path $outputsRoot 'family-parcel-android-release.json')) { throw 'A release already exists. Restore its original signing key instead of initializing another identity.' }
    if (Test-Path -LiteralPath $passfile) { throw 'Password exists without signing key; inspect private signing folder before regenerating' }
    $signBytes = New-Object byte[] 48
    [System.Security.Cryptography.RandomNumberGenerator]::Fill($signBytes)
    $signPassword = [Convert]::ToBase64String($signBytes)
    (ConvertFrom-SecureString (ConvertTo-SecureString $signPassword -AsPlainText -Force)) | Set-Content -LiteralPath $protectedPassfile -Encoding utf8NoBOM
    $env:FAMILY_PARCEL_SIGN_PASS = $signPassword
    try { Run-Native (Join-Path $Jdk 'bin\keytool.exe') @('-genkeypair','-keystore',$keystore,'-storetype','PKCS12','-alias','familyparcel-release','-keyalg','RSA','-keysize','3072','-validity','10000','-dname','CN=Family Parcel Private App','-storepass:env','FAMILY_PARCEL_SIGN_PASS','-keypass:env','FAMILY_PARCEL_SIGN_PASS') }
    finally { Remove-Item Env:FAMILY_PARCEL_SIGN_PASS -ErrorAction SilentlyContinue; $signPassword = $null }
}
# Migrate the initial one-time build password into the current Windows user's DPAPI vault.
if ((Test-Path -LiteralPath $passfile) -and -not (Test-Path -LiteralPath $protectedPassfile)) {
    $initialPassword=[System.IO.File]::ReadAllText($passfile)
    (ConvertFrom-SecureString (ConvertTo-SecureString $initialPassword -AsPlainText -Force)) | Set-Content -LiteralPath $protectedPassfile -Encoding utf8NoBOM
    Remove-Item -LiteralPath $passfile -Force
    $initialPassword=$null
}
$output = Join-Path $outputsRoot ([System.IO.Path]::GetFileName($OutputName))
$protectedPassword=ConvertTo-SecureString (Get-Content -LiteralPath $protectedPassfile -Raw).Trim()
$env:FAMILY_PARCEL_SIGN_PASS=[System.Net.NetworkCredential]::new('', $protectedPassword).Password
try { Run-Native (Join-Path $toolsRoot 'apksigner.bat') @('sign','--ks',$keystore,'--ks-key-alias','familyparcel-release','--ks-pass','env:FAMILY_PARCEL_SIGN_PASS','--out',$output,$alignedApk) }
finally { Remove-Item Env:FAMILY_PARCEL_SIGN_PASS -ErrorAction SilentlyContinue }
Run-Native (Join-Path $toolsRoot 'apksigner.bat') @('verify','--verbose','--print-certs',$output)
$apk=Get-Item -LiteralPath $output
$hash=(Get-FileHash -LiteralPath $output -Algorithm SHA256).Hash.ToLowerInvariant()
$metadata=[ordered]@{schema_version=1;package_id='com.familyparcel.app';version_code=$VersionCode;version_name=$VersionName;size=$apk.Length;sha256=$hash;download_url='/api/mobile-release/apk';download_filename=$apk.Name;notes=$Notes}
($metadata | ConvertTo-Json) | Set-Content -LiteralPath (Join-Path $outputsRoot 'family-parcel-android-release.json') -Encoding utf8NoBOM
Get-Item -LiteralPath $output | Select-Object FullName,Length
Get-FileHash -LiteralPath $output -Algorithm SHA256 | Select-Object Algorithm,Hash
