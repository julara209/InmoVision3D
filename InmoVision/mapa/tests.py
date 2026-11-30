from io import StringIO
from unittest import mock

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import DatabaseError, connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from inmovision_java.models import ImagenInmuebleJava, InmuebleJava, Plano2DJava
from publications.models import Inmueble
from publications.sincronizacion import importar_desde_java
from publications.tests_integracion import entrar, inmueble_java, usuario_java

from .models import UbicacionInmueble

API = "/mapa/api/inmuebles/"


def ubicar(java, lat=4.711, lng=-74.0721, aprobar=True):
    """Importa el inmueble de Java a Django, lo aprueba y le pone coordenadas."""
    importar_desde_java()
    copia = Inmueble.objects.get(java_id=java.pk)
    if aprobar:
        copia.estado_revision = Inmueble.EstadoRevision.APROBADA
        copia.save()
    UbicacionInmueble.objects.create(inmueble=copia, latitud=lat, longitud=lng)
    return copia


class ApiDelMapaTests(TestCase):

    def setUp(self):
        self.ana = usuario_java("ana@inmo.com", "PUBLICADOR")

    def ids(self, **parametros):
        respuesta = self.client.get(API, parametros)
        self.assertEqual(respuesta.status_code, 200)
        return {i["titulo"] for i in respuesta.json()["inmuebles"]}

    def test_muestra_lo_aprobado_disponible_y_ubicado(self):
        ubicar(inmueble_java(self.ana, "Visible", estado_publicacion="APROBADA"))

        self.assertEqual(self.ids(), {"Visible"})

    def test_no_muestra_lo_pendiente_aunque_tenga_ubicacion(self):
        ubicar(inmueble_java(self.ana, "Pendiente"), aprobar=False)

        self.assertEqual(self.ids(), set())

    def test_la_decision_de_java_manda_si_las_dos_copias_no_coinciden(self):
        java = inmueble_java(self.ana, "Desfasada", estado_publicacion="APROBADA")
        ubicar(java)
        InmuebleJava.objects.filter(pk=java.pk).update(estado_publicacion="PENDIENTE")

        self.assertEqual(self.ids(), set())

    def test_no_muestra_lo_que_no_esta_disponible(self):
        ubicar(inmueble_java(self.ana, "Vendida", estado_publicacion="APROBADA", estado="VENDIDO"))

        self.assertEqual(self.ids(), set())

    def test_cuenta_los_aprobados_que_aun_no_tienen_ubicacion(self):
        inmueble_java(self.ana, "Sin ubicar", estado_publicacion="APROBADA")

        datos = self.client.get(API).json()

        self.assertEqual(datos["inmuebles"], [])
        self.assertEqual(datos["sin_ubicacion"], 1)

    def test_filtra_por_tipo_y_operacion_e_ignora_valores_invalidos(self):
        ubicar(inmueble_java(self.ana, "Casa venta", estado_publicacion="APROBADA"))
        ubicar(inmueble_java(self.ana, "Apto arriendo", estado_publicacion="APROBADA",
                             tipo="APARTAMENTO", operacion="ARRIENDO"))

        self.assertEqual(self.ids(tipo="CASA"), {"Casa venta"})
        self.assertEqual(self.ids(operacion="arriendo"), {"Apto arriendo"})
        self.assertEqual(self.ids(tipo="DROP TABLE"), {"Casa venta", "Apto arriendo"})

    def test_ficha_con_coordenadas_enlaces_a_spring_y_foto_principal(self):
        java = inmueble_java(self.ana, "Con todo", estado_publicacion="APROBADA", habitaciones=3)
        ImagenInmuebleJava.objects.bulk_create([
            ImagenInmuebleJava(inmueble=java, url="/uploads/inmuebles/a.jpg", principal=False),
            ImagenInmuebleJava(inmueble=java, url="/uploads/inmuebles/b.jpg", principal=True),
        ])
        Plano2DJava.objects.bulk_create([
            Plano2DJava(inmueble=java, nombre="P1", url="/uploads/planos/p.png",
                        numero_piso=1, datos_3d='{"muros": []}'),
        ])
        ubicar(java, lat=6.2442, lng=-75.5812)

        ficha = self.client.get(API).json()["inmuebles"][0]

        self.assertEqual((ficha["lat"], ficha["lng"]), (6.2442, -75.5812))
        self.assertEqual(ficha["url"], f"http://localhost:8080/inmuebles/{java.pk}")
        self.assertEqual(ficha["url_3d"], f"http://localhost:8080/planos/visor3d/{java.pk}")
        self.assertEqual(ficha["imagen"], "http://localhost:8080/uploads/inmuebles/b.jpg")
        self.assertEqual(ficha["plano_2d_url"], "http://localhost:8080/uploads/planos/p.png")
        self.assertTrue(ficha["tiene_3d"])
        self.assertEqual(ficha["habitaciones"], 3)

    def test_sin_plano_ni_foto_no_hay_enlaces_rotos(self):
        ubicar(inmueble_java(self.ana, "Pelada", estado_publicacion="APROBADA"))

        ficha = self.client.get(API).json()["inmuebles"][0]

        self.assertEqual(ficha["plano_2d_url"], "")
        self.assertFalse(ficha["tiene_3d"])
        self.assertEqual(ficha["imagen"], "http://localhost:8080/img/logo.png")

    def test_plano_sin_modelo_3d_no_ofrece_recorrido(self):
        java = inmueble_java(self.ana, "Solo 2D", estado_publicacion="APROBADA")
        Plano2DJava.objects.bulk_create([
            Plano2DJava(inmueble=java, nombre="P1", url="/uploads/planos/p.png", datos_3d=""),
        ])
        ubicar(java)

        ficha = self.client.get(API).json()["inmuebles"][0]

        self.assertTrue(ficha["plano_2d_url"])
        self.assertFalse(ficha["tiene_3d"])

    def test_si_falla_la_base_de_datos_responde_503(self):
        with mock.patch("mapa.views.UbicacionInmueble.objects") as falso:
            falso.select_related.side_effect = DatabaseError("sin conexión")
            respuesta = self.client.get(API)

        self.assertEqual(respuesta.status_code, 503)


class PaginaDelMapaTests(TestCase):

    def test_la_pagina_carga_y_apunta_a_la_api(self):
        respuesta = self.client.get(reverse("mapa"))

        self.assertContains(respuesta, 'data-api="/mapa/api/inmuebles/"')
        self.assertContains(respuesta, "mapa/js/mapa.js")
        self.assertContains(respuesta, "http://localhost:8080/inmuebles")

    def test_se_puede_incrustar_en_el_iframe_de_spring(self):
        respuesta = self.client.get(reverse("mapa"), {"embed": "1"})

        self.assertNotIn("X-Frame-Options", respuesta.headers)
        self.assertNotContains(respuesta, 'class="barra"')

    def test_por_defecto_el_mapa_es_publico(self):
        self.assertEqual(self.client.get(reverse("mapa")).status_code, 200)
        self.assertEqual(self.client.get(API).status_code, 200)

    @override_settings(MAPA_REQUIERE_LOGIN=True)
    def test_con_login_obligatorio_el_anonimo_va_al_login(self):
        for url in (reverse("mapa"), API):
            respuesta = self.client.get(url)
            self.assertEqual(respuesta.status_code, 302)
            self.assertIn("/publicaciones/login/", respuesta["Location"])

    @override_settings(MAPA_REQUIERE_LOGIN=True)
    def test_con_login_obligatorio_entra_cualquier_rol_con_su_cuenta_de_spring(self):
        usuario_java("cli@inmo.com", "CLIENTE")
        entrar(self.client, "cli@inmo.com")

        self.assertEqual(self.client.get(reverse("mapa")).status_code, 200)
        self.assertEqual(self.client.get(API).status_code, 200)


class UbicacionTests(TestCase):

    def test_valida_los_rangos_de_latitud_y_longitud(self):
        for lat, lng in ((91, 0), (-91, 0), (0, 181), (0, -181)):
            with self.assertRaises(ValidationError):
                UbicacionInmueble(latitud=lat, longitud=lng).clean()
        UbicacionInmueble(latitud=4.7, longitud=-74.0).clean()

    def test_el_admin_edita_la_ubicacion_en_la_misma_pantalla_de_revision(self):
        usuario_java("admin@inmo.com", "ADMIN")
        java = inmueble_java(usuario_java("ana@inmo.com", "PUBLICADOR"), "Para ubicar")
        importar_desde_java()
        entrar(self.client, "admin@inmo.com")

        respuesta = self.client.get(
            f"/admin/publications/inmueble/{Inmueble.objects.get(java_id=java.pk).pk}/change/"
        )

        self.assertContains(respuesta, "Ubicación en el mapa")
        self.assertContains(respuesta, "ubicacion-0-latitud")


class ImportarUbicacionesAntiguasTests(TestCase):
    """Rescata las coordenadas del módulo Django anterior (tabla core_ubicacioninmueble)."""

    def test_sin_tabla_antigua_no_hace_nada(self):
        salida = StringIO()

        call_command("importar_ubicaciones_core", stdout=salida)

        self.assertIn("no hay nada que importar", salida.getvalue())


class ImportarUbicacionesAntiguasConTablaTests(TransactionTestCase):
    """
    Esta prueba usa CREATE TABLE. En MariaDB/MySQL esa instrucción confirma la
    transacción al instante, así que un TestCase normal no podría deshacer sus
    datos y los dejaría "filtrados" para las pruebas siguientes. Con
    TransactionTestCase la base se limpia sola al terminar; además se borra la
    tabla antigua para que no afecte a las demás pruebas.
    """

    serialized_rollback = True

    def tearDown(self):
        with connection.cursor() as c:
            c.execute("DROP TABLE IF EXISTS core_ubicacioninmueble")

    def test_copia_las_coordenadas_de_la_tabla_antigua(self):
        ana = usuario_java("ana@inmo.com", "PUBLICADOR")
        java = inmueble_java(ana, "Con coordenadas viejas")
        with connection.cursor() as c:
            c.execute(
                "CREATE TABLE core_ubicacioninmueble "
                "(id integer primary key, inmueble_id integer, latitud real, longitud real)"
            )
            c.execute("INSERT INTO core_ubicacioninmueble VALUES (1, %s, 4.5, -74.1)", [java.pk])
            c.execute("INSERT INTO core_ubicacioninmueble VALUES (2, 99999, 1.0, 1.0)")
        salida = StringIO()

        call_command("importar_ubicaciones_core", stdout=salida)

        ubicacion = UbicacionInmueble.objects.get(inmueble__java_id=java.pk)
        self.assertEqual((ubicacion.latitud, ubicacion.longitud), (4.5, -74.1))
        self.assertIn("copiadas: 1", salida.getvalue())
        self.assertIn("Omitidas (el inmueble ya no existe): 1", salida.getvalue())
