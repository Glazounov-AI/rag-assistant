param([string]$Root='D:\AI_Projects')
$ErrorActionPreference='Stop'; $PSNativeCommandUseErrorActionPreference=$true
$log=Join-Path $Root '_test_data\F10-FINAL-regression.log'
Set-Content $log ''
foreach($name in @('rag-assistant','ai-it-service-desk')){
 Push-Location (Join-Path $Root $name)
 try {
  $stage=Join-Path $Root ('_test_data\F10-FINAL-test-'+[guid]::NewGuid().ToString('N'))
  New-Item $stage -ItemType Directory | Out-Null
  foreach($f in (git -c core.quotepath=false ls-files --cached --others --exclude-standard | Sort-Object -Unique)) {if(Test-Path -LiteralPath $f -PathType Leaf){$dst=Join-Path $stage $f; New-Item (Split-Path $dst -Parent) -ItemType Directory -Force | Out-Null; Copy-Item -LiteralPath $f -Destination $dst}}
  docker build -f Dockerfile -t project-ci:runtime $stage
  $tag="f10-final-${name}:test"
  docker build -f scripts/ci/Dockerfile.test -t $tag $stage
  docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges --mount "type=bind,source=$stage,target=/src,readonly" -e PYTHONUNBUFFERED=1 $tag sh -ec 'mkdir -p /tmp/work; cp -R /src/. /tmp/work/; cd /tmp/work; python -c "import sys; assert sys.version_info[:3]==(3,14,4)"; python -m pytest -q' 2>&1 | Tee-Object -FilePath $log -Append
  if($LASTEXITCODE -ne 0){throw 'Regression failed'}
  Remove-Item -LiteralPath $stage -Recurse -Force
 } finally {Pop-Location}
}
'F10-FINAL REGRESSION PASS' | Tee-Object -FilePath $log -Append
