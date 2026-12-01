"""Pack data-URI JPEGs into a Parquet image column for direct Adaptive Data uploads."""
import argparse
import base64
import hashlib
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq


def convert(source, output):
    rows = [json.loads(line) for line in source.read_text().splitlines() if line.strip()]
    for row in rows:
        header, encoded = row["image"].split(",", 1)
        if header != "data:image/jpeg;base64":
            raise ValueError(f"Unexpected image encoding for {row['window_id']}")
        image = base64.b64decode(encoded, validate=True)
        if hashlib.sha256(image).hexdigest() != row["board_sha256"]:
            raise ValueError(f"JPEG checksum mismatch for {row['window_id']}")
        row["image"] = {"bytes": image, "path": None}
    table = pa.Table.from_pylist(rows)
    image_type = pa.struct([("bytes", pa.binary()), ("path", pa.string())])
    table = table.set_column(table.schema.get_field_index("image"), "image", table["image"].cast(image_type))
    pq.write_table(table, output)
    if not table.equals(pq.read_table(output)):
        raise ValueError("Parquet read-back differs from source rows")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    convert(args.source, args.output)
