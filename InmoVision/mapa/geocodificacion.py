"""
Consumo de un servicio externo: la API de geocodificación Nominatim de
OpenStreetMap (https://nominatim.org/release-docs/latest/api/Search/).

Convierte la dirección de un inmueble en coordenadas (latitud y longitud) para
que aparezca en el mapa, en lugar de escribirlas a mano.

Reglas de uso de Nominatim que se respetan aquí
(https://operations.osmfoundation.org/policies/nominatim/):
"""

import re
import time
from dataclasses import dataclass, field

import requests
from django.conf import settings

from .models import UbicacionInmueble


class ErrorGeocodificacion(Exception):
    """El servicio no respondió bien. El mensaje se puede mostrar al usuario."""


class LimiteDeUsoExcedido(ErrorGeocodificacion):
    """Nominatim pidió reducir el ritmo de consultas (HTTP 429)."""


def limpiar_direccion(direccion):
    """
    Deja la dirección en una forma que Nominatim entiende mejor:
    "Calle 100 # 15-20" / "Cra 7 No. 12-30" -> "Calle 100 15-20" / "Cra 7 12-30".
    """
    texto = re.sub(r"(?i)\b(?:no\.?|n[°º])\s*(?=\d)", " ", direccion or "")
    texto = texto.replace("#", " ")
    return re.sub(r"\s+", " ", texto).strip(" ,")


def construir_consulta(direccion, ciudad):
    partes = [limpiar_direccion(direccion), (ciudad or "").strip()]
    return ", ".join(parte for parte in partes if parte)


def buscar_coordenadas(direccion, ciudad):
    """
    Consulta Nominatim y devuelve (latitud, longitud), o None si no encontró
    la dirección. Lanza ErrorGeocodificacion si el servicio falla.
    """
    consulta = construir_consulta(direccion, ciudad)

    if not consulta:
        return None

    try:
        respuesta = requests.get(
            settings.NOMINATIM_URL,
            params={
                "q": consulta,
                "format": "jsonv2",
                "limit": 1,
                "countrycodes": settings.NOMINATIM_PAIS,
                "accept-language": "es",
            },
            headers={
                "User-Agent": settings.NOMINATIM_USER_AGENT,
                "Accept": "application/json",
            },
            timeout=settings.NOMINATIM_TIMEOUT,
        )
    except requests.Timeout:
        raise ErrorGeocodificacion(
            "El servicio de mapas tardó demasiado en responder."
        )
    except requests.RequestException:
        raise ErrorGeocodificacion(
            "No se pudo conectar con el servicio de mapas."
        )

    if respuesta.status_code == 429:
        raise LimiteDeUsoExcedido(
            "El servicio de mapas pidió bajar el ritmo de consultas (límite de uso). "
            "Espera unos minutos e inténtalo de nuevo."
        )

    if respuesta.status_code == 403:
        raise ErrorGeocodificacion(
            "El servicio de mapas rechazó la consulta. Revisa NOMINATIM_USER_AGENT: "
            "debe identificar la aplicación (ver .env.example)."
        )

    if respuesta.status_code >= 400:
        raise ErrorGeocodificacion(
            f"El servicio de mapas respondió con un error ({respuesta.status_code})."
        )

    try:
        resultados = respuesta.json()
    except ValueError:
        raise ErrorGeocodificacion("El servicio de mapas envió una respuesta no válida.")

    if not isinstance(resultados, list):
        raise ErrorGeocodificacion("El servicio de mapas envió una respuesta inesperada.")

    if not resultados:
        return None

    try:
        latitud = float(resultados[0]["lat"])
        longitud = float(resultados[0]["lon"])
    except (KeyError, TypeError, ValueError):
        raise ErrorGeocodificacion("El servicio de mapas envió una respuesta inesperada.")

    if not (-90 <= latitud <= 90 and -180 <= longitud <= 180):
        raise ErrorGeocodificacion("El servicio de mapas envió coordenadas fuera de rango.")

    return latitud, longitud


# ---------------------------------------------------------------------------
# Guardar la ubicación de uno o de muchos inmuebles
# ---------------------------------------------------------------------------

UBICADO = "ubicado"
OMITIDO = "omitido"
SIN_RESULTADO = "sin_resultado"


def _guardar(inmueble, coordenadas):
    latitud, longitud = coordenadas
    UbicacionInmueble.objects.update_or_create(
        inmueble=inmueble,
        defaults={"latitud": latitud, "longitud": longitud},
    )


def geocodificar_inmueble(inmueble, forzar=False):
    """
    Ubica un inmueble por su dirección. Devuelve UBICADO, OMITIDO (ya tenía
    ubicación y no se pidió forzar) o SIN_RESULTADO. Si el servicio falla,
    lanza ErrorGeocodificacion.
    """
    if not forzar and UbicacionInmueble.objects.filter(inmueble=inmueble).exists():
        return OMITIDO

    coordenadas = buscar_coordenadas(inmueble.direccion, inmueble.ciudad)

    if coordenadas is None:
        return SIN_RESULTADO

    _guardar(inmueble, coordenadas)
    return UBICADO


@dataclass
class ResultadoLote:
    ubicados: list = field(default_factory=list)
    omitidos: list = field(default_factory=list)
    sin_resultado: list = field(default_factory=list)
    errores: list = field(default_factory=list)  # (inmueble, mensaje)
    interrumpido: str = ""  # motivo, si el lote se detuvo antes de terminar


def geocodificar_lote(inmuebles, forzar=False, guardar=True, pausa=None):
    """
    Ubica varios inmuebles respetando las reglas de Nominatim: una consulta
    por segundo, una sola consulta por dirección repetida, y se detiene si el
    servicio indica que se superó el límite. Un fallo en un inmueble no
    impide procesar los demás.
    """
    pausa = settings.NOMINATIM_PAUSA if pausa is None else pausa
    resultado = ResultadoLote()
    ya_consultadas = {}
    hubo_consulta = False

    for inmueble in inmuebles:
        if not forzar and UbicacionInmueble.objects.filter(inmueble=inmueble).exists():
            resultado.omitidos.append(inmueble)
            continue

        clave = construir_consulta(inmueble.direccion, inmueble.ciudad)

        try:
            if clave in ya_consultadas:
                coordenadas = ya_consultadas[clave]
            else:
                if hubo_consulta and pausa:
                    time.sleep(pausa)  # máximo una consulta por segundo

                hubo_consulta = True
                coordenadas = buscar_coordenadas(inmueble.direccion, inmueble.ciudad)
                ya_consultadas[clave] = coordenadas
        except LimiteDeUsoExcedido as error:
            resultado.interrumpido = str(error)
            break
        except ErrorGeocodificacion as error:
            resultado.errores.append((inmueble, str(error)))
            continue

        if coordenadas is None:
            resultado.sin_resultado.append(inmueble)
            continue

        if guardar:
            _guardar(inmueble, coordenadas)

        resultado.ubicados.append(inmueble)

    return resultado
