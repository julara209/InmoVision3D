"""Pruebas de HU-012 (reporte de inmuebles), HU-013 (publicaciones por estado)
y HU-014 (estadísticas del publicador)."""

import csv
import io
import itertools
from datetime import date, datetime
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import DatabaseError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from inmovision_java.models import FavoritoJava, InmuebleJava, SolicitudJava, UsuarioJava

from . import reportes
from .models import Inmueble
from .roles import GRUPO_ADMINISTRADOR, GRUPO_CLIENTE, GRUPO_PUBLICADOR
from .views_reportes import _texto_seguro_para_excel

User = get_user_model()
CLAVE = "ClaveSegura#2026"
APROBADA = Inmueble.EstadoRevision.APROBADA
PENDIENTE = Inmueble.EstadoRevision.PENDIENTE
RECHAZADA = Inmueble.EstadoRevision.RECHAZADA
DEVUELTA = Inmueble.EstadoRevision.DEVUELTA

_java_ids = itertools.count(5000)


def usuario(correo, grupo, **extra):
    nuevo = User.objects.create_user(
        correo, correo, CLAVE, first_name=correo.split("@")[0], **extra
    )
    nuevo.groups.add(Group.objects.get(name=grupo))
    return nuevo


def inmueble(publicador=None, **campos):
    java_id = next(_java_ids)
    datos = dict(
        java_id=java_id,
        titulo=f"Inmueble {java_id}",
        precio=Decimal("100000000"),
        direccion="Calle 1 # 2-3",
        ciudad="Bogotá",
        tipo=Inmueble.TipoInmueble.CASA,
        operacion=Inmueble.TipoOperacion.VENTA,
        estado_revision=APROBADA,
        publicador=publicador,
    )
    datos.update(campos)
    return Inmueble.objects.create(**datos)


def recibido_el(un_inmueble, anio, mes, dia, hora=12, minuto=0):
    """`fecha_recepcion` es automática: se fuerza para probar los rangos."""
    momento = timezone.make_aware(datetime(anio, mes, dia, hora, minuto))
    Inmueble.objects.filter(pk=un_inmueble.pk).update(fecha_recepcion=momento)


class ReporteBase(TestCase):
    def setUp(self):
        self.admin = usuario("admin@demo.com", GRUPO_ADMINISTRADOR, is_staff=True)
        self.publicador = usuario("pablo@demo.com", GRUPO_PUBLICADOR)
        self.cliente = usuario("clara@demo.com", GRUPO_CLIENTE)


# ---------------------------------------------------------------------------
# HU-012: reporte de inmuebles
# ---------------------------------------------------------------------------

class ReporteInmueblesTests(ReporteBase):

    def setUp(self):
        super().setUp()
        Tipo, Op = Inmueble.TipoInmueble, Inmueble.TipoOperacion

        def crear(titulo, tipo, op, ciudad, precio, estado=APROBADA):
            return inmueble(
                self.publicador, titulo=titulo, tipo=tipo, operacion=op,
                ciudad=ciudad, precio=Decimal(precio), estado_revision=estado,
            )

        self.a1 = crear("Apto A1", Tipo.APARTAMENTO, Op.ARRIENDO, "Bogotá", "2000000")
        self.a2 = crear("Apto A2", Tipo.APARTAMENTO, Op.ARRIENDO, "Bogotá", "3000000")
        self.a3 = crear("Apto A3", Tipo.APARTAMENTO, Op.ARRIENDO, "Chía", "2500000")
        self.a4 = crear("Apto A4", Tipo.APARTAMENTO, Op.VENTA, "Bogotá", "300000000")
        self.c1 = crear("Casa C1", Tipo.CASA, Op.VENTA, "Bogotá", "500000000")
        self.c2 = crear("Casa C2", Tipo.CASA, Op.VENTA, "Chía", "400000000", PENDIENTE)
        self.l1 = crear("Local L1", Tipo.LOCAL_COMERCIAL, Op.ARRIENDO, "Soacha",
                        "1800000", RECHAZADA)

        self.url = reverse("reporte_inmuebles")
        self.client.force_login(self.admin)

    def consultar(self, **filtros):
        return self.client.get(self.url, filtros)

    # ---- Acceso -----------------------------------------------------------

    def test_el_administrador_abre_el_reporte(self):
        self.assertEqual(self.consultar().status_code, 200)

    def test_un_publicador_no_puede_abrir_el_reporte(self):
        self.client.force_login(self.publicador)

        for parametros in ({}, {"exportar": "csv"}):
            respuesta = self.consultar(**parametros)

            self.assertEqual(respuesta.status_code, 403)
            self.assertNotContains(respuesta, "Total de inmuebles", status_code=403)

    def test_un_cliente_no_puede_abrir_el_reporte(self):
        self.client.force_login(self.cliente)

        self.assertEqual(self.consultar().status_code, 403)
        self.assertEqual(self.consultar(exportar="csv").status_code, 403)

    def test_sin_sesion_redirige_al_login(self):
        self.client.logout()

        respuesta = self.consultar()

        self.assertEqual(respuesta.status_code, 302)
        self.assertIn(reverse("login"), respuesta["Location"])

    # ---- Alcance por defecto ---------------------------------------------

    def test_por_defecto_solo_cuenta_lo_que_se_ofrece_aprobado(self):
        respuesta = self.consultar()

        # 7 inmuebles en total, pero solo 5 aprobados.
        self.assertEqual(respuesta.context["estadisticas"]["resumen"]["total"], 5)

    def test_se_pueden_ver_todos_los_estados(self):
        respuesta = self.consultar(estado_revision="")

        self.assertEqual(respuesta.context["estadisticas"]["resumen"]["total"], 7)

    def test_se_puede_filtrar_por_un_estado_concreto(self):
        respuesta = self.consultar(estado_revision=PENDIENTE)

        self.assertEqual(respuesta.context["estadisticas"]["resumen"]["total"], 1)
        self.assertContains(respuesta, "Casa C2")

    # ---- Filtros combinados ----------------------------------------------

    def test_combina_tres_filtros_y_muestra_tabla_y_grafica(self):
        respuesta = self.consultar(
            tipo="APARTAMENTO", operacion="ARRIENDO", ciudad="Bogotá"
        )

        resumen = respuesta.context["estadisticas"]["resumen"]
        self.assertEqual(resumen["total"], 2)
        self.assertEqual(resumen["promedio"], Decimal("2500000.00"))
        self.assertEqual(resumen["minimo"], Decimal("2000000"))
        self.assertEqual(resumen["maximo"], Decimal("3000000"))

        # Tabla con exactamente esos dos inmuebles.
        titulos = {i.titulo for i in respuesta.context["pagina"]}
        self.assertEqual(titulos, {"Apto A1", "Apto A2"})
        self.assertContains(respuesta, "<table")

        # Gráfica de barras.
        self.assertContains(respuesta, "barra-relleno")
        self.assertContains(respuesta, "Por tipo de inmueble")

    def test_combina_cuatro_filtros_incluido_el_rango_de_precio(self):
        respuesta = self.consultar(
            tipo="APARTAMENTO", operacion="ARRIENDO", ciudad="Bogotá",
            precio_min="2500000",
        )

        titulos = {i.titulo for i in respuesta.context["pagina"]}
        self.assertEqual(titulos, {"Apto A2"})

    def test_combina_cinco_filtros(self):
        respuesta = self.consultar(
            tipo="CASA", operacion="VENTA", ciudad="Chía",
            precio_min="300000000", precio_max="450000000",
            estado_revision=PENDIENTE,
        )

        titulos = {i.titulo for i in respuesta.context["pagina"]}
        self.assertEqual(titulos, {"Casa C2"})

    def test_rango_de_precio_incluye_los_limites(self):
        respuesta = self.consultar(precio_min="2000000", precio_max="2500000")

        titulos = {i.titulo for i in respuesta.context["pagina"]}
        self.assertEqual(titulos, {"Apto A1", "Apto A3"})

    def test_cada_filtro_por_separado(self):
        casos = (
            ({"tipo": "CASA"}, {"Casa C1"}),
            ({"operacion": "VENTA"}, {"Apto A4", "Casa C1"}),
            ({"ciudad": "Chía"}, {"Apto A3"}),
            ({"precio_max": "2500000"}, {"Apto A1", "Apto A3"}),
        )

        for filtros, esperados in casos:
            respuesta = self.consultar(**filtros)

            self.assertEqual(
                {i.titulo for i in respuesta.context["pagina"]}, esperados, filtros
            )

    # ---- Los números coinciden con la base de datos ----------------------

    def test_las_estadisticas_coinciden_con_los_datos_reales(self):
        # Se calculan "a mano" desde los registros, sin usar las consultas
        # del reporte, para comprobar que no hay errores en ellas.
        aprobados = [i for i in Inmueble.objects.all() if i.estado_revision == APROBADA]
        precios = [i.precio for i in aprobados]

        estadisticas = self.consultar().context["estadisticas"]
        resumen = estadisticas["resumen"]

        self.assertEqual(resumen["total"], len(aprobados))
        self.assertEqual(resumen["minimo"], min(precios))
        self.assertEqual(resumen["maximo"], max(precios))
        self.assertEqual(
            resumen["promedio"],
            (sum(precios) / len(precios)).quantize(Decimal("0.01")),
        )

        for clave, atributo in (("por_tipo", "tipo"),
                                ("por_operacion", "operacion"),
                                ("por_ciudad", "ciudad")):
            esperado = {}
            for i in aprobados:
                esperado[getattr(i, atributo)] = esperado.get(getattr(i, atributo), 0) + 1

            obtenido = {f["codigo"]: f["total"] for f in estadisticas[clave]}
            self.assertEqual(obtenido, esperado, clave)

            # Los conteos de cada grupo suman el total.
            self.assertEqual(sum(obtenido.values()), len(aprobados))

    def test_el_promedio_por_tipo_es_correcto(self):
        estadisticas = self.consultar().context["estadisticas"]
        por_tipo = {f["codigo"]: f for f in estadisticas["por_tipo"]}

        # Apartamentos aprobados: 2.0M + 3.0M + 2.5M + 300M
        self.assertEqual(por_tipo["APARTAMENTO"]["total"], 4)
        self.assertEqual(
            por_tipo["APARTAMENTO"]["promedio"],
            (Decimal("2000000") + Decimal("3000000") + Decimal("2500000")
             + Decimal("300000000")) / 4,
        )
        self.assertEqual(por_tipo["CASA"]["promedio"], Decimal("500000000.00"))

    # ---- Sin resultados ---------------------------------------------------

    def test_sin_resultados_muestra_un_mensaje_en_lugar_de_una_tabla_vacia(self):
        respuesta = self.consultar(tipo="BODEGA")

        self.assertContains(respuesta, "No se encontraron inmuebles")
        self.assertNotContains(respuesta, "<table")
        self.assertNotContains(respuesta, "barra-relleno")
        self.assertNotContains(respuesta, "Exportar a CSV")

    # ---- Validación de los filtros ----------------------------------------

    def test_precio_minimo_mayor_que_el_maximo_es_un_error(self):
        respuesta = self.consultar(precio_min="5000000", precio_max="1000000")

        self.assertContains(respuesta, "no puede ser menor que el mínimo")
        self.assertNotContains(respuesta, "<table")

    def test_precio_negativo_o_invalido_es_un_error(self):
        for valor in ("-5", "abc"):
            respuesta = self.consultar(precio_min=valor)

            self.assertContains(respuesta, "Corrige los filtros")
            self.assertNotContains(respuesta, "<table")

    def test_una_opcion_inexistente_es_un_error(self):
        for filtros in ({"tipo": "CASTILLO"}, {"ciudad": "Atlantis"},
                        {"operacion": "TRUEQUE"}):
            respuesta = self.consultar(**filtros)

            self.assertContains(respuesta, "Elige una opción de la lista")
            self.assertNotContains(respuesta, "<table")

    def test_las_ubicaciones_disponibles_salen_de_los_datos(self):
        respuesta = self.consultar()

        for ciudad in ("Bogotá", "Chía", "Soacha"):
            self.assertContains(respuesta, f'<option value="{ciudad}"')

    # ---- Exportación a CSV -------------------------------------------------

    def leer_csv(self, respuesta):
        texto = respuesta.content.decode("utf-8")
        self.assertTrue(texto.startswith("\ufeff"), "Falta el BOM para Excel")
        return list(csv.reader(io.StringIO(texto.lstrip("\ufeff")), delimiter=";"))

    def test_exporta_a_csv_los_inmuebles_filtrados(self):
        respuesta = self.consultar(
            tipo="APARTAMENTO", operacion="ARRIENDO", exportar="csv"
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta["Content-Type"].startswith("text/csv"))
        self.assertRegex(
            respuesta["Content-Disposition"],
            r'attachment; filename="reporte_inmuebles_\d{8}\.csv"',
        )

        filas = self.leer_csv(respuesta)
        encabezado, datos = filas[0], filas[1:]

        self.assertEqual(encabezado[:3], ["ID", "ID Java", "Título"])
        self.assertEqual({f[2] for f in datos}, {"Apto A1", "Apto A2", "Apto A3"})

        a1 = next(f for f in datos if f[2] == "Apto A1")
        self.assertEqual(a1[3:6], ["Apartamento", "Arriendo", "Bogotá"])
        self.assertEqual(a1[7], "2000000")

    def test_el_csv_tiene_las_mismas_filas_que_la_tabla(self):
        filtros = {"ciudad": "Bogotá", "estado_revision": ""}

        en_tabla = self.consultar(**filtros).context["pagina"].paginator.count
        en_csv = len(self.leer_csv(self.consultar(exportar="csv", **filtros))) - 1

        self.assertEqual(en_csv, en_tabla)
        self.assertEqual(en_csv, 4)

    def test_el_csv_con_filtros_invalidos_no_se_descarga(self):
        respuesta = self.consultar(precio_min="9", precio_max="1", exportar="csv")

        self.assertNotIn("text/csv", respuesta["Content-Type"])
        self.assertContains(respuesta, "Corrige los filtros")

    def test_el_csv_neutraliza_formulas_de_excel(self):
        inmueble(self.publicador, titulo='=HYPERLINK("http://malo.com")')
        inmueble(self.publicador, titulo="+SUMA(1;1)", ciudad="@cmd")

        filas = self.leer_csv(self.consultar(exportar="csv"))
        titulos = [f[2] for f in filas[1:]]
        ciudades = [f[5] for f in filas[1:]]

        self.assertIn("'=HYPERLINK(\"http://malo.com\")", titulos)
        self.assertIn("'+SUMA(1;1)", titulos)
        self.assertIn("'@cmd", ciudades)
        self.assertFalse(any(t.startswith("=") or t.startswith("+") for t in titulos))

    def test_texto_seguro_para_excel(self):
        self.assertEqual(_texto_seguro_para_excel("=1+1"), "'=1+1")
        self.assertEqual(_texto_seguro_para_excel("-2"), "'-2")
        self.assertEqual(_texto_seguro_para_excel("Casa"), "Casa")
        self.assertEqual(_texto_seguro_para_excel(None), "")
        self.assertEqual(_texto_seguro_para_excel(25), "25")

    # ---- Paginación ---------------------------------------------------------

    def test_la_paginacion_conserva_los_filtros(self):
        for numero in range(40):
            inmueble(self.publicador, titulo=f"Lote {numero:02d}", ciudad="Medellín",
                     tipo=Inmueble.TipoInmueble.TERRENO)

        pagina1 = self.consultar(ciudad="Medellín")
        self.assertEqual(len(pagina1.context["pagina"]), 15)
        self.assertEqual(pagina1.context["pagina"].paginator.num_pages, 3)

        # Los enlaces de la siguiente página y del CSV mantienen los filtros
        # (el orden de los parámetros no importa).
        contenido = pagina1.content.decode()
        self.assertRegex(contenido, r'href="\?[^"]*ciudad=Medell%C3%ADn[^"]*&amp;page=2"')
        self.assertRegex(contenido, r'href="\?[^"]*ciudad=Medell%C3%ADn[^"]*&amp;exportar=csv"')
        self.assertNotIn("page=1", contenido)

        pagina3 = self.consultar(ciudad="Medellín", page=3)
        self.assertEqual(len(pagina3.context["pagina"]), 10)
        self.assertContains(pagina3, "Anterior")
        self.assertNotContains(pagina3, "Siguiente")

    # ---- Navegación -----------------------------------------------------------

    def test_el_administrador_aterriza_en_sus_reportes(self):
        self.client.logout()
        respuesta = self.client.post(
            reverse("login"),
            {"username": "admin@demo.com", "password": CLAVE},
            follow=True,
        )

        self.assertRedirects(respuesta, reverse("reporte_publicaciones"))
        self.assertContains(respuesta, reverse("reporte_inmuebles"))


# ---------------------------------------------------------------------------
# HU-013: publicaciones por estado
# ---------------------------------------------------------------------------

class ReportePublicacionesTests(ReporteBase):

    def setUp(self):
        super().setUp()
        self.pub1 = usuario("ana@demo.com", GRUPO_PUBLICADOR)
        self.pub2 = usuario("beto@demo.com", GRUPO_PUBLICADOR)

        def crear(quien, estado, dia, hora=12, mes=None, **extra):
            nuevo = inmueble(quien, estado_revision=estado, **extra)
            recibido_el(nuevo, 2026, mes[0], mes[1], hora)
            return nuevo

        # Ana: 2 aprobadas, 1 pendiente, 1 rechazada
        crear(self.pub1, APROBADA, 0, mes=(1, 10))
        crear(self.pub1, APROBADA, 0, mes=(2, 10))
        crear(self.pub1, PENDIENTE, 0, mes=(2, 20))
        crear(self.pub1, RECHAZADA, 0, mes=(3, 5), hora=23, )
        # Beto: 1 devuelta, 1 rechazada, 1 pendiente
        crear(self.pub2, DEVUELTA, 0, mes=(2, 15))
        crear(self.pub2, RECHAZADA, 0, mes=(3, 10))
        crear(self.pub2, PENDIENTE, 0, mes=(3, 15))
        # Sin publicador (importada de Java): 1 aprobada
        crear(None, APROBADA, 0, mes=(1, 5))

        self.url = reverse("reporte_publicaciones")
        self.client.force_login(self.admin)

    def consultar(self, **filtros):
        return self.client.get(self.url, filtros)

    def conteos(self, respuesta):
        return {e["codigo"]: e["total"] for e in respuesta.context["estados"]}

    # ---- Acceso -----------------------------------------------------------

    def test_solo_el_administrador_puede_verlo(self):
        self.assertEqual(self.consultar().status_code, 200)

        for quien in (self.pub1, self.cliente):
            self.client.force_login(quien)
            self.assertEqual(self.consultar().status_code, 403)

        self.client.logout()
        self.assertEqual(self.consultar().status_code, 302)

    # ---- Conteos y porcentajes -------------------------------------------

    def test_los_conteos_por_estado_coinciden_con_la_base_de_datos(self):
        respuesta = self.consultar()

        esperado = {estado: 0 for estado in ("PENDIENTE", "APROBADA", "RECHAZADA", "DEVUELTA")}
        for registro in Inmueble.objects.all():
            esperado[registro.estado_revision] += 1

        self.assertEqual(self.conteos(respuesta), esperado)
        self.assertEqual(
            self.conteos(respuesta),
            {"PENDIENTE": 2, "APROBADA": 3, "RECHAZADA": 2, "DEVUELTA": 1},
        )
        self.assertEqual(respuesta.context["total"], Inmueble.objects.count())

    def test_muestra_el_porcentaje_de_cada_estado(self):
        porcentajes = {
            e["codigo"]: e["porcentaje"]
            for e in self.consultar().context["estados"]
        }

        self.assertEqual(porcentajes["APROBADA"], Decimal("37.5"))
        self.assertEqual(porcentajes["PENDIENTE"], Decimal("25.0"))
        self.assertEqual(porcentajes["RECHAZADA"], Decimal("25.0"))
        self.assertEqual(porcentajes["DEVUELTA"], Decimal("12.5"))
        self.assertEqual(sum(porcentajes.values()), Decimal("100.0"))

    def test_siempre_aparecen_los_cuatro_estados_aunque_sean_cero(self):
        # Beto no tiene ninguna publicación aprobada.
        respuesta = self.consultar(publicador=str(self.pub2.pk))

        estados = respuesta.context["estados"]
        self.assertEqual([e["codigo"] for e in estados],
                         ["PENDIENTE", "APROBADA", "RECHAZADA", "DEVUELTA"])
        self.assertEqual(self.conteos(respuesta)["APROBADA"], 0)
        self.assertEqual(
            next(e for e in estados if e["codigo"] == "APROBADA")["porcentaje"],
            Decimal("0.0"),
        )

    # ---- Filtros ----------------------------------------------------------

    def test_el_filtro_por_fechas_cambia_los_resultados(self):
        todo = self.consultar().context["total"]
        febrero = self.consultar(fecha_desde="2026-02-01", fecha_hasta="2026-02-28")

        # Febrero: Ana (aprobada 10, pendiente 20) y Beto (devuelta 15).
        self.assertEqual(
            self.conteos(febrero),
            {"PENDIENTE": 1, "APROBADA": 1, "RECHAZADA": 0, "DEVUELTA": 1},
        )
        self.assertEqual(febrero.context["total"], 3)
        self.assertNotEqual(febrero.context["total"], todo)

    def test_las_fechas_limite_se_incluyen_completas(self):
        # La rechazada de Ana llegó el 5/mar a las 23:00: entra con hasta=5/mar.
        respuesta = self.consultar(fecha_desde="2026-03-05", fecha_hasta="2026-03-05")

        self.assertEqual(respuesta.context["total"], 1)
        self.assertEqual(self.conteos(respuesta)["RECHAZADA"], 1)

    def test_solo_fecha_desde_o_solo_fecha_hasta(self):
        desde = self.consultar(fecha_desde="2026-03-01")
        hasta = self.consultar(fecha_hasta="2026-01-31")

        self.assertEqual(desde.context["total"], 3)  # 5, 10 y 15 de marzo
        self.assertEqual(hasta.context["total"], 2)  # 5 y 10 de enero

    def test_el_filtro_por_publicador_cambia_los_resultados(self):
        ana = self.consultar(publicador=str(self.pub1.pk))
        beto = self.consultar(publicador=str(self.pub2.pk))
        sin = self.consultar(publicador="sin")

        self.assertEqual(ana.context["total"], 4)
        self.assertEqual(
            self.conteos(ana),
            {"PENDIENTE": 1, "APROBADA": 2, "RECHAZADA": 1, "DEVUELTA": 0},
        )
        self.assertEqual(beto.context["total"], 3)
        self.assertEqual(sin.context["total"], 1)
        self.assertEqual(self.conteos(sin)["APROBADA"], 1)

    def test_combina_fechas_y_publicador(self):
        respuesta = self.consultar(
            publicador=str(self.pub1.pk),
            fecha_desde="2026-02-01", fecha_hasta="2026-02-28",
        )

        self.assertEqual(
            self.conteos(respuesta),
            {"PENDIENTE": 1, "APROBADA": 1, "RECHAZADA": 0, "DEVUELTA": 0},
        )

    def test_rango_de_fechas_al_reves_es_un_error(self):
        respuesta = self.consultar(fecha_desde="2026-03-01", fecha_hasta="2026-01-01")

        self.assertContains(respuesta, "no puede ser anterior a la inicial")
        self.assertNotContains(respuesta, "<table")

    def test_fecha_o_publicador_invalidos_son_un_error(self):
        for filtros in ({"fecha_desde": "ayer"}, {"publicador": "99999"}):
            respuesta = self.consultar(**filtros)

            self.assertContains(respuesta, "Corrige los filtros")

    def test_sin_resultados_muestra_un_mensaje(self):
        respuesta = self.consultar(fecha_desde="2020-01-01", fecha_hasta="2020-12-31")

        self.assertContains(respuesta, "No hay publicaciones con los filtros")
        self.assertNotContains(respuesta, "<table")
        self.assertNotContains(respuesta, "conic-gradient")

    # ---- Gráfica y apoyo a la revisión --------------------------------------

    def test_muestra_la_grafica_de_torta_y_de_barras(self):
        respuesta = self.consultar()

        self.assertContains(respuesta, "conic-gradient")
        self.assertContains(respuesta, "barra-relleno")

    def test_avisa_cuantas_estan_pendientes_y_enlaza_a_la_revision(self):
        respuesta = self.consultar()

        self.assertEqual(respuesta.context["pendientes"], 2)
        self.assertContains(respuesta, "estado_revision__exact=PENDIENTE")
        self.assertContains(respuesta, "esperando revisión")

    def test_detecta_a_los_publicadores_con_mas_rechazos(self):
        ranking = self.consultar().context["ranking"]

        # Beto: 2 de 3 (devuelta + rechazada). Ana: 1 de 4.
        self.assertEqual([f["nombre"] for f in ranking], ["beto", "ana"])
        self.assertEqual(ranking[0]["no_aprobadas"], 2)
        self.assertEqual(ranking[0]["total"], 3)
        self.assertEqual(ranking[0]["porcentaje"], Decimal("66.7"))
        self.assertEqual(ranking[1]["no_aprobadas"], 1)


class FuncionesDeReporteTests(TestCase):

    def test_porcentaje_redondea_a_un_decimal_y_tolera_cero(self):
        self.assertEqual(reportes.porcentaje(1, 3), Decimal("33.3"))
        self.assertEqual(reportes.porcentaje(2, 3), Decimal("66.7"))
        self.assertEqual(reportes.porcentaje(0, 0), Decimal("0.0"))

    def test_anchos_de_barras(self):
        filas = reportes.agregar_anchos(
            [{"total": 10}, {"total": 5}, {"total": 0}, {"total": 1}]
        )

        self.assertEqual([f["ancho"] for f in filas], [100, 50, 0, 10])
        self.assertEqual(reportes.agregar_anchos([{"total": 1}, {"total": 1000}])[0]["ancho"], 3)
        self.assertEqual(reportes.agregar_anchos([]), [])

    def test_torta(self):
        filas = [
            {"total": 1, "color": "var(--a)"},
            {"total": 0, "color": "var(--b)"},
            {"total": 3, "color": "var(--c)"},
        ]

        self.assertEqual(
            reportes.grafico_de_torta(filas),
            "conic-gradient(var(--a) 0.00% 25.00%, var(--c) 25.00% 100.00%)",
        )
        self.assertEqual(reportes.grafico_de_torta([{"total": 0, "color": "x"}]), "")

    def test_limites_de_fechas(self):
        inicio, fin = reportes.limites_de_fechas(date(2026, 2, 1), date(2026, 2, 28))

        self.assertEqual((inicio.year, inicio.month, inicio.day, inicio.hour), (2026, 2, 1, 0))
        self.assertEqual((fin.year, fin.month, fin.day, fin.hour), (2026, 3, 1, 0))
        self.assertEqual(reportes.limites_de_fechas(None, None), (None, None))


# ---------------------------------------------------------------------------
# HU-014: estadísticas del publicador
# ---------------------------------------------------------------------------

class MisEstadisticasTests(ReporteBase):

    def setUp(self):
        super().setUp()
        self.otro = usuario("otro@demo.com", GRUPO_PUBLICADOR)
        Tipo = Inmueble.TipoInmueble

        self.casa1 = inmueble(self.publicador, titulo="Mi casa 1", tipo=Tipo.CASA,
                              precio=Decimal("400000000"), estado_revision=APROBADA)
        self.casa2 = inmueble(self.publicador, titulo="Mi casa 2", tipo=Tipo.CASA,
                              precio=Decimal("200000000"), estado_revision=APROBADA)
        self.apto = inmueble(self.publicador, titulo="Mi apto", tipo=Tipo.APARTAMENTO,
                             precio=Decimal("90000000"), estado_revision=PENDIENTE)

        # Propiedades de otro publicador: no deben aparecer ni sumar.
        self.ajeno1 = inmueble(self.otro, titulo="Ajena 1", tipo=Tipo.TERRENO,
                               precio=Decimal("999000000"), estado_revision=RECHAZADA)
        self.ajeno2 = inmueble(self.otro, titulo="Ajena 2", tipo=Tipo.BODEGA,
                               precio=Decimal("777000000"), estado_revision=APROBADA)

        self.url = reverse("mis_estadisticas")
        self.client.force_login(self.publicador)

    # ---- Acceso -----------------------------------------------------------

    def test_solo_un_publicador_puede_abrirlo(self):
        self.assertEqual(self.client.get(self.url).status_code, 200)

        for quien in (self.admin, self.cliente):
            self.client.force_login(quien)
            self.assertEqual(self.client.get(self.url).status_code, 403)

        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    # ---- Solo lo propio ---------------------------------------------------

    def test_el_publicador_ve_solo_las_estadisticas_de_sus_propiedades(self):
        respuesta = self.client.get(self.url)

        self.assertContains(respuesta, "Mi casa 1")
        self.assertContains(respuesta, "Mi apto")
        self.assertNotContains(respuesta, "Ajena 1")
        self.assertNotContains(respuesta, "Ajena 2")

        self.assertEqual(respuesta.context["total"], 3)
        self.assertEqual(respuesta.context["aprobadas"], 2)
        self.assertEqual(respuesta.context["pendientes"], 1)

    def test_los_datos_de_otro_publicador_no_alteran_los_totales(self):
        antes = self.client.get(self.url).context["total"]
        inmueble(self.otro, titulo="Ajena 3")

        self.assertEqual(self.client.get(self.url).context["total"], antes)

    def test_cada_publicador_ve_sus_propios_numeros(self):
        self.client.force_login(self.otro)

        respuesta = self.client.get(self.url)

        self.assertEqual(respuesta.context["total"], 2)
        self.assertContains(respuesta, "Ajena 1")
        self.assertNotContains(respuesta, "Mi casa 1")

    # ---- Los totales coinciden con el listado -----------------------------

    def test_los_totales_coinciden_con_su_listado_de_propiedades(self):
        estadisticas = self.client.get(self.url)
        listado = self.client.get(reverse("panel_publicador"))

        self.assertEqual(
            estadisticas.context["total"], len(listado.context["inmuebles"])
        )
        self.assertEqual(
            sum(e["total"] for e in estadisticas.context["estados"]),
            estadisticas.context["total"],
        )
        self.assertEqual(
            sum(t["total"] for t in estadisticas.context["por_tipo"]),
            estadisticas.context["total"],
        )

    def test_totales_por_estado_y_por_tipo(self):
        contexto = self.client.get(self.url).context

        self.assertEqual(
            {e["codigo"]: e["total"] for e in contexto["estados"]},
            {"PENDIENTE": 1, "APROBADA": 2, "RECHAZADA": 0, "DEVUELTA": 0},
        )
        self.assertEqual(
            {t["codigo"]: t["total"] for t in contexto["por_tipo"]},
            {"CASA": 2, "APARTAMENTO": 1},
        )

    def test_precio_promedio_de_sus_propiedades(self):
        resumen = self.client.get(self.url).context["resumen"]

        # (400M + 200M + 90M) / 3
        self.assertEqual(resumen["promedio"], Decimal("230000000.00"))
        self.assertEqual(resumen["minimo"], Decimal("90000000"))
        self.assertEqual(resumen["maximo"], Decimal("400000000"))

    def test_muestra_la_grafica(self):
        respuesta = self.client.get(self.url)

        self.assertContains(respuesta, "barra-relleno")
        self.assertContains(respuesta, "Por estado de revisión")

    # ---- Favoritos y solicitudes (tablas de Java) -------------------------

    def crear_interes_en_java(self):
        """Datos como los que dejaría la aplicación Java, enlazados por java_id."""
        ahora = timezone.now()
        UsuarioJava.objects.bulk_create([
            UsuarioJava(id=n, nombre=f"U{n}", apellido="X", email=f"u{n}@x.com",
                        password="x", rol="CLIENTE", fecha_registro=ahora, activo=True)
            for n in (1, 2, 3)
        ])
        dueno = UsuarioJava.objects.get(pk=1)

        def en_java(un_inmueble):
            return InmuebleJava(
                id=un_inmueble.java_id, titulo=un_inmueble.titulo,
                precio=un_inmueble.precio, direccion="x", tipo="CASA",
                operacion="VENTA", estado="DISPONIBLE",
                estado_publicacion="APROBADA", fecha_publicacion=ahora,
                propietario=dueno,
            )

        InmuebleJava.objects.bulk_create(
            [en_java(i) for i in (self.casa1, self.casa2, self.apto, self.ajeno2)]
        )
        favorito = lambda u, i: FavoritoJava(usuario_id=u, inmueble_id=i.java_id,
                                             fecha_agregado=ahora)
        solicitud = lambda u, i: SolicitudJava(usuario_id=u, inmueble_id=i.java_id,
                                               mensaje="Hola", estado="PENDIENTE",
                                               fecha_solicitud=ahora)

        # casa1: 3 favoritos y 1 solicitud (interés 4); casa2: 1 favorito;
        # apto: nada. La ajena tiene muchos, pero no son de este publicador.
        FavoritoJava.objects.bulk_create(
            [favorito(1, self.casa1), favorito(2, self.casa1), favorito(3, self.casa1),
             favorito(1, self.casa2)]
            + [favorito(u, self.ajeno2) for u in (1, 2, 3)]
        )
        SolicitudJava.objects.bulk_create(
            [solicitud(1, self.casa1)] + [solicitud(2, self.ajeno2)] * 5
        )

    def test_muestra_favoritos_y_solicitudes_de_cada_propiedad(self):
        self.crear_interes_en_java()

        respuesta = self.client.get(self.url)
        contexto = respuesta.context

        self.assertTrue(contexto["interes_disponible"])
        por_titulo = {i.titulo: i for i in contexto["inmuebles"]}

        self.assertEqual((por_titulo["Mi casa 1"].favoritos, por_titulo["Mi casa 1"].solicitudes), (3, 1))
        self.assertEqual((por_titulo["Mi casa 2"].favoritos, por_titulo["Mi casa 2"].solicitudes), (1, 0))
        self.assertEqual((por_titulo["Mi apto"].favoritos, por_titulo["Mi apto"].solicitudes), (0, 0))

        # Solo cuenta lo propio: los favoritos de la propiedad ajena no suman.
        self.assertEqual(contexto["total_favoritos"], 4)
        self.assertEqual(contexto["total_solicitudes"], 1)
        self.assertContains(respuesta, "Favoritos recibidos")

    def test_ordena_las_propiedades_por_el_interes_que_generan(self):
        self.crear_interes_en_java()

        titulos = [i.titulo for i in self.client.get(self.url).context["inmuebles"]]

        self.assertEqual(titulos, ["Mi casa 1", "Mi casa 2", "Mi apto"])

    def test_si_las_tablas_de_java_fallan_el_reporte_sigue_funcionando(self):
        with mock.patch("publications.reportes._contar_por_inmueble_java",
                        side_effect=DatabaseError("tabla inexistente")):
            respuesta = self.client.get(self.url)

        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(respuesta.context["interes_disponible"])
        self.assertContains(respuesta, "no están disponibles en este entorno")
        self.assertNotContains(respuesta, "Favoritos recibidos")
        self.assertContains(respuesta, "Mi casa 1")

    # ---- Sin propiedades ------------------------------------------------------

    def test_un_publicador_sin_propiedades_ve_un_mensaje(self):
        nuevo = usuario("nuevo@demo.com", GRUPO_PUBLICADOR)
        self.client.force_login(nuevo)

        respuesta = self.client.get(self.url)

        self.assertContains(respuesta, "Todavía no tienes inmuebles publicados")
        self.assertNotContains(respuesta, "<table")
        self.assertEqual(respuesta.context["total"], 0)

    def test_hay_acceso_desde_el_panel_y_el_menu(self):
        respuesta = self.client.get(reverse("panel_publicador"))

        self.assertContains(respuesta, reverse("mis_estadisticas"))
