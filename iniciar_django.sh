#!/usr/bin/env bash
# Prepara y arranca el módulo Django de InmoVision 3D (http://localhost:8000)
# Antes: MariaDB encendida y Spring Boot iniciado al menos una vez.
set -e
cd "$(dirname "$0")/InmoVision"

[ -d venv ] || python3 -m venv venv
source venv/bin/activate

echo "Instalando dependencias..."
pip install -r requirements.txt

if [ ! -f .env ]; then
    cp .env.example .env
    echo
    echo "Se creó InmoVision/.env a partir de .env.example."
    echo "Ábrelo, completa DB_USER y DB_PASSWORD (los mismos de MariaDB) y vuelve a ejecutar este archivo."
    exit 1
fi

python manage.py migrate
python manage.py crear_roles
python manage.py sincronizar_java || echo "(Aún no hay tablas de Java: inicia Spring Boot una vez y vuelve a ejecutar)"

echo
echo "Django listo: http://localhost:8000  (mapa: /mapa/  -  revisión: /admin/)"
python manage.py runserver 8000
