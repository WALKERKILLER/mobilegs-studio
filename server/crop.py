from pathlib import Path
import numpy as np


def subset(source: Path, dest: Path, first, second, invert):
    """Copy Brush binary vertices intact, including SH, rotation, scale and opacity."""
    with source.open("rb") as f:
        lines = []
        while len(lines) < 512:
            line = f.readline(512)
            if not line or not line.endswith(b"\n"):
                raise ValueError("无效的 PLY 头部")
            lines.append(line)
            if line.strip() == b"end_header":
                break
        if (
            lines[-1].strip() != b"end_header"
            or b"format binary_little_endian 1.0\n" not in lines
        ):
            raise ValueError("需要 Brush 二进制 PLY")
        elements = [line for line in lines if line.startswith(b"element ")]
        if len(elements) != 1 or not elements[0].startswith(b"element vertex "):
            raise ValueError("需要单顶点元素 PLY")
        count = int(elements[0].split()[2])
        props = [line.split() for line in lines if line.startswith(b"property ")]
        if not all(len(p) == 3 and p[1] == b"float" for p in props):
            raise ValueError("不支持的 PLY 属性类型")
        dtype = np.dtype([(p[2].decode(), "<f4") for p in props])
        header = f.tell()
        if (
            not {"x", "y", "z"} <= set(dtype.names)
            or source.stat().st_size != header + count * dtype.itemsize
        ):
            raise ValueError("顶点数据不完整")
        vertices = np.memmap(
            source, mode="r", dtype=dtype, offset=header, shape=(count,)
        )
        lo = np.minimum(first, second)
        hi = np.maximum(first, second)
        inside = np.ones(count, dtype=bool)
        for j, axis in enumerate("xyz"):
            inside &= (vertices[axis] >= lo[j]) & (vertices[axis] <= hi[j])
        if invert:
            inside = ~inside
        selected = int(inside.sum())
        if not selected:
            raise ValueError("选区内没有可导出的 Gaussian")
        with dest.open("wb") as out:
            for line in lines:
                out.write(
                    f"element vertex {selected}\n".encode()
                    if line == elements[0]
                    else line
                )
            for i in range(0, count, 16384):
                vertices[i : i + 16384][inside[i : i + 16384]].tofile(out)
        return selected
