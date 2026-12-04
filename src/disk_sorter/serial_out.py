"""Send the desired gate state to the microcontroller as lines like "G3\\n".

Protocol (host -> board):
    G<mask>   desired gate state; bit g-1 set = gate g open (G0 = all closed)
The host sends it whenever the mask changes and again every heartbeat_s, so the
board knows the host is alive. If the board hears nothing for 500 ms it closes
all gates. The board replies with ACK/ERR/ready lines, which poll() returns.
close() sends G0 first, so the gates close at once on a clean shutdown.

Servo angles: "A<g> <rest> <divert>" sets gate g's angles. They are sent on connect
and again whenever the board prints its boot line (a brown-out resets it to the
flashed defaults). "M<g>R" / "M<g>D" holds a gate at rest / divert for 5 s.

With no port configured, or if the port can't be opened, every call is a no-op
apart from a console message, so the sorter runs without hardware attached.
"""
try:
    import serial
except ImportError:          # pyserial is optional at runtime
    serial = None


def format_gates(mask):
    return f"G{int(mask)}\n"


def format_angles(gate, rest, divert):
    return f"A{int(gate)} {int(rest)} {int(divert)}\n"


BOOT_LINE = "disk sorter gate controller ready"


class SerialOut:
    def __init__(self, port="", baud=115200, heartbeat_s=0.2, rest_deg=None,
                 divert_deg=None):
        self.port = None
        self.heartbeat_s = heartbeat_s
        self.rest_deg = list(rest_deg or [])
        self.divert_deg = list(divert_deg or [])
        self._last_mask = None
        self._last_sent = None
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
            self.send_angles()
        except (serial.SerialException, OSError) as e:
            print(f"warning: serial: could not open {port} ({e}); running without it")

    @property
    def connected(self):
        return self.port is not None

    def set_gates(self, mask, t):
        """Write G<mask> if it changed or heartbeat_s has passed; return the line, else None."""
        if (mask == self._last_mask and self._last_sent is not None
                and t - self._last_sent < self.heartbeat_s):
            return None
        self._last_mask, self._last_sent = mask, t
        msg = format_gates(mask)
        self._write(msg)
        return msg

    def send_angles(self):
        """Send every gate's rest and divert angles."""
        for g, (rest, divert) in enumerate(zip(self.rest_deg, self.divert_deg), 1):
            self._write(format_angles(g, rest, divert))

    def set_angles(self, gate, rest, divert):
        """Change gate `gate`'s angles (1-based) here and on the board."""
        while len(self.rest_deg) < gate:
            self.rest_deg.append(0)
            self.divert_deg.append(60)
        self.rest_deg[gate - 1], self.divert_deg[gate - 1] = int(rest), int(divert)
        self._write(format_angles(gate, rest, divert))

    def pose(self, gate, divert):
        """Hold gate `gate` at its divert (True) or rest angle for a few seconds."""
        self._write(f"M{int(gate)}{'D' if divert else 'R'}\n")

    def _write(self, msg):
        if self.port is None:
            return
        try:
            self.port.write(msg.encode("ascii"))
        except (serial.SerialException, OSError) as e:
            print(f"warning: serial: write failed ({e}); disconnecting")
            self.close()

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
        lines = [l.decode("ascii", "replace").strip() for l in lines if l.strip()]
        if BOOT_LINE in lines:
            self.send_angles()       # the board reset to its flashed angles
        return lines

    def close(self):
        """Send G0 (all gates closed) for a clean shutdown, then close the port."""
        if self.port is None:
            return
        port, self.port = self.port, None
        try:
            port.write(format_gates(0).encode("ascii"))
        except OSError as e:     # already failing (e.g. unplugged): just close
            print(f"warning: serial: could not send G0 on close ({e})")
        finally:
            port.close()
