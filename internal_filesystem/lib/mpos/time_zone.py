from .time_zones import TIME_ZONE_MAP
from . import shared_preferences


class TimeZone:
    """Timezone utility class for converting and managing timezone information."""

    timezone_preference = None

    # Unix epoch seconds for 2026-01-01T00:00:00Z.
    # Used to detect a clock that has not yet been NTP-synced.
    _EPOCH_2026_01_01 = 1767225600

    @staticmethod
    def time_is_set():
        """Return True if the system clock has been synced (year >= 2026)."""
        import mpos.time
        return mpos.time.epoch_seconds() >= TimeZone._EPOCH_2026_01_01

    @staticmethod
    def timezone_to_posix_time_zone(timezone):
        """
        Convert a timezone name to its POSIX timezone string.

        Args:
            timezone (str or None): Timezone name (e.g., 'Africa/Abidjan') or None.

        Returns:
            str: POSIX timezone string (e.g., 'GMT0'). Returns 'GMT0' if timezone is None or not found.
        """
        if timezone is None or timezone not in TIME_ZONE_MAP:
            return "GMT0"
        return TIME_ZONE_MAP[timezone]

    @staticmethod
    def get_abbreviation(t=None):
        """
        Get the abbreviation of the timezone set in the settings, such as 'MST' or 'MDT'.

        Args:
            t (int or None): Time as returned by time.time(), or None for the current time.

        Returns:
            str: Abbreviation in effect at that time. Numeric zones give their offset (e.g., '+04').
        """
        import time
        import localPTZtime
        if not TimeZone.timezone_preference:
            TimeZone.refresh_timezone_preference()
        ptz = TimeZone.timezone_to_posix_time_zone(TimeZone.timezone_preference)
        names = []
        name = ""
        in_brackets = False
        for char in ptz.split(",")[0] + "0":
            if char == "<":
                in_brackets = True
            elif char == ">":
                in_brackets = False
            elif in_brackets or char.isalpha():
                name += char
                continue
            if name:
                names.append(name)
                name = ""
        if len(names) == 1:
            return names[0]
        isdst = localPTZtime.tzoffset(time.time() if t is None else t, ptz)[1]
        return names[1] if isdst else names[0]

    @staticmethod
    def get_timezones():
        """
        Get a list of all available timezone names.

        Returns:
            list: List of timezone names (e.g., ['Africa/Abidjan', 'Africa/Accra', ...]).
        """
        return sorted(TIME_ZONE_MAP.keys())  # even though they are defined alphabetical, the order isn't maintained in MicroPython

    @staticmethod
    def refresh_timezone_preference():
        """
        Refresh the timezone preference from SharedPreferences.
        """
        TimeZone.timezone_preference = shared_preferences.SharedPreferences("com.micropythonos.settings").get_string("timezone")
        if not TimeZone.timezone_preference:
            TimeZone.timezone_preference = "Etc/GMT" # Use a default value so that it doesn't refresh every time the time is requested
