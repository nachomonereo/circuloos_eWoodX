@echo off
REM Arranca la interfaz directamente con el escenario de prueba Mosaico 2x2
REM (Tabla 1,20 x 0,80 m + DXF 1:1 de 2,20 x 1,30 m) para evaluacion sin hardware.
call "%~dp0launch_design_projector.bat" --test-scenario mosaic_2x2 %*
