"""BLEManager - Bluetooth Low Energy framework for MicroPythonOS."""

import logging
import time

logger = logging.getLogger(__name__)


class ScanResult:
    __slots__ = ("addr_type", "addr", "rssi", "adv_data", "parsed_ad")

    def __init__(self, addr_type, addr, rssi, adv_data, parsed_ad=None):
        self.addr_type = addr_type
        self.addr = addr
        self.rssi = rssi
        self.adv_data = adv_data
        self.parsed_ad = parsed_ad or {}


class BLEManager:
    # IRQ event constants (match MicroPython bluetooth module)
    IRQ_CENTRAL_CONNECT = 1
    IRQ_CENTRAL_DISCONNECT = 2
    IRQ_GATTS_WRITE = 3
    IRQ_GATTS_READ_REQUEST = 4
    IRQ_SCAN_RESULT = 5
    IRQ_SCAN_DONE = 6
    IRQ_PERIPHERAL_CONNECT = 7
    IRQ_PERIPHERAL_DISCONNECT = 8
    IRQ_GATTC_SERVICE_RESULT = 9
    IRQ_GATTC_SERVICE_DONE = 10
    IRQ_GATTC_CHARACTERISTIC_RESULT = 11
    IRQ_GATTC_CHARACTERISTIC_DONE = 12
    IRQ_GATTC_DESCRIPTOR_RESULT = 13
    IRQ_GATTC_DESCRIPTOR_DONE = 14
    IRQ_GATTC_READ_RESULT = 15
    IRQ_GATTC_READ_DONE = 16
    IRQ_GATTC_WRITE_DONE = 17
    IRQ_GATTC_NOTIFY = 18
    IRQ_GATTC_INDICATE = 19
    IRQ_GATTS_INDICATE_DONE = 20
    IRQ_MTU_EXCHANGED = 21
    IRQ_L2CAP_ACCEPT = 22
    IRQ_L2CAP_CONNECT = 23
    IRQ_L2CAP_DISCONNECT = 24
    IRQ_L2CAP_RECV = 25
    IRQ_L2CAP_SEND_READY = 26
    IRQ_CONNECTION_UPDATE = 27
    IRQ_ENCRYPTION_UPDATE = 28
    IRQ_GET_SECRET = 29
    IRQ_SET_SECRET = 30
    IRQ_PASSKEY_ACTION = 31

    # AD structure types
    AD_TYPE_FLAGS = 0x01
    AD_TYPE_SERVICE_UUID_16_INCOMPLETE = 0x02
    AD_TYPE_SERVICE_UUID_16_COMPLETE = 0x03
    AD_TYPE_SERVICE_UUID_32_INCOMPLETE = 0x04
    AD_TYPE_SERVICE_UUID_32_COMPLETE = 0x05
    AD_TYPE_SERVICE_UUID_128_INCOMPLETE = 0x06
    AD_TYPE_SERVICE_UUID_128_COMPLETE = 0x07
    AD_TYPE_SHORT_NAME = 0x08
    AD_TYPE_COMPLETE_NAME = 0x09
    AD_TYPE_SERVICE_DATA_16 = 0x16
    AD_TYPE_SERVICE_DATA_32 = 0x20
    AD_TYPE_SERVICE_DATA_128 = 0x21
    AD_TYPE_MANUFACTURER = 0xFF

    # GATT characteristic flags
    FLAG_BROADCAST = 0x0001
    FLAG_READ = 0x0002
    FLAG_WRITE_NO_RESPONSE = 0x0004
    FLAG_WRITE = 0x0008
    FLAG_NOTIFY = 0x0010
    FLAG_INDICATE = 0x0020
    FLAG_AUTHENTICATED_SIGNED_WRITES = 0x0040
    FLAG_READ_ENCRYPTED = 0x0200
    FLAG_READ_AUTHENTICATED = 0x0400
    FLAG_READ_AUTHORIZED = 0x0800
    FLAG_WRITE_ENCRYPTED = 0x1000
    FLAG_WRITE_AUTHENTICATED = 0x2000
    FLAG_WRITE_AUTHORIZED = 0x4000

    _MAX_SCAN_RESULTS = 64
    _RETURN_VALUE_IRQS = (
        IRQ_GATTS_READ_REQUEST,
        IRQ_L2CAP_ACCEPT,
        IRQ_GET_SECRET,
        IRQ_SET_SECRET,
    )

    _ble = None
    _simulation_mode = False
    _irq_handlers = []
    _irq_depth = 0
    _scan_results = []
    _scan_index = {}
    _scanning = False
    _scan_filters = []
    _scan_config = None
    _advertising = False
    _adv_config = None
    _gatt_server = None
    _gatt_clients = []
    _owner_tag = None
    _owner_state = None

    @classmethod
    def is_available(cls):
        try:
            import bluetooth  # noqa: F401
            return True
        except ImportError:
            return False

    @classmethod
    def is_simulation(cls):
        cls.get_ble()
        return cls._simulation_mode

    @classmethod
    def get_ble(cls):
        if cls._ble is None:
            cls._ble = cls._init_ble()
        return cls._ble

    @classmethod
    def _init_ble(cls):
        try:
            import bluetooth
        except ImportError:
            bluetooth = None
        if bluetooth is None:
            from mpos.testing.mocks import MockBluetooth

            cls._simulation_mode = True
            if __debug__:
                logger.debug("BLEManager: simulation mode (no bluetooth module)")
            return MockBluetooth().BLE()
        cls._simulation_mode = False
        return bluetooth.BLE()

    @classmethod
    def activate(cls):
        ble = cls.get_ble()
        if cls.is_active():
            return
        ble.irq(cls._internal_irq)
        try:
            ble.active(True)
        except Exception:
            cls._advertising = False
            cls._adv_config = None
            raise
        cls._advertising = False
        cls._adv_config = None
        cls._scanning = False
        cls._scan_config = None
        if __debug__:
            logger.debug("BLEManager: activated")

    @classmethod
    def deactivate(cls):
        ble = cls.get_ble()
        cls._scanning = False
        cls._scan_config = None
        cls._advertising = False
        cls._adv_config = None
        if cls._gatt_server is not None:
            cls._gatt_server._on_radio_off(clear_callbacks=True)
        for client in list(cls._gatt_clients):
            client._reset_connection()
        try:
            if ble.active():
                ble.active(False)
        except Exception as e:
            if __debug__:
                logger.debug("BLEManager: deactivate error: %s", e)
        if __debug__:
            logger.debug("BLEManager: deactivated")

    @classmethod
    def is_active(cls):
        ble = cls.get_ble()
        try:
            return bool(ble.active())
        except Exception:
            return False

    @classmethod
    def register_irq(cls, handler):
        if handler is None:
            return
        if handler not in cls._irq_handlers:
            cls._irq_handlers.append(handler)
        cls.get_ble().irq(cls._internal_irq)

    @classmethod
    def unregister_irq(cls, handler):
        if handler is None:
            return
        if handler in cls._irq_handlers:
            cls._irq_handlers.remove(handler)

    @classmethod
    def _internal_irq(cls, event, data):
        cls._irq_depth += 1
        if cls._irq_depth > 8:
            cls._irq_depth -= 1
            return None
        try:
            return cls._dispatch_event(event, data)
        except Exception as e:
            logger.error("BLEManager IRQ error (event=%s): %s", event, e)
            return None
        finally:
            cls._irq_depth -= 1

    @classmethod
    def _copy_uuid(cls, uuid):
        if isinstance(uuid, int) or isinstance(uuid, str):
            return uuid
        try:
            raw = bytes(uuid)
        except Exception:
            return uuid
        if len(raw) not in (2, 4, 16):
            return uuid
        if cls._simulation_mode:
            return raw
        try:
            import bluetooth
            return bluetooth.UUID(raw)
        except Exception:
            return raw

    @classmethod
    def _dispatch_gatt_clients(cls, event, data):
        for client in list(cls._gatt_clients):
            try:
                client._irq(event, data)
            except Exception as e:
                logger.error("GattClient IRQ error: %s", e)

    @classmethod
    def _dispatch_handlers(cls, event, data):
        result = None
        collect = event in cls._RETURN_VALUE_IRQS
        for handler in list(cls._irq_handlers):
            try:
                value = handler(event, data)
            except Exception as e:
                logger.error("BLEManager IRQ handler error (event=%s): %s", event, e)
                continue
            if collect and result is None and value is not None:
                result = value
        return result

    @classmethod
    def _dispatch_event(cls, event, data):
        result = None

        if event == cls.IRQ_SCAN_RESULT:
            addr_type, addr, adv_type, rssi, adv_data = data
            addr = bytes(addr)
            adv_data = bytes(adv_data) if adv_data is not None else b""
            user_data = (addr_type, addr, adv_type, rssi, adv_data)
            parsed = cls.ad_parse(adv_data)
            if cls._apply_scan_filters(addr, parsed):
                cls._store_scan_result(addr_type, addr, rssi, adv_data, parsed)
                cls._dispatch_handlers(event, user_data)
        elif event == cls.IRQ_SCAN_DONE:
            cls._scanning = False
            cls._dispatch_handlers(event, data)
        elif event == cls.IRQ_CENTRAL_CONNECT:
            conn_handle, addr_type, addr = data
            user_data = (conn_handle, addr_type, bytes(addr))
            cls._dispatch_handlers(event, user_data)
        elif event == cls.IRQ_CENTRAL_DISCONNECT:
            conn_handle, addr_type, addr = data
            user_data = (conn_handle, addr_type, bytes(addr))
            cls._dispatch_handlers(event, user_data)
            cls._maybe_readvertise()
        elif event == cls.IRQ_PERIPHERAL_CONNECT:
            conn_handle, addr_type, addr = data
            user_data = (conn_handle, addr_type, bytes(addr))
            cls._dispatch_gatt_clients(event, user_data)
            cls._dispatch_handlers(event, user_data)
        elif event == cls.IRQ_PERIPHERAL_DISCONNECT:
            conn_handle, addr_type, addr = data
            user_data = (conn_handle, addr_type, bytes(addr))
            cls._dispatch_gatt_clients(event, user_data)
            cls._dispatch_handlers(event, user_data)
        elif event == cls.IRQ_GATTS_WRITE:
            conn_handle, value_handle = data
            user_data = (conn_handle, value_handle)
            if cls._gatt_server is not None:
                try:
                    cls._gatt_server._on_gatts_write(conn_handle, value_handle)
                except Exception as e:
                    logger.error("GattServer write handler error: %s", e)
            cls._dispatch_handlers(event, user_data)
        elif event == cls.IRQ_GATTS_READ_REQUEST:
            conn_handle, attr_handle = data
            user_data = (conn_handle, attr_handle)
            server_result = 0
            if cls._gatt_server is not None:
                try:
                    server_result = cls._gatt_server._on_gatts_read_request(conn_handle, attr_handle)
                except Exception as e:
                    logger.error("GattServer read handler error: %s", e)
                    server_result = 0x0B
            handler_result = cls._dispatch_handlers(event, user_data)
            if server_result:
                result = server_result
            elif handler_result is not None:
                result = handler_result
            else:
                result = 0
        elif event == cls.IRQ_GATTC_SERVICE_RESULT:
            conn_handle, start_handle, end_handle, uuid = data
            user_data = (conn_handle, start_handle, end_handle, cls._copy_uuid(uuid))
            cls._dispatch_gatt_clients(event, user_data)
            cls._dispatch_handlers(event, user_data)
        elif event == cls.IRQ_GATTC_CHARACTERISTIC_RESULT:
            conn_handle, def_handle, value_handle, props, uuid = data
            user_data = (conn_handle, def_handle, value_handle, props, cls._copy_uuid(uuid))
            cls._dispatch_gatt_clients(event, user_data)
            cls._dispatch_handlers(event, user_data)
        elif event == cls.IRQ_GATTC_DESCRIPTOR_RESULT:
            conn_handle, handle, uuid = data
            user_data = (conn_handle, handle, cls._copy_uuid(uuid))
            cls._dispatch_gatt_clients(event, user_data)
            cls._dispatch_handlers(event, user_data)
        elif event in (
            cls.IRQ_GATTC_SERVICE_DONE,
            cls.IRQ_GATTC_CHARACTERISTIC_DONE,
            cls.IRQ_GATTC_DESCRIPTOR_DONE,
            cls.IRQ_GATTC_READ_DONE,
            cls.IRQ_GATTC_WRITE_DONE,
        ):
            cls._dispatch_gatt_clients(event, data)
            cls._dispatch_handlers(event, data)
        elif event in (cls.IRQ_GATTC_READ_RESULT, cls.IRQ_GATTC_NOTIFY, cls.IRQ_GATTC_INDICATE):
            conn_handle, value_handle, payload = data
            payload = bytes(payload) if payload is not None else b""
            user_data = (conn_handle, value_handle, payload)
            cls._dispatch_gatt_clients(event, user_data)
            cls._dispatch_handlers(event, user_data)
        else:
            result = cls._dispatch_handlers(event, data)
        return result

    @classmethod
    def _maybe_readvertise(cls):
        cfg = cls._adv_config
        if not cls._advertising or cfg is None or not cfg.get("auto_restart", True):
            return
        try:
            cls.start_advertising(
                interval_us=cfg["interval_us"],
                connectable=cfg["connectable"],
                adv_data=cfg["adv_data"],
                resp_data=cfg["resp_data"],
                auto_restart=True,
            )
        except Exception as e:
            logger.error("BLEManager: re-advertise failed: %s", e)

    @classmethod
    def _store_scan_result(cls, addr_type, addr, rssi, adv_data, parsed):
        key = (addr_type, addr)
        existing = cls._scan_index.get(key)
        if existing is not None:
            existing.rssi = rssi
            existing.adv_data = adv_data
            existing.parsed_ad = parsed
            return
        result = ScanResult(addr_type, addr, rssi, adv_data, parsed)
        cls._scan_results.append(result)
        cls._scan_index[key] = result
        while len(cls._scan_results) > cls._MAX_SCAN_RESULTS:
            dropped = cls._scan_results.pop(0)
            cls._scan_index.pop((dropped.addr_type, dropped.addr), None)

    @classmethod
    def _ad_values(cls, parsed_ad, ad_type):
        value = parsed_ad.get(ad_type)
        if value is None:
            return []
        if isinstance(value, list):
            return value
        return [value]

    @classmethod
    def _apply_scan_filters(cls, addr, parsed_ad):
        if not cls._scan_filters:
            return True
        for flt in cls._scan_filters:
            if flt.get("mac") is not None and flt["mac"] != bytes(addr):
                continue
            name_ok = True
            if flt.get("name") is not None:
                needle = flt["name"]
                name_ok = False
                for ad_type in (cls.AD_TYPE_COMPLETE_NAME, cls.AD_TYPE_SHORT_NAME):
                    for value in cls._ad_values(parsed_ad, ad_type):
                        if needle in value:
                            name_ok = True
                            break
                    if name_ok:
                        break
            uuid_ok = True
            if flt.get("service_uuid") is not None:
                needle_uuid = flt["service_uuid"]
                uuid_ok = False
                size = len(needle_uuid)
                if size == 2:
                    uuid_types = (
                        cls.AD_TYPE_SERVICE_UUID_16_INCOMPLETE,
                        cls.AD_TYPE_SERVICE_UUID_16_COMPLETE,
                    )
                elif size == 4:
                    uuid_types = (
                        cls.AD_TYPE_SERVICE_UUID_32_INCOMPLETE,
                        cls.AD_TYPE_SERVICE_UUID_32_COMPLETE,
                    )
                elif size == 16:
                    uuid_types = (
                        cls.AD_TYPE_SERVICE_UUID_128_INCOMPLETE,
                        cls.AD_TYPE_SERVICE_UUID_128_COMPLETE,
                    )
                else:
                    uuid_types = ()
                for ad_type in uuid_types:
                    for value in cls._ad_values(parsed_ad, ad_type):
                        start = 0
                        while start + size <= len(value):
                            if value[start : start + size] == needle_uuid:
                                uuid_ok = True
                                break
                            start += size
                        if uuid_ok:
                            break
                    if uuid_ok:
                        break
            mfr_ok = True
            if flt.get("manufacturer_id") is not None:
                mfr_ok = False
                for value in cls._ad_values(parsed_ad, cls.AD_TYPE_MANUFACTURER):
                    if len(value) >= 2:
                        cid = value[0] | (value[1] << 8)
                        if cid == flt["manufacturer_id"]:
                            mfr_ok = True
                            break
            if name_ok and uuid_ok and mfr_ok:
                return True
        return False

    @staticmethod
    def ad_parse(adv_data):
        result = {}
        i = 0
        length = len(adv_data)
        while i < length - 1:
            field_len = adv_data[i]
            if field_len == 0 or i + field_len >= length:
                break
            ad_type = adv_data[i + 1]
            payload = bytes(adv_data[i + 2 : i + field_len + 1])
            if ad_type in result:
                existing = result[ad_type]
                if isinstance(existing, list):
                    existing.append(payload)
                else:
                    result[ad_type] = [existing, payload]
            else:
                result[ad_type] = payload
            i += field_len + 1
        return result

    @staticmethod
    def ad_field(ad_type, data):
        data = bytes(data)
        if len(data) > 253:
            raise ValueError("AD field too long")
        return bytes([len(data) + 1, ad_type & 0xFF]) + data

    @staticmethod
    def ad_build(fields, max_len=31):
        parts = []
        total = 0
        for item in fields:
            if isinstance(item, (tuple, list)) and len(item) == 2:
                field = BLEManager.ad_field(item[0], item[1])
            else:
                field = bytes(item)
            if total + len(field) > max_len:
                raise ValueError("AD data exceeds %d bytes" % max_len)
            parts.append(field)
            total += len(field)
        return b"".join(parts)

    @staticmethod
    def ad_build_scan_resp(fields):
        return BLEManager.ad_build(fields, 31)

    @classmethod
    def ad_name(cls, name, short=False):
        name_bytes = name.encode("utf-8") if isinstance(name, str) else bytes(name)
        if len(name_bytes) > 29:
            name_bytes = name_bytes[:29]
        ad_type = cls.AD_TYPE_SHORT_NAME if short else cls.AD_TYPE_COMPLETE_NAME
        return (ad_type, name_bytes)

    @classmethod
    def ad_service_uuid(cls, uuid, complete=True):
        raw = cls.uuid_bytes(uuid)
        if raw is None:
            raise ValueError("invalid UUID")
        size = len(raw)
        if size == 2:
            ad_type = cls.AD_TYPE_SERVICE_UUID_16_COMPLETE if complete else cls.AD_TYPE_SERVICE_UUID_16_INCOMPLETE
        elif size == 4:
            ad_type = cls.AD_TYPE_SERVICE_UUID_32_COMPLETE if complete else cls.AD_TYPE_SERVICE_UUID_32_INCOMPLETE
        elif size == 16:
            ad_type = cls.AD_TYPE_SERVICE_UUID_128_COMPLETE if complete else cls.AD_TYPE_SERVICE_UUID_128_INCOMPLETE
        else:
            raise ValueError("invalid UUID")
        return (ad_type, raw)

    @classmethod
    def ad_service_data(cls, uuid, data, uuid_size=None):
        raw = cls.uuid_bytes(uuid)
        if raw is None or uuid_size is not None and len(raw) != uuid_size:
            raise ValueError("invalid UUID")
        size = len(raw)
        if size == 2:
            ad_type = cls.AD_TYPE_SERVICE_DATA_16
        elif size == 4:
            ad_type = cls.AD_TYPE_SERVICE_DATA_32
        elif size == 16:
            ad_type = cls.AD_TYPE_SERVICE_DATA_128
        else:
            raise ValueError("invalid UUID")
        return (ad_type, raw + bytes(data))

    @classmethod
    def ad_manufacturer(cls, company_id, data):
        payload = bytes([company_id & 0xFF, (company_id >> 8) & 0xFF]) + bytes(data)
        return (cls.AD_TYPE_MANUFACTURER, payload)

    @staticmethod
    def _parse_uuid_str(s):
        s = s.strip().replace("-", "")
        if s.startswith("0x") or s.startswith("0X"):
            s = s[2:]
        try:
            if len(s) == 4:
                value = int(s, 16)
                return bytes([value & 0xFF, (value >> 8) & 0xFF])
            if len(s) == 8:
                value = int(s, 16)
                return bytes([
                    value & 0xFF,
                    (value >> 8) & 0xFF,
                    (value >> 16) & 0xFF,
                    (value >> 24) & 0xFF,
                ])
            if len(s) == 32:
                out = bytearray()
                i = 30
                while i >= 0:
                    out.append(int(s[i : i + 2], 16))
                    i -= 2
                return bytes(out)
        except Exception:
            return None
        return None

    @classmethod
    def uuid_bytes(cls, val):
        if isinstance(val, int):
            if val < 0:
                return None
            if val <= 0xFFFF:
                return bytes([val & 0xFF, (val >> 8) & 0xFF])
            if val <= 0xFFFFFFFF:
                return bytes([
                    val & 0xFF,
                    (val >> 8) & 0xFF,
                    (val >> 16) & 0xFF,
                    (val >> 24) & 0xFF,
                ])
            return None
        if isinstance(val, str):
            return cls._parse_uuid_str(val)
        try:
            raw = bytes(val)
        except Exception:
            return None
        if len(raw) in (2, 4, 16):
            return raw
        return None

    @classmethod
    def uuid(cls, val):
        cls.get_ble()
        if cls._simulation_mode:
            return val
        try:
            import bluetooth
            if isinstance(val, bluetooth.UUID):
                return val
            raw = cls.uuid_bytes(val)
            if raw is not None:
                return bluetooth.UUID(raw)
            return bluetooth.UUID(val)
        except Exception:
            return val

    @classmethod
    def uuid_eq(cls, a, b):
        ba = cls.uuid_bytes(a)
        bb = cls.uuid_bytes(b)
        if ba is not None and bb is not None:
            return ba == bb
        try:
            return a == b
        except Exception:
            return False

    @staticmethod
    def mac_str(addr):
        return ":".join("%02x" % b for b in addr)

    @staticmethod
    def mac_bytes(s):
        if isinstance(s, (bytes, bytearray, memoryview)):
            raw = bytes(s)
        else:
            try:
                raw = bytes(int(part, 16) for part in s.split(":"))
            except Exception:
                raise ValueError("invalid address")
        if len(raw) != 6:
            raise ValueError("invalid address")
        return raw

    @staticmethod
    def mac_compare(a, b):
        try:
            ba = BLEManager.mac_bytes(a)
            bb = BLEManager.mac_bytes(b)
            return ba == bb
        except Exception:
            return False

    @classmethod
    def start_scan(cls, duration_ms=0, interval_us=30000, window_us=30000, active=False):
        ble = cls.get_ble()
        cfg = {
            "duration_ms": duration_ms,
            "interval_us": interval_us,
            "window_us": window_us,
            "active": active,
        }
        prev_scanning = cls._scanning
        prev_config = cls._scan_config
        cls._scanning = True
        cls._scan_config = cfg
        try:
            ble.gap_scan(duration_ms, interval_us, window_us, active)
        except Exception:
            cls._scanning = prev_scanning
            cls._scan_config = prev_config
            raise
        if __debug__:
            logger.debug("BLEManager: scan started (duration=%sms)", duration_ms)

    @classmethod
    def stop_scan(cls):
        ble = cls.get_ble()
        cls._scanning = False
        cls._scan_config = None
        try:
            ble.gap_scan(None)
        except Exception as e:
            if __debug__:
                logger.debug("BLEManager: stop_scan error: %s", e)
        if __debug__:
            logger.debug("BLEManager: scan stopped")

    @classmethod
    def is_scanning(cls):
        return cls._scanning

    @classmethod
    def get_scan_results(cls):
        return list(cls._scan_results)

    @classmethod
    def clear_scan_results(cls):
        cls._scan_results = []
        cls._scan_index = {}

    @classmethod
    def add_scan_filter(cls, mac=None, name=None, service_uuid=None, manufacturer_id=None):
        flt = {}
        if mac is not None:
            flt["mac"] = cls.mac_bytes(mac)
        if name is not None:
            flt["name"] = name.encode("utf-8") if isinstance(name, str) else bytes(name)
        if service_uuid is not None:
            raw_uuid = cls.uuid_bytes(service_uuid)
            if raw_uuid is None:
                raise ValueError("invalid service_uuid")
            flt["service_uuid"] = raw_uuid
        if manufacturer_id is not None:
            flt["manufacturer_id"] = manufacturer_id
        if flt:
            cls._scan_filters.append(flt)
        if __debug__:
            logger.debug("BLEManager: scan filter added: %s", flt)

    @classmethod
    def clear_scan_filters(cls):
        cls._scan_filters = []
        if __debug__:
            logger.debug("BLEManager: scan filters cleared")

    @classmethod
    def start_advertising(
        cls,
        interval_us=100000,
        connectable=True,
        adv_data=None,
        resp_data=None,
        name=None,
        service_uuid=None,
        auto_restart=True,
    ):
        ble = cls.get_ble()
        if adv_data is None and (name is not None or service_uuid is not None):
            fields = []
            if name is not None:
                fields.append(cls.ad_name(name))
            if service_uuid is not None:
                fields.append(cls.ad_service_uuid(service_uuid))
            adv_data = cls.ad_build(fields)
        if adv_data is not None:
            adv_data = bytes(adv_data)
        if resp_data is not None:
            resp_data = bytes(resp_data)
        ble.gap_advertise(interval_us, adv_data=adv_data, resp_data=resp_data, connectable=connectable)
        cls._advertising = True
        cls._adv_config = {
            "interval_us": interval_us,
            "connectable": connectable,
            "adv_data": adv_data,
            "resp_data": resp_data,
            "auto_restart": auto_restart,
        }
        if __debug__:
            logger.debug("BLEManager: advertising started (connectable=%s)", connectable)

    @classmethod
    def stop_advertising(cls):
        ble = cls.get_ble()
        cls._advertising = False
        cls._adv_config = None
        try:
            ble.gap_advertise(None)
        except Exception as e:
            if __debug__:
                logger.debug("BLEManager: stop_advertising error: %s", e)
        if __debug__:
            logger.debug("BLEManager: advertising stopped")

    @classmethod
    def is_advertising(cls):
        return cls._advertising

    @classmethod
    def suspend(cls, owner_tag):
        if cls._owner_tag is not None:
            if cls._owner_tag == owner_tag:
                return True
            logger.warning("BLEManager: already suspended by %s", cls._owner_tag)
            return False
        cls._owner_tag = owner_tag
        adv_cfg = dict(cls._adv_config) if cls._adv_config is not None else None
        scan_cfg = dict(cls._scan_config) if cls._scan_config is not None else None
        cls._owner_state = {
            "advertising": cls._advertising,
            "adv_config": adv_cfg,
            "scanning": cls._scanning,
            "scan_config": scan_cfg,
            "scan_filters": list(cls._scan_filters),
        }
        try:
            cls.stop_scan()
        except Exception:
            pass
        try:
            cls.stop_advertising()
        except Exception:
            pass
        cls._scan_filters = []
        if __debug__:
            logger.debug("BLEManager: suspended by %s", owner_tag)
        return True

    @classmethod
    def resume(cls, owner_tag):
        if cls._owner_tag != owner_tag:
            if __debug__:
                logger.debug("BLEManager: resume tag mismatch %s != %s", owner_tag, cls._owner_tag)
            return False
        state = cls._owner_state
        cls._owner_tag = None
        cls._owner_state = None
        if state is None:
            return True
        cls._scan_filters = state["scan_filters"]
        if cls.is_active():
            if state["advertising"] and state["adv_config"] is not None:
                cfg = state["adv_config"]
                try:
                    cls.start_advertising(
                        interval_us=cfg["interval_us"],
                        connectable=cfg["connectable"],
                        adv_data=cfg["adv_data"],
                        resp_data=cfg["resp_data"],
                        auto_restart=cfg.get("auto_restart", True),
                    )
                except Exception as e:
                    logger.error("BLEManager: resume advertise failed: %s", e)
            if state["scanning"] and state["scan_config"] is not None:
                cfg = state["scan_config"]
                try:
                    cls.start_scan(
                        cfg["duration_ms"],
                        cfg["interval_us"],
                        cfg["window_us"],
                        cfg["active"],
                    )
                except Exception as e:
                    logger.error("BLEManager: resume scan failed: %s", e)
        if __debug__:
            logger.debug("BLEManager: resumed by %s", owner_tag)
        return True

    @classmethod
    def create_gatt_server(cls):
        if cls._gatt_server is not None:
            return cls._gatt_server
        cls._gatt_server = GattServer()
        return cls._gatt_server

    @classmethod
    def get_gatt_server(cls):
        return cls._gatt_server

    @classmethod
    def create_gatt_client(cls, addr_type=None, addr=None, target_service_uuid=None, target_char_uuid=None):
        return GattClient(addr_type, addr, target_service_uuid, target_char_uuid)

    @classmethod
    def _reset_all(cls):
        ble = cls._ble
        try:
            if ble is not None and ble.active():
                ble.active(False)
        except Exception:
            pass
        cls._ble = None
        cls._simulation_mode = False
        cls._irq_handlers = []
        cls._irq_depth = 0
        cls._scan_results = []
        cls._scan_index = {}
        cls._scanning = False
        cls._scan_filters = []
        cls._scan_config = None
        cls._advertising = False
        cls._adv_config = None
        cls._gatt_server = None
        cls._gatt_clients = []
        cls._owner_tag = None
        cls._owner_state = None

    @staticmethod
    def irq_name(event):
        names = {
            1: "CENTRAL_CONNECT",
            2: "CENTRAL_DISCONNECT",
            3: "GATTS_WRITE",
            4: "GATTS_READ_REQUEST",
            5: "SCAN_RESULT",
            6: "SCAN_DONE",
            7: "PERIPHERAL_CONNECT",
            8: "PERIPHERAL_DISCONNECT",
            9: "GATTC_SERVICE_RESULT",
            10: "GATTC_SERVICE_DONE",
            11: "GATTC_CHARACTERISTIC_RESULT",
            12: "GATTC_CHARACTERISTIC_DONE",
            13: "GATTC_DESCRIPTOR_RESULT",
            14: "GATTC_DESCRIPTOR_DONE",
            15: "GATTC_READ_RESULT",
            16: "GATTC_READ_DONE",
            17: "GATTC_WRITE_DONE",
            18: "GATTC_NOTIFY",
            19: "GATTC_INDICATE",
            20: "GATTS_INDICATE_DONE",
            21: "MTU_EXCHANGED",
            22: "L2CAP_ACCEPT",
            23: "L2CAP_CONNECT",
            24: "L2CAP_DISCONNECT",
            25: "L2CAP_RECV",
            26: "L2CAP_SEND_READY",
            27: "CONNECTION_UPDATE",
            28: "ENCRYPTION_UPDATE",
            29: "GET_SECRET",
            30: "SET_SECRET",
            31: "PASSKEY_ACTION",
        }
        return names.get(event, "UNKNOWN(%d)" % event)


class GattServer:
    def __init__(self):
        self._ble = BLEManager.get_ble()
        self._service_defs = []
        self._handles = []
        self._registered = False
        self._probe_handle = None
        self._default_write_cb = None
        self._write_cbs = {}
        self._default_read_cb = None
        self._read_cbs = {}

    def add_service(self, uuid, characteristics, on_handles=None, owner_tag=None):
        if self._registered:
            raise RuntimeError("GattServer: services already registered")
        svc_uuid = BLEManager.uuid(uuid)
        chars = []
        buffer_sizes = []
        for char in characteristics:
            char_uuid = BLEManager.uuid(char[0])
            flags = char[1]
            chars.append((char_uuid, flags))
            if len(char) > 2 and char[2] is not None:
                if not isinstance(char[2], int) or char[2] <= 0:
                    raise ValueError("characteristic buffer size must be a positive integer")
                buffer_sizes.append(char[2])
            else:
                buffer_sizes.append(0)
        self._service_defs.append((svc_uuid, tuple(chars), on_handles, buffer_sizes, owner_tag))
        if __debug__:
            logger.debug("GattServer: service added (%d characteristics)", len(chars))

    def remove_owner(self, owner_tag):
        if self._registered:
            raise RuntimeError("GattServer: cannot remove services while registered")
        self._service_defs = [defn for defn in self._service_defs if defn[4] != owner_tag]

    def register(self):
        if not self._service_defs:
            return None
        if self._registered:
            if self._is_healthy():
                return self._handles
        svcs = tuple((defn[0], defn[1]) for defn in self._service_defs)
        handles = self._ble.gatts_register_services(svcs)
        if handles and not isinstance(handles[0], (tuple, list)):
            handles = (handles,)
        self._handles = handles
        self._registered = True
        if self._probe_handle is None and handles and handles[0]:
            self._probe_handle = handles[0][0]
        try:
            for index, defn in enumerate(self._service_defs):
                _, _, on_handles, buffer_sizes, _ = defn
                svc_handles = handles[index]
                for char_index, size in enumerate(buffer_sizes):
                    if size:
                        self._ble.gatts_set_buffer(svc_handles[char_index], size, False)
                if callable(on_handles):
                    on_handles(svc_handles)
        except Exception:
            self._on_radio_off()
            raise
        if __debug__:
            logger.debug("GattServer: registered %d services", len(self._service_defs))
        return self._handles

    def _is_healthy(self):
        if self._probe_handle is None:
            return True
        try:
            old = self._ble.gatts_read(self._probe_handle)
            self._ble.gatts_write(self._probe_handle, old)
            return True
        except Exception:
            if __debug__:
                logger.debug("GattServer: stale handles, re-registering")
            self._on_radio_off()
            return False

    def _on_radio_off(self, clear_callbacks=False):
        self._handles = []
        self._registered = False
        self._probe_handle = None
        if clear_callbacks:
            self._default_write_cb = None
            self._default_read_cb = None
            self._write_cbs = {}
            self._read_cbs = {}

    def set_probe_handle(self, handle):
        self._probe_handle = handle

    def is_registered(self):
        return self._registered

    def on_write(self, callback, value_handle=None):
        if value_handle is None:
            self._default_write_cb = callback
        else:
            self._write_cbs[value_handle] = callback

    def on_read(self, callback, value_handle=None):
        if value_handle is None:
            self._default_read_cb = callback
        else:
            self._read_cbs[value_handle] = callback

    def _on_gatts_write(self, conn_handle, value_handle):
        cb = self._write_cbs.get(value_handle)
        if cb is None:
            cb = self._default_write_cb
        if cb is None:
            return
        value = self._ble.gatts_read(value_handle)
        cb(conn_handle, value_handle, value)

    def _on_gatts_read_request(self, conn_handle, value_handle):
        cb = self._read_cbs.get(value_handle)
        if cb is None:
            cb = self._default_read_cb
        if cb is None:
            return 0
        res = cb(conn_handle, value_handle)
        if isinstance(res, (bytes, bytearray, memoryview)):
            self._ble.gatts_write(value_handle, bytes(res))
            return 0
        if isinstance(res, int):
            return res
        return 0

    def read(self, value_handle):
        return self._ble.gatts_read(value_handle)

    def write(self, value_handle, data, send_update=False):
        self._ble.gatts_write(value_handle, bytes(data), send_update)

    def notify(self, conn_handle, value_handle, data):
        self._ble.gatts_notify(conn_handle, value_handle, bytes(data))

    def indicate(self, conn_handle, value_handle, data):
        self._ble.gatts_indicate(conn_handle, value_handle, bytes(data))

    def set_buffer(self, value_handle, size, append=False):
        if hasattr(self._ble, "gatts_set_buffer"):
            self._ble.gatts_set_buffer(value_handle, size, append)


class GattClient:
    _IDLE = 0
    _CONNECTING = 1
    _CONNECTED = 2
    _DISCOVERING = 3
    _DISCOVERING_CHARS = 4
    _WRITING = 5
    _READING = 6

    def __init__(self, addr_type=None, addr=None, target_service_uuid=None, target_char_uuid=None):
        self._ble = BLEManager.get_ble()
        self.addr_type = addr_type
        self.addr = BLEManager.mac_bytes(addr) if addr is not None else None
        self.target_service_uuid = target_service_uuid
        self.target_char_uuid = target_char_uuid
        self.disconnect_on_error = True
        self.on_connect = None
        self.on_disconnect = None
        self.on_service_done = None
        self.on_char_done = None
        self.on_write_done = None
        self.on_read_done = None
        self.on_notify = None
        self.on_error = None
        self.services = []
        self.characteristics = []
        self.last_status = 0
        self.error = None
        self._state = self._IDLE
        self._conn_handle = None
        self._svc_start = None
        self._svc_end = None
        self._value_handle = None
        self._char_props = 0
        self._busy = False
        self._deadline = 0
        self._read_handle = None
        self._read_data = None
        BLEManager._gatt_clients.append(self)

    def close(self):
        if self._conn_handle is not None or self._state == self._CONNECTING or self._busy:
            self.disconnect()
        if self in BLEManager._gatt_clients:
            BLEManager._gatt_clients.remove(self)

    def _cancel_pending_connect(self):
        try:
            self._ble.gap_connect(None)
        except Exception as e:
            if __debug__:
                logger.debug("GattClient: cancel connect failed: %s", e)

    def _reset_connection(self):
        self._state = self._IDLE
        self._conn_handle = None
        self._svc_start = None
        self._svc_end = None
        self._value_handle = None
        self._char_props = 0
        self._busy = False
        self._deadline = 0
        self._read_handle = None
        self._read_data = None
        self.last_status = 0
        self.services = []
        self.characteristics = []

    def _report_error(self, message):
        self.error = message
        if __debug__:
            logger.debug("GattClient: %s", message)
        cb = self.on_error
        if cb:
            try:
                cb(self, message)
            except Exception as e:
                logger.error("GattClient on_error callback failed: %s", e)

    def _fail(self, message):
        if self._state == self._CONNECTING and self._conn_handle is None:
            self._cancel_pending_connect()
        self._report_error(message)
        if self._conn_handle is not None and self.disconnect_on_error:
            self.disconnect()
        elif self._conn_handle is None:
            self._state = self._IDLE
            self._busy = False
            self._deadline = 0
        else:
            self._state = self._CONNECTED

    def connect(self, addr_type=None, addr=None, timeout_ms=10000):
        if addr_type is not None:
            self.addr_type = addr_type
        if addr is not None:
            self.addr = BLEManager.mac_bytes(addr)
        if self.addr is None:
            raise ValueError("GattClient: address required")
        if self._conn_handle is not None or self._busy or self._state == self._CONNECTING:
            raise RuntimeError("GattClient: already connected or connecting")
        self.error = None
        self.services = []
        self.characteristics = []
        self._svc_start = None
        self._svc_end = None
        self._value_handle = None
        self._state = self._CONNECTING
        self._busy = True
        self._deadline = time.ticks_add(time.ticks_ms(), timeout_ms)
        at = self.addr_type if self.addr_type is not None else 0
        try:
            self._ble.gap_connect(at, bytes(self.addr), timeout_ms)
        except Exception:
            self._state = self._IDLE
            self._busy = False
            self._deadline = 0
            raise

    def disconnect(self):
        conn_handle = self._conn_handle
        was_connected = conn_handle is not None
        was_connecting = self._state == self._CONNECTING and conn_handle is None
        self._reset_connection()
        if was_connecting:
            self._cancel_pending_connect()
        if conn_handle is not None:
            try:
                self._ble.gap_disconnect(conn_handle)
            except Exception as e:
                if __debug__:
                    logger.debug("GattClient: gap_disconnect failed: %s", e)
        if was_connected and self.on_disconnect:
            try:
                self.on_disconnect(self)
            except Exception as e:
                logger.error("GattClient on_disconnect callback failed: %s", e)

    def discover_services(self):
        if self._conn_handle is None:
            self._reset_connection()
            return False
        self._state = self._DISCOVERING
        self.services = []
        self._svc_start = None
        self._svc_end = None
        try:
            self._ble.gattc_discover_services(self._conn_handle)
        except Exception:
            self._state = self._CONNECTED
            raise
        return True

    def discover_characteristics(self, start_handle, end_handle):
        if self._conn_handle is None:
            self._reset_connection()
            return False
        self._state = self._DISCOVERING_CHARS
        self.characteristics = []
        self._value_handle = None
        try:
            self._ble.gattc_discover_characteristics(self._conn_handle, start_handle, end_handle)
        except Exception:
            self._state = self._CONNECTED
            raise
        return True

    def read(self, value_handle):
        if self._conn_handle is None:
            self._reset_connection()
            return False
        self._state = self._READING
        self._read_handle = value_handle
        self._read_data = None
        try:
            self._ble.gattc_read(self._conn_handle, value_handle)
        except Exception:
            self._state = self._CONNECTED
            raise
        return True

    def write(self, value_handle, data, response=True):
        if self._conn_handle is None:
            self._reset_connection()
            return False
        mode = 1 if response else 0
        self._state = self._WRITING
        try:
            self._ble.gattc_write(self._conn_handle, value_handle, bytes(data), mode)
        except Exception:
            self._state = self._CONNECTED
            raise
        if not response:
            self._state = self._CONNECTED
            self.last_status = 0
            if self.on_write_done:
                try:
                    self.on_write_done(self)
                except Exception as e:
                    logger.error("GattClient on_write_done callback failed: %s", e)
        return True

    @property
    def is_connected(self):
        return self._conn_handle is not None

    @property
    def value_handle(self):
        return self._value_handle

    @property
    def char_props(self):
        return self._char_props

    @property
    def is_busy(self):
        if self._busy and self._deadline:
            if time.ticks_diff(time.ticks_ms(), self._deadline) >= 0:
                self._busy = False
                self._deadline = 0
                self._fail("connect timeout")
        return self._busy

    def _irq(self, event, data):
        if event == BLEManager.IRQ_PERIPHERAL_CONNECT:
            conn_handle, addr_type, addr = data
            if self._state != self._CONNECTING or self._conn_handle is not None:
                return
            if bytes(addr) != self.addr:
                return
            self._conn_handle = conn_handle
            self._state = self._CONNECTED
            self._busy = False
            self._deadline = 0
            if self.on_connect:
                try:
                    self.on_connect(self)
                except Exception as e:
                    logger.error("GattClient on_connect callback failed: %s", e)
            if self._state == self._CONNECTED and self._conn_handle is not None and (
                self.target_service_uuid is not None or self.target_char_uuid is not None
            ):
                try:
                    self.discover_services()
                except Exception as e:
                    self._fail("service discovery failed: %s" % e)
        elif event == BLEManager.IRQ_PERIPHERAL_DISCONNECT:
            conn_handle, addr_type, addr = data
            if self._state == self._CONNECTING and self._conn_handle is None:
                if addr_type == 0xFF or bytes(addr) == self.addr:
                    self._fail("connect failed")
                return
            if self._conn_handle is not None and conn_handle == self._conn_handle:
                self._reset_connection()
                if self.on_disconnect:
                    try:
                        self.on_disconnect(self)
                    except Exception as e:
                        logger.error("GattClient on_disconnect callback failed: %s", e)
        elif event == BLEManager.IRQ_GATTC_SERVICE_RESULT:
            conn_handle, start, end, uuid = data
            if self._conn_handle is None or conn_handle != self._conn_handle:
                return
            self.services.append((start, end, uuid))
            if self.target_service_uuid is None or BLEManager.uuid_eq(uuid, self.target_service_uuid):
                if self._svc_start is None:
                    self._svc_start = start
                    self._svc_end = end
        elif event == BLEManager.IRQ_GATTC_CHARACTERISTIC_RESULT:
            conn_handle, def_handle, value_handle, props, uuid = data
            if self._conn_handle is None or conn_handle != self._conn_handle:
                return
            self.characteristics.append((def_handle, value_handle, props, uuid))
            if self.target_char_uuid is None or BLEManager.uuid_eq(uuid, self.target_char_uuid):
                if self._value_handle is None:
                    self._value_handle = value_handle
                    self._char_props = props
        elif event == BLEManager.IRQ_GATTC_SERVICE_DONE:
            conn_handle, status = data
            if self._conn_handle is None or conn_handle != self._conn_handle:
                return
            self.last_status = status
            if status != 0:
                self._fail("service discovery failed (%d)" % status)
                return
            if self.target_service_uuid is not None and self._svc_start is None:
                self._fail("service not found")
                return
            if self.on_service_done:
                try:
                    self.on_service_done(self)
                except Exception as e:
                    logger.error("GattClient on_service_done callback failed: %s", e)
            if self._state == self._DISCOVERING and self._conn_handle is not None:
                if self.target_service_uuid is None and self.target_char_uuid is not None:
                    start_handle, end_handle = 1, 0xFFFF
                elif self._svc_start is not None:
                    start_handle, end_handle = self._svc_start, self._svc_end
                else:
                    start_handle = end_handle = None
                if start_handle is not None:
                    try:
                        self.discover_characteristics(start_handle, end_handle)
                    except Exception as e:
                        self._fail("characteristic discovery failed: %s" % e)
        elif event == BLEManager.IRQ_GATTC_CHARACTERISTIC_DONE:
            conn_handle, status = data
            if self._conn_handle is None or conn_handle != self._conn_handle:
                return
            self.last_status = status
            if status != 0:
                self._fail("characteristic discovery failed (%d)" % status)
                return
            if self.target_char_uuid is not None and self._value_handle is None:
                self._fail("characteristic not found")
                return
            self._state = self._CONNECTED
            if self.on_char_done:
                try:
                    self.on_char_done(self)
                except Exception as e:
                    logger.error("GattClient on_char_done callback failed: %s", e)
        elif event == BLEManager.IRQ_GATTC_WRITE_DONE:
            conn_handle, value_handle, status = data
            if self._conn_handle is None or conn_handle != self._conn_handle:
                return
            self.last_status = status
            self._state = self._CONNECTED
            if status != 0:
                self._report_error("write failed (%d)" % status)
            if self.on_write_done:
                try:
                    self.on_write_done(self)
                except Exception as e:
                    logger.error("GattClient on_write_done callback failed: %s", e)
        elif event == BLEManager.IRQ_GATTC_READ_RESULT:
            conn_handle, value_handle, payload = data
            if self._conn_handle is None or conn_handle != self._conn_handle:
                return
            self._read_handle = value_handle
            self._read_data = bytes(payload)
        elif event == BLEManager.IRQ_GATTC_READ_DONE:
            conn_handle, value_handle, status = data
            if self._conn_handle is None or conn_handle != self._conn_handle:
                return
            self.last_status = status
            payload = self._read_data if status == 0 else None
            self._read_data = None
            self._read_handle = None
            self._state = self._CONNECTED
            if status != 0:
                self._report_error("read failed (%d)" % status)
            if self.on_read_done:
                try:
                    self.on_read_done(self, value_handle, payload)
                except Exception as e:
                    logger.error("GattClient on_read_done callback failed: %s", e)
        elif event in (BLEManager.IRQ_GATTC_NOTIFY, BLEManager.IRQ_GATTC_INDICATE):
            conn_handle, value_handle, payload = data
            if self._conn_handle is None or conn_handle != self._conn_handle:
                return
            if self.on_notify:
                try:
                    self.on_notify(self, value_handle, bytes(payload))
                except Exception as e:
                    logger.error("GattClient on_notify callback failed: %s", e)


class Simulation:
    @classmethod
    def _mock_ble(cls):
        if not BLEManager.is_simulation():
            raise RuntimeError("BLEManager.Simulation requires simulation mode")
        return BLEManager.get_ble()

    @classmethod
    def set_scan_results(cls, results):
        cls._mock_ble().set_scan_results(results)

    @classmethod
    def inject_scan_result(cls, addr, rssi, adv_data, addr_type=0, adv_type=0):
        if isinstance(addr, str):
            addr = BLEManager.mac_bytes(addr)
        cls._mock_ble().inject_scan_result(addr, rssi, adv_data, addr_type, adv_type)

    @classmethod
    def inject_central_connect(cls, conn_handle, addr, addr_type=0):
        if isinstance(addr, str):
            addr = BLEManager.mac_bytes(addr)
        cls._mock_ble().inject_central_connect(conn_handle, addr, addr_type)

    @classmethod
    def inject_central_disconnect(cls, conn_handle, addr=None, addr_type=None):
        cls._mock_ble().inject_central_disconnect(conn_handle, addr, addr_type)

    @classmethod
    def inject_gatt_write(cls, conn_handle, value_handle, value):
        cls._mock_ble().inject_gatt_write(conn_handle, value_handle, value)

    @classmethod
    def inject_gatt_notify(cls, conn_handle, value_handle, value):
        cls._mock_ble().inject_gatt_notify(conn_handle, value_handle, value)

    @classmethod
    def reset(cls):
        BLEManager._reset_all()


BLEManager.Simulation = Simulation
