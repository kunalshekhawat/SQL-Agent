import json
import sys
from contextlib import AsyncExitStack

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from sql_agent.config import settings


class MCPDatabase:
    def __init__(self, db_url: str, max_rows: int | None = None, docs_dir: str = ""):
        self.db_url = db_url
        self.max_rows = max_rows or settings.max_rows
        self.docs_dir = docs_dir
        self._stack = AsyncExitStack()
        self.session: ClientSession | None = None

    async def __aenter__(self):
        cmd = ["-m", "sql_agent.mcp_server.server", "--db", self.db_url,
               "--max-rows", str(self.max_rows), "--timeout", str(settings.query_timeout_s), "--docs-dir", self.docs_dir]
        if not settings.value_hints:
            cmd.append("--no-values")  # server options travel as arguments, not environment variables
        params = StdioServerParameters(command=sys.executable, args=cmd)
        read, write = await self._stack.enter_async_context(stdio_client(params))
        self.session = await self._stack.enter_async_context(ClientSession(read, write))
        await self.session.initialize()
        return self

    async def __aexit__(self, *exc):
        await self._stack.aclose()

    async def call(self, tool: str, **arguments):
        result = await self.session.call_tool(tool, arguments)
        return json.loads(result.content[0].text)