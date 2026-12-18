@echo off
chcp 65001 >nul
echo Removendo inicio automatico do Proxy de Placas...
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v "CentralSuportePlacaProxy" /f >nul 2>nul
schtasks /delete /tn "CentralSuportePlacaProxy" /f >nul 2>nul
taskkill /f /im pythonw.exe >nul 2>nul
where tailscale >nul 2>nul
if %errorlevel% equ 0 (
    tailscale funnel --https=443 off >nul 2>nul
)
echo Concluido!
pause
