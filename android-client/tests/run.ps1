param([string]$Jdk='C:\Program Files\Eclipse Adoptium\jdk-17.0.20.101-hotspot')
$ErrorActionPreference='Stop'
$clientRoot=[System.IO.Directory]::GetParent($PSScriptRoot).FullName
$testBuild=Join-Path ([System.IO.Directory]::GetParent($clientRoot).FullName) 'work\android-rule-tests'
New-Item -ItemType Directory -Force -Path $testBuild | Out-Null
& (Join-Path $Jdk 'bin\javac.exe') -encoding UTF-8 -d $testBuild (Join-Path $clientRoot 'src\com\familyparcel\app\FeedLogic.java') (Join-Path $clientRoot 'src\com\familyparcel\app\RefreshChanges.java') (Join-Path $clientRoot 'src\com\familyparcel\app\RefreshCommand.java') (Join-Path $clientRoot 'src\com\familyparcel\app\PhoneOrderLogic.java') (Join-Path $clientRoot 'src\com\familyparcel\app\VisualStyle.java') (Join-Path $clientRoot 'src\com\familyparcel\app\UpdatePolicy.java') (Join-Path $PSScriptRoot 'FeedLogicTest.java') (Join-Path $PSScriptRoot 'ProductRulesTest.java') (Join-Path $clientRoot 'src\com\familyparcel\app\ReadFeedback.java') (Join-Path $clientRoot 'src\com\familyparcel\app\PickupSourceGroups.java') (Join-Path $PSScriptRoot 'OfflineFeedbackTest.java') (Join-Path $clientRoot 'src\com\familyparcel\app\ProductImageUrl.java') (Join-Path $PSScriptRoot 'ProductImageUrlTest.java')
if($LASTEXITCODE -ne 0){throw 'Native rule tests did not compile'}
& (Join-Path $Jdk 'bin\java.exe') -cp $testBuild com.familyparcel.app.FeedLogicTest
if($LASTEXITCODE -ne 0){throw 'Native rule tests failed'}
& (Join-Path $Jdk 'bin\java.exe') -cp $testBuild com.familyparcel.app.ProductRulesTest
if($LASTEXITCODE -ne 0){throw 'Native product rule tests failed'}

& (Join-Path $Jdk 'bin\java.exe') -cp $testBuild com.familyparcel.app.OfflineFeedbackTest
if($LASTEXITCODE -ne 0){throw 'Native offline/source feedback tests failed'}

& (Join-Path $Jdk 'bin\java.exe') -cp $testBuild com.familyparcel.app.ProductImageUrlTest
if($LASTEXITCODE -ne 0){throw 'Product image URL checks failed'}
