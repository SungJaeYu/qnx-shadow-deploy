"""Receive the passive QNX board UART on a Unix serial device."""
import errno
import os
import select
import termios
import threading
import tty

from board_relay import MAX_FRAME_BYTES

RECONNECT_SECONDS = 0.25
DISCONNECT_ERRORS = {errno.EIO, errno.ENODEV, errno.ENXIO}


class SerialReader:
    def __init__(self, fd, stop):
        self.fd = fd
        self.stop = stop
        self.pending = bytearray()

    def readline(self, limit):
        while True:
            newline = self.pending.find(b"\n", 0, limit)
            if newline >= 0 or len(self.pending) >= limit:
                end = newline + 1 if newline >= 0 else limit
                break
            if self.stop.is_set():
                end = len(self.pending)
                break
            ready, _, _ = select.select([self.fd], [], [], RECONNECT_SECONDS)
            if not ready:
                continue
            try:
                chunk = os.read(self.fd, MAX_FRAME_BYTES)
            except BlockingIOError:
                continue
            except OSError as error:
                if error.errno not in DISCONNECT_ERRORS:
                    raise
                chunk = b""
            if not chunk:
                end = len(self.pending)
                break
            self.pending.extend(chunk)
        line = bytes(self.pending[:end])
        del self.pending[:end]
        return line


def configure_serial(fd):
    tty.setraw(fd, termios.TCSANOW)
    options = termios.tcgetattr(fd)
    for flag in ("CRTSCTS", "CCTS_OFLOW", "CRTS_IFLOW", "CDTR_IFLOW", "CDSR_OFLOW", "CCAR_OFLOW"):
        options[2] &= ~getattr(termios, flag, 0)
    options[2] &= ~(termios.CSIZE | termios.PARENB | termios.CSTOPB)
    options[2] |= termios.CS8 | termios.CLOCAL | termios.CREAD
    options[4] = options[5] = termios.B115200
    termios.tcsetattr(fd, termios.TCSANOW, options)


def consume_serial(relay, device, stop=None):
    stop = stop if stop is not None else threading.Event()
    while not stop.is_set():
        try:
            fd = os.open(device, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
        except OSError:
            stop.wait(RECONNECT_SECONDS)
            continue
        try:
            configure_serial(fd)
            relay.consume(SerialReader(fd, stop), serial=True)
        except (OSError, termios.error):
            with relay.lock:
                relay.upstream = "read-error"
        finally:
            os.close(fd)
        stop.wait(RECONNECT_SECONDS)
