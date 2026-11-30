from django.apps import apps as registro_apps
from django.contrib.auth.management import create_permissions
from django.contrib.auth.models import Group, Permission

GRUPO_ADMINISTRADOR = "Administrador"
GRUPO_PUBLICADOR = "Publicador"
GRUPO_CLIENTE = "Cliente"

ROL_ADMINISTRADOR = "administrador"
ROL_PUBLICADOR = "publicador"
ROL_CLIENTE = "cliente"

PERMISOS_PUBLICADOR = [
    "add_inmueble",
    "change_inmueble",
    "view_inmueble",
]

PERMISOS_CLIENTE = [
    "view_inmueble",
]


def _pertenece(usuario, nombre_grupo):
    return usuario.groups.filter(name=nombre_grupo).exists()


def es_administrador(usuario):
    return usuario.is_authenticated and (
        usuario.is_superuser or _pertenece(usuario, GRUPO_ADMINISTRADOR)
    )


def es_publicador(usuario):
    return usuario.is_authenticated and _pertenece(usuario, GRUPO_PUBLICADOR)


def es_cliente(usuario):
    return usuario.is_authenticated and _pertenece(usuario, GRUPO_CLIENTE)


def rol_de(usuario):
    """
    Devuelve el rol principal del usuario. Si tiene varios, manda el de
    mayor privilegio (administrador > publicador > cliente).
    """
    if es_administrador(usuario):
        return ROL_ADMINISTRADOR
    if es_publicador(usuario):
        return ROL_PUBLICADOR
    if es_cliente(usuario):
        return ROL_CLIENTE
    return None


APPS_CON_PERMISOS = ("publications", "inmovision_java", "mapa")


def _asegurar_permisos_de_modelos():
    for etiqueta in APPS_CON_PERMISOS:
        create_permissions(registro_apps.get_app_config(etiqueta), verbosity=0)


def crear_grupos_y_permisos():
    _asegurar_permisos_de_modelos()

    administrador, _ = Group.objects.get_or_create(name=GRUPO_ADMINISTRADOR)
    publicador, _ = Group.objects.get_or_create(name=GRUPO_PUBLICADOR)
    cliente, _ = Group.objects.get_or_create(name=GRUPO_CLIENTE)
   
    administrador.permissions.set(
        Permission.objects.filter(content_type__app_label__in=("publications", "mapa"))
        | Permission.objects.filter(
            content_type__app_label="inmovision_java",
            codename__startswith="view_",
        )
    )

    publicador.permissions.set(
        Permission.objects.filter(
            content_type__app_label="publications",
            codename__in=PERMISOS_PUBLICADOR,
        )
    )

    cliente.permissions.set(
        Permission.objects.filter(
            content_type__app_label="publications",
            codename__in=PERMISOS_CLIENTE,
        )
    )

    return administrador, publicador, cliente
