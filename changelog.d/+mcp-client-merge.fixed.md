`MCPClient.merge_into()` now applies previously discovered tools to the supplied
registry using the requested prefix and the destination's event bus. A remote
tool takes precedence if its resulting name matches a local tool.
