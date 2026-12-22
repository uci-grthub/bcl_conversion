#!/usr/bin/env python3
"""Rewrite every empty .fastq.gz under a directory as one canonical 20-byte gzip.

DRAGEN BCL Convert writes a zero-read FASTQ in one of two valid gzip forms,
seemingly at random per file (its compression threads race):

    23 bytes  1f8b 0800 0000 0000 04ff | 0100 00ff ff | 0000 0000 0000 0000
    20 bytes  1f8b 0800 0000 0000 00ff | 0300         | 0000 0000 0000 0000

Both decompress to nothing, but they hash differently, so md5sums.txt lists
two checksums for "no reads" (xR136 lane 8: 665 vs 487 empty files). This
rewrites every empty one as the 20-byte form, so all empty FASTQs share one
md5 on every run. calculate_md5sums runs it before hashing.

Only files that decompress to zero bytes are touched; anything with reads, or
anything that is not a valid gzip, is left alone. Rewrites happen in place
(symlink targets and hardlinks keep pointing at the same inode), and the
original mtime is restored so Snakemake does not see the FASTQ as newer than
outputs already built from it.

    python3 src/normalize_empty_gz.py <dir> [<dir> ...]
"""
import gzip
import os
import sys
import zlib

# Header with no name and mtime 0, one final empty fixed-Huffman block (03 00),
# CRC32 0 and ISIZE 0. Identical to `gzip -n < /dev/null` apart from XFL/OS.
CANONICAL_EMPTY_GZ = bytes.fromhex("1f8b08000000000000ff03000000000000000000")

# An empty gzip is 20-23 bytes; one compressed FASTQ record is well past this.
# Larger files cannot be empty, so they are skipped without being opened.
MAX_EMPTY_SIZE = 64


def is_empty_gzip(path):
    """True if path is a valid gzip whose content is zero bytes."""
    if os.path.getsize(path) > MAX_EMPTY_SIZE:
        return False
    try:
        with gzip.open(path, "rb") as fh:
            return fh.read() == b""  # full read: raises on a bad CRC or truncation
    except (OSError, EOFError, zlib.error):
        return False


def normalize_file(path):
    """Rewrite path as the canonical empty gzip. Returns True if it changed."""
    if not is_empty_gzip(path):
        return False
    with open(path, "rb") as fh:
        if fh.read() == CANONICAL_EMPTY_GZ:
            return False
    st = os.stat(path)  # follows symlinks: the target's times
    with open(path, "r+b") as fh:  # in place: same inode for links
        fh.write(CANONICAL_EMPTY_GZ)
        fh.truncate()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    return True


def normalize_tree(root):
    """Normalize every *.fastq.gz under root. Returns (empty_seen, rewritten)."""
    seen = rewritten = 0
    for dirpath, _dirs, files in os.walk(root):
        for name in sorted(files):
            if not name.endswith(".fastq.gz"):
                continue
            path = os.path.join(dirpath, name)
            if not os.path.isfile(path):  # dangling symlink
                continue
            if is_empty_gzip(path):
                seen += 1
                rewritten += normalize_file(path)
    return seen, rewritten


def main(argv):
    if not argv:
        print(__doc__.strip().splitlines()[-1].strip(), file=sys.stderr)
        return 2
    for root in argv:
        seen, rewritten = normalize_tree(root)
        print(f"{root}: {seen} empty FASTQ(s), {rewritten} rewritten to the canonical empty gzip")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
