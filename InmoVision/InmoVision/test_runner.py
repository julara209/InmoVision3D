from django.apps import apps
from django.test.runner import DiscoverRunner


class EjecutorConTablasJava(DiscoverRunner):
    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)

        self._modelos_java = list(
            apps.get_app_config("inmovision_java").get_models()
        )

        for modelo in self._modelos_java:
            modelo._meta.managed = True

    def teardown_test_environment(self, **kwargs):
        for modelo in self._modelos_java:
            modelo._meta.managed = False

        super().teardown_test_environment(**kwargs)
