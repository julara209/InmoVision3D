"""
El encabezado y el menú de Django deben coincidir con los de la aplicación Java, y el
catálogo de Django muestra las fotos de los inmuebles.
"""
import re
from pathlib import Path

from django.conf import settings
from django.test import TestCase
from django.urls import reverse

from .models import ImagenInmueble, Inmueble
from .tests_integracion import entrar, usuario_java

SPRING = "http://localhost:8080"
PLANTILLAS_SPRING = Path(settings.BASE_DIR).parent / "src" / "main" / "resources" / "templates"


def etiquetas(html):
    """Textos de los enlaces <a> de un fragmento HTML."""
    return [re.sub(r"\s+", " ", t).strip() for t in re.findall(r"<a [^>]*>(.*?)</a>", html, re.S)]


def seccion(html, inicio, fin):
    i = html.index(inicio)
    return html[i:html.index(fin, i)]


class EncabezadoDeDjangoTests(TestCase):

    def pagina(self, correo=None, nombre="panel_publicador"):
        if correo:
            entrar(self.client, correo)
        return self.client.get(reverse(nombre)).content.decode()

    def test_el_menu_superior_es_el_de_java_y_ya_no_tiene_catalogo(self):
        usuario_java("ana@inmo.com", "PUBLICADOR")

        html = self.pagina("ana@inmo.com")
        nav = seccion(html, '<nav class="adm-header-nav">', "</nav>")

        self.assertEqual(etiquetas(nav), ["Inicio", "Inmuebles", "Mapa", "Publicar"])
        self.assertIn(f'href="{SPRING}/inmuebles/publicar"', nav)
        self.assertNotIn("Catálogo", nav)

    def test_el_cliente_no_ve_publicar(self):
        usuario_java("cli@inmo.com", "CLIENTE")

        html = self.pagina("cli@inmo.com", "catalogo")

        self.assertEqual(
            etiquetas(seccion(html, '<nav class="adm-header-nav">', "</nav>")),
            ["Inicio", "Inmuebles", "Mapa"],
        )

    def test_sin_sesion_se_ofrece_entrar_o_crear_cuenta(self):
        html = self.client.get(reverse("login")).content.decode()

        self.assertEqual(
            etiquetas(seccion(html, '<nav class="adm-header-nav">', "</nav>")),
            ["Inicio", "Inmuebles", "Mapa", "Iniciar sesión", "Crear cuenta"],
        )

    def test_el_admin_tiene_en_su_menu_panel_admin_de_java_y_las_herramientas_de_django(self):
        usuario_java("admin@inmo.com", "ADMIN")

        html = self.pagina("admin@inmo.com", "reporte_publicaciones")
        menu = seccion(html, 'id="profileDropdown"', "</form>")

        self.assertIn(f'href="{SPRING}/admin/dashboard">Panel Admin</a>', menu)
        for texto in ("Revisar publicaciones", "Reportes de publicaciones", "Reporte de inmuebles"):
            self.assertIn(texto, etiquetas(menu))
        self.assertIn("Publicar", etiquetas(seccion(html, '<nav class="adm-header-nav">', "</nav>")))

    def test_el_menu_del_admin_de_django_incluye_todo_lo_del_menu_del_admin_de_java(self):

        usuario_java("admin@inmo.com", "ADMIN")
        spring = (PLANTILLAS_SPRING / "Admin" / "dashboard.html").read_text(encoding="utf-8")
        de_java = etiquetas(seccion(spring, 'id="profileDropdown"', "</div>"))
        exclusivos_del_publicador = {"Carga masiva (CSV)"}

        html = self.pagina("admin@inmo.com", "reporte_publicaciones")
        de_django = etiquetas(seccion(html, 'id="profileDropdown"', "</form>"))

        faltan = [t for t in de_java if t not in de_django and t not in exclusivos_del_publicador
                  and t != "Cerrar sesión"]
        self.assertEqual(faltan, [])
        self.assertIn("Cerrar sesión", html)  

    def test_el_sitio_admin_de_django_usa_el_mismo_encabezado(self):
        usuario_java("admin@inmo.com", "ADMIN")
        entrar(self.client, "admin@inmo.com")

        html = self.client.get("/admin/").content.decode()

        self.assertIn('<header class="adm-header">', html)
        self.assertIn("admin_encabezado.css", html)
        self.assertEqual(
            etiquetas(seccion(html, '<nav class="adm-header-nav">', "</nav>")),
            ["Inicio", "Inmuebles", "Mapa", "Publicar"],
        )
        self.assertIn(f'href="{SPRING}/admin/dashboard">Panel Admin</a>', html)
        self.assertNotIn('id="branding"', html)
        self.assertIn("Sitio administrativo", html)  # el contenido propio del admin sigue ahí

    def test_el_sitio_admin_tambien_funciona_en_las_pantallas_de_revision(self):
        usuario_java("admin@inmo.com", "ADMIN")
        entrar(self.client, "admin@inmo.com")

        respuesta = self.client.get("/admin/publications/inmueble/")

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, '<header class="adm-header">')


class CatalogoConImagenesTests(TestCase):

    def setUp(self):
        usuario_java("cli@inmo.com", "CLIENTE")
        entrar(self.client, "cli@inmo.com")

    def crear(self, titulo, **extra):
        datos = dict(java_id=Inmueble.objects.count() + 1, titulo=titulo, precio=100000000,
                     direccion="Calle 1", ciudad="Bogotá", tipo="CASA", operacion="VENTA",
                     estado_revision=Inmueble.EstadoRevision.APROBADA)
        datos.update(extra)
        return Inmueble.objects.create(**datos)

    def test_cada_inmueble_muestra_su_foto_principal(self):
        casa = self.crear("Con fotos")
        ImagenInmueble.objects.create(inmueble=casa, url="http://x.test/a.jpg", principal=False)
        ImagenInmueble.objects.create(inmueble=casa, url="http://x.test/b.jpg", principal=True)

        respuesta = self.client.get(reverse("catalogo"))

        self.assertContains(respuesta, 'class="inmueble-card"')
        self.assertContains(respuesta, 'src="http://x.test/b.jpg"')
        self.assertNotContains(respuesta, "http://x.test/a.jpg")

    def test_sin_fotos_se_muestra_el_logo(self):
        self.crear("Sin fotos")

        respuesta = self.client.get(reverse("catalogo"))

        self.assertContains(respuesta, 'class="card-image"')
        self.assertContains(respuesta, 'src="/static/publications/img/logo.png" alt="Sin fotos"')

    def test_sin_foto_principal_usa_la_primera(self):
        casa = self.crear("Sin principal")
        ImagenInmueble.objects.create(inmueble=casa, url="http://x.test/primera.jpg")

        self.assertContains(self.client.get(reverse("catalogo")), "http://x.test/primera.jpg")

    def test_la_tarjeta_muestra_operacion_precio_y_enlace_al_detalle(self):
        casa = self.crear("Apto", operacion="ARRIENDO", precio=2500000, habitaciones=2, banos=1)

        respuesta = self.client.get(reverse("catalogo"))

        self.assertContains(respuesta, 'card-badge arriendo">Arriendo')
        self.assertContains(respuesta, "/mes")
        self.assertContains(respuesta, "2 Hab.")
        self.assertContains(respuesta, reverse("detalle_inmueble_publico", args=[casa.pk]))

    def test_solo_se_muestran_los_aprobados(self):
        self.crear("Aprobada")
        self.crear("Pendiente", estado_revision=Inmueble.EstadoRevision.PENDIENTE)

        respuesta = self.client.get(reverse("catalogo"))

        self.assertContains(respuesta, "Aprobada")
        self.assertNotContains(respuesta, "Pendiente")

    def test_no_hace_una_consulta_de_fotos_por_inmueble(self):
        def consultas():
            from django.db import connection
            from django.test.utils import CaptureQueriesContext

            with CaptureQueriesContext(connection) as capturadas:
                self.client.get(reverse("catalogo"))
            return len(capturadas)

        casa = self.crear("Casa 0")
        ImagenInmueble.objects.create(inmueble=casa, url="http://x.test/0.jpg", principal=True)
        con_uno = consultas()

        for n in range(1, 6):
            casa = self.crear(f"Casa {n}")
            ImagenInmueble.objects.create(inmueble=casa, url=f"http://x.test/{n}.jpg", principal=True)

        self.assertEqual(consultas(), con_uno, "las fotos deben cargarse en una sola consulta")


class MenusDeSpringTests(TestCase):
    """El menú del panel admin de Java no debe volver a cambiarse sin querer, y la
    contraseña de la base de datos nunca debe quedar escrita en un archivo versionado."""

    def test_panel_admin_de_spring_lleva_al_panel_de_java(self):
        archivos = [p for p in PLANTILLAS_SPRING.rglob("*.html") if "Panel Admin" in p.read_text(encoding="utf-8")]
        self.assertGreaterEqual(len(archivos), 9)

        for archivo in archivos:
            lineas = [l for l in archivo.read_text(encoding="utf-8").splitlines() if "Panel Admin" in l]
            for linea in lineas:
                self.assertIn("/admin/dashboard", linea, f"{archivo.name}: Panel Admin debe ir al panel de Java")
                self.assertNotIn("djangoUrl", linea, f"{archivo.name}: Panel Admin no debe ir a Django")

    def test_los_menus_de_spring_enlazan_las_herramientas_de_django_del_admin(self):
        for archivo in PLANTILLAS_SPRING.rglob("*.html"):
            texto = archivo.read_text(encoding="utf-8")
            if "Panel Admin" in texto:
                for etiqueta in ("Revisar publicaciones", "Reportes de publicaciones", "Reporte de inmuebles"):
                    self.assertIn(etiqueta, texto, f"{archivo.name} no enlaza «{etiqueta}»")

    def test_application_yaml_no_trae_la_contrasena_escrita(self):
        yaml = (PLANTILLAS_SPRING.parent / "application.yaml").read_text(encoding="utf-8")

        for linea in yaml.splitlines():
            if re.match(r"\s*(password|username)\s*:", linea):
                self.assertIn("${", linea, f"Dato privado escrito en application.yaml: {linea.strip()}")
