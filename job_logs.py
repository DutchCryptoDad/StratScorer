"""Bound the optional Redis tail of each backtest's on-disk log."""

import logging

from redis.exceptions import RedisError


TTL_SECONDS = 3600
MAX_LINES = 1000
MAX_BYTES = 2048

# Leave headroom for RQ on a shared Redis. Each script runs without interleaving
# other clients, including between creating the list and setting its expiry.
_APPEND = """
local mem = redis.call('INFO', 'memory')
local limit = tonumber(mem:match('maxmemory:(%d+)'))
local used = tonumber(mem:match('used_memory:(%d+)'))
if limit > 0 and used >= limit * 0.75 then return 0 end
local size = redis.call('RPUSH', KEYS[1], ARGV[1])
redis.call('EXPIRE', KEYS[1], ARGV[2])
local removed = size - tonumber(ARGV[3])
if removed > 0 then
    redis.call('LTRIM', KEYS[1], removed, -1)
    redis.call('INCRBY', KEYS[2], removed)
    redis.call('EXPIRE', KEYS[2], ARGV[2])
elseif size == 1 then
    redis.call('DEL', KEYS[2])
end
return 1
"""

_READ = """
local offset = tonumber(redis.call('GET', KEYS[2]) or '0')
local start = math.max(tonumber(ARGV[1]) - offset, 0)
return {offset, redis.call('LRANGE', KEYS[1], start, -1)}
"""


def keys(job_id):
    """Return the list and its absolute starting position."""
    return f"job_logs:{job_id}", f"job_log_offset:{job_id}"


class LogTail:
    """Mirror lines until Redis refuses a write, keeping disk logging independent."""

    def __init__(self, connection, job_id):
        self.connection = connection
        self.job_id = job_id
        self.disabled = False

    def append(self, line):
        """Limit UTF-8 bytes and warn once per job on memory pressure or failure."""
        if self.disabled:
            return
        data = line[:MAX_BYTES + 1].encode("utf-8", errors="replace")
        if len(data) > MAX_BYTES:
            data = data[:MAX_BYTES - 3].decode("utf-8", errors="ignore").encode() + b"..."
        try:
            if self.connection.eval(_APPEND, 2, *keys(self.job_id), data, TTL_SECONDS, MAX_LINES):
                return
            reason = "Redis memory threshold reached"
        except RedisError as exc:
            reason = type(exc).__name__
        self.disabled = True
        logging.getLogger(__name__).warning(
            "Redis log disabled for job %s (%s). See the job log file.", self.job_id, reason
        )


def read_tail(connection, job_id, start):
    """Resume polling with an absolute cursor even after the list rolls over."""
    offset, entries = connection.eval(_READ, 2, *keys(job_id), max(0, start))
    lines = [entry.decode("utf-8", errors="replace") for entry in entries]
    return lines, max(start, offset) + len(lines)
