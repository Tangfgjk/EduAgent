"""Read PGDMP 1.16 (gzip) COPY data without restoring or executing any SQL."""

import re
import zlib


class Archive:
    def __init__(self, path):
        self.file = path.open("rb")
        header = self.file.read(12)
        if not (header[:8] == b"PGDMP\x01\x10\x00" and header[10:] == b"\x01\x01"):
            raise ValueError("Invalid PGDMP stream")
        self.int_width, offset_width = header[8:10]
        for _ in range(7):
            self.integer()
        self.string()
        self.versions = [self.string(), self.string()]
        self.tables = {}
        for _ in range(self.integer()):
            entry, _ = self.integer(), self.integer()
            _, _, name, kind = (self.string() for _ in range(4))
            self.integer()
            _, _, copy, schema, _, _ = (self.string() for _ in range(6))
            self.integer()
            self.string()
            self.string()
            while self.string() is not None:
                pass
            flag = self.file.read(1)
            offset = int.from_bytes(self.file.read(offset_width), "little")
            if kind == "TABLE DATA" and schema == "public":
                if not (flag == b"\x02"):
                    raise ValueError("Invalid PGDMP stream")
                columns = re.search(r"\(([^)]+)\) FROM stdin", copy)[1].split(", ")
                self.tables[name] = entry, offset, columns

    def integer(self):
        raw = self.file.read(self.int_width + 1)
        if not (len(raw) == self.int_width + 1 and raw[0] in (0, 1)):
            raise ValueError("Invalid PGDMP stream")
        return (-1 if raw[0] else 1) * int.from_bytes(raw[1:], "little")

    def string(self):
        n = self.integer()
        if not (-1 <= n <= 10000000):
            raise ValueError("Invalid PGDMP stream")
        if n == -1:
            return None
        raw = self.file.read(n)
        if not (len(raw) == n):
            raise ValueError("Invalid PGDMP stream")
        return raw.decode("utf8")

    def rows(self, table, *fields):
        entry, offset, columns = self.tables[table]
        indexes = [columns.index(field) for field in fields]
        self.file.seek(offset)
        if not (self.file.read(1) == b"\x01" and self.integer() == entry):
            raise ValueError("Invalid PGDMP stream")
        decoder = zlib.decompressobj()
        tail = b""
        while size := self.integer():
            if not (size > 0):
                raise ValueError("Invalid PGDMP stream")
            chunk = self.file.read(size)
            if not (len(chunk) == size):
                raise ValueError("Invalid PGDMP stream")
            lines = (tail + decoder.decompress(chunk)).split(b"\n")
            tail = lines.pop()
            for line in lines:
                if line and line != rb"\.":
                    values = line.split(b"\t")
                    if not (len(values) == len(columns)):
                        raise ValueError("Invalid PGDMP stream")
                    yield tuple(values[index] for index in indexes)
        if not (decoder.eof):
            raise ValueError("Invalid PGDMP stream")
        if (tail + decoder.flush()).strip() not in (b"", rb"\."):
            raise ValueError("Invalid PGDMP stream")
