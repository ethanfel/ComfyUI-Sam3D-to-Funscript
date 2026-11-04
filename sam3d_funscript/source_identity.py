"""Keep shared-media identities stable between SMB workers and a native web host."""
import os


def source_mtime_ns(stat):
    # SMB FILETIME represents 100 ns ticks. Opt in on the native Docker host;
    # existing local libraries keep their original nanosecond identities.
    resolution = int(os.environ.get('S3F_SOURCE_TIMESTAMP_NS', '1'))
    if resolution not in (1, 100):
        raise ValueError('S3F_SOURCE_TIMESTAMP_NS must be 1 or 100.')
    return stat.st_mtime_ns // resolution * resolution
