$action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument '/c "E:\РФА\Автопостинг\Запустить бота (system python).bat"'
$trigger = New-ScheduledTaskTrigger -AtLogon
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartInterval (New-TimeSpan -Minutes 5) -RestartCount 999
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERNAME" -LogonType Interactive -RunLevel Highest
Register-ScheduledTask -TaskName 'RFA Bot Autostart' -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force
Write-Host "Task created successfully"
