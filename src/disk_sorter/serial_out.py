"""Send sorted classes to the microcontroller as lines like "C2 48.5\\n".

Protocol (host -> board), one line per disk as it crosses the trigger line:
    C<n> <speed>   class n (1-based, 0 = unknown), belt speed in mm/s
    C<n>           same, speed unknown: the board uses its default travel time
The board replies with free-form lines (ACK/ERR), which are printed.

With no port configured, or if the port can't be opened, every call is a no-op
apart from a console message, so the sorter runs without hardware attached.
"""
try:
    import serial
except ImportError:          # pyserial is optional at runtime
    serial = None


def format_message(code, speed_mm_s=None):
    if speed_mm_s is None:
        return f"C{code}\n"
    return f"C{code} {speed_mm_s:.1f}\n"


class SerialOut:
    def __init__(self, port="", baud=115200):
        self.port = None
        self._buf = b""
        if not port:
            print("serial: no port configured, running without a microcontroller")
            return
        if serial is None:
            print("warning: serial: pyserial not installed, running without a microcontroller")
            return
        try:
            s = serial.Serial()
            s.port, s.baudrate, s.timeout, s.write_timeout = port, baud, 0, 0.1
            # Keep DTR/RTS low: toggling them can reset an ESP32 on open.
            s.dtr = s.rts = False
            s.open()
            self.port = s
            print(f"serial: connected to {port} @ {baud}")
        except (serial.SerialException, OSError) as e:
            print(f"warning: serial: could not open {port} ({e}); running without it")

    @property
    def connected(self):
        return self.port is not None

    def send(self, code, speed_mm_s=None):
        msg = format_message(code, speed_mm_s)
        if self.port is None:
            return msg
        try:
            self.port.write(msg.encode("ascii"))
        except (serial.SerialException, OSError) as e:
            print(f"warning: serial: write failed ({e}); disconnecting")
            self.close()
        return msg

    def poll(self):
        """Return any complete lines the board has sent back."""
        if self.port is None:
            return []
        try:
            data = self.port.read(self.port.in_waiting or 0)
        except (serial.SerialException, OSError) as e:
            print(f"warning: serial: read failed ({e}); disconnecting")
            self.close()
            return []
        self._buf += data
        *lines, self._buf = self._buf.split(b"\n")
        return [l.decode("ascii", "replace").strip() for l in lines if l.strip()]

    def close(self):
        if self.port is not None:
            try:
                self.port.close()
            finally:
                self.port = None
