The MCP client loads its optional HTTP transport on its first request. If
`httpx` is missing, `ProviderNotInstalledError` now names the MCP client and
the dependency to install.
