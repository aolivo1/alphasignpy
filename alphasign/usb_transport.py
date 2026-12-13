"""USB bulk transport for compatible BetaBrite Prism signs."""

from __future__ import annotations

import time

import libusb_package
import usb.core
import usb.util

from .exceptions import ConnectionError


class USBTransport:
    """A paced USB bulk connection with buffered reads."""

    def __init__(
        self, vendor_id: int, product_id: int, timeout: float, write_timeout: float | None = None
    ) -> None:
        if timeout <= 0 or (write_timeout is not None and write_timeout <= 0):
            raise ValueError("USB timeouts must be greater than zero.")
        self.timeout_ms = max(1, int(timeout * 1000))
        self.write_timeout_ms = (
            self.timeout_ms if write_timeout is None else max(1, int(write_timeout * 1000))
        )
        self.buffer = bytearray()
        self.device: usb.core.Device | None = None
        backend = libusb_package.get_libusb1_backend()
        if backend is None:
            raise ConnectionError("Could not load a libusb backend.")
        try:
            devices = list(
                usb.core.find(
                    find_all=True, idVendor=vendor_id, idProduct=product_id, backend=backend
                )
            )
            if len(devices) != 1:
                raise ConnectionError(f"Expected one USB sign; found {len(devices)}.")
            device = devices[0]
            try:
                interface = device.get_active_configuration()[(0, 0)]
                for address in (0x02, 0x82):
                    endpoint = usb.util.find_descriptor(interface, bEndpointAddress=address)
                    if (
                        endpoint is None
                        or usb.util.endpoint_type(endpoint.bmAttributes)
                        != usb.util.ENDPOINT_TYPE_BULK
                    ):
                        raise ConnectionError(f"USB bulk endpoint {address:#04x} was not found.")
                usb.util.claim_interface(device, interface.bInterfaceNumber)
            except (usb.core.USBError, ConnectionError, KeyError):
                usb.util.dispose_resources(device)
                raise
            self.device = device
        except usb.core.USBError as exc:
            raise ConnectionError(f"Could not open USB sign: {exc}") from exc
        except KeyError as exc:
            raise ConnectionError("USB interface 0 was not found.") from exc

    def close(self) -> None:
        if self.device is not None:
            usb.util.dispose_resources(self.device)
            self.device = None
            self.buffer.clear()

    def write(self, data: bytes) -> None:
        if self.device is None:
            raise ConnectionError("USB sign is not open.")
        try:
            for offset in range(0, len(data), 32):
                chunk = data[offset : offset + 32]
                written = self.device.write(0x02, chunk, timeout=self.write_timeout_ms)
                if written != len(chunk):
                    raise ConnectionError(f"Short USB write: {written} of {len(chunk)} bytes.")
                if offset + len(chunk) < len(data):
                    time.sleep(0.1)
        except usb.core.USBError as exc:
            raise ConnectionError(f"USB write failed: {exc}") from exc

    def read(self, size: int) -> bytes:
        if self.device is None:
            raise ConnectionError("USB sign is not open.")
        if size < 0:
            raise ValueError("Read size must not be negative.")
        while len(self.buffer) < size:
            try:
                chunk = self.device.read(0x82, 512, timeout=self.timeout_ms)
            except usb.core.USBTimeoutError:
                break
            except usb.core.USBError as exc:
                raise ConnectionError(f"USB read failed: {exc}") from exc
            if not chunk:
                break
            self.buffer.extend(chunk)
        result = bytes(self.buffer[:size])
        del self.buffer[:size]
        return result

    def clear_input(self) -> None:
        if self.device is None:
            raise ConnectionError("USB sign is not open.")
        self.buffer.clear()
        try:
            for _ in range(32):
                self.device.read(0x82, 512, timeout=250)
        except usb.core.USBTimeoutError:
            return
        except usb.core.USBError as exc:
            raise ConnectionError(f"USB input drain failed: {exc}") from exc
        raise ConnectionError("USB input did not drain before the query.")
