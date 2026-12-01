@echo off
cd /d "%~dp0"
echo ========================================
echo   1. Descargando datos de Biwenger...
echo ========================================
python biwenger_admin.py

echo.
echo ========================================
echo   2. Subiendo cambios a GitHub...
echo ========================================
git add index.html biwenger-seg-aux-2026-27.html
git commit -m "Actualizacion automatica de jornada"
git push origin main

echo.
echo ========================================
echo   ¡Proceso finalizado con exito!
echo ========================================
pause