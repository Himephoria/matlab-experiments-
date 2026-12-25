"""iQ-LED light through the user's labkit.iqled wrapper (iQ-LED C-API V3.3.0).

Only the LED controller is opened; no spectrometer is needed or touched.
Not yet run against the device.
"""
from __future__ import annotations

import ctypes


class IQLedLight:
    def __init__(self, serial: str | None = None):
        from labkit.iqled import IQLED, _Ctrl
        self.iq = IQLED()
        ctrls, n = (_Ctrl * 16)(), ctypes.c_uint(16)
        self.iq.call("iQ_LED_CreateObjects", ctrls, ctypes.byref(n))
        self.iq._leds = [(ctrls[i].id, ctrls[i].deviceID.decode()) for i in range(n.value)]  # so close() frees them
        handles = {self.iq.led_serial(h): h for h, _ in self.iq._leds}
        if not handles:
            raise RuntimeError("no iQ-LED found")
        if serial is not None and serial not in handles:
            raise RuntimeError(f"iQ-LED {serial} not found; connected: {', '.join(handles)}")
        self.serial = serial if serial is not None else next(iter(handles))
        self.led = handles[self.serial]
        self.on: set[int] = set()
        self.iq.led_off(self.led)

    def set_channels(self, channels: dict[str, float]) -> None:
        new = {int(ch): float(v) for ch, v in channels.items()}
        for ch, v in new.items():
            if not 0 <= v <= 1:
                raise ValueError(f"drive {v} out of range for channel {ch}")
        for ch in self.on - new.keys():
            self.iq.led_channel(self.led, ch, 0)
        for ch, v in new.items():
            self.iq.led_channel(self.led, ch, 100 * v)
        self.on = set(new)

    def off(self) -> None:
        self.iq.led_off(self.led)
        self.on = set()

    def channel_wavelengths(self) -> dict[int, float]:
        from labkit.iqled import IQError
        out = {}
        for ch in range(1, 35):
            try:
                out[ch] = self.iq.led_channel_wavelength(self.led, ch)
            except IQError:
                pass
        return out

    def close(self) -> None:
        self.off()
        self.iq.close()
