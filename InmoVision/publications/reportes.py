"""
Consultas de los reportes (HU-012, HU-013 y HU-014).

Todo se calcula con el ORM de Django directamente en la base de datos
(Count, Avg, Min, Max): no se cargan los inmuebles en memoria para sumarlos.
"""

from datetime import datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db import DatabaseError, transaction
from django.db.models import Avg, Count, Max, Min, Q
from django.utils import timezone

from inmovision_java.models import FavoritoJava, SolicitudJava

from .models import Inmueble

ESTADOS = list(Inmueble.EstadoRevision)

# Color de cada estado en las gráficas (variables CSS del tema de Java).
COLOR_ESTADO = {
    Inmueble.EstadoRevision.PENDIENTE: "var(--color-warning)",
    Inmueble.EstadoRevision.APROBADA: "var(--color-success)",
    Inmueble.EstadoRevision.RECHAZADA: "var(--color-error)",
    Inmueble.EstadoRevision.DEVUELTA: "var(--color-secondary)",
}

SIN_UBICACION = "(Sin ubicación)"


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------

def redondear(valor, decimales=2):
    if valor is None:
        return None

    base = Decimal(1).scaleb(-decimales)
    return Decimal(valor).quantize(base, rounding=ROUND_HALF_UP)


def porcentaje(parte, total):
    if not total:
        return Decimal("0.0")

    return redondear(Decimal(parte) * 100 / Decimal(total), 1)


def agregar_anchos(filas, clave="total"):
    """
    Añade a cada fila `ancho` (0-100, entero) para dibujar la barra, en
    proporción a la fila más grande. Las filas con valor > 0 siempre se
    ven (mínimo 3 %).
    """
    maximo = max((fila[clave] for fila in filas), default=0)

    for fila in filas:
        if not maximo or not fila[clave]:
            fila["ancho"] = 0
        else:
            fila["ancho"] = max(3, round(fila[clave] * 100 / maximo))

    return filas


# ---------------------------------------------------------------------------
# HU-012: reporte de inmuebles con filtros combinables
# ---------------------------------------------------------------------------

def filtrar_inmuebles(filtros):
    """Aplica TODOS los filtros recibidos a la vez (se combinan con AND)."""
    inmuebles = Inmueble.objects.all()

    if filtros.get("tipo"):
        inmuebles = inmuebles.filter(tipo=filtros["tipo"])

    if filtros.get("operacion"):
        inmuebles = inmuebles.filter(operacion=filtros["operacion"])

    if filtros.get("ciudad"):
        inmuebles = inmuebles.filter(ciudad=filtros["ciudad"])

    if filtros.get("precio_min") is not None:
        inmuebles = inmuebles.filter(precio__gte=filtros["precio_min"])

    if filtros.get("precio_max") is not None:
        inmuebles = inmuebles.filter(precio__lte=filtros["precio_max"])

    if filtros.get("estado_revision"):
        inmuebles = inmuebles.filter(estado_revision=filtros["estado_revision"])

    return inmuebles


def resumen_precios(inmuebles):
    """Total de inmuebles y precio promedio, mínimo y máximo."""
    datos = inmuebles.aggregate(
        total=Count("id"),
        promedio=Avg("precio"),
        minimo=Min("precio"),
        maximo=Max("precio"),
    )

    return {
        "total": datos["total"],
        "promedio": redondear(datos["promedio"]),
        "minimo": datos["minimo"],
        "maximo": datos["maximo"],
    }


def agrupar(inmuebles, campo, etiquetas=None, vacio=None):
    """
    Cantidad de inmuebles y precio promedio agrupados por `campo`.
    `etiquetas` traduce el código guardado (CASA -> Casa).
    """
    etiquetas = etiquetas or {}

    filas = (
        inmuebles.values(campo)
        .annotate(total=Count("id"), promedio=Avg("precio"))
        .order_by("-total", campo)
    )

    resultado = []
    for fila in filas:
        codigo = fila[campo]
        etiqueta = etiquetas.get(codigo, codigo)

        if vacio is not None and not codigo:
            etiqueta = vacio

        resultado.append({
            "codigo": codigo,
            "etiqueta": etiqueta,
            "total": fila["total"],
            "promedio": redondear(fila["promedio"]),
        })

    return agregar_anchos(resultado)


def etiquetas_de(choices_cls):
    return {valor: etiqueta for valor, etiqueta in choices_cls.choices}


def estadisticas_inmuebles(inmuebles):
    """Todas las estadísticas del reporte de inmuebles en un solo diccionario."""
    return {
        "resumen": resumen_precios(inmuebles),
        "por_tipo": agrupar(
            inmuebles, "tipo", etiquetas_de(Inmueble.TipoInmueble)
        ),
        "por_operacion": agrupar(
            inmuebles, "operacion", etiquetas_de(Inmueble.TipoOperacion)
        ),
        "por_ciudad": agrupar(inmuebles, "ciudad", vacio=SIN_UBICACION),
    }


# ---------------------------------------------------------------------------
# HU-013: publicaciones por estado de revisión
# ---------------------------------------------------------------------------

def limites_de_fechas(desde, hasta):
    """
    Convierte las fechas del formulario en un rango [inicio, fin) con zona
    horaria. Se evita el filtro `__date` porque en MariaDB necesita tablas de
    zonas horarias cargadas en el servidor.
    """
    zona = timezone.get_current_timezone()
    inicio = fin = None

    if desde:
        inicio = timezone.make_aware(datetime.combine(desde, time.min), zona)

    if hasta:
        fin = timezone.make_aware(
            datetime.combine(hasta + timedelta(days=1), time.min), zona
        )

    return inicio, fin


def filtrar_publicaciones(desde=None, hasta=None, publicador=""):
    publicaciones = Inmueble.objects.all()
    inicio, fin = limites_de_fechas(desde, hasta)

    if inicio:
        publicaciones = publicaciones.filter(fecha_recepcion__gte=inicio)

    if fin:
        publicaciones = publicaciones.filter(fecha_recepcion__lt=fin)

    if publicador == "sin":
        publicaciones = publicaciones.filter(publicador__isnull=True)
    elif publicador:
        publicaciones = publicaciones.filter(publicador_id=publicador)

    return publicaciones


def conteo_por_estado(publicaciones):
    """
    Cantidad y porcentaje de cada estado. Siempre devuelve los cuatro
    estados (con 0 si no hay), en orden fijo, y el total general.
    """
    cuentas = dict(
        publicaciones.values_list("estado_revision")
        .annotate(total=Count("id"))
    )
    total = sum(cuentas.values())

    filas = []
    for estado in ESTADOS:
        cantidad = cuentas.get(estado.value, 0)
        filas.append({
            "codigo": estado.value,
            "etiqueta": estado.label,
            "total": cantidad,
            "porcentaje": porcentaje(cantidad, total),
            "color": COLOR_ESTADO[estado],
        })

    return agregar_anchos(filas), total


def grafico_de_torta(filas):
    """Texto `conic-gradient(...)` para dibujar la torta solo con CSS."""
    total = sum(fila["total"] for fila in filas)

    if not total:
        return ""

    tramos = []
    acumulado = Decimal(0)

    for fila in filas:
        if not fila["total"]:
            continue

        inicio = acumulado
        acumulado += Decimal(fila["total"]) * 100 / total
        tramos.append(f"{fila['color']} {inicio:.2f}% {acumulado:.2f}%")

    return "conic-gradient(" + ", ".join(tramos) + ")"


def publicadores_con_mas_rechazos(publicaciones, limite=5):
    """Quiénes acumulan más publicaciones rechazadas o devueltas."""
    malas = Q(estado_revision__in=[
        Inmueble.EstadoRevision.RECHAZADA,
        Inmueble.EstadoRevision.DEVUELTA,
    ])

    filas = (
        publicaciones.values(
            "publicador_id",
            "publicador__first_name",
            "publicador__username",
        )
        .annotate(
            total=Count("id"),
            no_aprobadas=Count("id", filter=malas),
        )
        .filter(no_aprobadas__gt=0)
        .order_by("-no_aprobadas", "-total", "publicador__username")[:limite]
    )

    return [
        {
            "nombre": (
                fila["publicador__first_name"]
                or fila["publicador__username"]
                or "(Sin publicador)"
            ),
            "total": fila["total"],
            "no_aprobadas": fila["no_aprobadas"],
            "porcentaje": porcentaje(fila["no_aprobadas"], fila["total"]),
        }
        for fila in filas
    ]


# ---------------------------------------------------------------------------
# HU-014: estadísticas del publicador
# ---------------------------------------------------------------------------

def _contar_por_inmueble_java(modelo, java_ids):
    filas = (
        modelo.objects.filter(inmueble_id__in=java_ids)
        .values_list("inmueble_id")
        .annotate(total=Count("id"))
    )
    return dict(filas)


def interes_por_inmueble(java_ids):
    """
    Favoritos y solicitudes que recibió cada inmueble, leídos de las tablas de
    la aplicación Java (relacionadas por `java_id`).

    Devuelve None si esas tablas no están disponibles (por ejemplo, al
    desarrollar con SQLite en lugar de la base compartida con Java): así el
    reporte sigue funcionando y solo omite esas columnas.
    """
    java_ids = list(java_ids)

    if not java_ids:
        return {}

    try:
        with transaction.atomic():
            favoritos = _contar_por_inmueble_java(FavoritoJava, java_ids)
            solicitudes = _contar_por_inmueble_java(SolicitudJava, java_ids)
    except DatabaseError:
        return None

    return {
        java_id: {
            "favoritos": favoritos.get(java_id, 0),
            "solicitudes": solicitudes.get(java_id, 0),
        }
        for java_id in java_ids
    }
