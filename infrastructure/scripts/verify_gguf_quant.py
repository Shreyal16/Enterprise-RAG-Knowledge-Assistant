#!/usr/bin/env python3
"""Verify GGUF file header metadata (magic, architecture, tensor quantization, file_type)
using Python stdlib only — proves exact quantization instead of trusting filenames.
"""
from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

# GGML file_type enum values commonly used by llama.cpp / GGUF
FILE_TYPE_NAMES = {
    0: "ALL_F32",
    1: "MOSTLY_F16",
    2: "MOSTLY_Q4_0",
    3: "MOSTLY_Q4_1",
    7: "MOSTLY_Q8_0",
    8: "MOSTLY_Q5_0",
    9: "MOSTLY_Q5_1",
    10: "MOSTLY_Q2_K",
    11: "MOSTLY_Q3_K_S",
    12: "MOSTLY_Q3_K_M",
    13: "MOSTLY_Q3_K_L",
    14: "MOSTLY_Q4_K_S",
    15: "MOSTLY_Q4_K_M",
    16: "MOSTLY_Q5_K_S",
    17: "MOSTLY_Q5_K_M",
    18: "MOSTLY_Q6_K",
    19: "MOSTLY_IQ2_XXS",
    20: "MOSTLY_IQ2_XS",
    21: "MOSTLY_Q2_K_S",
    22: "MOSTLY_IQ3_XS",
    23: "MOSTLY_IQ3_XXS",
    24: "MOSTLY_IQ1_S",
    25: "MOSTLY_IQ4_NL",
    26: "MOSTLY_IQ3_S",
    27: "MOSTLY_IQ3_M",
    28: "MOSTLY_IQ2_S",
    29: "MOSTLY_IQ2_M",
    30: "MOSTLY_IQ4_XS",
    31: "MOSTLY_IQ1_M",
    32: "MOSTLY_BF16",
}

SCALAR_FORMATS = {
    0: "<B",  # UINT8
    1: "<b",  # INT8
    2: "<H",  # UINT16
    3: "<h",  # INT16
    4: "<I",  # UINT32
    5: "<i",  # INT32
    6: "<f",  # FLOAT32
    7: "<?",  # BOOL
    10: "<Q",  # UINT64
    11: "<q",  # INT64
    12: "<d",  # FLOAT64
}


def _read_exact(f, n: int) -> bytes:
    data = f.read(n)
    if len(data) != n:
        raise EOFError(f"Unexpected EOF while reading {n} bytes")
    return data


def _read_str(f) -> str:
    (length,) = struct.unpack("<Q", _read_exact(f, 8))
    return _read_exact(f, length).decode("utf-8", errors="replace")


def _skip_value(f, vtype: int) -> None:
    if vtype == 8:  # STRING
        (length,) = struct.unpack("<Q", _read_exact(f, 8))
        f.seek(length, 1)
    elif vtype == 9:  # ARRAY
        (elem_type,) = struct.unpack("<I", _read_exact(f, 4))
        (count,) = struct.unpack("<Q", _read_exact(f, 8))
        if elem_type in SCALAR_FORMATS:
            size = struct.calcsize(SCALAR_FORMATS[elem_type])
            f.seek(size * count, 1)
        else:
            for _ in range(count):
                _skip_value(f, elem_type)
    elif vtype in SCALAR_FORMATS:
        f.seek(struct.calcsize(SCALAR_FORMATS[vtype]), 1)
    else:
        raise ValueError(f"Unsupported GGUF value type: {vtype}")


def inspect_gguf(path: Path) -> dict:
    if not path.is_file():
        raise FileNotFoundError(f"GGUF file not found: {path}")

    interested = {
        "general.architecture",
        "general.name",
        "general.basename",
        "general.size_label",
        "general.quantization_version",
        "general.file_type",
        "qwen3.context_length",
        "qwen3.block_count",
        "qwen3.embedding_length",
        "qwen3.attention.head_count",
        "qwen3.attention.head_count_kv",
    }

    metadata: dict = {}
    with path.open("rb") as f:
        magic = _read_exact(f, 4)
        if magic != b"GGUF":
            raise ValueError(f"Invalid GGUF magic bytes: {magic!r}")
        (version,) = struct.unpack("<I", _read_exact(f, 4))
        (tensor_count,) = struct.unpack("<Q", _read_exact(f, 8))
        (kv_count,) = struct.unpack("<Q", _read_exact(f, 8))

        for _ in range(kv_count):
            key = _read_str(f)
            (vtype,) = struct.unpack("<I", _read_exact(f, 4))
            if key in interested and vtype == 8:
                metadata[key] = _read_str(f)
            elif key in interested and vtype in SCALAR_FORMATS:
                fmt = SCALAR_FORMATS[vtype]
                (val,) = struct.unpack(fmt, _read_exact(f, struct.calcsize(fmt)))
                metadata[key] = val
            else:
                _skip_value(f, vtype)

    ft = metadata.get("general.file_type")
    ft_name = FILE_TYPE_NAMES.get(ft, f"UNKNOWN({ft})") if ft is not None else "MISSING"
    is_q3_k_m = ft == 12

    return {
        "path": str(path.resolve()),
        "file_size_gib": round(path.stat().st_size / (1024**3), 3),
        "gguf_version": version,
        "tensor_count": tensor_count,
        "kv_count": kv_count,
        "file_type_id": ft,
        "file_type_name": ft_name,
        "is_exact_q3_k_m": is_q3_k_m,
        "metadata": metadata,
    }


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: python verify_gguf_quant.py <path-to-model.gguf>", file=sys.stderr)
        return 2
    path = Path(sys.argv[1])
    try:
        info = inspect_gguf(path)
    except Exception as exc:
        print(json.dumps({"error": str(exc)}, indent=2), file=sys.stderr)
        return 1

    print(json.dumps(info, indent=2))
    if not info["is_exact_q3_k_m"]:
        print(
            f"ERROR: Expected MOSTLY_Q3_K_M (file_type=12), found {info['file_type_name']}.",
            file=sys.stderr,
        )
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
