param([string]$Sdk='D:\DevData\Android\Sdk',[string]$Jdk='C:\Program Files\Eclipse Adoptium\jdk-17.0.20.101-hotspot')
$ErrorActionPreference='Stop'
$clientRoot=[System.IO.Directory]::GetParent($PSScriptRoot).FullName
$projectRoot=[System.IO.Directory]::GetParent($clientRoot).FullName
$build=Join-Path $projectRoot 'work\android-build'
$qa=Join-Path $projectRoot 'work\android-qa-build'
$sign=Join-Path ($projectRoot+'-private') 'android-signing'
$tools=Join-Path $Sdk 'build-tools\36.1.0'
$platform=Join-Path $Sdk 'platforms\android-36.1\android.jar'
$env:JAVA_HOME=$Jdk
foreach($path in @($qa,(Join-Path $qa 'classes'),(Join-Path $qa 'dex'))){New-Item -ItemType Directory -Force -Path $path | Out-Null}
function Run([string]$program,[string[]]$arguments){& $program @arguments;if($LASTEXITCODE -ne 0){throw 'QA build failed'}}
$qaSources=@(Get-ChildItem -LiteralPath $PSScriptRoot -Filter '*Instrumentation.java' | ForEach-Object {$_.FullName})
Run (Join-Path $Jdk 'bin\javac.exe') (@('-encoding','UTF-8','-source','8','-target','8','-classpath',($platform+';'+(Join-Path $build 'classes.jar')),'-d',(Join-Path $qa 'classes'))+$qaSources)
Run (Join-Path $Jdk 'bin\jar.exe') @('cf',(Join-Path $qa 'classes.jar'),'-C',(Join-Path $qa 'classes'),'.')
Run (Join-Path $tools 'd8.bat') @('--release','--min-api','26','--lib',$platform,'--classpath',(Join-Path $build 'classes.jar'),'--output',(Join-Path $qa 'dex'),(Join-Path $qa 'classes.jar'))
Run (Join-Path $tools 'aapt2.exe') @('link','-I',$platform,'--manifest',(Join-Path $PSScriptRoot 'AndroidManifest.xml'),'-o',(Join-Path $qa 'base.apk'))
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip=[System.IO.Compression.ZipFile]::Open((Join-Path $qa 'base.apk'),[System.IO.Compression.ZipArchiveMode]::Update)
try{[System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip,(Join-Path $qa 'dex\classes.dex'),'classes.dex',[System.IO.Compression.CompressionLevel]::Optimal)|Out-Null}finally{$zip.Dispose()}
Run (Join-Path $tools 'zipalign.exe') @('-f','4',(Join-Path $qa 'base.apk'),(Join-Path $qa 'aligned.apk'))
$protectedPassword=ConvertTo-SecureString (Get-Content -LiteralPath (Join-Path $sign 'keystore-password.dpapi') -Raw).Trim()
$env:FAMILY_PARCEL_SIGN_PASS=[System.Net.NetworkCredential]::new('', $protectedPassword).Password
try{Run (Join-Path $tools 'apksigner.bat') @('sign','--ks',(Join-Path $sign 'familyparcel-release.p12'),'--ks-key-alias','familyparcel-release','--ks-pass','env:FAMILY_PARCEL_SIGN_PASS','--out',(Join-Path $qa 'FamilyParcelHub-QA-only.apk'),(Join-Path $qa 'aligned.apk'))}finally{Remove-Item Env:FAMILY_PARCEL_SIGN_PASS -ErrorAction SilentlyContinue}
Write-Output (Join-Path $qa 'FamilyParcelHub-QA-only.apk')
