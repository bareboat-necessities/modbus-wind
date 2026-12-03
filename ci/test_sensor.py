"""Smoke-test the packaged reader against a SEN0658 on a pseudo-terminal."""

from contextlib import ExitStack
import os
import pty
import select
import subprocess
import sys
import time


# The sensor example in the README supplies all four request/response pairs.
EXCHANGES = (
    ("01 03 01 F4 00 04 04 07", "01 03 08 00 0E 00 01 00 02 00 6E 67 FB"),
    ("01 03 01 F8 00 03 85 C6", "01 03 06 01 C3 00 F6 02 06 05 E5"),
    ("01 03 01 FB 00 03 75 C6", "01 03 06 00 05 00 0F 03 FB 9C 05"),
    ("01 03 01 FE 00 02 A4 07", "01 03 04 00 00 00 32 7B E6"),
)


def read_frame(fd, size):
    frame = bytearray()
    deadline = time.monotonic() + 10
    while len(frame) < size:
        remaining = max(0, deadline - time.monotonic())
        if not select.select([fd], [], [], remaining)[0]:
            raise RuntimeError(f"Modbus reader timed out after sending {frame.hex(' ')}")
        frame.extend(os.read(fd, size - len(frame)))
    return frame


def test_sensor(executable):
    with ExitStack() as cleanup:
        sensor, reader = pty.openpty()
        cleanup.callback(os.close, sensor)
        cleanup.callback(os.close, reader)
        command = [executable, "--port", os.ttyname(reader), "--nmea", "--once", "--timeout-ms", "10000"]
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
            try:
                for request, response in EXCHANGES:
                    expected = bytes.fromhex(request)
                    frame = read_frame(sensor, len(expected))
                    if frame != expected:
                        raise RuntimeError(f"Expected {request}, received {frame.hex(' ')}")
                    os.write(sensor, bytes.fromhex(response))
                output, errors = process.communicate(timeout=10)
            finally:
                if process.poll() is None:
                    process.kill()
            if process.returncode:
                raise RuntimeError(f"sen0658_poll exited with {process.returncode}: {errors}")

    lines = output.splitlines()
    if len(lines) != 6 or lines[0] != "$WIMWV,110.0,R,0.14,M,A*15" or lines[-1] != "$WIXDR,G,50,LX,LIGHT*58":
        raise RuntimeError(f"Unexpected NMEA sentences:\n{output}")


if __name__ == "__main__":
    test_sensor(sys.argv[1])
