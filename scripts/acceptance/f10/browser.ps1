$ErrorActionPreference='Stop'; $PSNativeCommandUseErrorActionPreference=$true
$port=9996
if(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue){throw 'Port 9996 busy'}
$name='f10-final-browser-'+[guid]::NewGuid().ToString('N')
$image='f10-final-rag-assistant:test'
$log='D:\AI_Projects\_test_data\F10-FINAL-browser.log'
python -c 'import sys,playwright; assert sys.version_info[:3]==(3,14,4)'
docker run -d --name $name --cap-drop ALL --security-opt no-new-privileges -p "127.0.0.1:${port}:9996" --mount "type=bind,source=$PSScriptRoot,target=/accept,readonly" -e F10_BIND=0.0.0.0 -e PYTHONPATH=/app/assistant_api --entrypoint python $image /accept/browser_server.py
$env:PYTHONIOENCODING='utf-8'
[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)
try {
 $ready=$false
 for($i=0;$i -lt 120;$i++){try{if((Invoke-WebRequest "http://127.0.0.1:$port/health" -TimeoutSec 2).StatusCode -eq 200){$ready=$true;break}}catch{}; Start-Sleep -Seconds 1}
 if(-not $ready){throw 'Server not ready'}
 python "$PSScriptRoot\browser.py" "http://127.0.0.1:$port" 2>&1 | Tee-Object -FilePath $log
 if($LASTEXITCODE -ne 0){throw 'Browser acceptance failed'}
 if($env:F10_MANUAL -eq '1'){Start-Process "http://127.0.0.1:$port/admin/"; Read-Host 'Password f10-local-only. Enter to stop test container'}
} catch {
 if($env:F10_MANUAL -eq '1' -and $ready){Write-Warning 'Browser acceptance failed; test container remains available until Enter'; Start-Process "http://127.0.0.1:$port/admin/"; Read-Host 'Enter to stop test container'}
 Write-Warning $_.Exception.Message
 $failed=$true
} finally {docker logs $name 2>&1 | Tee-Object -FilePath $log -Append; docker rm -f $name}

if($failed){throw 'Browser acceptance failed'}
