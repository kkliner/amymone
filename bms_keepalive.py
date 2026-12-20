#!/usr/bin/env python3

import os
import termios
import time
from datetime import datetime
import serial

# Replace 'bms_lib' with the actual filename of your library (without .py)
import amymone_functions as amy

SERIAL_PORT = "/dev/ttyUSB0"
BAUD_RATE = 115200          # Match your BMS baud rate
READ_TIMEOUT_SEC = 2.0
INTERVAL_SEC = 3600         # 1 hour (resets the 4-hour auto-off timer)


def timestamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_port_attrs(port: str) -> list | None:
    """Snapshot current termios settings for the serial device."""
    try:
        fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            return termios.tcgetattr(fd)
        finally:
            os.close(fd)
    except OSError:
        return None


def restore_port_attrs(port: str, attrs: list | None) -> None:
    """Restore previously saved termios settings to the serial device."""
    if attrs is None:
        return
    try:
        fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            termios.tcsetattr(fd, termios.TCSANOW, attrs)
        finally:
            os.close(fd)
    except OSError as exc:
        print(f"[{timestamp()}] WARNING: Could not restore port settings: {exc}")


def send_keepalive() -> None:
    cmd = amy.build_r001()
    original_attrs = get_port_attrs(SERIAL_PORT)

    try:
        with serial.Serial(
            port=SERIAL_PORT,
            baudrate=BAUD_RATE,
            timeout=READ_TIMEOUT_SEC,
            write_timeout=READ_TIMEOUT_SEC,
        ) as ser:
            fd = ser.fileno()
            attrs = termios.tcgetattr(fd)
            attrs[2] &= ~termios.HUPCL  # cflag: disable hang-up on close
            termios.tcsetattr(fd, termios.TCSANOW, attrs)
            ser.reset_input_buffer()
            ser.write(cmd)
            ser.flush()
            print(f"[{timestamp()}] Sent {cmd!r} to {SERIAL_PORT}")

            raw_response = ser.read_until(b":D001END\r\n", size=128)

        if not raw_response:
            print(f"[{timestamp()}] WARNING: No response received (timeout).")
            return

        parsed = amy.parse_d001(raw_response)
        print(
            f"[{timestamp()}] OK: Received valid :D001 response "
            f"(Pack: {parsed['pack_voltage_v']:.2f} V, "
            f"SoC: {parsed['charge_percent']}%, "
            f"Current: {parsed['current_a']:.3f} A)"
        )

    except serial.SerialException as exc:
        print(f"[{timestamp()}] ERROR: Serial port error on {SERIAL_PORT}: {exc}")
    except ValueError as exc:
        print(f"[{timestamp()}] WARNING: Unexpected or invalid response: {exc}")
    finally:
        # Always restore exact prior tty/termios settings after pyserial closes
        restore_port_attrs(SERIAL_PORT, original_attrs)


def main() -> None:
    print(f"[{timestamp()}] Starting BMS keep-alive loop (interval: {INTERVAL_SEC}s)...")
    while True:
        send_keepalive()
        time.sleep(INTERVAL_SEC)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print(f"\n[{timestamp()}] Keep-alive stopped by user.")
