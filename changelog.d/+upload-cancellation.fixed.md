Cancelled upload reads and saves now let the request handler exit promptly on AnyIO 4.17. Request cleanup still waits for the worker to finish before closing the files.
