$ErrorActionPreference='Stop'; $PSNativeCommandUseErrorActionPreference=$true
if(Get-NetTCPConnection -LocalPort 9996 -State Listen -ErrorAction SilentlyContinue){throw 'Port 9996 busy'}
python -c 'import sys; assert sys.version_info[:3]==(3,14,4)'
python "$PSScriptRoot\persistence.py" 2>&1 | Tee-Object -FilePath 'D:\AI_Projects\_test_data\F10-FINAL-accept.log'
