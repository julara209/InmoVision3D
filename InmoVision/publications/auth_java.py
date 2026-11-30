"""
Inicio de sesión único con la aplicación Java (Spring Boot).

La cuenta vive en la tabla `usuarios` de Spring (contraseña BCrypt). Django no
guarda ninguna contraseña de esos usuarios: al entrar comprueba el hash de Java y
mantiene un usuario "sombra" de Django (sin contraseña usable) que solo sirve para
la sesión, los grupos y los permisos.

    Rol en Java   ->  Grupo en Django   ->  Qué puede hacer
    ADMIN             Administrador         revisa publicaciones (/admin/), ve todo
    PUBLICADOR        Publicador            panel propio y carga masiva CSV
    CLIENTE           Cliente               catálogo y mapa

Las sesiones de Spring y de Django son independientes (hay que iniciar sesión en
cada una), pero el correo y la contraseña son los mismos.
"""

import bcrypt
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.models import Group
from django.db import DatabaseError

from inmovision_java.models import UsuarioJava

from .roles import (
    GRUPO_ADMINISTRADOR,
    GRUPO_CLIENTE,
    GRUPO_PUBLICADOR,
    crear_grupos_y_permisos,
)

GRUPO_POR_ROL_JAVA = {
    "ADMIN": GRUPO_ADMINISTRADOR,
    "PUBLICADOR": GRUPO_PUBLICADOR,
    "CLIENTE": GRUPO_CLIENTE,
}

# Hash BCrypt de relleno: se compara cuando el correo no existe para que responder
# "no existe" y "clave incorrecta" tarde lo mismo.
_HASH_DE_RELLENO = bcrypt.hashpw(b"relleno", bcrypt.gensalt(rounds=10))


def _hash_coincide(clave, hash_java):
    try:
        return bcrypt.checkpw(clave.encode("utf-8"), hash_java.encode("utf-8"))
    except (ValueError, TypeError):
        # Hash con formato desconocido o clave demasiado larga para BCrypt.
        return False


def _grupo(nombre):
    grupo = Group.objects.filter(name=nombre).first()
    if grupo is None:
        crear_grupos_y_permisos()
        grupo = Group.objects.get(name=nombre)
    return grupo


def usuario_django_para(usuario_java):
    """Crea o actualiza el usuario de Django que representa a un usuario de Java."""
    from .models import Inmueble  # evita importar modelos al cargar el backend

    User = get_user_model()
    correo = usuario_java.email.strip().lower()

    usuario = (
        User.objects.filter(username__iexact=correo).first()
        or User.objects.filter(email__iexact=correo).first()
    )
    if usuario is None:
        usuario = User(username=correo)
        usuario.set_unusable_password()

    usuario.email = correo
    usuario.first_name = usuario_java.nombre[:150]
    usuario.last_name = usuario_java.apellido[:150]
    usuario.is_active = True
    # Solo el administrador de Java entra al sitio /admin/. Un superusuario propio
    # de Django conserva siempre el acceso.
    usuario.is_staff = usuario.is_superuser or usuario_java.rol == "ADMIN"
    usuario.save()

    # Queda en el grupo de su rol actual y en ningún otro grupo de rol.
    nombre_grupo = GRUPO_POR_ROL_JAVA.get(usuario_java.rol)
    if nombre_grupo is not None:
        usuario.groups.remove(
            *Group.objects.filter(name__in=GRUPO_POR_ROL_JAVA.values()).exclude(name=nombre_grupo)
        )
        usuario.groups.add(_grupo(nombre_grupo))

    # Las publicaciones que este usuario hizo en Spring antes de entrar a Django
    # quedan a su nombre.
    Inmueble.objects.filter(
        publicador__isnull=True, propietario_email__iexact=correo
    ).update(publicador=usuario)

    return usuario


class JavaUserBackend(ModelBackend):
    """Autentica con el correo y la contraseña de la aplicación Java."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username or not password:
            return None

        try:
            usuario_java = UsuarioJava.objects.filter(
                email__iexact=username.strip()
            ).first()
        except DatabaseError:
            # Las tablas de Java no existen (p. ej. SQLite de pruebas): se
            # prueba con los usuarios propios de Django.
            return None

        if usuario_java is None or not usuario_java.activo:
            _hash_coincide(password, _HASH_DE_RELLENO.decode())
            return None

        if not _hash_coincide(password, usuario_java.password):
            return None

        return usuario_django_para(usuario_java)
