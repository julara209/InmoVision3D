@echo off
REM ---------------------------------------------------------------------------
REM Prepara y arranca el modulo Django de InmoVision 3D (http://localhost:8000)
REM Antes: MariaDB encendida y Spring Boot iniciado al menos una vez.
REM ---------------------------------------------------------------------------
cd /d "%~dp0InmoVision"

if not exist venv\Scripts\activate.bat (
    echo Creando entorno virtual...
    python -m venv venv
)
call venv\Scripts\activate.bat

echo Instalando dependencias...
pip install -r requirements.txt
if errorlevel 1 goto error

if not exist .env (
    copy .env.example .env >nul
    echo.
    echo Se creo el archivo InmoVision\.env a partir de .env.example.
    echo Abrelo, completa DB_USER y DB_PASSWORD ^(los mismos de MariaDB^) y vuelve a ejecutar este archivo.
    pause
    exit /b 1
)

python manage.py migrate
if errorlevel 1 goto error
python manage.py crear_roles
python manage.py sincronizar_java

echo.
echo Django listo: http://localhost:8000  ^(mapa: /mapa/  -  revision: /admin/^)
python manage.py runserver 8000
exit /b 0

:error
echo.
echo Hubo un error. Revisa el mensaje de arriba y la seccion "Problemas frecuentes" de GUIA_ACTIVACION.md
pause
exit /b 1
