import shutil
import tempfile

from django.conf import settings
from django.test.runner import DiscoverRunner


class TempMediaRunner(DiscoverRunner):
    """Runs tests with MEDIA_ROOT in a temporary directory."""

    def setup_test_environment(self, **kwargs):
        self._old_media_root = settings.MEDIA_ROOT
        self._media_root = tempfile.mkdtemp()
        settings.MEDIA_ROOT = self._media_root
        super().setup_test_environment(**kwargs)

    def teardown_test_environment(self, **kwargs):
        settings.MEDIA_ROOT = self._old_media_root
        shutil.rmtree(self._media_root, ignore_errors=True)
        super().teardown_test_environment(**kwargs)
