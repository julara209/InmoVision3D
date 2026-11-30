"""Control de errores: el usuario ve páginas claras, nunca detalles técnicos."""

from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, RequestFactory, TestCase
from django.views.defaults import server_error

from .roles import GRUPO_CLIENTE, GRUPO_PUBLICADOR

User = get_user_model()
CLAVE = "ClaveSegura#2026"


def usuario(correo, grupo, **extra):
    nuevo = User.objects.create_user(correo, correo, CLAVE, **extra)
    nuevo.groups.add(Group.objects.get(name=grupo))
    return nuevo


class PaginasDeErrorTests(TestCase):

    def test_una_direccion_inexistente_muestra_una_pagina_404_propia(self):
        respuesta = self.client.get("/publicaciones/esto/no/existe/")

        self.assertEqual(respuesta.status_code, 404)
        self.assertContains(respuesta, "Página no encontrada", status_code=404)
        self.assertContains(respuesta, "publications/css/styles.css", status_code=404)
        self.assertNotContains(respuesta, "Request URL", status_code=404)

    def test_el_404_tambien_se_ve_con_la_sesion_iniciada(self):
        self.client.force_login(usuario("clara@demo.com", GRUPO_CLIENTE))

        respuesta = self.client.get("/publicaciones/esto/no/existe/")

        self.assertEqual(respuesta.status_code, 404)
        self.assertContains(respuesta, "Volver al inicio", status_code=404)

    def test_el_acceso_denegado_del_panel_de_django_usa_la_pagina_403_propia(self):
        publicador = usuario("pablo@demo.com", GRUPO_PUBLICADOR, is_staff=True)
        self.client.force_login(publicador)

        respuesta = self.client.get("/admin/publications/inmueble/")

        self.assertEqual(respuesta.status_code, 403)
        self.assertContains(respuesta, "Acceso denegado", status_code=403)
        self.assertContains(respuesta, "publications/css/styles.css", status_code=403)

    def test_un_error_interno_muestra_la_pagina_500_sin_detalles_tecnicos(self):
        # Se fuerza una falla real dentro de una vista del catálogo.
        self.client.force_login(usuario("clara@demo.com", GRUPO_CLIENTE))
        cliente = Client(raise_request_exception=False)
        cliente.force_login(User.objects.get(username="clara@demo.com"))

        with mock.patch(
            "publications.views.obtener_inmuebles_publicados",
            side_effect=RuntimeError("secreto-interno-xyz"),
        ):
            respuesta = cliente.get("/publicaciones/catalogo/")

        self.assertEqual(respuesta.status_code, 500)
        self.assertContains(respuesta, "Algo salió mal", status_code=500)
        # Ni el mensaje de la excepción ni la traza llegan al navegador.
        self.assertNotContains(respuesta, "secreto-interno-xyz", status_code=500)
        self.assertNotContains(respuesta, "Traceback", status_code=500)
        self.assertNotContains(respuesta, "RuntimeError", status_code=500)

    def test_la_pagina_500_no_depende_de_la_plantilla_base(self):
        respuesta = server_error(RequestFactory().get("/"))

        self.assertEqual(respuesta.status_code, 500)
        contenido = respuesta.content.decode()
        self.assertIn("Algo salió mal", contenido)
        self.assertIn("publications/css/styles.css", contenido)
