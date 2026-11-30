"""Consumo de la API externa Nominatim (OpenStreetMap). No usa internet: simula las respuestas."""

import itertools
from decimal import Decimal
from io import StringIO
from unittest import mock

import requests
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from inmovision_java.models import InmuebleJava, UsuarioJava
from publications.models import Inmueble
from publications.roles import GRUPO_ADMINISTRADOR, GRUPO_PUBLICADOR

from . import geocodificacion as geo
from .geocodificacion import (
    OMITIDO, SIN_RESULTADO, UBICADO, ErrorGeocodificacion, LimiteDeUsoExcedido,
    buscar_coordenadas, construir_consulta, geocodificar_inmueble,
    geocodificar_lote, limpiar_direccion,
)
from .models import UbicacionInmueble

User = get_user_model()
GET = "mapa.geocodificacion.requests.get"
SLEEP = "mapa.geocodificacion.time.sleep"
CLAVE = "ClaveSegura#2026"
_ids = itertools.count(9000)


class Respuesta:
    """Respuesta falsa de Nominatim."""

    def __init__(self, estado=200, datos=None, json_invalido=False):
        self.status_code = estado
        self._datos = datos
        self._json_invalido = json_invalido

    def json(self):
        if self._json_invalido:
            raise ValueError("no es JSON")
        return self._datos


def hallazgo(lat="4.7110", lon="-74.0721"):
    return Respuesta(200, [{"lat": lat, "lon": lon, "display_name": "Bogotá"}])


def inmueble(**campos):
    n = next(_ids)
    datos = dict(
        java_id=n, titulo=f"Inmueble {n}", precio=Decimal("100000000"),
        direccion=f"Calle {n} # 5-10", ciudad="Bogotá",
        estado_revision=Inmueble.EstadoRevision.APROBADA,
    )
    datos.update(campos)
    return Inmueble.objects.create(**datos)


class BuscarCoordenadasTests(TestCase):

    def test_devuelve_latitud_y_longitud_como_numeros(self):
        with mock.patch(GET, return_value=hallazgo("4.7110", "-74.0721")):
            self.assertEqual(buscar_coordenadas("Calle 100 # 15-20", "Bogotá"), (4.711, -74.0721))

    def test_la_peticion_cumple_las_reglas_de_nominatim(self):
        with mock.patch(GET, return_value=hallazgo()) as llamada:
            buscar_coordenadas("Calle 100 # 15-20", "Bogotá")

        (url,), argumentos = llamada.call_args
        self.assertEqual(url, settings.NOMINATIM_URL)
        self.assertEqual(argumentos["params"]["q"], "Calle 100 15-20, Bogotá")
        self.assertEqual(argumentos["params"]["format"], "jsonv2")
        self.assertEqual(argumentos["params"]["limit"], 1)
        self.assertEqual(argumentos["params"]["countrycodes"], settings.NOMINATIM_PAIS)
        # Identifica la aplicación y no se queda esperando para siempre.
        self.assertEqual(argumentos["headers"]["User-Agent"], settings.NOMINATIM_USER_AGENT)
        self.assertEqual(argumentos["timeout"], settings.NOMINATIM_TIMEOUT)

    def test_sin_resultados_devuelve_none(self):
        with mock.patch(GET, return_value=Respuesta(200, [])):
            self.assertIsNone(buscar_coordenadas("Calle inventada 999", "Bogotá"))

    def test_sin_direccion_ni_ciudad_no_consulta_el_servicio(self):
        with mock.patch(GET) as llamada:
            self.assertIsNone(buscar_coordenadas("", ""))
            self.assertIsNone(buscar_coordenadas("  ", None))

        llamada.assert_not_called()

    def test_tiempo_agotado(self):
        with mock.patch(GET, side_effect=requests.Timeout()):
            with self.assertRaisesMessage(ErrorGeocodificacion, "tardó demasiado"):
                buscar_coordenadas("Calle 1", "Bogotá")

    def test_sin_conexion(self):
        with mock.patch(GET, side_effect=requests.ConnectionError()):
            with self.assertRaisesMessage(ErrorGeocodificacion, "No se pudo conectar"):
                buscar_coordenadas("Calle 1", "Bogotá")

    def test_error_del_servidor(self):
        with mock.patch(GET, return_value=Respuesta(503)):
            with self.assertRaisesMessage(ErrorGeocodificacion, "(503)"):
                buscar_coordenadas("Calle 1", "Bogotá")

    def test_limite_de_uso_tiene_su_propio_error(self):
        with mock.patch(GET, return_value=Respuesta(429)):
            with self.assertRaises(LimiteDeUsoExcedido):
                buscar_coordenadas("Calle 1", "Bogotá")

    def test_identificacion_rechazada(self):
        with mock.patch(GET, return_value=Respuesta(403)):
            with self.assertRaisesMessage(ErrorGeocodificacion, "NOMINATIM_USER_AGENT"):
                buscar_coordenadas("Calle 1", "Bogotá")

    def test_respuestas_mal_formadas(self):
        malas = (
            Respuesta(200, json_invalido=True),
            Respuesta(200, {"error": "x"}),
            Respuesta(200, [{"lat": "4.7"}]),
            Respuesta(200, [{"lat": "abc", "lon": "-74"}]),
            Respuesta(200, [{"lat": "200", "lon": "-74"}]),
            Respuesta(200, [{"lat": "4.7", "lon": "-500"}]),
        )

        for mala in malas:
            with mock.patch(GET, return_value=mala):
                with self.assertRaises(ErrorGeocodificacion):
                    buscar_coordenadas("Calle 1", "Bogotá")

    def test_limpia_las_direcciones_colombianas(self):
        self.assertEqual(limpiar_direccion("Calle 100 # 15-20"), "Calle 100 15-20")
        self.assertEqual(limpiar_direccion("Cra 7 No. 12-30"), "Cra 7 12-30")
        self.assertEqual(limpiar_direccion("Av 68 N° 24 - 10 "), "Av 68 24 - 10")
        self.assertEqual(construir_consulta("Calle 1", " Chía "), "Calle 1, Chía")
        self.assertEqual(construir_consulta("", "Chía"), "Chía")


class GeocodificarInmuebleTests(TestCase):

    def test_crea_la_ubicacion(self):
        casa = inmueble()

        with mock.patch(GET, return_value=hallazgo("4.5", "-74.1")):
            self.assertEqual(geocodificar_inmueble(casa), UBICADO)

        ubicacion = UbicacionInmueble.objects.get(inmueble=casa)
        self.assertEqual((ubicacion.latitud, ubicacion.longitud), (4.5, -74.1))

    def test_no_consulta_si_ya_tiene_ubicacion(self):
        casa = inmueble()
        UbicacionInmueble.objects.create(inmueble=casa, latitud=1.0, longitud=2.0)

        with mock.patch(GET) as llamada:
            self.assertEqual(geocodificar_inmueble(casa), OMITIDO)

        llamada.assert_not_called()
        self.assertEqual(UbicacionInmueble.objects.get(inmueble=casa).latitud, 1.0)

    def test_forzar_actualiza_la_ubicacion(self):
        casa = inmueble()
        UbicacionInmueble.objects.create(inmueble=casa, latitud=1.0, longitud=2.0)

        with mock.patch(GET, return_value=hallazgo("4.5", "-74.1")):
            self.assertEqual(geocodificar_inmueble(casa, forzar=True), UBICADO)

        self.assertEqual(UbicacionInmueble.objects.get(inmueble=casa).latitud, 4.5)
        self.assertEqual(UbicacionInmueble.objects.count(), 1)

    def test_sin_resultado_no_crea_nada(self):
        casa = inmueble()

        with mock.patch(GET, return_value=Respuesta(200, [])):
            self.assertEqual(geocodificar_inmueble(casa), SIN_RESULTADO)

        self.assertFalse(UbicacionInmueble.objects.exists())

    def test_si_el_servicio_falla_no_deja_basura(self):
        casa = inmueble()

        with mock.patch(GET, side_effect=requests.Timeout()):
            with self.assertRaises(ErrorGeocodificacion):
                geocodificar_inmueble(casa)

        self.assertFalse(UbicacionInmueble.objects.exists())


class GeocodificarLoteTests(TestCase):

    def test_un_fallo_no_detiene_a_los_demas(self):
        ok, sin, falla, ok2 = inmueble(), inmueble(), inmueble(), inmueble()
        respuestas = [hallazgo("4.1", "-74.1"), Respuesta(200, []), requests.Timeout(), hallazgo("4.2", "-74.2")]

        with mock.patch(GET, side_effect=respuestas), mock.patch(SLEEP):
            resultado = geocodificar_lote([ok, sin, falla, ok2])

        self.assertEqual([i.pk for i in resultado.ubicados], [ok.pk, ok2.pk])
        self.assertEqual([i.pk for i in resultado.sin_resultado], [sin.pk])
        self.assertEqual([i.pk for i, _ in resultado.errores], [falla.pk])
        self.assertIn("tardó", resultado.errores[0][1])
        self.assertEqual(UbicacionInmueble.objects.count(), 2)

    def test_se_detiene_si_el_servicio_pide_bajar_el_ritmo(self):
        primero, segundo, tercero = inmueble(), inmueble(), inmueble()

        with mock.patch(GET, side_effect=[hallazgo(), Respuesta(429), hallazgo()]) as llamada, mock.patch(SLEEP):
            resultado = geocodificar_lote([primero, segundo, tercero])

        self.assertEqual(llamada.call_count, 2)  # no insiste con el tercero
        self.assertEqual(len(resultado.ubicados), 1)
        self.assertIn("límite de uso", resultado.interrumpido)
        self.assertFalse(UbicacionInmueble.objects.filter(inmueble=tercero).exists())

    def test_espera_entre_consultas_para_cumplir_una_por_segundo(self):
        lote = [inmueble(), inmueble(), inmueble()]

        with mock.patch(GET, return_value=hallazgo()), mock.patch(SLEEP) as dormir:
            geocodificar_lote(lote, pausa=1.1)

        # 3 consultas -> 2 esperas (no se espera antes de la primera).
        self.assertEqual(dormir.call_count, 2)
        dormir.assert_called_with(1.1)

    def test_las_direcciones_repetidas_se_consultan_una_sola_vez(self):
        # Típico de una carga masiva: varios inmuebles en el mismo edificio.
        lote = [inmueble(direccion="Calle 10 # 5-5", ciudad="Chía") for _ in range(3)]

        with mock.patch(GET, return_value=hallazgo("4.8", "-74.0")) as llamada, mock.patch(SLEEP) as dormir:
            resultado = geocodificar_lote(lote, pausa=1.1)

        self.assertEqual(llamada.call_count, 1)
        dormir.assert_not_called()
        self.assertEqual(len(resultado.ubicados), 3)
        self.assertEqual(UbicacionInmueble.objects.count(), 3)

    def test_omite_los_que_ya_tienen_ubicacion(self):
        ya, nuevo = inmueble(), inmueble()
        UbicacionInmueble.objects.create(inmueble=ya, latitud=1.0, longitud=1.0)

        with mock.patch(GET, return_value=hallazgo()) as llamada, mock.patch(SLEEP):
            resultado = geocodificar_lote([ya, nuevo])

        self.assertEqual(llamada.call_count, 1)
        self.assertEqual([i.pk for i in resultado.omitidos], [ya.pk])

    def test_simular_no_guarda(self):
        with mock.patch(GET, return_value=hallazgo()), mock.patch(SLEEP):
            resultado = geocodificar_lote([inmueble()], guardar=False)

        self.assertEqual(len(resultado.ubicados), 1)
        self.assertFalse(UbicacionInmueble.objects.exists())


@override_settings(NOMINATIM_PAUSA=0)
class ComandoGeocodificarTests(TestCase):

    def ejecutar(self, *argumentos):
        salida = StringIO()
        call_command("geocodificar_inmuebles", *argumentos, stdout=salida)
        return salida.getvalue()

    def test_por_defecto_ubica_solo_los_aprobados_sin_ubicacion(self):
        aprobado = inmueble()
        con_ubicacion = inmueble()
        UbicacionInmueble.objects.create(inmueble=con_ubicacion, latitud=1.0, longitud=1.0)
        pendiente = inmueble(estado_revision=Inmueble.EstadoRevision.PENDIENTE)

        with mock.patch(GET, return_value=hallazgo()) as llamada:
            texto = self.ejecutar()

        self.assertEqual(llamada.call_count, 1)
        self.assertTrue(UbicacionInmueble.objects.filter(inmueble=aprobado).exists())
        self.assertFalse(UbicacionInmueble.objects.filter(inmueble=pendiente).exists())
        self.assertIn("Ubicados: 1", texto)
        self.assertIn("OpenStreetMap", texto)

    def test_todos_incluye_los_no_aprobados(self):
        inmueble()
        inmueble(estado_revision=Inmueble.EstadoRevision.PENDIENTE)

        with mock.patch(GET, return_value=hallazgo()):
            texto = self.ejecutar("--todos")

        self.assertIn("Ubicados: 2", texto)

    def test_forzar_vuelve_a_consultar(self):
        casa = inmueble()
        UbicacionInmueble.objects.create(inmueble=casa, latitud=1.0, longitud=1.0)

        with mock.patch(GET, return_value=hallazgo("4.5", "-74.1")):
            self.ejecutar("--forzar")

        self.assertEqual(UbicacionInmueble.objects.get(inmueble=casa).latitud, 4.5)

    def test_limite(self):
        for _ in range(3):
            inmueble()

        with mock.patch(GET, return_value=hallazgo()) as llamada:
            self.ejecutar("--limite", "2")

        self.assertEqual(llamada.call_count, 2)
        self.assertEqual(UbicacionInmueble.objects.count(), 2)

    def test_simular_no_guarda(self):
        inmueble()

        with mock.patch(GET, return_value=hallazgo()):
            texto = self.ejecutar("--simular")

        self.assertIn("Se ubicarían: 1", texto)
        self.assertFalse(UbicacionInmueble.objects.exists())

    def test_sin_pendientes_no_consulta_el_servicio(self):
        with mock.patch(GET) as llamada:
            texto = self.ejecutar()

        llamada.assert_not_called()
        self.assertIn("No hay inmuebles por ubicar", texto)

    def test_informa_los_que_no_encontro_y_los_errores(self):
        sin = inmueble(titulo="Sin dirección real")
        falla = inmueble(titulo="Se cayó el servicio")

        with mock.patch(GET, side_effect=[Respuesta(200, []), requests.ConnectionError()]):
            texto = self.ejecutar()

        self.assertIn("Sin resultado", texto)
        self.assertIn("Sin dirección real", texto)
        self.assertIn("Con error: 1", texto)
        self.assertIn("No se pudo conectar", texto)

    def test_informa_cuando_se_detiene_por_el_limite_de_uso(self):
        inmueble(), inmueble()

        with mock.patch(GET, return_value=Respuesta(429)):
            texto = self.ejecutar()

        self.assertIn("Proceso detenido", texto)


@override_settings(NOMINATIM_PAUSA=0)
class AccionDelPanelTests(TestCase):

    def setUp(self):
        self.admin = User.objects.create_user("admin@demo.com", "admin@demo.com", CLAVE, is_staff=True)
        self.admin.groups.add(Group.objects.get(name=GRUPO_ADMINISTRADOR))
        self.url = "/admin/publications/inmueble/"

    def ejecutar(self, seleccion, usuario=None):
        self.client.force_login(usuario or self.admin)
        return self.client.post(
            self.url,
            {"action": "ubicar_en_el_mapa", "_selected_action": [i.pk for i in seleccion]},
            follow=True,
        )

    def test_el_administrador_ubica_inmuebles_desde_el_panel(self):
        a, b = inmueble(), inmueble()

        with mock.patch(GET, return_value=hallazgo("4.5", "-74.1")):
            respuesta = self.ejecutar([a, b])

        self.assertContains(respuesta, "2 inmueble(s) ubicado(s) en el mapa")
        self.assertEqual(UbicacionInmueble.objects.count(), 2)

    def test_avisa_los_que_no_se_encontraron(self):
        casa = inmueble(titulo="Casa fantasma")

        with mock.patch(GET, return_value=Respuesta(200, [])):
            respuesta = self.ejecutar([casa])

        self.assertContains(respuesta, "No se encontró la dirección de: Casa fantasma")
        self.assertFalse(UbicacionInmueble.objects.exists())

    def test_muestra_el_error_del_servicio(self):
        with mock.patch(GET, side_effect=requests.Timeout()):
            respuesta = self.ejecutar([inmueble()])

        self.assertContains(respuesta, "tardó demasiado")

    def test_limita_cuantos_se_pueden_ubicar_a_la_vez(self):
        muchos = [inmueble() for _ in range(26)]

        with mock.patch(GET) as llamada:
            respuesta = self.ejecutar(muchos)

        llamada.assert_not_called()
        self.assertContains(respuesta, "Selecciona máximo 25")
        self.assertContains(respuesta, "geocodificar_inmuebles")

    def test_un_publicador_no_puede_usar_la_accion(self):
        publicador = User.objects.create_user("pablo@demo.com", "pablo@demo.com", CLAVE, is_staff=True)
        publicador.groups.add(Group.objects.get(name=GRUPO_PUBLICADOR))

        with mock.patch(GET) as llamada:
            self.ejecutar([inmueble()], usuario=publicador)

        llamada.assert_not_called()
        self.assertFalse(UbicacionInmueble.objects.exists())


class CriteriosDelMapaTests(TestCase):
    """Criterios de aceptación de «Ver los inmuebles en un mapa» (HU-010 y HU-011)."""

    def preparar(self, estado_django, estado_java="APROBADA"):
        ahora = timezone.now()
        UsuarioJava.objects.bulk_create([UsuarioJava(
            id=1, nombre="Ana", apellido="X", email="ana@x.com", password="x",
            rol="PUBLICADOR", fecha_registro=ahora, activo=True)])
        casa = inmueble(estado_revision=estado_django)
        InmuebleJava.objects.bulk_create([InmuebleJava(
            id=casa.java_id, titulo=casa.titulo, precio=casa.precio, direccion=casa.direccion,
            ciudad="Bogotá", tipo="CASA", operacion="VENTA", estado="DISPONIBLE",
            estado_publicacion=estado_java, fecha_publicacion=ahora,
            propietario=UsuarioJava.objects.get(pk=1))])
        UbicacionInmueble.objects.create(inmueble=casa, latitud=4.7, longitud=-74.0)
        return casa

    def test_solo_las_publicaciones_aprobadas_aparecen_en_el_mapa(self):
        casos = {"APROBADA": 1, "PENDIENTE": 0, "RECHAZADA": 0, "DEVUELTA": 0}

        for estado, esperados in casos.items():
            with self.subTest(estado=estado):
                Inmueble.objects.all().delete()
                InmuebleJava.objects.all().delete()
                UsuarioJava.objects.all().delete()
                self.preparar(estado, estado_java=estado)

                datos = self.client.get("/mapa/api/inmuebles/").json()

                self.assertEqual(len(datos["inmuebles"]), esperados)

    def test_abrir_el_mapa_no_consulta_el_servicio_de_geocodificacion(self):
        # Las coordenadas se guardan una vez: ver el mapa nunca llama a Nominatim.
        self.preparar("APROBADA")

        with mock.patch(GET) as llamada:
            self.client.get("/mapa/")
            self.client.get("/mapa/api/inmuebles/")
            self.client.get("/mapa/api/inmuebles/?tipo=CASA&operacion=VENTA")

        llamada.assert_not_called()

    def test_el_mapa_explica_que_pasa_si_falla_el_servicio_de_mapas(self):
        # El comportamiento del navegador vive en el JavaScript: se comprueba que
        # existan los avisos para el mapa de fondo y para las librerías de Leaflet.
        from django.contrib.staticfiles import finders

        with open(finders.find("mapa/js/mapa.js"), encoding="utf-8") as archivo:
            js = archivo.read()

        self.assertIn("tileerror", js)
        self.assertIn('typeof L === "undefined"', js)
        self.assertIn("No se pudo cargar el mapa", js)


class MapaConGeocodificacionTests(TestCase):
    """De punta a punta: la dirección termina siendo un marcador en el mapa."""

    def test_el_inmueble_aparece_en_el_mapa_despues_de_ubicarlo(self):
        ahora = timezone.now()
        UsuarioJava.objects.bulk_create([UsuarioJava(
            id=1, nombre="Ana", apellido="X", email="ana@x.com", password="x",
            rol="PUBLICADOR", fecha_registro=ahora, activo=True)])
        casa = inmueble(titulo="Casa del mapa")
        InmuebleJava.objects.bulk_create([InmuebleJava(
            id=casa.java_id, titulo=casa.titulo, precio=casa.precio, direccion=casa.direccion,
            ciudad="Bogotá", tipo="CASA", operacion="VENTA", estado="DISPONIBLE",
            estado_publicacion="APROBADA", fecha_publicacion=ahora,
            propietario=UsuarioJava.objects.get(pk=1))])

        antes = self.client.get("/mapa/api/inmuebles/").json()
        self.assertEqual(antes["inmuebles"], [])
        self.assertEqual(antes["sin_ubicacion"], 1)

        with mock.patch(GET, return_value=hallazgo("4.7110", "-74.0721")):
            call_command("geocodificar_inmuebles", stdout=StringIO())

        despues = self.client.get("/mapa/api/inmuebles/").json()
        self.assertEqual(despues["sin_ubicacion"], 0)
        self.assertEqual(len(despues["inmuebles"]), 1)
        self.assertEqual(despues["inmuebles"][0]["lat"], 4.711)
        self.assertEqual(despues["inmuebles"][0]["lng"], -74.0721)
