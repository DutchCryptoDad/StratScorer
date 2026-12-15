"""One threaded WSGI service owns the maintenance threads and optional SDK."""

import signal

from waitress import serve

from mcp_web import shared_endpoint


def run_web(app, host, port, maintenance):
    """Keep enough threads free for the SDK's own loopback API requests."""
    def shutdown(signum, frame):
        # Waitress catches KeyboardInterrupt and drains its worker pool.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, shutdown)
    try:
        with shared_endpoint(app, port):
            serve(app, host=host, port=port, threads=12, connection_limit=100,
                  channel_timeout=90, cleanup_interval=5, asyncore_use_poll=True,
                  max_request_header_size=32 * 1024, max_request_body_size=16 * 1024**2,
                  clear_untrusted_proxy_headers=True, expose_tracebacks=False)
    except KeyboardInterrupt:
        # A stop can arrive while the SDK is starting, before Waitress runs.
        pass
    finally:
        maintenance.shutdown()
        signal.signal(signal.SIGTERM, previous)
