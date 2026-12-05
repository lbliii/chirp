The async test client now runs the same application startup and shutdown as the ASGI server. It honors `skip_migrations` and starts and closes configured signal backplanes.
