from django.core.management.base import BaseCommand
from django.db import DatabaseError, connection

from mapa.models import UbicacionInmueble
from publications.models import Inmueble
from publications.sincronizacion import sincronizar_sin_errores


class Command(BaseCommand):
    help = (
        "Rescata las coordenadas guardadas por el módulo Django anterior (tabla "
        "core_ubicacioninmueble) y las pasa a mapa_ubicacioninmueble. Solo hace falta "
        "si ya habías cargado ubicaciones con ese módulo."
    )

    def handle(self, *args, **opciones):
        if "core_ubicacioninmueble" not in connection.introspection.table_names():
            self.stdout.write("No existe la tabla core_ubicacioninmueble: no hay nada que importar.")
            return

        sincronizar_sin_errores()  # asegura que cada inmueble de Java tenga su copia

        copiadas = omitidas = 0
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT inmueble_id, latitud, longitud FROM core_ubicacioninmueble")
                filas = cursor.fetchall()
        except DatabaseError as error:
            self.stderr.write(f"No se pudo leer core_ubicacioninmueble: {error}")
            return

        for java_id, latitud, longitud in filas:
            inmueble = Inmueble.objects.filter(java_id=java_id).first()
            if inmueble is None:
                omitidas += 1
                continue
            UbicacionInmueble.objects.update_or_create(
                inmueble=inmueble, defaults={"latitud": latitud, "longitud": longitud}
            )
            copiadas += 1

        self.stdout.write(self.style.SUCCESS(
            f"Ubicaciones copiadas: {copiadas}. Omitidas (el inmueble ya no existe): {omitidas}."
        ))
