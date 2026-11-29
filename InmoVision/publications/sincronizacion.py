"""
Sincronización entre Django y la aplicación Java (Spring Boot).

La tabla `inmuebles` de Java es la fuente de la verdad. Django guarda una copia
de cada inmueble (publications.Inmueble, enlazada por `java_id`) para el flujo de
revisión. Dos movimientos mantienen ambos lados de acuerdo:

* Java -> Django: `importar_desde_java()` trae los inmuebles que se publicaron en
  Spring y todavía no tienen copia en Django (quedan con el estado que tengan en Java,
  normalmente PENDIENTE, y aparecen en la cola de revisión del administrador).
* Django -> Java: `escribir_revision_en_java()` pasa la decisión del administrador
  (aprobada, rechazada, devuelta y su observación) a la tabla real. Solo escribe
  esas dos columnas; Spring muestra en su catálogo únicamente lo APROBADO.
"""

import logging

from django.db import DatabaseError

from inmovision_java.models import (
    ImagenInmuebleJava,
    InmuebleJava,
    Plano2DJava,
)

from .models import ImagenInmueble, Inmueble, Plano2D

logger = logging.getLogger(__name__)

# `observacion_revision` mide 500 en la tabla de Java.
MAX_OBSERVACION_JAVA = 500

_ESTADOS_VALIDOS = {valor for valor, _ in Inmueble.EstadoRevision.choices}


def _url_absoluta(ruta):
    """Java guarda rutas relativas (/uploads/...); se completan con su dirección."""
    from django.conf import settings

    if not ruta:
        return ""
    if ruta.startswith(("http://", "https://")):
        return ruta
    return settings.SPRING_BASE_URL + (ruta if ruta.startswith("/") else "/" + ruta)


def _copiar(inmueble_java):
    from django.contrib.auth import get_user_model

    propietario = inmueble_java.propietario
    correo = (propietario.email or "").strip().lower()
    publicador = (
        get_user_model().objects.filter(email__iexact=correo).first() if correo else None
    )
    estado = inmueble_java.estado_publicacion
    if estado not in _ESTADOS_VALIDOS:
        estado = Inmueble.EstadoRevision.PENDIENTE

    copia = Inmueble.objects.create(
        java_id=inmueble_java.pk,
        titulo=inmueble_java.titulo,
        descripcion=inmueble_java.descripcion or "",
        precio=inmueble_java.precio,
        direccion=inmueble_java.direccion,
        ciudad=inmueble_java.ciudad or "",
        tipo=inmueble_java.tipo,
        operacion=inmueble_java.operacion,
        estado_comercial=inmueble_java.estado,
        area=inmueble_java.area,
        habitaciones=inmueble_java.habitaciones,
        banos=inmueble_java.banos,
        fecha_publicacion=inmueble_java.fecha_publicacion,
        publicador=publicador,
        propietario_java_id=propietario.pk,
        propietario_nombre=propietario.nombre,
        propietario_apellido=propietario.apellido,
        propietario_email=propietario.email,
        propietario_telefono=propietario.telefono or "",
        estado_revision=estado,
        observacion_revision=inmueble_java.observacion_revision or "",
    )
    for imagen in ImagenInmuebleJava.objects.filter(inmueble_id=inmueble_java.pk).order_by("id"):
        ImagenInmueble.objects.create(
            inmueble=copia,
            url=_url_absoluta(imagen.url),
            descripcion=imagen.descripcion or "",
            principal=imagen.principal,
        )
    # No se copia `datos_3d`: es un JSON pesado que Django no necesita.
    for plano in Plano2DJava.objects.filter(inmueble_id=inmueble_java.pk).order_by("id"):
        Plano2D.objects.create(
            inmueble=copia,
            nombre=plano.nombre,
            url=_url_absoluta(plano.url),
            piso=plano.numero_piso,
        )
    return copia


def crear_inmueble_en_java(inmueble, propietario):
    """
    Crea en la tabla real de Java el inmueble de una carga masiva (CSV) y devuelve su
    id. Queda PENDIENTE, a nombre de `propietario` (UsuarioJava), igual que si se
    hubiera publicado desde Spring Boot.
    """
    from django.utils import timezone

    nuevo = InmuebleJava(
        titulo=inmueble.titulo,
        descripcion=inmueble.descripcion or None,
        precio=inmueble.precio,
        direccion=inmueble.direccion,
        ciudad=inmueble.ciudad or None,
        tipo=inmueble.tipo,
        operacion=inmueble.operacion,
        estado=inmueble.estado_comercial,
        estado_publicacion=Inmueble.EstadoRevision.PENDIENTE,
        observacion_revision=None,
        area=inmueble.area,
        habitaciones=inmueble.habitaciones,
        banos=inmueble.banos,
        fecha_publicacion=timezone.now(),
        propietario=propietario,
    )
    InmuebleJava.objects.bulk_create([nuevo])
    if nuevo.pk is None:  # el motor no devolvió el id: se busca el recién creado
        nuevo = (
            InmuebleJava.objects.filter(propietario=propietario, titulo=inmueble.titulo)
            .order_by("-pk")
            .first()
        )
    return nuevo.pk


def importar_desde_java():
    """
    Crea la copia de Django de cada inmueble de Java que aún no la tiene.
    Devuelve {"nuevos": n, "huerfanos": n}; `huerfanos` son copias de Django cuyo
    inmueble ya no existe en Java (se borró en Spring). Puede lanzar DatabaseError
    si las tablas de Java no existen.
    """
    ids_java = set(InmuebleJava.objects.values_list("pk", flat=True))
    ids_django = set(Inmueble.objects.values_list("java_id", flat=True))

    nuevos = 0
    faltantes = ids_java - ids_django
    if faltantes:
        for inmueble_java in InmuebleJava.objects.select_related("propietario").filter(
            pk__in=faltantes
        ).order_by("pk"):
            _copiar(inmueble_java)
            nuevos += 1

    return {"nuevos": nuevos, "huerfanos": len(ids_django - ids_java)}


def eliminar_huerfanos():
    """Borra las copias de Django cuyo inmueble ya no existe en Java. Devuelve cuántas."""
    ids_java = set(InmuebleJava.objects.values_list("pk", flat=True))
    huerfanos = Inmueble.objects.exclude(java_id__in=ids_java)
    cantidad = huerfanos.count()
    huerfanos.delete()
    return cantidad


def sincronizar_sin_errores():
    """
    Para usar dentro de las vistas: nunca rompe la página. Si no hay conexión con
    las tablas de Java, lo registra en el log y devuelve None.
    """
    try:
        return importar_desde_java()
    except DatabaseError:
        logger.warning("No se pudo sincronizar con las tablas de Java.", exc_info=True)
        return None


def escribir_revision_en_java(inmueble):
    """
    Pasa la decisión de revisión a la tabla real de Java. Solo actualiza
    `estado_publicacion` y `observacion_revision`. Devuelve True si el inmueble
    existe en Java y se actualizó.
    """
    observacion = (inmueble.observacion_revision or "").strip()[:MAX_OBSERVACION_JAVA]
    try:
        filas = InmuebleJava.objects.filter(pk=inmueble.java_id).update(
            estado_publicacion=inmueble.estado_revision,
            observacion_revision=observacion or None,
        )
    except DatabaseError:
        logger.warning("No se pudo escribir la revisión en Java.", exc_info=True)
        return False
    return filas > 0
