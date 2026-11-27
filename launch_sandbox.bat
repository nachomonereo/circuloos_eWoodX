@echo off
REM Arranca el SANDBOX completo de eWoodX en local:
REM   1) EWoodXStreamHost TCP real
REM   2) Simulador de camara enviando JSONs (ewoodx.measurement)
REM   3) Interfaz de Diseno y Mosaico pre-conectada (http://127.0.0.1:8765)
REM   4) Receptor ProjectorRenderer OpenCV real (1280x800)
call "%~dp0launch_design_projector.bat" --sandbox --test-scenario progressive_demo %*
