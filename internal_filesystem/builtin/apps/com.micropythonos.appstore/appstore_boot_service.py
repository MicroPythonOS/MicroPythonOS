import logging

from mpos import AppManager, Service

logger = logging.getLogger(__name__)

try:
    from appstore_core import AppUpdateManager
except ImportError as e:
    AppUpdateManager = None
    logger.error("appstore_core unavailable: %s", e)


class AppStoreService(Service):

    def onStart(self, intent):
        try:
            if AppManager.recover_interrupted_install():
                AppManager.refresh_apps()
        except Exception as e:
            logger.warning("recovering an interrupted install failed: %s", e)
        if AppUpdateManager is None:
            return
        AppUpdateManager.get_instance().start()

    def onDestroy(self):
        if AppUpdateManager is None:
            return
        AppUpdateManager.get_instance().stop()
