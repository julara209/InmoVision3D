"""
Pruebas de la conexión entre Django y Spring Boot:

* Inicio de sesión único (correo y contraseña BCrypt de la tabla `usuarios` de Java).
* Sincronización: lo publicado en Spring llega a Django y la decisión del
  administrador vuelve a la tabla real de Java.
* Flujo completo: publicar en Spring -> revisar en Django -> visible en Spring.
"""
from decimal import Decimal
from io import StringIO

import bcrypt
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from inmovision_java.models import (
    ImagenInmuebleJava,
    InmuebleJava,
    Plano2DJava,
    UsuarioJava,
)

from .models import Inmueble
from .roles import GRUPO_ADMINISTRADOR, GRUPO_CLIENTE, GRUPO_PUBLICADOR
from .sincronizacion import (
    escribir_revision_en_java,
    eliminar_huerfanos,
    importar_desde_java,
)

User = get_user_model()
CLAVE = "ClaveDeSpring#2026"


def hash_de_spring(clave):
    """Spring (BCryptPasswordEncoder) genera hashes que empiezan por $2a$."""
    hash_ = bcrypt.hashpw(clave.encode(), bcrypt.gensalt(rounds=4)).decode()
    return "$2a$" + hash_[4:]


def usuario_java(email, rol, clave=CLAVE, activo=True, nombre="Ana"):
    UsuarioJava.objects.bulk_create([UsuarioJava(
        nombre=nombre, apellido="Pérez", email=email, password=hash_de_spring(clave),
        telefono="3001112233", rol=rol, fecha_registro=timezone.now(), activo=activo,
    )])
    return UsuarioJava.objects.get(email=email)


def inmueble_java(propietario, titulo="Casa nueva", estado_publicacion="PENDIENTE", **extra):
    datos = dict(
        titulo=titulo, precio=Decimal("250000000.00"), direccion="Calle 1 # 2-3",
        ciudad="Bogotá", tipo="CASA", operacion="VENTA", estado="DISPONIBLE",
        estado_publicacion=estado_publicacion, fecha_publicacion=timezone.now(),
        propietario=propietario,
    )
    datos.update(extra)
    InmuebleJava.objects.bulk_create([InmuebleJava(**datos)])
    return InmuebleJava.objects.get(titulo=titulo)


def entrar(cliente, correo, clave=CLAVE):
    return cliente.post(reverse("login"), {"username": correo, "password": clave})


# ---------------------------------------------------------------------------
# Inicio de sesión único
# ---------------------------------------------------------------------------

class InicioSesionUnicoTests(TestCase):

    def test_un_admin_de_spring_entra_a_django_con_su_clave_de_spring(self):
        usuario_java("admin@inmo.com", "ADMIN")

        respuesta = entrar(self.client, "admin@inmo.com")

        self.assertEqual(respuesta.status_code, 302)
        usuario = User.objects.get(username="admin@inmo.com")
        self.assertTrue(usuario.groups.filter(name=GRUPO_ADMINISTRADOR).exists())
        self.assertTrue(usuario.is_staff)
        self.assertFalse(usuario.is_superuser)
        self.assertFalse(usuario.has_usable_password(), "Django no guarda la clave de Java")

    def test_el_correo_no_distingue_mayusculas(self):
        usuario_java("Admin@Inmo.com", "ADMIN")

        self.assertEqual(entrar(self.client, "ADMIN@inmo.COM").status_code, 302)

    def test_cada_rol_de_java_queda_en_su_grupo(self):
        casos = {"PUBLICADOR": GRUPO_PUBLICADOR, "CLIENTE": GRUPO_CLIENTE}
        for rol, grupo in casos.items():
            correo = f"{rol.lower()}@inmo.com"
            usuario_java(correo, rol)
            entrar(self.client, correo)
            usuario = User.objects.get(username=correo)
            self.assertEqual(
                list(usuario.groups.values_list("name", flat=True)), [grupo]
            )
            self.assertFalse(usuario.is_staff, f"{rol} no debe entrar a /admin/")
            self.client.logout()

    def test_clave_incorrecta_no_entra_ni_crea_usuario(self):
        usuario_java("ana@inmo.com", "CLIENTE")

        respuesta = entrar(self.client, "ana@inmo.com", "otra-clave-1")

        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(User.objects.filter(username="ana@inmo.com").exists())

    def test_usuario_desactivado_en_spring_no_entra(self):
        usuario_java("baja@inmo.com", "CLIENTE", activo=False)

        respuesta = entrar(self.client, "baja@inmo.com")

        self.assertEqual(respuesta.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_correo_inexistente_no_entra(self):
        self.assertEqual(entrar(self.client, "nadie@inmo.com").status_code, 200)

    def test_clave_muy_larga_no_rompe_el_login(self):
        usuario_java("ana@inmo.com", "CLIENTE")

        respuesta = entrar(self.client, "ana@inmo.com", "x" * 200)

        self.assertEqual(respuesta.status_code, 200)

    def test_si_cambia_el_rol_en_spring_cambia_en_django_al_volver_a_entrar(self):
        java = usuario_java("ana@inmo.com", "ADMIN")
        entrar(self.client, "ana@inmo.com")
        self.client.logout()

        UsuarioJava.objects.filter(pk=java.pk).update(rol="CLIENTE")
        entrar(self.client, "ana@inmo.com")

        usuario = User.objects.get(username="ana@inmo.com")
        self.assertEqual(
            list(usuario.groups.values_list("name", flat=True)), [GRUPO_CLIENTE]
        )
        self.assertFalse(usuario.is_staff)

    def test_un_superusuario_propio_de_django_no_pierde_el_acceso(self):
        User.objects.create_superuser("jefe@inmo.com", "jefe@inmo.com", "ClaveLocal#2026")
        usuario_java("jefe@inmo.com", "CLIENTE")

        entrar(self.client, "jefe@inmo.com")

        self.assertTrue(User.objects.get(username="jefe@inmo.com").is_staff)

    def test_los_usuarios_solo_de_django_siguen_entrando(self):
        User.objects.create_user("local@inmo.com", "local@inmo.com", "ClaveLocal#2026")

        respuesta = entrar(self.client, "local@inmo.com", "ClaveLocal#2026")

        self.assertEqual(respuesta.status_code, 302)

    def test_las_publicaciones_previas_quedan_a_nombre_del_usuario_al_entrar(self):
        Inmueble.objects.create(
            java_id=501, titulo="Previa", precio=1, direccion="x", tipo="CASA",
            operacion="VENTA", propietario_email="Ana@Inmo.com",
        )
        usuario_java("ana@inmo.com", "PUBLICADOR")

        entrar(self.client, "ana@inmo.com")

        self.assertEqual(
            Inmueble.objects.get(java_id=501).publicador.username, "ana@inmo.com"
        )


# ---------------------------------------------------------------------------
# Registro
# ---------------------------------------------------------------------------

class RegistroEnSpringTests(TestCase):

    def test_el_registro_de_django_envia_a_spring(self):
        respuesta = self.client.get(reverse("registro"))

        self.assertRedirects(
            respuesta, "http://localhost:8080/auth/registro", fetch_redirect_response=False
        )

    @override_settings(SPRING_BASE_URL="http://spring.test:9090")
    def test_usa_la_direccion_de_spring_configurada(self):
        respuesta = self.client.get(reverse("registro"))

        self.assertEqual(respuesta["Location"], "http://spring.test:9090/auth/registro")


# ---------------------------------------------------------------------------
# Sincronización
# ---------------------------------------------------------------------------

class SincronizacionTests(TestCase):

    def setUp(self):
        self.ana = usuario_java("ana@inmo.com", "PUBLICADOR")

    def test_un_inmueble_nuevo_de_spring_llega_a_django_pendiente(self):
        inmueble_java(self.ana, "Casa nueva")

        resumen = importar_desde_java()

        self.assertEqual(resumen["nuevos"], 1)
        copia = Inmueble.objects.get(titulo="Casa nueva")
        self.assertEqual(copia.estado_revision, Inmueble.EstadoRevision.PENDIENTE)
        self.assertEqual(copia.propietario_email, "ana@inmo.com")
        self.assertEqual(copia.precio, Decimal("250000000.00"))

    def test_importar_dos_veces_no_duplica(self):
        inmueble_java(self.ana)
        importar_desde_java()

        self.assertEqual(importar_desde_java()["nuevos"], 0)
        self.assertEqual(Inmueble.objects.count(), 1)

    def test_conserva_el_estado_que_ya_tenia_en_java(self):
        inmueble_java(self.ana, "Vieja", estado_publicacion="APROBADA")

        importar_desde_java()

        self.assertEqual(
            Inmueble.objects.get(titulo="Vieja").estado_revision,
            Inmueble.EstadoRevision.APROBADA,
        )

    def test_copia_imagenes_y_planos_con_direccion_completa_de_spring(self):
        java = inmueble_java(self.ana)
        ImagenInmuebleJava.objects.bulk_create([
            ImagenInmuebleJava(inmueble=java, url="/uploads/inmuebles/a.jpg", principal=True),
        ])
        Plano2DJava.objects.bulk_create([
            Plano2DJava(inmueble=java, nombre="Piso 1", url="/uploads/planos/p.png",
                        numero_piso=1, datos_3d='{"muros": []}'),
        ])

        importar_desde_java()

        copia = Inmueble.objects.get()
        self.assertEqual(
            copia.imagenes.get().url, "http://localhost:8080/uploads/inmuebles/a.jpg"
        )
        self.assertTrue(copia.imagenes.get().principal)
        self.assertEqual(copia.planos.get().piso, 1)
        self.assertEqual(copia.planos.get().datos3d, "", "el JSON 3D pesado no se copia")

    def test_enlaza_al_publicador_si_ya_tiene_cuenta_en_django(self):
        usuario = User.objects.create_user("ana@inmo.com", "ana@inmo.com")
        inmueble_java(self.ana)

        importar_desde_java()

        self.assertEqual(Inmueble.objects.get().publicador, usuario)

    def test_cuenta_y_elimina_las_copias_cuyo_inmueble_se_borro_en_spring(self):
        java = inmueble_java(self.ana)
        importar_desde_java()
        InmuebleJava.objects.filter(pk=java.pk).delete()

        self.assertEqual(importar_desde_java()["huerfanos"], 1)
        self.assertEqual(eliminar_huerfanos(), 1)
        self.assertEqual(Inmueble.objects.count(), 0)

    def test_la_decision_se_escribe_en_java(self):
        java = inmueble_java(self.ana)
        importar_desde_java()
        copia = Inmueble.objects.get()
        copia.estado_revision = Inmueble.EstadoRevision.DEVUELTA
        copia.observacion_revision = "Falta la foto de la fachada"

        self.assertTrue(escribir_revision_en_java(copia))

        java.refresh_from_db()
        self.assertEqual(java.estado_publicacion, "DEVUELTA")
        self.assertEqual(java.observacion_revision, "Falta la foto de la fachada")

    def test_solo_se_tocan_las_dos_columnas_de_revision(self):
        java = inmueble_java(self.ana, "Original")
        importar_desde_java()
        copia = Inmueble.objects.get()
        copia.titulo = "Titulo cambiado en Django"
        copia.estado_revision = Inmueble.EstadoRevision.APROBADA

        escribir_revision_en_java(copia)

        java.refresh_from_db()
        self.assertEqual(java.titulo, "Original")
        self.assertEqual(java.estado_publicacion, "APROBADA")
        self.assertIsNone(java.observacion_revision)

    def test_devuelve_false_si_el_inmueble_no_existe_en_java(self):
        copia = Inmueble.objects.create(
            java_id=987654, titulo="Sin Java", precio=1, direccion="x",
            tipo="CASA", operacion="VENTA",
        )

        self.assertFalse(escribir_revision_en_java(copia))

    def test_el_comando_importa_y_avisa_de_huerfanos(self):
        inmueble_java(self.ana)
        salida = StringIO()

        call_command("sincronizar_java", stdout=salida)

        self.assertIn("Importados desde Spring Boot: 1", salida.getvalue())
        self.assertEqual(Inmueble.objects.count(), 1)

    def test_el_comando_limpiar_borra_huerfanos(self):
        Inmueble.objects.create(
            java_id=987654, titulo="Sin Java", precio=1, direccion="x",
            tipo="CASA", operacion="VENTA",
        )
        salida = StringIO()

        call_command("sincronizar_java", "--limpiar", stdout=salida)

        self.assertIn("huérfanas eliminadas: 1", salida.getvalue())
        self.assertEqual(Inmueble.objects.count(), 0)


# ---------------------------------------------------------------------------
# Flujo completo: publicar en Spring -> revisar en Django -> visible en Spring
# ---------------------------------------------------------------------------

LISTA = "/admin/publications/inmueble/"


def accion(cliente, nombre, *pks):
    return cliente.post(
        LISTA,
        {"action": nombre, "_selected_action": [str(pk) for pk in pks]},
        follow=True,
    )


class FlujoDeAprobacionTests(TestCase):

    def setUp(self):
        self.admin = usuario_java("admin@inmo.com", "ADMIN", nombre="Admin")
        self.ana = usuario_java("ana@inmo.com", "PUBLICADOR")
        self.java = inmueble_java(self.ana, "Casa de Ana")

    def _entrar_como_admin(self):
        entrar(self.client, "admin@inmo.com")

    def test_el_admin_ve_en_su_cola_lo_publicado_en_spring(self):
        self._entrar_como_admin()

        respuesta = self.client.get(LISTA)

        self.assertContains(respuesta, "Casa de Ana")
        self.assertContains(respuesta, "Se importaron 1 inmueble(s)")

    def test_aprobar_en_django_lo_aprueba_en_la_tabla_de_spring(self):
        self._entrar_como_admin()
        self.client.get(LISTA)
        copia = Inmueble.objects.get(titulo="Casa de Ana")

        accion(self.client, "aprobar_publicaciones", copia.pk)

        self.java.refresh_from_db()
        self.assertEqual(self.java.estado_publicacion, "APROBADA")
        copia.refresh_from_db()
        self.assertEqual(copia.estado_revision, Inmueble.EstadoRevision.APROBADA)
        self.assertEqual(copia.administrador_revisor.username, "admin@inmo.com")

    def test_rechazar_escribe_la_observacion_que_spring_le_muestra_al_publicador(self):
        self._entrar_como_admin()
        self.client.get(LISTA)
        copia = Inmueble.objects.get(titulo="Casa de Ana")
        copia.observacion_revision = "Precio fuera de mercado"
        copia.save()

        accion(self.client, "rechazar_publicaciones", copia.pk)

        self.java.refresh_from_db()
        self.assertEqual(self.java.estado_publicacion, "RECHAZADA")
        self.assertEqual(self.java.observacion_revision, "Precio fuera de mercado")

    def test_rechazar_sin_observacion_no_cambia_nada_en_spring(self):
        self._entrar_como_admin()
        self.client.get(LISTA)
        copia = Inmueble.objects.get(titulo="Casa de Ana")

        accion(self.client, "rechazar_publicaciones", copia.pk)

        self.java.refresh_from_db()
        self.assertEqual(self.java.estado_publicacion, "PENDIENTE")

    def test_una_observacion_mas_larga_que_la_columna_de_java_se_rechaza(self):
        self._entrar_como_admin()
        self.client.get(LISTA)
        copia = Inmueble.objects.get(titulo="Casa de Ana")
        copia.observacion_revision = "x" * 501
        copia.save()

        respuesta = accion(self.client, "devolver_publicaciones", copia.pk)

        self.assertContains(respuesta, "no puede superar los 500")
        self.java.refresh_from_db()
        self.assertEqual(self.java.estado_publicacion, "PENDIENTE")

    def test_un_admin_no_revisa_sus_propias_publicaciones(self):
        propia = inmueble_java(self.admin, "Casa del admin")
        self._entrar_como_admin()
        self.client.get(LISTA)
        Inmueble.objects.get(titulo="Casa del admin")  # ya importada y enlazada

        accion(self.client, "aprobar_publicaciones", Inmueble.objects.get(titulo="Casa del admin").pk)

        propia.refresh_from_db()
        self.assertEqual(propia.estado_publicacion, "PENDIENTE")

    def test_aprobar_algo_que_ya_no_existe_en_spring_avisa(self):
        self._entrar_como_admin()
        self.client.get(LISTA)
        copia = Inmueble.objects.get(titulo="Casa de Ana")
        InmuebleJava.objects.filter(pk=self.java.pk).delete()

        respuesta = accion(self.client, "aprobar_publicaciones", copia.pk)

        self.assertContains(respuesta, "No existen en Spring Boot")

    def test_el_publicador_ve_en_su_panel_lo_que_publico_en_spring(self):
        entrar(self.client, "ana@inmo.com")

        respuesta = self.client.get(reverse("panel_publicador"))

        self.assertContains(respuesta, "Casa de Ana")

    def test_un_publicador_ve_la_devolucion_de_su_inmueble(self):
        entrar(self.client, "ana@inmo.com")
        self.client.get(reverse("panel_publicador"))
        copia = Inmueble.objects.get(titulo="Casa de Ana")
        copia.estado_revision = Inmueble.EstadoRevision.DEVUELTA
        copia.observacion_revision = "Sube mejores fotos"
        copia.save()

        respuesta = self.client.get(reverse("mis_observaciones"))

        self.assertContains(respuesta, "Sube mejores fotos")

    def test_el_catalogo_de_django_solo_muestra_lo_aprobado(self):
        inmueble_java(self.ana, "Ya aprobada", estado_publicacion="APROBADA")
        entrar(self.client, "ana@inmo.com")

        respuesta = self.client.get(reverse("catalogo"))

        self.assertContains(respuesta, "Ya aprobada")
        self.assertNotContains(respuesta, "Casa de Ana")

    def test_un_publicador_no_entra_a_la_revision(self):
        entrar(self.client, "ana@inmo.com")

        # Un publicador no es staff: Django lo manda al login del admin.
        respuesta = self.client.get(LISTA)

        self.assertEqual(respuesta.status_code, 302)
        self.assertIn("/admin/login/", respuesta["Location"])

    def test_el_menu_de_django_enlaza_con_spring_y_con_el_mapa(self):
        entrar(self.client, "ana@inmo.com")

        respuesta = self.client.get(reverse("panel_publicador"))

        self.assertContains(respuesta, "http://localhost:8080/inmuebles/publicar")
        self.assertContains(respuesta, reverse("mapa"))


# ---------------------------------------------------------------------------
# Carga masiva CSV: los inmuebles se crean también en la base de Spring Boot
# ---------------------------------------------------------------------------

from django.core.files.uploadedfile import SimpleUploadedFile  # noqa: E402

CABECERA = "titulo,descripcion,precio,direccion,ciudad,tipo,operacion,area,habitaciones,banos\n"


def subir_csv(cliente, filas, cabecera=CABECERA):
    archivo = SimpleUploadedFile("lote.csv", (cabecera + filas).encode("utf-8"))
    return cliente.post(reverse("cargar_inmuebles_csv"), {"archivo": archivo})


class CargaCsvEnJavaTests(TestCase):

    def setUp(self):
        self.ana = usuario_java("ana@inmo.com", "PUBLICADOR")
        entrar(self.client, "ana@inmo.com")

    def test_sin_java_id_el_inmueble_se_crea_en_la_tabla_de_spring_pendiente(self):
        respuesta = subir_csv(self.client, "Casa CSV,Linda,300000000,Calle 9,Bogota,CASA,VENTA,90,3,2\n")

        self.assertContains(respuesta, "1 inmueble(s) cargado(s)")
        java = InmuebleJava.objects.get(titulo="Casa CSV")
        self.assertEqual(java.estado_publicacion, "PENDIENTE")
        self.assertEqual(java.estado, "DISPONIBLE")
        self.assertEqual(java.propietario_id, self.ana.pk)
        self.assertEqual(java.precio, Decimal("300000000"))
        copia = Inmueble.objects.get(titulo="Casa CSV")
        self.assertEqual(copia.java_id, java.pk)
        self.assertEqual(copia.publicador.username, "ana@inmo.com")
        self.assertEqual(copia.propietario_java_id, self.ana.pk)

    def test_varios_inmuebles_reciben_ids_distintos_de_java(self):
        subir_csv(self.client,
                  "Uno,d,100,Calle 1,Bogota,CASA,VENTA,50,1,1\nDos,d,200,Calle 2,Chia,APARTAMENTO,ARRIENDO,60,2,1\n")

        self.assertEqual(InmuebleJava.objects.count(), 2)
        self.assertEqual(
            set(Inmueble.objects.values_list("java_id", flat=True)),
            set(InmuebleJava.objects.values_list("pk", flat=True)),
        )

    def test_si_una_fila_es_invalida_no_se_crea_nada_ni_en_java(self):
        respuesta = subir_csv(self.client,
                              "Buena,d,100,Calle 1,Bogota,CASA,VENTA,50,1,1\nMala,d,100,Calle 2,Bogota,CASTILLO,VENTA,50,1,1\n")

        self.assertContains(respuesta, "Fila 3")
        self.assertEqual(InmuebleJava.objects.count(), 0)
        self.assertEqual(Inmueble.objects.count(), 0)

    def test_quien_no_tiene_cuenta_en_spring_debe_indicar_java_id(self):
        self.client.logout()
        publicador = User.objects.create_user("local@inmo.com", "local@inmo.com", CLAVE)
        publicador.groups.add(Group.objects.get(name=GRUPO_PUBLICADOR))
        entrar(self.client, "local@inmo.com")

        respuesta = subir_csv(self.client, "Casa,d,100,Calle 1,Bogota,CASA,VENTA,50,1,1\n")

        self.assertContains(respuesta, "Tu cuenta no existe en Spring Boot")
        self.assertEqual(InmuebleJava.objects.count(), 0)

    def test_con_java_id_sigue_funcionando_como_antes(self):
        subir_csv(self.client,
                  "java_id," + CABECERA.rstrip("\n") + ",estado_comercial\n"
                  "880001,Con id,d,100,Calle 1,Bogota,CASA,VENTA,50,1,1,RESERVADO\n",
                  cabecera="")

        copia = Inmueble.objects.get(java_id=880001)
        self.assertEqual(copia.estado_comercial, "RESERVADO")
        self.assertEqual(InmuebleJava.objects.count(), 0, "con java_id no se crea nada en Java")

    def test_lo_cargado_por_csv_aparece_para_revision_y_al_aprobarse_queda_aprobado_en_spring(self):
        usuario_java("admin@inmo.com", "ADMIN")
        subir_csv(self.client, "Casa CSV,Linda,300000000,Calle 9,Bogota,CASA,VENTA,90,3,2\n")
        self.client.logout()
        entrar(self.client, "admin@inmo.com")

        self.client.get(LISTA)
        accion(self.client, "aprobar_publicaciones", Inmueble.objects.get(titulo="Casa CSV").pk)

        self.assertEqual(InmuebleJava.objects.get(titulo="Casa CSV").estado_publicacion, "APROBADA")
