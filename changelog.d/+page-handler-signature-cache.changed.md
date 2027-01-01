Page routes reuse each handler’s evaluated signature instead of calling ``inspect.signature()`` on every request. Hot reload still picks up a new handler object.
