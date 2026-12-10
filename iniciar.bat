@echo off
chcp 65001 >nul
title Crypto Trend System - Binance Baixo Preço
cd /d "%~dp0"

echo ============================================
echo  Crypto Trend System v2.0
echo  Binance - Baixo Preço - Indicadores de Compra
echo ============================================
echo.

rem Verificar se Python está instalado
where python >nul 2>&1
if errorlevel 1 (
    echo ERRO: Python não encontrado no PATH.
    echo Instale o Python em https://python.org e tente novamente.
    pause
    exit /b 1
)

echo [1/2] Instalando/atualizando dependências Python...
python -m pip install -r requirements.txt >nul 2>&1
if errorlevel 1 (
    echo AVISO: Falha ao instalar algumas dependências, tentando continuar...
)

rem Iniciar aplicação
echo [2/2] Iniciando servidor web...
echo.
echo ============================================
echo  PRONTO! Acesse no navegador:
echo     http://localhost:5000
echo ============================================
echo.
echo Pressione CTRL+C para parar o servidor.
echo ============================================
echo.

python app.py

pause
