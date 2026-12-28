"""Exercise the installed stdio server with read-only requests against the current profile."""
import asyncio
from pathlib import Path
import sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def check():
    params = StdioServerParameters(command=sys.executable,
                                   args=["-B", str(Path(sys.argv[1]).resolve()), "--profile", sys.argv[2]])
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            tools = {t.name for t in (await session.list_tools()).tools}
            assert tools == {"mail_team", "mail_accept_rules", "mail_inbox", "mail_sent", "mail_thread",
                             "mail_attention", "mail_run_sent",
                             "mail_devices", "mail_send", "mail_send_and_run", "mail_reply", "mail_mark_read", "mail_jobs", "mail_job_create",
                             "mail_audit","mail_resume","mail_delegate","mail_collect","mail_cancel_delegation"}
            for name in sorted(tools):
                if name in {"mail_accept_rules", "mail_send", "mail_send_and_run", "mail_run_sent", "mail_mark_read", "mail_reply", "mail_thread", "mail_job_create",
                            "mail_delegate","mail_collect","mail_cancel_delegation"}:
                    continue
                result = await session.call_tool(name, {})
                assert not result.isError and result.structuredContent is not None, name
                print(name, "OK")
            print(len(tools), "tools available")


if __name__ == "__main__":
    asyncio.run(check())
