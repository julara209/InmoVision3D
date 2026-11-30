from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from publications.sincronizacion import eliminar_huerfanos, importar_desde_java


class Command(BaseCommand):
    help = (
        "Trae a Django los inmuebles publicados en Spring Boot que aún no tienen "
        "copia (quedan pendientes de revisión). Es seguro ejecutarlo varias veces."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--limpiar",
            action="store_true",
            help="Además borra de Django los inmuebles que ya no existen en Spring Boot.",
        )

    def handle(self, *args, **opciones):
        try:
            resumen = importar_desde_java()
            borrados = eliminar_huerfanos() if opciones["limpiar"] else 0
        except DatabaseError as error:
            raise CommandError(
                "No se pudo leer la base de datos de Spring Boot. Inicia primero la "
                f"aplicación Java para que cree las tablas. Detalle: {error}"
            )

        self.stdout.write(self.style.SUCCESS(
            f"Importados desde Spring Boot: {resumen['nuevos']}"
        ))
        if opciones["limpiar"]:
            self.stdout.write(f"Copias huérfanas eliminadas: {borrados}")
        elif resumen["huerfanos"]:
            self.stdout.write(self.style.WARNING(
                f"{resumen['huerfanos']} inmueble(s) ya no existen en Spring Boot "
                "(usa --limpiar para quitarlos)."
            ))
