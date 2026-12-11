class LoRaManager:
    """Shared access point for the configured LoRa radio chip."""

    radioChip = None
    # TCXO supply voltage for SX126x begin(); boards whose TCXO runs at another voltage set it.
    tcxoVoltage = 3.0
