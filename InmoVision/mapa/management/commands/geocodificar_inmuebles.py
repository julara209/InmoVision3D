from django.core.management.base import BaseCommand

from mapa.geocodificacion import geocodificar_lote
from publications.models import Inmueble
from publications.sincronizacion import sincronizar_sin_errores


class Command(BaseCommand):
    help = (
        "Ubica en el mapa los inmuebles que aún no tienen coordenadas, usando la "
        "API de geocodificación Nominatim (OpenStreetMap) con su dirección. "
        "Por defecto solo los aprobados, que son los que muestra el mapa."
    )

    def add_arguments(self, parser):
        parser.add_argument("--todos", action="store_true",
                            help="Incluir también los que aún no están aprobados.")
        parser.add_argument("--forzar", action="store_true",
                            help="Volver a consultar los que ya tienen ubicación.")
        parser.add_argument("--limite", type=int, default=None,
                            help="Máximo de inmuebles a procesar en esta ejecución.")
        parser.add_argument("--simular", action="store_true",
                            help="Consulta el servicio pero NO guarda nada.")

    def handle(self, *args, **opciones):
        sincronizar_sin_errores()  # que cada inmueble de Spring tenga su copia

        inmuebles = Inmueble.objects.all().order_by("id")

        if not opciones["todos"]:
            inmuebles = inmuebles.filter(estado_revision=Inmueble.EstadoRevision.APROBADA)

        if not opciones["forzar"]:
            inmuebles = inmuebles.filter(ubicacion__isnull=True)

        if opciones["limite"]:
            inmuebles = inmuebles[: opciones["limite"]]

        inmuebles = list(inmuebles)

        if not inmuebles:
            self.stdout.write("No hay inmuebles por ubicar.")
            return

        self.stdout.write(
            f"Consultando el servicio de mapas para {len(inmuebles)} inmueble(s) "
            "(una consulta por segundo)..."
        )

        resultado = geocodificar_lote(
            inmuebles,
            forzar=opciones["forzar"],
            guardar=not opciones["simular"],
        )

        verbo = "Se ubicarían" if opciones["simular"] else "Ubicados"
        self.stdout.write(self.style.SUCCESS(f"{verbo}: {len(resultado.ubicados)}"))

        if resultado.omitidos:
            self.stdout.write(f"Omitidos (ya tenían ubicación): {len(resultado.omitidos)}")

        if resultado.sin_resultado:
            self.stdout.write(self.style.WARNING(
                f"Sin resultado (revisa la dirección o ponlas a mano en el panel): "
                f"{len(resultado.sin_resultado)}"
            ))
            for inmueble in resultado.sin_resultado[:10]:
                self.stdout.write(f"  - #{inmueble.pk} {inmueble.titulo} ({inmueble.direccion}, {inmueble.ciudad})")

        if resultado.errores:
            self.stdout.write(self.style.ERROR(f"Con error: {len(resultado.errores)}"))
            for inmueble, mensaje in resultado.errores[:10]:
                self.stdout.write(f"  - #{inmueble.pk} {inmueble.titulo}: {mensaje}")

        if resultado.interrumpido:
            self.stdout.write(self.style.ERROR(f"Proceso detenido: {resultado.interrumpido}"))

        self.stdout.write("Datos de mapa © colaboradores de OpenStreetMap.")
