@echo off
setlocal
title eWoodX - Proyeccion y Mosaico

cd /d "%~dp0"

REM Use local .venv if available, otherwise system Python
if exist ".venv\Scripts\python.exe" (
    set "PY_EXE=.venv\Scripts\python.exe"
) else (
    set "PY_EXE=python"
)

%PY_EXE% --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python no encontrado en el PATH. Instala Python 3.10+ o crea un .venv.
    pause
    exit /b 1
)

REM Quick check for required middleware packages
%PY_EXE% -c "import fastapi, uvicorn, ezdxf, fitz, cv2, PIL" >nul 2>&1
if errorlevel 1 (
    echo [eWoodX] Instalando dependencias ligeras faltantes...
    %PY_EXE% -m pip install --quiet fastapi uvicorn python-multipart websockets ezdxf pymupdf opencv-python pillow
    if errorlevel 1 (
        echo [ERROR] No se pudieron instalar las dependencias automaticamente.
        pause
        exit /b 1
    )
)

echo [eWoodX] Iniciando interfaz de proyeccion y mosaico...
%PY_EXE% -m projects.ewoodx.entrypoints.design_projector_entrypoint %*

if errorlevel 1 (
    echo.
    echo [ERROR] La aplicacion termino con un error.
    pause
)
endlocal
