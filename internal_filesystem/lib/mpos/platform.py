"""The host's platform keys for native app files.

An app's ``MANIFEST.JSON`` can carry a ``"native"`` map: platform key to the
files that platform installs. There are two kinds of key because the two kinds
of engine need different things:

* ``soc()`` names the chip (``esp32s3``, ``esp32p4``, ``esp32``). A chip selects
  a flash-resident core (``<soc>.xip``), which is linked for that chip's
  instruction and data windows, so the key has to be the SoC. On an ESP32-P4
  of chip revision v3.x that key is ``esp32p4-rev3`` (see ``chip_key()``):
  v0.x/v1.x and v3.x cannot run the same image, the same split as the
  firmware files.
* ``natmod_arch()`` names the ``.mpy`` native module architecture
  (``xtensawin``, ``rv32imc``, ``x64``). A module only has to match the
  bytecode ABI, so the same ``xtensawin`` build serves classic ESP32 and the
  S3, and one ``rv32imc`` build serves both ESP32-P4 chip revisions.

The installer and the apps both read these, so the ``sys.implementation``
probing lives here once instead of in each of them.
"""

import sys

# natmod architectures from MicroPython's py/persistentcode.h.
_NATMOD_NAMES = {
    1: "x86",
    2: "x64",
    3: "armv6",
    4: "armv6m",
    5: "armv7m",
    6: "armv7em",
    7: "armv7emsp",
    8: "armv7emdp",
    9: "xtensa",
    10: "xtensawin",
    11: "rv32imc",
    12: "rv64imc",
}

# Longest first: "esp32s3" contains "esp32".
_SOC_NAMES = (
    ("ESP32S3", "esp32s3"),
    ("ESP32-P4", "esp32p4"),
    ("ESP32P4", "esp32p4"),
    ("ESP32C6", "esp32c6"),
    ("ESP32C3", "esp32c3"),
    ("ESP32S2", "esp32s2"),
    ("ESP32", "esp32"),
)


def soc():
    """The chip's key (``esp32s3``, ...), or None off a badge.

    ``sys.platform`` is ``esp32`` for every Espressif chip, so the variant comes
    from ``sys.implementation._machine`` (MicroPython's banner string).
    """
    if sys.platform != "esp32":
        return None
    name = getattr(sys.implementation, "_machine", "").upper()
    for marker, key in _SOC_NAMES:
        if marker in name:
            return key
    return None


# EFUSE_RD_MAC_SYS_2_REG, at the same address in both of ESP-IDF's register
# maps for the chip (soc/esp32p4/register/hw_ver1 and hw_ver3).
_P4_EFUSE_MAC_SYS_2 = 0x5012D04C


def _p4_revision(word):
    return ((word >> 23 & 1) << 2 | (word >> 4 & 3), word & 15)


def p4_chip_revision():
    """An ESP32-P4's chip revision as ``(major, minor)``, or None on any other host.

    v1.x and v3.x chips cannot run the same firmware image, and nothing in
    MicroPython tells them apart: ``sys.implementation`` is the same on both.
    """
    if soc() != "esp32p4":
        return None
    import machine
    return _p4_revision(machine.mem32[_P4_EFUSE_MAC_SYS_2])


def chip_key():
    """The chip's key in a manifest's ``"native"`` map (``esp32s3``, ...).

    The same as :func:`soc`, except on an ESP32-P4 of chip revision v3.x:
    those boards run the ``esp32p4-rev3`` firmware and cannot run the
    ``esp32p4`` image or core, so their key is ``esp32p4-rev3`` too.
    """
    chip = soc()
    if chip == "esp32p4":
        revision = p4_chip_revision()
        if revision is not None and revision[0] >= 3:
            return "esp32p4-rev3"
    return chip


def natmod_arch():
    """The native-module architecture key (``x64``, ``xtensawin``), or None.

    ``sys.implementation._mpy`` is the .mpy header integer: bits 8.. hold the
    feature byte (sub-version in bits 0-1, architecture in bits 2-7).
    """
    mpy = getattr(sys.implementation, "_mpy", None)
    if mpy is None:
        return None
    return _NATMOD_NAMES.get((mpy >> 10) & 0x2F)


def native_keys():
    """The keys this host installs from a manifest's ``"native"`` map."""
    keys = []
    chip = chip_key()
    if chip is not None:
        keys.append(chip)
    arch = natmod_arch()
    if arch is not None and arch not in keys:
        keys.append(arch)
    return keys


def engine_names():
    """The file names an app's engine build can have on this host.

    A chip selects a flash-resident core (``<soc>.xip``, linked for that chip's
    instruction and data windows) and a .mpy architecture selects a native
    module (``module_<arch>.mpy``). Those are the keys a package's manifest
    ``"native"`` map installs under, so an installed app holds exactly one of
    these names; the apps look for them in this order.
    """
    names = []
    chip = chip_key()
    if chip is not None:
        names.append(chip + ".xip")
    arch = natmod_arch()
    if arch is not None:
        names.append("module_" + arch + ".mpy")
    return names


def find_engine(directory):
    """(path, file name) of the engine file in ``directory``, or (None, None).

    The path is ``directory`` joined with the name, as given: a caller that
    needs it absolute resolves it before asking.
    """
    for name in engine_names():
        path = directory + "/" + name
        try:
            open(path, "rb").close()
        except OSError:
            continue
        return path, name
    return None, None
