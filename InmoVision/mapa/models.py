from django.core.exceptions import ValidationError
from django.db import models


class UbicacionInmueble(models.Model):
    """
    Coordenadas de un inmueble para el mapa. Es una tabla propia de Django
    (mapa_ubicacioninmueble): la tabla `inmuebles` de Java no se toca. Se enlaza
    con la copia del inmueble en Django, que a su vez apunta al inmueble de Java
    por `java_id`. Solo los inmuebles con ubicación aparecen en el mapa.
    """

    inmueble = models.OneToOneField(
        "publications.Inmueble",
        related_name="ubicacion",
        on_delete=models.CASCADE,
    )
    latitud = models.FloatField(help_text="Entre -90 y 90. Ej: 4.7110")
    longitud = models.FloatField(help_text="Entre -180 y 180. Ej: -74.0721")

    class Meta:
        verbose_name = "ubicación en el mapa"
        verbose_name_plural = "ubicaciones en el mapa"

    def clean(self):
        if self.latitud is not None and not -90 <= self.latitud <= 90:
            raise ValidationError({"latitud": "La latitud debe estar entre -90 y 90."})
        if self.longitud is not None and not -180 <= self.longitud <= 180:
            raise ValidationError({"longitud": "La longitud debe estar entre -180 y 180."})

    def __str__(self):
        return f"{self.latitud}, {self.longitud}"
