import logging
from .service import Service
from ..content.app_manager import AppManager

logger = logging.getLogger(__name__)


class WifiBootService(Service):

    def onStart(self, intent):
        import _thread
        from ..net.connectivity_manager import HAS_NETWORK_MODULE, ConnectivityManager
        from ..net.wifi_service import WifiService
        from ..task_manager import TaskManager
        _thread.stack_size(TaskManager.good_stack_size())
        _thread.start_new_thread(WifiService.auto_connect, ())
        if HAS_NETWORK_MODULE:
            ConnectivityManager.get()


class TimeSyncBootService(Service):

    def onStart(self, intent):
        from .. import time
        from ..net import wifi_service
        from ..task_manager import TaskManager
        if wifi_service.HAS_NETWORK_MODULE:
            TaskManager.create_supervised_task(time.retry_time_sync)


class PowerBootService(Service):

    def onStart(self, intent):
        from ..power_manager import PowerManager
        PowerManager.start_policy()


class WebServerBootService(Service):

    def onStart(self, intent):
        from ..webserver.webserver import WebServer
        WebServer.auto_start()


class AIOReplService(Service):

    def onStart(self, intent):
        import aiorepl
        import lvgl as lv
        import mpos
        from ..task_manager import TaskManager

        def asyncio_repl():
            logger.warning("Starting very limited asyncio REPL task. To stop all asyncio tasks and go to real REPL, do: mpos.TaskManager.stop()")
            return aiorepl.task(g={"lv": lv, "mpos": mpos}, prompt=">>> ")
        # restart_on_return: a console that exits quietly for any reason
        # cannot be got back without a power cycle, so treat every exit as
        # something to recover from.
        TaskManager.create_supervised_task(asyncio_repl, restart_on_return=True)


AppManager.register_service("boot_completed", WifiBootService, fullname="com.micropythonos.system")
AppManager.register_service("boot_completed", TimeSyncBootService, fullname="com.micropythonos.system")
AppManager.register_service("boot_completed", PowerBootService, fullname="com.micropythonos.system")
AppManager.register_service("boot_completed", WebServerBootService, fullname="com.micropythonos.system")
AppManager.register_service("boot_completed", AIOReplService, fullname="com.micropythonos.system")
