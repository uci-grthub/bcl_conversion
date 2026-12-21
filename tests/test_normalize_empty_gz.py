"""Empty FASTQs are rewritten as one canonical gzip so they share one md5."""
import gzip
import hashlib
import os

import normalize_empty_gz as neg

# The two forms DRAGEN 4.4.7 wrote for zero-read FASTQs in xR136 lane 8.
DRAGEN_EMPTY_23 = bytes.fromhex("1f8b08000000000004ff010000ffff0000000000000000")
DRAGEN_EMPTY_20 = bytes.fromhex("1f8b08000000000000ff03000000000000000000")


def _write(path, data, mtime=1_700_000_000):
    with open(path, "wb") as fh:
        fh.write(data)
    os.utime(path, (mtime, mtime))
    return path


def _md5(path):
    with open(path, "rb") as fh:
        return hashlib.md5(fh.read()).hexdigest()


def test_canonical_form_is_a_valid_empty_gzip():
    assert gzip.decompress(neg.CANONICAL_EMPTY_GZ) == b""
    assert gzip.decompress(DRAGEN_EMPTY_23) == b""
    assert DRAGEN_EMPTY_20 == neg.CANONICAL_EMPTY_GZ


def test_both_dragen_forms_end_up_with_one_md5(tmp_path):
    a = _write(os.path.join(tmp_path, "S1_R1_001.fastq.gz"), DRAGEN_EMPTY_23)
    b = _write(os.path.join(tmp_path, "S1_I1_001.fastq.gz"), DRAGEN_EMPTY_20)
    c = _write(os.path.join(tmp_path, "S2_R1_001.fastq.gz"), gzip.compress(b"", mtime=123))
    assert len({_md5(a), _md5(b), _md5(c)}) == 3

    seen, rewritten = neg.normalize_tree(tmp_path)

    assert (seen, rewritten) == (3, 2)
    assert len({_md5(a), _md5(b), _md5(c)}) == 1
    assert os.stat(a).st_mtime == 1_700_000_000  # Snakemake sees no change


def test_files_with_reads_and_non_gzip_are_untouched(tmp_path):
    reads = gzip.compress(b"@r1\nACGT\n+\nIIII\n")
    full = _write(os.path.join(tmp_path, "S1_R1_001.fastq.gz"), reads)
    junk = _write(os.path.join(tmp_path, "S2_R1_001.fastq.gz"), b"not a gzip")
    truncated = _write(os.path.join(tmp_path, "S3_R1_001.fastq.gz"), DRAGEN_EMPTY_23[:-4])
    other = _write(os.path.join(tmp_path, "notes.txt.gz"), DRAGEN_EMPTY_23)

    assert neg.normalize_tree(tmp_path) == (0, 0)
    with open(full, "rb") as fh:
        assert fh.read() == reads
    for path, data in ((junk, b"not a gzip"), (truncated, DRAGEN_EMPTY_23[:-4]), (other, DRAGEN_EMPTY_23)):
        with open(path, "rb") as fh:
            assert fh.read() == data


def test_hardlink_and_symlink_targets_are_rewritten_in_place(tmp_path):
    real = _write(os.path.join(tmp_path, "real.fastq.gz"), DRAGEN_EMPTY_23)
    os.makedirs(os.path.join(tmp_path, "proj"))
    hard = os.path.join(tmp_path, "proj", "hard_R1_001.fastq.gz")
    soft = os.path.join(tmp_path, "proj", "soft_R1_001.fastq.gz")
    os.link(real, hard)
    os.symlink(real, soft)

    neg.normalize_tree(os.path.join(tmp_path, "proj"))

    assert os.path.islink(soft)
    assert os.stat(hard).st_ino == os.stat(real).st_ino
    assert _md5(real) == hashlib.md5(neg.CANONICAL_EMPTY_GZ).hexdigest()
