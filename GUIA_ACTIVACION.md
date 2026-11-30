# Guía de activación: Spring Boot + Django conectados

Este proyecto reúne la aplicación Java (Spring Boot, puerto **8080**) y el módulo Django (puerto **8000**). Los dos usan la **misma base de datos MariaDB** (`inmovision3d`) y ahora están conectados así:

```
                     ┌──────────────── MariaDB: inmovision3d ────────────────┐
                     │  usuarios · inmuebles · imagenes · planos · ...       │
                     └───────▲───────────────────────────────▲───────────────┘
                             │ Hibernate (crea las tablas)   │ Django (lee, y escribe SOLO
                             │                               │ estado_publicacion y
                      Spring Boot :8080  ◄── enlaces ──►  Django :8000
                      catálogo, publicar,                 revisión de publicaciones,
                      planos, visor 3D                    carga masiva CSV, mapa
```

## Qué quedó conectado

| Conexión | Cómo funciona |
|---|---|
| **Una sola cuenta** | En Django se entra con el **correo y la contraseña de Spring** (tabla `usuarios`, BCrypt). Django no guarda esas contraseñas. El rol de Java pasa a Django: `ADMIN` → Administrador, `PUBLICADOR` → Publicador, `CLIENTE` → Cliente. |
| **Registro** | `/publicaciones/registro/` de Django redirige a `/auth/registro` de Spring, para que la cuenta valga en los dos. |
| **Publicar → revisar** | Lo que un publicador publica en Spring queda `PENDIENTE` y aparece solo en la cola de revisión de Django. |
| **Revisar → catálogo** | Al aprobar, rechazar o devolver en Django, la decisión (y su observación) se escribe en la tabla real `inmuebles`. Spring solo muestra lo `APROBADA`, y el publicador ve el estado y la observación en *Mis inmuebles* de Spring. |
| **Carga masiva CSV** | Los inmuebles cargados en Django se crean también en la base de Spring (`PENDIENTE`, a nombre del publicador). |
| **Mapa** | `/mapa/` muestra los inmuebles disponibles + aprobados + con ubicación. Está incrustado en el inicio de Spring y sus fichas enlazan al detalle, plano y visor 3D de Spring. |
| **Reportes** | El administrador ve **Publicaciones por estado** (al iniciar sesión) e **Inmuebles** (filtros, gráficas y CSV) en `/publicaciones/reportes/...`; el publicador ve **Mis estadísticas** (con favoritos y solicitudes de Spring). Se calculan sobre los inmuebles ya sincronizados con Spring. |
| **Menús cruzados** | Spring enlaza a Mapa, Revisar publicaciones (admin) y Carga masiva (publicador). Django enlaza a Inicio, Publicar y Mapa. |
| **Configuración común** | Spring y Django leen las mismas variables `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`. |

## Requisitos

- Java 21 y Maven (o el `mvnw` incluido)
- Python 3.12+
- MariaDB 10.11+ encendida (Django 6.1 no funciona con versiones anteriores; revisa la tuya con `SELECT VERSION();`)

## Paso a paso (Windows)

**1. Crear la base de datos** (una sola vez), en HeidiSQL, DBeaver o la consola de MariaDB:

```sql
CREATE DATABASE inmovision3d;
```

**2. Iniciar Spring Boot** (crea todas las tablas). En una terminal, en la carpeta del proyecto:

```bat
mvnw.cmd spring-boot:run
```

Espera a ver *Started ...* y abre http://localhost:8080. Si tu MariaDB tiene contraseña, antes define `set DB_PASSWORD=tu_clave` en esa misma terminal (si usa otro puerto: `set DB_PORT=3307`).

**3. Crear tu usuario administrador.** Regístrate en http://localhost:8080/auth/registro y conviértete en `ADMIN` (solo la primera vez):

```sql
UPDATE usuarios SET rol = 'ADMIN' WHERE email = 'tu_correo@ejemplo.com';
```

**4. Iniciar Django.** Haz doble clic en `iniciar_django.bat` (o en Mac/Linux: `./iniciar_django.sh`).
La primera vez crea `InmoVision\.env` y se detiene: ábrelo, completa `DB_USER` y `DB_PASSWORD` (los mismos de MariaDB) y vuelve a ejecutarlo. Si ya tenías un `.env` de antes, cópialo a `InmoVision\` y úsalo tal cual: los nombres de variables no cambiaron (solo se agregaron tres opcionales).

El script instala dependencias, aplica migraciones, crea los roles, trae a Django lo que ya exista en Spring y arranca http://localhost:8000.

## Probar que todo está conectado (5 minutos)

1. En Spring, entra como un usuario **PUBLICADOR** (o cambia el rol de uno con SQL) y publica un inmueble en `/inmuebles/publicar`. Queda *pendiente*: no sale en el catálogo público.
2. En Django, entra con tu **admin** en http://localhost:8000/publicaciones/login/ (mismo correo y clave de Spring). Ve a **Revisar publicaciones** (también desde el menú de Spring). El inmueble ya está en la cola.
3. Abre el inmueble, en **Ubicación en el mapa** escribe latitud y longitud (ej. Bogotá: `4.7110`, `-74.0721`) y guarda. Luego, desde la lista, selecciona el inmueble y usa la acción **Aprobar publicaciones seleccionadas**.
4. Recarga el catálogo de Spring: el inmueble ya aparece. Mira http://localhost:8000/mapa/ (o el inicio de Spring): aparece en el mapa.
5. Prueba **Devolver** con una observación: el publicador la verá en *Mis inmuebles* de Spring.

## Variables de entorno

| Variable | Dónde se usa | Valor por defecto |
|---|---|---|
| `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` | Spring y Django | `localhost`, `3306`, `inmovision3d`, `root`, vacío |
| `DJANGO_URL` | Spring: a dónde enlaza | `http://localhost:8000` |
| `SPRING_BASE_URL` | Django (`.env`): a dónde enlaza | `http://localhost:8080` |
| `REGISTRO_EN_SPRING` | Django | `True` |
| `MAPA_REQUIERE_LOGIN` | Django | `False` (el mapa es público porque Spring lo incrusta; con `True`, el iframe de Spring pedirá login) |

Spring **no lee** archivos `.env`: usa variables del sistema (`set` en Windows, `export` en Mac/Linux). Django sí lee `InmoVision/.env`.

## Límites que conviene conocer

- **Sesiones separadas.** Mismo correo y contraseña, pero hay que iniciar sesión una vez en Spring y otra en Django.
- **Si cambias el rol en Spring**, Django lo toma la próxima vez que esa persona inicie sesión en Django.
- **Si borras un inmueble en Spring**, su copia queda en Django hasta que ejecutes `python manage.py sincronizar_java --limpiar` (el panel de revisión te avisa).
- **Las coordenadas se escriben a mano** en el panel de revisión (el mapa no geocodifica direcciones).
- **Datos de demo de Django** (`crear_usuarios_demo`, `cargar_datos_demo`): sirven para probar Django solo; sus inmuebles no existen en Spring, así que no salen en el catálogo ni en el mapa.
- **Si ya usabas el módulo de mapa anterior** (tabla `core_ubicacioninmueble`), rescata tus coordenadas con `python manage.py importar_ubicaciones_core`.
- Los cambios a las columnas de revisión se hacen **solo desde Django**: Spring no tiene pantalla para aprobar.

## Problemas frecuentes

| Síntoma | Causa y solución |
|---|---|
| Django: error de acceso a la base de datos (*Access denied*, *Can't connect*) | Completa `DB_USER` y `DB_PASSWORD` (y `DB_PORT` si no es 3306) en `InmoVision/.env`, y verifica que MariaDB esté encendida. |
| Panel de revisión: *"No se pudo leer la base de datos de Spring Boot"* | Spring aún no ha creado las tablas: inícialo una vez. |
| `/mapa/api/inmuebles/` responde 503 | Igual: tablas de Java inexistentes o MariaDB apagada. |
| El mapa no muestra el inmueble | Debe estar `DISPONIBLE`, `APROBADA` **y** tener latitud/longitud. El mapa indica cuántos aprobados faltan por ubicar. |
| No puedo entrar a Django con mi clave de Spring | El usuario debe estar activo en Spring y la clave ser la de Spring. Pruebas con `createsuperuser` siguen funcionando para cuentas que no existan en Spring. |
| Puertos ocupados | Spring: `set SERVER_PORT=8081` y en Django `SPRING_BASE_URL=http://localhost:8081`. Django: cambia el puerto en el script y `DJANGO_URL` en Spring. |
| `pip install` falla en `mysqlclient` | En Windows usa Python 3.12–3.13 de 64 bits (hay rueda precompilada); en Linux instala `libmariadb-dev` y `pkg-config`. |

## Qué cambió al combinar los dos ZIP

- **Base del repositorio:** `InmoVision3D.zip` (trae el historial de git y es el más reciente). Contiene el flujo de aprobación (`estadoPublicacion`) en Spring y el módulo Django de roles, revisión y CSV.
- **Aporte de `..._con_mapa.zip`:** el mapa (incrustado en el inicio de Spring, botón "Ver en el mapa", Leaflet), el contador de planos 3D del panel admin y la limpieza del código PHP viejo en `main.js` / `admin.js`. Se fusionaron con el ancestro común (`2b9ab6a`); solo `HomeController.java` y `application.yaml` tenían cambios de ambos lados y se resolvieron sin conflictos.
- **Descartado:** el segundo Django (`modulo_django/core`) duplicaba los modelos de Java; su mapa se portó como la app `mapa`, que ahora usa los datos reales y respeta la aprobación. Los puertos `3307`/`8081` de ese ZIP eran de otra máquina; ahora son variables.
- **Errores existentes corregidos:**
  1. `settings.py`, `manage.py`, `wsgi.py` y `asgi.py` apuntaban a un paquete `approval_system` que no existe; Django no arrancaba.
  2. `.gitignore` ignoraba `.env.example` (la plantilla nunca se subía a git).
  3. El CSS de Django se había desincronizado del de Java (una prueba ya fallaba por eso).
  4. El README mencionaba rutas y comandos inexistentes (`inmovision_django`, `cargar_demo`) y geocodificación con Nominatim que no está implementada.
- **No se incluyó** `InmoVision/.env` (contiene tu contraseña) ni la carpeta `venv` (es específica de tu equipo).
