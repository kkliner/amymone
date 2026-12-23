#!/usr/bin/env python3

import struct
from typing import Any
from datetime import datetime
import math
import time

# Command library
R001 = b"R001"  # Request 1
R002 = b"R002"  # Request 2
R003 = b"R003"  # Request 3
R004 = b"R004"  # Request 4
R005 = b"R005"  # Request 5 
SETD = b"SETD"  # Set Date
DELB = b"DELB"  # Delete Battery Data
SETB = b"SETB"  # Set Battery Data
DELF = b"DELF"  # Delete Battery Faults and Events
SRST = b"SRST"  # Reset the BMS

# Command constants
CMD_HEADER = b":"
CMD_FOOTER = b"\r\n"

# Response library
D001 = b"D001"  # Data 1
D002 = b"D002"  # Data 2
D003 = b"D003"  # Data 3
D004 = b"D004"  # Data 4
D005 = b"D005"  # Data 5
DELDONE = b"DELDONE"    # Delete Battery Log Done
SETBOK = b"SETBOK"  # Confirm Battery Data Set
SETDOK = b"SETDOK"  # Confirm Date Set
PWRDWN = b"PWRDWN"  # BMS Powering Down
RDY = b"RDY"        # BMS is Ready on Power Up
NOBATTDATA = b"NOBATTDATA"  # No Battery Data Set

# Response constants
RESP_FOOTER = b"END" + CMD_FOOTER
CHECKSUM_HEADER = b"X"

# Alarm code library
ALARM_CODES: dict[int, str] = {
    1: "CHG_OVERCURRENT",
    2: "DSG_OVERCURRENT",
    3: "BMS_HW_MALFUNCTION",
    4: "OVERVOLTAGE",
    5: "CHG_SHORT_CIRCUIT",
    6: "DSG_SHORT_CIRCUIT",
    7: "UNDERVOLTAGE",
    8: "CLOCK_OUT_OF_DATE",
    9: "PCB_OVERTEMPERATURE",
    10: "DEEP_UNDERVOLTAGE",
    11: "CHANGE_BATTERY",
    12: "CELL_UNBALANCED",
    13: "UNDERTEMPERATURE",
    14: "OVERTEMPERATURE",
}

BMS_STATUS_BITS: dict[int, tuple[str, str]] = {
    0: ("MOSFET_DSG_OFF", "MOSFET_DSG_ON"),
    1: ("MOSFET_CHG_OFF", "MOSFET_CHG_ON"),
}

CELL_PROFILES: dict[int, dict[str, Any]] = {
    0: {
        "cell_capacity_mah": 3070,
        "cell_resistance_tenth_mohm": 1040,
        "cell_resistance_mohm": 104.0,
        "description": "Li-ion 3070 mAh (104.0 mΩ)",
    },
    1: {
        "cell_capacity_mah": 2900,
        "cell_resistance_tenth_mohm": 430,
        "cell_resistance_mohm": 43.0,
        "description": "Li-ion 2900 mAh (43.0 mΩ, Default)",
    },
    2: {
        "cell_capacity_mah": 2050,
        "cell_resistance_tenth_mohm": 250,
        "cell_resistance_mohm": 25.0,
        "description": "Li-ion 2050 mAh (25.0 mΩ)",
    },
    3: {
        "cell_capacity_mah": 3350,
        "cell_resistance_tenth_mohm": 440,
        "cell_resistance_mohm": 44.0,
        "description": "Li-ion 3350 mAh (44.0 mΩ)",
    },
    4: {
        "cell_capacity_mah": 2850,
        "cell_resistance_tenth_mohm": 470,
        "cell_resistance_mohm": 47.0,
        "description": "Li-ion 2850 mAh (47.0 mΩ)",
    },
    5: {
        "cell_capacity_mah": 3200,
        "cell_resistance_tenth_mohm": 520,
        "cell_resistance_mohm": 52.0,
        "description": "Li-ion 3200 mAh (52.0 mΩ)",
    },
}

NOMINAL_CELL_VOLTAGE = 3.6  # Standard Li-ion nominal cell voltage (V)


def decode_alarm_codes(alarm_code: bytes | bytearray | int) -> list[str]:
    """Decode a 2-byte LSB or integer BMS alarm bitmask into active alarm names."""
    if isinstance(alarm_code, (bytes, bytearray)):
        if len(alarm_code) != 2:
            raise ValueError(f"Expected 2-byte alarm_code, got {len(alarm_code)} bytes")
        mask = int.from_bytes(alarm_code, byteorder="little")
    else:
        mask = int(alarm_code)

    return [name for bit, name in ALARM_CODES.items() if mask & (1 << bit)]


def decode_bms_status(bms_status: bytes | bytearray | int) -> list[str]:
    """Decode a BMS status integer or LSB bytes into MOSFET state labels."""
    if isinstance(bms_status, (bytes, bytearray)):
        mask = int.from_bytes(bms_status, byteorder="little")
    else:
        mask = int(bms_status)

    return [
        on_label if (mask & (1 << bit)) else off_label
        for bit, (off_label, on_label) in BMS_STATUS_BITS.items()
    ]


def decode_battery_config(battery_config: bytes | bytearray) -> dict[str, Any]:
    """
    Decode the 3-byte BMS batteryConfig field [S, P, Profile] into pack specs.
      - Byte 0: Series cell count (S, valid firmware range 5..12)
      - Byte 1: Parallel cell count (P, valid firmware range >= 2)
      - Byte 2: Cell profile index (0..5 populated in flash; 6..7 zero-initialized)
    """
    if len(battery_config) != 3:
        raise ValueError(f"battery_config must be 3 bytes, got {len(battery_config)}")

    series_cells = battery_config[0]
    parallel_cells = battery_config[1]
    profile_id = battery_config[2]

    profile = CELL_PROFILES.get(profile_id)
    if series_cells == 0 and parallel_cells == 0:
        cell_capacity_mah = 0
        pack_capacity_mah = 0
        pack_capacity_ah = 0.0
        pack_resistance_mohm = 0.0
        profile_description = "Unconfigured / Blank"
    elif profile is not None and parallel_cells > 0:
        cell_capacity_mah = profile["cell_capacity_mah"]
        pack_capacity_mah = cell_capacity_mah * parallel_cells
        pack_capacity_ah = round(pack_capacity_mah / 1000.0, 2)
        pack_resistance_mohm = round(
            (profile["cell_resistance_mohm"] / parallel_cells) * series_cells, 2
        )
        profile_description = profile["description"]
    else:
        cell_capacity_mah = 0
        pack_capacity_mah = 0
        pack_capacity_ah = 0.0
        pack_resistance_mohm = 0.0
        profile_description = f"Unknown / Uninitialized Profile ({profile_id})"

    return {
        "series_cells": series_cells,
        "parallel_cells": parallel_cells,
        "profile_id": profile_id,
        "profile_description": profile_description,
        "cell_capacity_mah": cell_capacity_mah,
        "pack_capacity_mah": pack_capacity_mah,
        "pack_capacity_ah": pack_capacity_ah,
        "nominal_voltage_v": round(series_cells * NOMINAL_CELL_VOLTAGE, 2),
        "estimated_pack_resistance_mohm": pack_resistance_mohm,
    }


def encode_battery_config(series_cells: int, parallel_cells: int, profile_id: int) -> bytes:
    """Validate and pack [S, P, Profile] into the 3-byte battery_config payload for :SETB."""
    if not (5 <= series_cells <= 12):
        raise ValueError(f"series_cells (S) must be 5..12, got {series_cells}")
    if parallel_cells < 2:
        raise ValueError(f"parallel_cells (P) must be >= 2, got {parallel_cells}")
    if profile_id not in CELL_PROFILES:
        raise ValueError(f"profile_id must be one of {list(CELL_PROFILES)}, got {profile_id}")

    return bytes([series_cells, parallel_cells, profile_id])


def crc32(data: bytes | bytearray) -> int:
    """CRC-32/MPEG-2: poly=0x04C11DB7, init=0xFFFFFFFF, non-reflected, xorout=0."""
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            if crc & 0x80000000:
                crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF
            else:
                crc = (crc << 1) & 0xFFFFFFFF
    return crc


def verify_frame_checksum(frame: bytes | bytearray) -> None:
    """Verify the 'X' marker and 8-bit modular sum from offset 5 up to the checksum."""
    checksum_offset = len(frame) - 12  # 2-byte checksum + 10-byte ':D00xEND\r\n'
    expected_sum = sum(frame[5:checksum_offset]) & 0xFF
    expected_bytes = CHECKSUM_HEADER + bytes([expected_sum])
    actual_bytes = bytes(frame[checksum_offset : checksum_offset + 2])

    if actual_bytes != expected_bytes:
        raise ValueError(
            f"Checksum mismatch: got {actual_bytes.hex(' ')}, expected {expected_bytes.hex(' ')}"
        )
    

def frame_formatter(raw_frame: bytes) -> bytes:
    """Escape intentional 0x0D bytes and append the CRLF frame terminator."""
    escaped_payload = raw_frame.replace(b'\r', b'\r\r')
    return CMD_HEADER + escaped_payload + CMD_FOOTER


def extract_response_frame(
    buffer: bytes | bytearray,
    resp_code: bytes,
    frame_length: int | None = None,
    verify_checksum: bool = True,
    has_end_tag: bool = True,
) -> bytes:
    """Locate and validate the header, footer, and optional checksum of any BMS response."""
    expected_header = CMD_HEADER + resp_code
    expected_footer = (expected_header + RESP_FOOTER) if has_end_tag else CMD_FOOTER

    start = buffer.find(expected_header)
    if start == -1:
        raise ValueError(f"Header {expected_header!r} not found in buffer")

    end = buffer.find(expected_footer, start + len(expected_header))
    if end == -1:
        raise ValueError(f"End terminator {expected_footer!r} not found after header")

    frame = bytes(buffer[start : end + len(expected_footer)])

    if frame_length is not None and len(frame) != frame_length:
        raise ValueError(
            f"Unexpected frame length ({len(frame)} bytes); expected {frame_length} bytes"
        )

    if has_end_tag and verify_checksum:
        verify_frame_checksum(frame)

    return frame


def unpack_date(data: bytes | bytearray, offset: int) -> datetime | None:
    """Unpack a 6-byte date (<HBBBB: year, month, day, hour, minute)."""
    year, month, day, hour, minute = struct.unpack_from("<HBBBB", data, offset)
    if year == 0 or month == 0 or day == 0:
        return None
    return datetime(year, month, day, hour, minute)


def build_r001() -> bytes:
    return frame_formatter(R001)


def send_and_receive(
    ser: Any,
    tx_frame: bytes,
    resp_code: bytes,
    has_end_tag: bool = True,
    timeout: float = 2.0,
    pre_tx_delay: float = 0.2,
) -> bytes:
    """Transmit a command frame and read until the matching response header and footer arrive."""
    expected_header = CMD_HEADER + resp_code
    expected_footer = (expected_header + RESP_FOOTER) if has_end_tag else CMD_FOOTER

    if pre_tx_delay > 0:
        time.sleep(pre_tx_delay)

    ser.reset_input_buffer()
    ser.write(tx_frame)
    ser.flush()

    buf = bytearray()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        chunk = ser.read(ser.in_waiting or 1)
        if chunk:
            buf.extend(chunk)
            start_idx = buf.find(expected_header)
            if start_idx != -1 and buf.find(expected_footer, start_idx + len(expected_header)) != -1:
                return bytes(buf)

    raise TimeoutError(
        f"Timed out waiting for {expected_header!r}...{expected_footer!r}; "
        f"received {len(buf)} bytes: {bytes(buf)!r}"
    )


def parse_d001(buffer: bytes | bytearray) -> dict[str, Any]:
    """Locate and parse a :D001 telemetry frame."""
    frame = extract_response_frame(buffer, D001, 61)

    # Offset 5: lengthHeader (1s), length (i -> INT32 LSB), dataHeader (1s)
    _, length, _ = struct.unpack_from("<1sI1s", frame, 5)

    # Offset 11: 12 cell voltages (12H -> 12x UINT16 LSB, 24 bytes)
    raw_cells = struct.unpack_from("<12H", frame, 11)
    cell_voltages_v = [mv / 1000.0 for mv in raw_cells]

    # Offset 35: current (i), tempExt (h), tempInt (h),
    #            packVoltage (H), chargePercent (H), residualCharge (H)
    (
        raw_current,
        temp_ext,
        temp_int,
        raw_pack_v,
        charge_percent,
        raw_residual,
    ) = struct.unpack_from("<ihhHHH", frame, 35)

    return {
        "header": bytes(frame[0:5]).decode("ascii"),
        "length": length,
        "cell_voltages_v": cell_voltages_v,
        "current_a": raw_current / 1000.0,
        "temp_ext": temp_ext,
        "temp_int": temp_int,
        "pack_voltage_v": raw_pack_v / 1000.0,
        "charge_percent": charge_percent,
        "residual_charge": raw_residual / 10000.0,
        "checksum": bytes(frame[-12:-10]),
        "end_terminator": bytes(frame[-10:]),
    }


def build_r002() -> bytes:
    return frame_formatter(R002)


def parse_d002(buffer: bytes | bytearray) -> dict[str, Any]:
    """Locate and parse a :D002 status/alarm frame."""
    frame = extract_response_frame(buffer, D002, 41)

    # Offset 5: lengthHeader (1s), length (I -> UINT32 LSB), dataHeader (1s)
    _, length, _ = struct.unpack_from("<1sI1s", frame, 5)

    # Offset 11: equalization (2B), alarmCode (2B), bmsStatus (H -> UINT16 LSB)
    equalization = bytes(frame[11:13])
    raw_alarm_code = bytes(frame[13:15])
    (bms_status,) = struct.unpack_from("<H", frame, 15)

    return {
        "header": bytes(frame[0:5]).decode("ascii"),
        "length": length,
        "equalization": equalization,
        "alarm_code": raw_alarm_code,
        "alarms": decode_alarm_codes(raw_alarm_code),
        "bms_status": bms_status,
        "mosfet_states": decode_bms_status(bms_status),
        "reserved": bytes(frame[17:29]),
        "checksum": bytes(frame[-12:-10]),
        "end_terminator": bytes(frame[-10:]),
    }


def build_r003() -> bytes:
    return frame_formatter(R003)


def parse_d003(buffer: bytes | bytearray) -> dict[str, Any]:
    """Locate and parse a :D003 pack identity, cycle count, and date frame."""
    frame = extract_response_frame(buffer, D003, 68)

    # Offset 5: lengthHeader (1s), length (i -> INT32 LSB), dataHeader (1s)
    _, length, _ = struct.unpack_from("<1sI1s", frame, 5)

    # Offset 11: bmsFirmwareVersion (minor, major -> e.g. 0x17, 0x02 => "2.23")
    fw_minor, fw_major = struct.unpack_from("<BB", frame, 11)

    # Offset 13..25: serialNumber (12 bytes)
    serial_number = bytes(frame[13:25]).rstrip(b"\x00").decode("ascii", errors="replace")

    # Offset 25..28: batteryConfig (3 bytes)
    battery_config = bytes(frame[25:28])

    # Offset 34..38: fullChargeCycles (H), partialChargeCycles (H)
    full_cycles, partial_cycles = struct.unpack_from("<HH", frame, 34)

    result: dict[str, Any] = {
        "header": bytes(frame[0:5]).decode("ascii"),
        "length": length,
        "bms_firmware_version": f"{fw_major}.{fw_minor:02d}",
        "serial_number": serial_number,
        "battery_config": battery_config,
        **decode_battery_config(battery_config),
        "battery_production_date": unpack_date(frame, 28),
        "full_charge_cycles": full_cycles,
        "partial_charge_cycles": partial_cycles,
        "last_full_charge": unpack_date(frame, 38),
        "last_charge": unpack_date(frame, 44),
        "actual_date": unpack_date(frame, 50),
        "checksum": bytes(frame[-12:-10]),
        "end_terminator": bytes(frame[-10:]),
    }

    return result


def build_r004() -> bytes:
    return frame_formatter(R004)


def parse_d004(buffer: bytes | bytearray) -> dict[str, Any]:
    """Locate and parse a variable-length :D004 event/alarm history frame."""
    frame = extract_response_frame(buffer, D004, frame_length=None, verify_checksum=False)

    if len(frame) < 22:
        raise ValueError(f"Frame too short ({len(frame)} bytes); expected at least 22 bytes")

    # Offset 5: lengthHeader (1s), length (I -> UINT32 LSB)
    _, length = struct.unpack_from("<1sI", frame, 5)
    payload = frame[10:-12]

    # Empty log edge case: device sends 4-byte b"NULL" and checksum b"X\xff"
    if payload == b"NULL":
        if bytes(frame[-12:-10]) != CHECKSUM_HEADER + b"\xff":
            raise ValueError(
                f"Checksum mismatch on empty :D004 frame: got {bytes(frame[-12:-10]).hex(' ')}"
            )
        events: list[dict[str, Any]] = []
    else:
        verify_frame_checksum(frame)
        if len(payload) != length or len(payload) % 10 != 0:
            raise ValueError(
                f"Invalid :D004 payload length ({len(payload)} bytes); expected {length} bytes (multiple of 10)"
            )

        events = []
        for offset in range(0, len(payload), 10):
            # Each 10-byte record: 'D' (1s), eventType (B), eventCode (B), 'A' (1s), date (6B)
            _, event_type, event_code, _ = struct.unpack_from("<1sBB1s", payload, offset)
            events.append(
                {
                    "event_type": event_type,
                    "event_code": event_code,
                    "timestamp": unpack_date(payload, offset + 4),
                }
            )

    return {
        "header": bytes(frame[0:5]).decode("ascii"),
        "length": length,
        "event_count": len(events),
        "events": events,
        "checksum": bytes(frame[-12:-10]),
        "end_terminator": bytes(frame[-10:]),
    }


def build_r005() -> bytes:
    return frame_formatter(R005)


def parse_d005(
    buffer: bytes | bytearray,
    *,
    verify_checksum: bool = False,
) -> dict[str, Any]:
    """Locate and parse a variable-length :D005 historical telemetry log frame.

    Unique validation strategy:
    1. Structural markers: ':D005' header, 'L' length marker, 'X' checksum marker,
       ':D005END\r\n' terminator, and per-record 'A'/'D' field markers.
    2. Record count cross-check: Adjusts for the protocol's 102-byte (0x66) vs.
       103-byte length-header scaling offset to verify the expected record count
       against the received payload length.
    3. Checksum handling: Validates the 'X' checksum marker by default without
       enforcing the modular byte sum, as multi-packet :D005 transfers can have
       interleaved status traffic (e.g., :S0400...) affect the running checksum.
    """
    frame = extract_response_frame(buffer, D005, frame_length=None, verify_checksum=False)

    if len(frame) < 22:
        raise ValueError(f"Frame too short ({len(frame)} bytes); expected at least 22 bytes")

    # Offset 5: lengthHeader ('L', 1s), length (I -> UINT32 LSB)
    length_header, declared_length = struct.unpack_from("<1sI", frame, 5)
    if length_header != b"L":
        raise ValueError(f"Invalid :D005 length marker: got {length_header!r}, expected b'L'")

    # Validate the 1-byte 'X' checksum designation right before the 10-byte ':D005END\r\n' footer
    if bytes(frame[-12:-11]) != CHECKSUM_HEADER:
        raise ValueError(
            f"Missing checksum marker 'X' on :D005 frame: got {bytes(frame[-12:-10]).hex(' ')}"
        )

    payload = frame[10:-12]

    # Empty log edge case: device sends 4-byte b"NULL" and checksum b"X\xff"
    if payload == b"NULL":
        if bytes(frame[-12:-10]) != CHECKSUM_HEADER + b"\xff":
            raise ValueError(
                f"Checksum mismatch on empty :D005 frame: got {bytes(frame[-12:-10]).hex(' ')}"
            )
        records: list[dict[str, Any]] = []
    else:
        if verify_checksum:
            verify_frame_checksum(frame)

        # Each record is 105 bytes on the wire (103 data bytes + 'A' and 'D' markers)
        if len(payload) % 105 != 0:
            raise ValueError(
                f"Invalid :D005 payload length ({len(payload)} bytes); expected multiple of 105"
            )
        record_size = 105

        actual_record_count = len(payload) // record_size

        # Protocol length-header scaling adjustment:
        # Each record consists of 103 unframed data bytes (6-byte timestamp + 97-byte payload)
        # plus 2 framing markers ('A' and 'D') added on the wire for 105 bytes total.
        # The protocol header calculates declared_length from unframed_bytes (103 * N) using:
        #     declared_length = ((unframed_bytes * 2) // 102) + unframed_bytes
        # Dividing by 102 instead of 103 inflates declared_length by ~2/102
        # (e.g., for 1,374 records: unframed=141,522, wire=144,270, declared=144,296).
        #
        # Invert that scaling factor to verify the expected record count:
        #     ceil((51 / 52) * (record_size / 103) * declared_length) / record_size
        # (51/52 reverses the 104/102 inflation back to unframed_bytes; record_size/103
        # scales unframed_bytes to wire payload bytes.)
        if declared_length > 0:
            estimated_payload_bytes = math.ceil((51 / 52) * (record_size / 103) * declared_length)
            expected_record_count = round(estimated_payload_bytes / record_size)
            if expected_record_count != actual_record_count:
                raise ValueError(
                    f"Record count mismatch on :D005 frame: header implies {expected_record_count} "
                    f"records (declared_length={declared_length}), but payload has "
                    f"{actual_record_count} records ({len(payload)} bytes)"
                )

        records = []
        for offset in range(0, len(payload), record_size):
            date_marker = payload[offset : offset + 1]
            data_marker = payload[offset + 7 : offset + 8]
            if date_marker != b"A" or data_marker != b"D":
                raise ValueError(
                    f"Invalid :D005 record markers at offset {offset}: {date_marker!r}, {data_marker!r}"
                )

            (raw_pack_v,) = struct.unpack_from("<I", payload, offset + 8)
            raw_cells = struct.unpack_from("<12H", payload, offset + 12)
            raw_load_v, load_power_w = struct.unpack_from("<Ii", payload, offset + 36)
            temp_int, temp_equ = struct.unpack_from("<hh", payload, offset + 44)
            temp_ext = list(struct.unpack_from("<4h", payload, offset + 48))
            (temp_ext_avg,) = struct.unpack_from("<h", payload, offset + 56)
            raw_gpio = struct.unpack_from("<5h", payload, offset + 58)
            soc, raw_load_i, raw_logic_i = struct.unpack_from("<hii", payload, offset + 68)
            (
                raw_coulomb,
                raw_n_coulomb,
                charge_cycles,
                raw_capacity_mah,
                equalization,
                bms_status,
            ) = struct.unpack_from("<QQii2sB", payload, offset + 78)

            record: dict[str, Any] = {
                "timestamp": unpack_date(payload, offset + 1),
                "pack_voltage_v": raw_pack_v / 1000.0,
                "cell_voltages_v": [mv / 1000.0 for mv in raw_cells],
                "load_voltage_v": raw_load_v / 1000.0,
                "load_power_w": load_power_w,
                "temp_int": temp_int,
                "temp_equ": temp_equ,
                "temp_ext": temp_ext,
                "temp_ext_avg": temp_ext_avg,
                "voltage_gpio_v": [mv / 1000.0 for mv in raw_gpio],
                "soc": soc,
                "load_current_a": raw_load_i / 1000.0,
                "logic_current_a": raw_logic_i / 1000.0,
                "coulomb_count_c": raw_coulomb / 1_000_000.0,
                "n_coulomb_count_c": raw_n_coulomb / 1_000_000.0,
                "charge_cycles": charge_cycles,
                "battery_capacity_ah": raw_capacity_mah / 1000.0,
                "equalization": equalization,
                "bms_status": bms_status,
                "mosfet_states": decode_bms_status(bms_status)
            }

            records.append(record)

    return {
        "header": bytes(frame[0:5]).decode("ascii"),
        "length": declared_length,
        "record_count": len(records),
        "records": records,
        "checksum": bytes(frame[-12:-10]),
        "end_terminator": bytes(frame[-10:]),
    }


def build_setd(year: int, month: int, day: int, hour: int, minute: int) -> bytes:
    """Build a :SETD command frame to set the device real-time clock."""
    if not (2000 <= year <= 2099):
        raise ValueError(f"Year out of nominal range (2000..2099): {year}")
    if not (1 <= month <= 12 and 1 <= day <= 31):
        raise ValueError(f"Invalid month/day: {month}/{day}")
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Invalid hour/minute: {hour}:{minute}")

    raw_payload = bytes([
        (year >> 8) & 0xFF,   # year high (big-endian)
        year & 0xFF,          # year low
        month,
        day,
        hour,
        minute,
    ])
    return frame_formatter(SETD + raw_payload)


def parse_setd(buffer: bytes | bytearray) -> dict[str, Any]:
    """Locate and validate a :SETDOK acknowledgment frame."""
    frame = extract_response_frame(buffer, SETDOK, 9, has_end_tag=False)  # ":SETDOK\r\n"

    return {
        "header": bytes(frame[0:5]).decode("ascii"),    # ":SETD"
        "status": bytes(frame[5:7]).decode("ascii"),    # "OK"
        "end_terminator": bytes(frame[7:9]),            # "\r\n"
    }


def build_delb() -> bytes:
    """
    Build a :DELB command frame to wipe stored battery identity, config, and cycle counters.

    Physically erases both SPI flash Block 1 (0x000000: cumulative Amp-hours, full charge
    cycles, and S/P/Profile config) and Block 2 (0x200000: serial number, mirrored S/P/Profile
    config, manufacture date, and cycle counters), and zeroes the 45-byte (0x2D) in-RAM
    battery block (0x1FFFFF6C..0x1FFFFF98). Does NOT erase the event logs at
    0x1000 or 0x100000 (use :DELF for log erasure).
    """
    return frame_formatter(DELB)


def build_delf() -> bytes:
    """
    Build a :DELF command frame to wipe stored fault/event and periodic telemetry logs.

    Physically erases both SPI flash circular log partitions:
    - Partition 1 (0x001000..0x0FFFF8): 8-byte fault/event log entries.
    - Partition 2 (0x100000..0x1FFFF4): 103-byte (0x67) periodic telemetry snapshots.

    Does NOT erase battery identity, S/P/Profile config, or cycle counters at
    0x000000 or 0x200000 (use :DELB for config erasure). Responds with :DELDONE\r\n.
    """
    return frame_formatter(DELF)


def parse_deldone(buffer: bytes | bytearray) -> dict[str, Any]:
    """Locate and parse a :DELDONE confirmation frame.

    This is an acknowledgment with no data payload.
    """
    frame = extract_response_frame(buffer, DELDONE, 10, has_end_tag=False)  # ":DELDONE\r\n"

    return {
        "header": bytes(frame[0:8]).decode("ascii"),  # ":DELDONE"
        "end_terminator": bytes(frame[8:]),            # "\r\n"
    }


def build_setb(
    serial_number: str,
    series_cells: int,
    parallel_cells: int,
    profile_id: int,
    year: int,
    month: int,
    day: int,
    hour: int,
    minute: int,
) -> bytes:
    """
    Build a :SETB command frame to provision battery identity, pack topology, and manufacture date.

    Writes the 21-byte payload into BMS RAM, binds the 12-byte
    serial/MAC on the BLE module, persists Block 2 (0x200000, 45 bytes + CRC32), and
    persists Block 1 (0x000000, 31 bytes + CRC32) preserving existing cumulative cycle
    counters and recalibrating remaining Amp-hours from OCV.

    Args:
        serial_number: Up to 12 ASCII characters (padded with '\x00' to 12 bytes).
        series_cells: Number of series cells (S, valid firmware range 5..12).
        parallel_cells: Number of parallel cells (P, valid firmware range >= 2).
        profile_id: Cell chemistry/capacity profile index (0..5).
        year: Manufacture year (2000..2099), packed as big-endian uint16 (>H).
        month: Manufacture month (1..12).
        day: Manufacture day (1..31).
        hour: Manufacture hour (0..23).
        minute: Manufacture minute (0..59).
    """
    serial_bytes = serial_number.encode("ascii")
    if len(serial_bytes) > 12:
        raise ValueError(f"Serial number exceeds 12 bytes: {len(serial_bytes)}")

    encoded_config = encode_battery_config(series_cells, parallel_cells, profile_id)

    if not (2000 <= year <= 2099):
        raise ValueError(f"Year out of nominal range (2000..2099): {year}")
    if not (1 <= month <= 12 and 1 <= day <= 31):
        raise ValueError(f"Invalid month/day: {month}/{day}")
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Invalid hour/minute: {hour}:{minute}")

    raw_payload = (
        serial_bytes.ljust(12, b"\x00")
        + encoded_config
        + struct.pack(">HBBBB", year, month, day, hour, minute)
    )
    return frame_formatter(SETB + raw_payload)


def parse_setb(buffer: bytes | bytearray) -> dict[str, Any]:
    """Locate and parse a :SETBOK acknowledgement frame."""
    frame = extract_response_frame(
        buffer,
        SETBOK,
        frame_length=len(CMD_HEADER) + len(SETBOK) + len(CMD_FOOTER),
        has_end_tag=False,
    )
    return {
        "header": bytes(frame[0:7]).decode("ascii"),
        "ok": True,
    }


def build_srst() -> bytes:
    """
    Build an :SRST command frame to gracefully flush state and warm-reboot the BMS.

    1. State 0 -> 1: Queues :PWRDWN\r\n.
    2. State 1 -> 2 -> 3: Waits for :PWRDWN\r\n UART transmission + hardware delay timer.
    3. State 3 (in main): Flushes pending fault/event logs (0x001000) and a final
       telemetry snapshot (0x100000), saves the 45-byte (0x2D) battery config and
       31-byte (0x1F) counter blocks to SPI flash, writes reset reason 8 and 
       triggers NVIC_SystemReset.

    Note: Listen for :PWRDWN\r\n as confirmation before the BMS disconnects/reboots.
    """
    return frame_formatter(SRST)


def parse_pwrdwn(buffer: bytes | bytearray) -> dict[str, Any]:
    """Locate and parse a :PWRDWN event frame.

    Transmitted before the BMS flushes logs/counters to SPI flash and
    either powers down, warm-reboots (:SRST), or enters
    firmware update mode (:FWUD, after :FWINIT).
    """
    frame = extract_response_frame(buffer, PWRDWN, 9, has_end_tag=False)  # ":PWRDWN\r\n"

    return {
        "header": bytes(frame[0:7]).decode("ascii"),  # ":PWRDWN"
        "end_terminator": bytes(frame[7:]),            # "\r\n"
    }


def parse_rdy(buffer: bytes | bytearray) -> dict[str, Any]:
    """Locate and parse a :RDY event frame.

    Transmitted during startup initialization.
    """
    frame = extract_response_frame(buffer, RDY, 6, has_end_tag=False)  # ":RDY\r\n"

    return {
        "header": bytes(frame[0:4]).decode("ascii"),  # ":RDY"
        "end_terminator": bytes(frame[4:]),            # "\r\n"
    }


def parse_nobattdata(buffer: bytes | bytearray) -> dict[str, Any]:
    """Locate and parse a :NOBATTDATA status frame.

    Transmitted immediately after :RDY during startup if reading the battery 
    identity/configuration block from SPI flash Block 2 fails or
    is uninitialized (e.g., on a fresh unit or after :DELB).
    """
    frame = extract_response_frame(buffer, NOBATTDATA, 13, has_end_tag=False)  # ":NOBATTDATA\r\n"

    return {
        "header": bytes(frame[0:11]).decode("ascii"),  # ":NOBATTDATA"
        "end_terminator": bytes(frame[11:]),            # "\r\n"
    }


def parse_status_heartbeat(buffer: bytes | bytearray) -> dict[str, Any]:
    """Locate and parse a 13-byte periodic status heartbeat packet (S<4hex>A<4hex>X<2hex>).

    - Byte 0:       'S' (0x53) header
    - Bytes 1..4:   4 ASCII hex chars encoding Ram1fffff6a (u16 LE: BMS_STATUS_BITS MOSFET state)
    - Byte 5:       'A' (0x41) separator
    - Bytes 6..9:   4 ASCII hex chars encoding Ram1fffff68 (u16 LE: ALARM_CODES bitmask)
    - Byte 10:      'X' (0x58) checksum marker
    - Bytes 11..12: 2 ASCII hex chars encoding the 1-byte checksum over bytes 0..9
    """
    frame = extract_response_frame(buffer, b"S", 13)
    if frame[5:6] != b"A" or frame[10:11] != CHECKSUM_HEADER:
        raise ValueError(f"Invalid status heartbeat framing: {bytes(frame)!r}")

    field_s = bytes.fromhex(frame[1:5].decode("ascii"))
    field_a = bytes.fromhex(frame[6:10].decode("ascii"))
    expected_checksum = sum(frame[0:10]) & 0xFF
    checksum = int(frame[11:13].decode("ascii"), 16)
    if checksum != expected_checksum:
        raise ValueError(
            f"Status heartbeat checksum mismatch: expected 0x{expected_checksum:02X}, got 0x{checksum:02X}"
        )

    return {
        "header": "S",
        "bms_status_raw": field_s,
        "bms_status_code": int.from_bytes(field_s, "little"),     # u16 LE status bitmask
        "bms_status": decode_bms_status(field_s),                 # Decoded MOSFET state labels
        "separator": "A",
        "alarm_code_raw": field_a,
        "alarm_code": int.from_bytes(field_a, "little"),          # u16 LE alarm bitmask
        "alarms": decode_alarm_codes(field_a),                    # Decoded ALARM_CODES list
        "checksum_header": "X",
        "checksum": checksum,
    }

