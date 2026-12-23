#!/usr/bin/env python3
"""
Read the current BMS configuration via :R003 and update only the cell profile ID
via :SETB, preserving serial number, cell topology (S/P), and production date.
"""

import argparse
from datetime import datetime
from pathlib import Path
import sys
import time
import serial

sys.path.insert(0, str(Path(__file__).resolve().parent))
import amymone_functions as amy  # noqa: E402


def send_and_receive(ser: serial.Serial, tx_frame: bytes, end_marker: bytes, timeout: float = 2.0) -> bytes:
    """Transmit a command frame and read until end_marker or timeout."""
    ser.reset_input_buffer()
    ser.write(tx_frame)
    ser.flush()

    buf = bytearray()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        chunk = ser.read(ser.in_waiting or 1)
        if chunk:
            buf.extend(chunk)
            if end_marker in buf:
                return bytes(buf)
    raise TimeoutError(f"Timed out waiting for {end_marker!r}; received {len(buf)} bytes: {bytes(buf)!r}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Update BMS cell profile ID while preserving existing config")
    parser.add_argument("port", help="Serial port (e.g., /dev/ttyUSB0)")
    parser.add_argument("profile_id", type=int, choices=range(6), help="Target cell profile ID (0..5)")
    parser.add_argument("--baud", type=int, default=115200, help="Serial baud rate (default: 115200)")
    args = parser.parse_args()

    with serial.Serial(args.port, baudrate=args.baud, timeout=0.1) as ser:
        # 1. Read current configuration
        print(f"Querying current BMS configuration on {args.port}...")
        d003_raw = send_and_receive(ser, amy.build_r003(), b":D003END\r\n")
        current = amy.parse_d003(d003_raw)

        prod_dt: datetime | None = current["battery_production_date"]
        if prod_dt is None:
            raise RuntimeError("Current battery_production_date is None; cannot safely reconstruct :SETB payload")

        print("\nCurrent Configuration:")
        print(f"  Serial Number   : {current['serial_number']}")
        print(f"  Topology        : {current['series_cells']}S {current['parallel_cells']}P")
        print(f"  Production Date : {prod_dt:%Y-%m-%d %H:%M}")
        print(f"  Current Profile : {current['profile_id']} ({current['profile_description']})")
        print(f"  Target Profile  : {args.profile_id}")

        if current["profile_id"] == args.profile_id:
            print("\nBMS is already configured with target profile. Nothing to do.")
            return

        # 2. Build :SETB frame preserving all fields except profile_id
        setb_frame = amy.build_setb(
            serial_number=current["serial_number"],
            series_cells=current["series_cells"],
            parallel_cells=current["parallel_cells"],
            profile_id=args.profile_id,
            year=prod_dt.year,
            month=prod_dt.month,
            day=prod_dt.day,
            hour=prod_dt.hour,
            minute=prod_dt.minute,
        )

        # 3. Write updated configuration and verify via :R003
        time.sleep(0.2)
        print("\nSending :SETB command...")
        ack_raw = send_and_receive(ser, setb_frame, b":SETBOK\r\n", timeout=10.0)
        amy.parse_setb(ack_raw)
        print("Received :SETBOK acknowledgement.")

        time.sleep(0.2)
        verify_raw = send_and_receive(ser, amy.build_r003(), b":D003END\r\n", timeout=10.0)
        updated = amy.parse_d003(verify_raw)
        print(f"Verified Profile  : {updated['profile_id']} ({updated['profile_description']})")
        print(f"Verified Capacity : {updated['pack_capacity_ah']:.2f} Ah ({updated['pack_capacity_mah']} mAh)")


if __name__ == "__main__":
    main()
