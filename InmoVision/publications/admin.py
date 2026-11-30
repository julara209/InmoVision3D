
from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, transaction
from django.utils import timezone
from django.utils.html import format_html

from .models import (
    Inmueble,
    ImagenInmueble,
    Plano2D,
    TipoInmuebleCatalogo,
    Modalidad,
    Ubicacion,
)
from mapa.geocodificacion import geocodificar_lote
from mapa.models import UbicacionInmueble

from .roles import es_administrador
from .sincronizacion import (
    MAX_OBSERVACION_JAVA,
    escribir_revision_en_java,
    importar_desde_java,
)


class InmuebleAdminForm(forms.ModelForm):

    class Meta:
        model = Inmueble
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        mensajes = {
            "java_id": "El identificador del inmueble es obligatorio.",
            "titulo": "El título del inmueble es obligatorio.",
            "precio": "El precio del inmueble es obligatorio.",
            "direccion": "La dirección del inmueble es obligatoria.",
            "tipo": "Selecciona el tipo de inmueble.",
            "operacion": "Selecciona la modalidad.",
        }

        for campo, mensaje in mensajes.items():
            if campo in self.fields:
                self.fields[campo].error_messages["required"] = mensaje

        self.fields["precio"].error_messages["invalid"] = (
            "Ingresa un precio válido."
        )

        # Catálogo de tipos de inmueble
        tipos = TipoInmuebleCatalogo.objects.all()

        self.fields["tipo"].choices = [
            ("", "Selecciona un tipo de inmueble")
        ] + [
            (tipo.codigo, tipo.nombre)
            for tipo in tipos
        ]

        # Catálogo de modalidades
        modalidades = Modalidad.objects.all()

        self.fields["operacion"].choices = [
            ("", "Selecciona una modalidad")
        ] + [
            (modalidad.codigo, modalidad.nombre)
            for modalidad in modalidades
        ]

        # Catálogo de ciudades
        ubicaciones = Ubicacion.objects.all()

        self.fields["ciudad"].widget = forms.Select(
            choices=[
                ("", "Selecciona una ciudad")
            ] + [
                (ubicacion.nombre, ubicacion.nombre)
                for ubicacion in ubicaciones
            ]
        )

        self.fields["ciudad"].required = False

    def clean_titulo(self):
        titulo = self.cleaned_data.get("titulo", "").strip()

        if not titulo:
            raise forms.ValidationError(
                "El título del inmueble es obligatorio."
            )

        return titulo

    def clean_direccion(self):
        direccion = self.cleaned_data.get("direccion", "").strip()

        if not direccion:
            raise forms.ValidationError(
                "La dirección del inmueble es obligatoria."
            )

        return direccion

    def clean_precio(self):
        precio = self.cleaned_data.get("precio")

        if precio is not None and precio <= 0:
            raise forms.ValidationError(
                "El precio debe ser mayor que cero."
            )

        return precio

    def clean(self):
        cleaned_data = super().clean()

        area = cleaned_data.get("area")
        habitaciones = cleaned_data.get("habitaciones")
        banos = cleaned_data.get("banos")

        if area is not None and area < 0:
            self.add_error(
                "area",
                "El área no puede ser negativa."
            )

        if habitaciones is not None and habitaciones < 0:
            self.add_error(
                "habitaciones",
                "La cantidad de habitaciones no puede ser negativa."
            )

        if banos is not None and banos < 0:
            self.add_error(
                "banos",
                "La cantidad de baños no puede ser negativa."
            )

        return cleaned_data


class UbicacionInline(admin.StackedInline):
    """Coordenadas del inmueble: solo los inmuebles ubicados salen en el mapa."""

    model = UbicacionInmueble
    fields = ("latitud", "longitud")
    extra = 1
    max_num = 1
    verbose_name = "ubicación en el mapa"
    verbose_name_plural = "ubicación en el mapa"


class ImagenInmuebleInline(admin.TabularInline):
    model = ImagenInmueble
    extra = 0
    fields = ("vista_previa", "url", "descripcion", "principal")
    readonly_fields = ("vista_previa",)

    @admin.display(description="Vista previa")
    def vista_previa(self, obj):
        if not obj or not obj.url:
            return "—"
        return format_html(
            '<a href="{0}" target="_blank" rel="noopener">'
            '<img src="{0}" alt="" '
            'style="height:90px;border-radius:6px;object-fit:cover"></a>',
            obj.url,
        )


class Plano2DInline(admin.TabularInline):
    model = Plano2D
    extra = 0


@admin.register(Inmueble)
class InmuebleAdmin(admin.ModelAdmin):
    form = InmuebleAdminForm

    list_display = (
        "titulo",
        "miniatura",
        "java_id",
        "tipo",
        "operacion",
        "estado_revision",
        "publicador",
        "fecha_recepcion",
        "administrador_revisor",
    )

    list_filter = (
        "estado_revision",
        "publicador",
        "tipo",
        "operacion",
        "estado_comercial",
    )

    search_fields = (
        "titulo",
        "direccion",
        "ciudad",
        "propietario_nombre",
        "propietario_email",
    )

    readonly_fields = (
        "fecha_recepcion",
        "fecha_revision",
        "administrador_revisor",
    )

    inlines = [
        UbicacionInline,
        ImagenInmuebleInline,
        Plano2DInline,
    ]

    actions = [
        "aprobar_publicaciones",
        "rechazar_publicaciones",
        "devolver_publicaciones",
        "ubicar_en_el_mapa",
    ]

    # ------------------------------------------------------------------
    # HU-003: solo el rol Administrador revisa publicaciones.
    # Un publicador (o un cliente) no ve ni modifica nada de este módulo,
    # aunque por error tuviera acceso al sitio de administración.
    # ------------------------------------------------------------------
    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("imagenes")

    @admin.display(description="Foto")
    def miniatura(self, obj):
        imagenes = list(obj.imagenes.all())
        if not imagenes:
            return "—"
        foto = next((i for i in imagenes if i.principal), imagenes[0])
        return format_html(
            '<img src="{}" alt="" '
            'style="height:48px;width:72px;object-fit:cover;border-radius:4px">',
            foto.url,
        )

    def has_module_permission(self, request):
        return es_administrador(request.user) and super().has_module_permission(request)

    def has_view_permission(self, request, obj=None):
        return es_administrador(request.user) and super().has_view_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        return es_administrador(request.user) and super().has_change_permission(request, obj)

    def has_add_permission(self, request):
        return es_administrador(request.user) and super().has_add_permission(request)

    def has_delete_permission(self, request, obj=None):
        return es_administrador(request.user) and super().has_delete_permission(request, obj)

    def changelist_view(self, request, extra_context=None):
        # Antes de listar, trae lo que se publicó en Spring Boot.
        if es_administrador(request.user):
            try:
                resumen = importar_desde_java()
            except DatabaseError:
                resumen = None
                self.message_user(
                    request,
                    "No se pudo leer la base de datos de Spring Boot: ¿ya la "
                    "iniciaste una vez para que cree las tablas?",
                    messages.WARNING,
                )
            if resumen and resumen["nuevos"]:
                self.message_user(
                    request,
                    f"Se importaron {resumen['nuevos']} inmueble(s) publicados en "
                    "Spring Boot. Quedan pendientes de revisión.",
                    messages.INFO,
                )
            if resumen and resumen["huerfanos"]:
                self.message_user(
                    request,
                    f"{resumen['huerfanos']} inmueble(s) ya no existen en Spring Boot. "
                    "Para quitarlos: python manage.py sincronizar_java --limpiar",
                    messages.WARNING,
                )
        return super().changelist_view(request, extra_context)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if change and {"estado_revision", "observacion_revision"} & set(form.changed_data):
            if not escribir_revision_en_java(obj):
                self.message_user(
                    request,
                    "El cambio quedó en Django, pero ese inmueble no existe en Spring Boot.",
                    messages.WARNING,
                )

    def get_actions(self, request):
        if not es_administrador(request.user):
            return {}
        return super().get_actions(request)

    def registrar_revision(self, request, queryset, estado):
        """
        Guarda la decisión del administrador. Devuelve False (sin cambiar
        nada) si algún inmueble seleccionado es del propio revisor: nadie
        aprueba, rechaza ni devuelve sus propias publicaciones.
        """
        if not es_administrador(request.user):
            raise PermissionDenied

        if queryset.filter(publicador=request.user).exists():
            self.message_user(
                request,
                "No puedes revisar tus propias publicaciones.",
                messages.ERROR,
            )
            return False

        if any(
            len(i.observacion_revision or "") > MAX_OBSERVACION_JAVA for i in queryset
        ):
            self.message_user(
                request,
                f"La observación no puede superar los {MAX_OBSERVACION_JAVA} caracteres.",
                messages.ERROR,
            )
            return False

        # Django y Java comparten base de datos: la decisión se guarda en la copia
        # de Django y en la tabla real de Java, o en ninguna de las dos.
        sin_java = []
        with transaction.atomic():
            for inmueble in queryset:
                inmueble.estado_revision = estado
                inmueble.administrador_revisor = request.user
                inmueble.fecha_revision = timezone.now()

                inmueble.save(
                    update_fields=[
                        "estado_revision",
                        "administrador_revisor",
                        "fecha_revision",
                    ]
                )

                if not escribir_revision_en_java(inmueble):
                    sin_java.append(inmueble.titulo)

        if sin_java:
            self.message_user(
                request,
                "No existen en Spring Boot (la decisión solo quedó en Django): "
                + ", ".join(sin_java),
                messages.WARNING,
            )

        return True

    MAX_UBICAR_EN_PANEL = 25

    @admin.action(description="Ubicar en el mapa (OpenStreetMap)")
    def ubicar_en_el_mapa(self, request, queryset):
        """Busca las coordenadas de la dirección con la API Nominatim."""
        if not es_administrador(request.user):
            raise PermissionDenied

        if queryset.count() > self.MAX_UBICAR_EN_PANEL:
            self.message_user(
                request,
                f"Selecciona máximo {self.MAX_UBICAR_EN_PANEL} inmuebles a la vez "
                "(el servicio de mapas permite una consulta por segundo). Para "
                "muchos usa: python manage.py geocodificar_inmuebles",
                messages.ERROR,
            )
            return

        resultado = geocodificar_lote(queryset)

        if resultado.ubicados:
            self.message_user(
                request,
                f"{len(resultado.ubicados)} inmueble(s) ubicado(s) en el mapa.",
                messages.SUCCESS,
            )

        if resultado.omitidos:
            self.message_user(
                request,
                f"{len(resultado.omitidos)} ya tenían ubicación y no se cambiaron.",
                messages.INFO,
            )

        if resultado.sin_resultado:
            nombres = ", ".join(i.titulo for i in resultado.sin_resultado)
            self.message_user(
                request,
                f"No se encontró la dirección de: {nombres}. Escribe las "
                "coordenadas a mano en la sección «Ubicación en el mapa».",
                messages.WARNING,
            )

        for mensaje in sorted({mensaje for _, mensaje in resultado.errores}):
            self.message_user(request, mensaje, messages.ERROR)

        if resultado.interrumpido:
            self.message_user(request, resultado.interrumpido, messages.ERROR)

    @admin.action(description="Aprobar publicaciones seleccionadas")
    def aprobar_publicaciones(self, request, queryset):
        cantidad = queryset.count()

        if not self.registrar_revision(
            request,
            queryset,
            Inmueble.EstadoRevision.APROBADA,
        ):
            return

        self.message_user(
            request,
            f"{cantidad} publicación(es) aprobada(s).",
            messages.SUCCESS,
        )

    @admin.action(description="Rechazar publicaciones seleccionadas")
    def rechazar_publicaciones(self, request, queryset):
        sin_observacion = [
            inmueble.titulo
            for inmueble in queryset
            if not inmueble.observacion_revision.strip()
        ]

        if sin_observacion:
            self.message_user(
                request,
                "No se puede rechazar: escribe una observación para cada publicación seleccionada.",
                messages.ERROR,
            )
            return

        cantidad = queryset.count()

        if not self.registrar_revision(
            request,
            queryset,
            Inmueble.EstadoRevision.RECHAZADA,
        ):
            return

        self.message_user(
            request,
            f"{cantidad} publicación(es) rechazada(s).",
            messages.SUCCESS,
        )

    @admin.action(description="Devolver publicaciones seleccionadas")
    def devolver_publicaciones(self, request, queryset):
        sin_observacion = [
            inmueble.titulo
            for inmueble in queryset
            if not inmueble.observacion_revision.strip()
        ]

        if sin_observacion:
            self.message_user(
                request,
                "No se puede devolver: escribe una observación para cada publicación seleccionada.",
                messages.ERROR,
            )
            return

        cantidad = queryset.count()

        if not self.registrar_revision(
            request,
            queryset,
            Inmueble.EstadoRevision.DEVUELTA,
        ):
            return

        self.message_user(
            request,
            f"{cantidad} publicación(es) devuelta(s).",
            messages.SUCCESS,
        )


@admin.register(TipoInmuebleCatalogo)
class TipoInmuebleCatalogoAdmin(admin.ModelAdmin):
    list_display = ("codigo", "nombre")
    search_fields = ("codigo", "nombre")


@admin.register(Modalidad)
class ModalidadAdmin(admin.ModelAdmin):
    list_display = ("codigo", "nombre")
    search_fields = ("codigo", "nombre")


@admin.register(Ubicacion)
class UbicacionAdmin(admin.ModelAdmin):
    list_display = ("codigo", "nombre")
    search_fields = ("codigo", "nombre")
