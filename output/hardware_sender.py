"""
output/hardware_sender.py
Handles sending LED colour data to: simulator (no-op), WLED via UDP (DRGB
protocol), or a physical serial device.
"""

from __future__ import annotations

import socket
import struct
from typing import Optional

from capture.zone_mapper import LEDArray

try:
    import serial as _serial  # type: ignore[import]
    _SERIAL_AVAILABLE = True
except ImportError:
    _SERIAL_AVAILABLE = False


class HardwareSender:
    """
    Sends processed LED arrays to the selected output target.

    Parameters
    ----------
    target : str
        Output mode: 'simulator', 'wled_udp', or 'serial'.
    wled_ip : str
        IP address of the WLED controller (used when target='wled_udp').
    wled_port : int
        UDP port for WLED (default 21324).
    serial_port : str
        Serial port name, e.g. 'COM3' or '/dev/ttyUSB0' (used when target='serial').
    serial_baud : int
        Baud rate for the serial connection (default 115200).
    """

    def __init__(
        self,
        target: str = "simulator",
        wled_ip: str = "192.168.1.100",
        wled_port: int = 21324,
        serial_port: str = "COM3",
        serial_baud: int = 115200,
    ) -> None:
        self.target = target
        self._sock: Optional[socket.socket] = None
        self._ser: Optional[object] = None

        if target == "wled_udp":
            self._init_udp(wled_ip, wled_port)
        elif target == "serial":
            self._init_serial(serial_port, serial_baud)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def send(self, leds: LEDArray) -> None:
        """
        Send the LED array to the configured output.

        Parameters
        ----------
        leds : LEDArray
            List of (R, G, B) tuples.
        """
        if self.target == "simulator":
            return  # Data is broadcast via WebSocket from api.py
        elif self.target == "wled_udp":
            self._send_wled(leds)
        elif self.target == "serial":
            self._send_serial(leds)

    def close(self) -> None:
        """Release underlying socket / serial connections."""
        if self._sock is not None:
            self._sock.close()
            self._sock = None
        if self._ser is not None and _SERIAL_AVAILABLE:
            try:
                self._ser.close()  # type: ignore[union-attr]
            except Exception:
                pass
            self._ser = None

    # ------------------------------------------------------------------
    # Private helpers — initialisation
    # ------------------------------------------------------------------

    def _init_udp(self, ip: str, port: int) -> None:
        """Open a UDP socket aimed at the WLED controller."""
        self._wled_addr = (ip, port)
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def _init_serial(self, port: str, baud: int) -> None:
        """Open a serial connection."""
        if not _SERIAL_AVAILABLE:
            raise RuntimeError(
                "pyserial is not installed. Run: pip install pyserial"
            )
        self._ser = _serial.Serial(port, baud, timeout=0.1)  # type: ignore[attr-defined]

    # ------------------------------------------------------------------
    # Private helpers — send implementations
    # ------------------------------------------------------------------

    def _send_wled(self, leds: LEDArray) -> None:
        """
        WLED DRGB protocol packet:
            Byte 0 : 0x02  (DRGB mode)
            Byte 1 : 0xFF  (wait-for-timeout, no early frame end)
            Bytes 2… : R G B R G B … (one triplet per LED)
        """
        if self._sock is None:
            return
        payload = bytearray(b"\x02\xff")
        for r, g, b in leds:
            payload += bytes([r & 0xFF, g & 0xFF, b & 0xFF])
        try:
            self._sock.sendto(payload, self._wled_addr)
        except OSError:
            pass  # Silently drop if network is unreachable

    def _send_serial(self, leds: LEDArray) -> None:
        """
        Simple framed serial protocol:
            Start byte : 0x02
            Length     : 2 bytes big-endian (number of LEDs × 3)
            Data       : R G B × N
            End byte   : 0x03
        """
        if self._ser is None:
            return
        data = bytearray()
        for r, g, b in leds:
            data += bytes([r & 0xFF, g & 0xFF, b & 0xFF])
        length = struct.pack(">H", len(data))
        packet = b"\x02" + length + bytes(data) + b"\x03"
        try:
            self._ser.write(packet)  # type: ignore[union-attr]
        except Exception:
            pass  # Silently drop write errors (e.g., device disconnected)
