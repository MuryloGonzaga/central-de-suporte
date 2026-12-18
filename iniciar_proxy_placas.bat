@echo off
chcp 65001 >nul
title Proxy Local de Placas - Central de Suporte

echo ========================================================
echo   PROXY LOCAL DE CONSULTA DE PLACAS (KEPLACA)
echo ========================================================
echo.

where cloudflared >nul 2>nul
if %errorlevel% neq 0 (
    echo [AVISO] cloudflared nao encontrado! Instalando via winget...
    winget install --id Cloudflare.cloudflared --accept-package-agreements --accept-source-agreements
    echo.
    echo Se acabou de instalar, feche e abra este script novamente se o comando nao for reconhecido.
)

echo [1/2] Iniciando servidor Python de placas na porta 8001...
start "Servidor Placas (8001)" cmd /k "python placa_proxy.py"

timeout /t 2 /nobreak >nul

echo [2/2] Abrindo Cloudflare Tunnel...
echo Copie a URL https://xxxx.trycloudflare.com que aparecer abaixo
echo e cole na variavel PLACA_PROXY_URL da Vercel!
echo ========================================================
echo.
cloudflared tunnel --url http://localhost:8001
pause
