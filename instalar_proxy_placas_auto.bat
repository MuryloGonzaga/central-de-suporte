@echo off
chcp 65001 >nul
title Instalador Automatico - Proxy de Placas (Segundo Plano)

echo ====================================================================
echo   INSTALADOR AUTOMATICO - PROXY DE PLACAS (SEM CMD / AUTO-START)
echo ====================================================================
echo.

set "PROJ_DIR=%~dp0"
if "%PROJ_DIR:~-1%"=="\" set "PROJ_DIR=%PROJ_DIR:~0,-1%"

for /f "delims=" %%i in ('python -c "import sys, os; print(os.path.join(os.path.dirname(sys.executable), 'pythonw.exe'))"') do set "PYTHONW_PATH=%%i"

if not exist "%PYTHONW_PATH%" (
    echo [ERRO] Nao foi possivel localizar o pythonw.exe em: %PYTHONW_PATH%
    pause
    exit /b 1
)

echo [1/4] Python silencioso encontrado:
echo       %PYTHONW_PATH%
echo.

echo [2/4] Registrando inicio automatico do usuario (sem precisar de Admin)...
reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v "CentralSuportePlacaProxy" /t REG_SZ /d "\"%PYTHONW_PATH%\" \"%PROJ_DIR%\placa_proxy.py\"" /f >nul
if %errorlevel% neq 0 (
    echo [ERRO] Falha ao registrar inicio automatico no Registro do Windows.
    pause
    exit /b 1
)
echo       Inicio automatico registrado com sucesso!
echo.

echo [3/4] Iniciando o servidor local em segundo plano agora...
start "" "%PYTHONW_PATH%" "%PROJ_DIR%\placa_proxy.py"
timeout /t 2 /nobreak >nul
echo       Servidor rodando invisivel na porta 8001!
echo.

echo [4/4] Configurando Tailscale Funnel (URL fixa permanente sem CMD)...
where tailscale >nul 2>nul
if %errorlevel% neq 0 (
    echo       Tailscale nao encontrado. Instalando via winget...
    winget install --id Tailscale.Tailscale --accept-package-agreements --accept-source-agreements
    echo.
    echo [IMPORTANTE] Apos instalar o Tailscale:
    echo  1. Abra o Tailscale no menu Iniciar e faca login na sua conta gratuita.
    echo  2. Execute este script novamente para ativar o Funnel permanente na porta 8001.
    pause
    exit /b 0
)

echo       Ativando Funnel persistente na porta 8001...
tailscale funnel --bg 8001
echo.
echo ====================================================================
echo   PRONTO! TUDO RODANDO EM SEGUNDO PLANO (SEM JANELA DE CMD)
echo ====================================================================
echo.
echo Status do Funnel (copie a URL https://...ts.net para PLACA_PROXY_URL na Vercel):
tailscale funnel status
echo.
pause
