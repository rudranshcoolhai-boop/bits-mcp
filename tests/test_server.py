"""The real server process, spoken to over stdio the way an MCP client does it. No website is contacted."""
import asyncio
import os
import sys

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

from bits.sites import ROOT


def test_the_server_answers_over_stdio(tmp_path):
    async def talk():
        env = {"HOME": str(tmp_path), "PATH": os.environ["PATH"], "BITS_STATE": str(tmp_path)}
        async with Client(stdio_client(StdioServerParameters(command=sys.executable, args=["-m", "bits.server"], cwd=str(ROOT), env=env))) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            recipes = await client.call_tool("run", {})
            nothing = await client.call_tool("open", {"do": ["click Submit"]})
            return client.instructions, tools, recipes, nothing

    instructions, tools, recipes, nothing = asyncio.run(asyncio.wait_for(talk(), 60))
    assert set(tools) == {"open", "find", "commit", "run", "look", "login"}
    assert tools["commit"].annotations.destructive_hint and tools["find"].annotations.read_only_hint
    assert len(instructions) < 2048, "some clients cut longer instructions off"
    assert all(len(t.description) < 2048 for t in tools.values())
    assert "timetable" in recipes.content[0].text and not recipes.is_error
    assert nothing.is_error and "No page is open" in nothing.content[0].text
