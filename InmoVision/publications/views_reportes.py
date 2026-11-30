"""Vistas de los reportes (HU-012, HU-013 y HU-014)."""

import csv
from decimal import Decimal

from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone

from .decorators import rol_requerido
from .forms import FiltroInmueblesForm, FiltroPublicacionesForm
from .models import Inmueble
from .reportes import (
    COLOR_ESTADO,
    agrupar,
    agregar_anchos,
    conteo_por_estado,
    estadisticas_inmuebles,
    etiquetas_de,
    filtrar_inmuebles,
    filtrar_publicaciones,
    grafico_de_torta,
    interes_por_inmueble,
    publicadores_con_mas_rechazos,
    redondear,
    resumen_precios,
)
from .roles import ROL_ADMINISTRADOR, ROL_PUBLICADOR
from .sincronizacion import sincronizar_sin_errores

FILAS_POR_PAGINA = 15


# ---------------------------------------------------------------------------
# HU-012: reporte de inmuebles
# ---------------------------------------------------------------------------

def _texto_seguro_para_excel(valor):
    """
    Evita la "inyección de fórmulas": una celda que empieza con = + - @
    se ejecutaría como fórmula al abrir el CSV en Excel.
    """
    texto = "" if valor is None else str(valor)

    if texto[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + texto

    return texto


def _numero(valor):
    """Número sin decimales sobrantes: 320000000.00 -> 320000000."""
    if valor is None:
        return ""

    valor = Decimal(valor)
    return int(valor) if valor == valor.to_integral_value() else valor


def exportar_inmuebles_csv(inmuebles):
    """CSV con los mismos inmuebles (y filtros) que muestra la tabla."""
    respuesta = HttpResponse(content_type="text/csv; charset=utf-8")
    respuesta["Content-Disposition"] = (
        'attachment; filename="reporte_inmuebles_'
        f'{timezone.localdate():%Y%m%d}.csv"'
    )

    # BOM para que Excel respete las tildes; ";" es el separador que Excel
    # usa con la configuración regional de Colombia.
    respuesta.write("\ufeff")
    escritor = csv.writer(respuesta, delimiter=";")
    escritor.writerow([
        "ID", "ID Java", "Título", "Tipo", "Modalidad", "Ubicación",
        "Dirección", "Precio", "Área (m²)", "Habitaciones", "Baños",
        "Estado comercial", "Estado de publicación", "Publicador",
    ])

    for inmueble in inmuebles.select_related("publicador").order_by("id"):
        publicador = inmueble.publicador
        escritor.writerow([
            _texto_seguro_para_excel(valor) for valor in (
                inmueble.pk,
                inmueble.java_id,
                inmueble.titulo,
                inmueble.get_tipo_display(),
                inmueble.get_operacion_display(),
                inmueble.ciudad,
                inmueble.direccion,
                _numero(inmueble.precio),
                inmueble.area if inmueble.area is not None else "",
                inmueble.habitaciones if inmueble.habitaciones is not None else "",
                inmueble.banos if inmueble.banos is not None else "",
                inmueble.get_estado_comercial_display(),
                inmueble.get_estado_revision_display(),
                (publicador.first_name or publicador.username) if publicador else "",
            )
        ])

    return respuesta


@rol_requerido(ROL_ADMINISTRADOR)
def reporte_inmuebles(request):
    sincronizar_sin_errores()  # trae lo nuevo de Spring: cifras al día
    consulta = request.GET.copy()

    # Por defecto el reporte muestra lo que se está ofreciendo (aprobadas).
    # Elegir "Todos" envía el campo vacío y entonces no se filtra por estado.
    if "estado_revision" not in consulta:
        consulta["estado_revision"] = Inmueble.EstadoRevision.APROBADA

    form = FiltroInmueblesForm(consulta)
    contexto = {"form": form, "seccion": "inmuebles"}

    if form.is_valid():
        inmuebles = filtrar_inmuebles(form.cleaned_data)

        if request.GET.get("exportar") == "csv":
            return exportar_inmuebles_csv(inmuebles)

        estadisticas = estadisticas_inmuebles(inmuebles)
        contexto["estadisticas"] = estadisticas
        contexto["hay_resultados"] = estadisticas["resumen"]["total"] > 0

        if contexto["hay_resultados"]:
            paginador = Paginator(
                inmuebles.select_related("publicador").order_by(
                    "-fecha_recepcion", "id"
                ),
                FILAS_POR_PAGINA,
            )
            contexto["pagina"] = paginador.get_page(request.GET.get("page"))

            # Los enlaces de paginación y de exportar conservan los filtros.
            consulta.pop("page", None)
            consulta.pop("exportar", None)
            contexto["consulta"] = consulta.urlencode()

    return render(request, "publications/reporte_inmuebles.html", contexto)


# ---------------------------------------------------------------------------
# HU-013: publicaciones por estado de revisión
# ---------------------------------------------------------------------------

@rol_requerido(ROL_ADMINISTRADOR)
def reporte_publicaciones(request):
    sincronizar_sin_errores()  # trae lo nuevo de Spring: cifras al día
    form = FiltroPublicacionesForm(request.GET)
    contexto = {"form": form, "seccion": "publicaciones"}

    if form.is_valid():
        publicaciones = filtrar_publicaciones(
            desde=form.cleaned_data["fecha_desde"],
            hasta=form.cleaned_data["fecha_hasta"],
            publicador=form.cleaned_data["publicador"],
        )
        estados, total = conteo_por_estado(publicaciones)

        contexto.update({
            "estados": estados,
            "total": total,
            "hay_resultados": total > 0,
            "torta": grafico_de_torta(estados),
            "ranking": publicadores_con_mas_rechazos(publicaciones),
            "pendientes": next(
                e["total"] for e in estados
                if e["codigo"] == Inmueble.EstadoRevision.PENDIENTE
            ),
            # Acceso directo a la bandeja de revisión del panel de Django.
            "url_revisar": (
                reverse("admin:publications_inmueble_changelist")
                + "?estado_revision__exact=PENDIENTE"
            ),
        })

    return render(request, "publications/reporte_publicaciones.html", contexto)


# ---------------------------------------------------------------------------
# HU-014: estadísticas del publicador
# ---------------------------------------------------------------------------

@rol_requerido(ROL_PUBLICADOR)
def mis_estadisticas(request):
    sincronizar_sin_errores()  # trae lo nuevo de Spring: cifras al día
    # Solo las propiedades del publicador que tiene la sesión abierta.
    propias = Inmueble.objects.filter(publicador=request.user)

    estados, total = conteo_por_estado(propias)
    resumen = resumen_precios(propias)

    contexto = {
        "total": total,
        "hay_inmuebles": total > 0,
        "resumen": resumen,
        "estados": estados,
        "por_tipo": agrupar(propias, "tipo", etiquetas_de(Inmueble.TipoInmueble)),
        "aprobadas": next(
            e["total"] for e in estados
            if e["codigo"] == Inmueble.EstadoRevision.APROBADA
        ),
        "pendientes": next(
            e["total"] for e in estados
            if e["codigo"] == Inmueble.EstadoRevision.PENDIENTE
        ),
    }

    inmuebles = list(propias.order_by("-fecha_recepcion", "id"))
    interes = interes_por_inmueble(i.java_id for i in inmuebles)
    contexto["interes_disponible"] = interes is not None

    if interes is not None:
        for inmueble in inmuebles:
            datos = interes[inmueble.java_id]
            inmueble.favoritos = datos["favoritos"]
            inmueble.solicitudes = datos["solicitudes"]
            inmueble.interes = inmueble.favoritos + inmueble.solicitudes

        # Primero los que más interés generan.
        inmuebles.sort(key=lambda i: i.interes, reverse=True)

        contexto["total_favoritos"] = sum(i.favoritos for i in inmuebles)
        contexto["total_solicitudes"] = sum(i.solicitudes for i in inmuebles)

    contexto["inmuebles"] = inmuebles

    return render(request, "publications/mis_estadisticas.html", contexto)
