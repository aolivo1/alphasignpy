"""Tests for the optional USB bulk transport."""

from __future__ import annotations

from unittest.mock import MagicMock, call, patch

import pytest

from alphasign.exceptions import ConnectionError
from alphasign.sign import Sign

usb_core = pytest.importorskip("usb.core")
pytest.importorskip("libusb_package")


@pytest.fixture
def usb_device():
    device = MagicMock()
    interface = MagicMock()
    interface.bInterfaceNumber = 0
    device.get_active_configuration.return_value.__getitem__.return_value = interface
    device.write.side_effect = lambda endpoint, data, timeout: len(data)
    endpoint = MagicMock()
    endpoint.bmAttributes = 2
    with (
        patch("alphasign.usb_transport.libusb_package.get_libusb1_backend", return_value=object()),
        patch("alphasign.usb_transport.usb.core.find", return_value=[device]),
        patch("alphasign.usb_transport.usb.util.find_descriptor", return_value=endpoint),
        patch("alphasign.usb_transport.usb.util.claim_interface"),
        patch("alphasign.usb_transport.usb.util.dispose_resources") as dispose,
    ):
        yield device, dispose


def test_usb_send_paces_chunks_and_respects_protocol_delays(usb_device):
    device, dispose = usb_device
    sign = Sign()
    sign.open_usb()
    assert sign.connection == "usb"
    with patch("alphasign.sign.time.sleep") as sleep:
        sign.send(b"A" * 65 + b"\xff" + b"B")
    assert device.write.call_args_list == [
        call(0x02, b"A" * 32, timeout=1000),
        call(0x02, b"A" * 32, timeout=1000),
        call(0x02, b"A", timeout=1000),
        call(0x02, b"B", timeout=1000),
    ]
    assert sleep.call_args_list == [call(0.1), call(0.1), call(0.1)]
    sign.close()
    assert not sign.is_open
    dispose.assert_called_once_with(device)


def test_usb_response_buffers_multiple_bytes_and_checks_ack(usb_device):
    device, _ = usb_device
    device.read.side_effect = [b"\x06\x40", b"\x01hello\x04"]
    sign = Sign()
    sign.open_usb()
    sign.enable_ack_nak()
    sign.send(b"command")
    assert sign.read_response(raise_on_timeout=True) == b"\x01hello\x04"
    assert device.read.call_count == 2
    sign.close()


def test_usb_timeout_and_short_write_are_reported(usb_device):
    device, _ = usb_device
    sign = Sign()
    sign.open_usb()
    device.read.side_effect = usb_core.USBTimeoutError("timeout")
    assert sign.read(1) == b""
    device.write.side_effect = None
    device.write.return_value = 1
    with pytest.raises(ConnectionError, match="Short USB write"):
        sign.write(b"longer")
    sign.close()


def test_usb_clear_input_discards_pending_data_and_preserves_write_timeout(usb_device):
    device, _ = usb_device
    device.read.side_effect = [b"old", usb_core.USBTimeoutError("timeout")]
    sign = Sign()
    sign.open_usb(timeout=2, write_timeout=5)
    sign.clear_input()
    sign.write(b"test")
    assert device.read.call_args_list == [
        call(0x82, 512, timeout=250),
        call(0x82, 512, timeout=250),
    ]
    device.write.assert_called_once_with(0x02, b"test", timeout=5000)
    sign.close()


def test_usb_clear_input_fails_when_stream_never_drains(usb_device):
    device, _ = usb_device
    device.read.return_value = b"old"
    sign = Sign()
    sign.open_usb()
    with pytest.raises(ConnectionError, match="did not drain"):
        sign.clear_input()
    sign.close()


def test_usb_open_rejects_missing_or_ambiguous_signs():
    sign = Sign()
    with (
        patch("alphasign.usb_transport.libusb_package.get_libusb1_backend", return_value=object()),
        patch("alphasign.usb_transport.usb.core.find", return_value=[]),
        pytest.raises(ConnectionError, match="found 0"),
    ):
        sign.open_usb()
    assert not sign.is_open


def test_usb_open_releases_device_when_endpoint_is_missing(usb_device):
    device, dispose = usb_device
    with patch("alphasign.usb_transport.usb.util.find_descriptor", return_value=None):
        with pytest.raises(ConnectionError, match="endpoint"):
            Sign().open_usb()
    dispose.assert_called_once_with(device)


def test_opening_serial_closes_existing_usb(usb_device):
    device, dispose = usb_device
    serial_port = MagicMock()
    serial_port.is_open = True
    sign = Sign()
    sign.open_usb()
    with patch("alphasign.sign.serial.Serial", return_value=serial_port):
        sign.open("COM3")
    assert sign.connection == "serial"
    dispose.assert_called_once_with(device)
    sign.close()
