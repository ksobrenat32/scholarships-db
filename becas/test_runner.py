import shutil
import tempfile

from django.conf import settings
from django.test.runner import DiscoverRunner


class BecasTestRunner(DiscoverRunner):
    """Runs tests with a temporary MEDIA_ROOT and no static manifest."""

    def setup_test_environment(self, **kwargs):
        self._old_media_root = settings.MEDIA_ROOT
        self._old_storages = settings.STORAGES
        self._media_root = tempfile.mkdtemp()
        settings.MEDIA_ROOT = self._media_root
        # {% static %} has no collected manifest during tests.
        settings.STORAGES = {
            **settings.STORAGES,
            'staticfiles': {
                'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage',
            },
        }
        super().setup_test_environment(**kwargs)

    def teardown_test_environment(self, **kwargs):
        settings.MEDIA_ROOT = self._old_media_root
        settings.STORAGES = self._old_storages
        shutil.rmtree(self._media_root, ignore_errors=True)
        super().teardown_test_environment(**kwargs)
