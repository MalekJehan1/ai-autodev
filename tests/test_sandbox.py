import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.llm import CONFIG
from app.tools.sandbox import Sandbox, execute_tool

CONFIG["limits"]["max_output_chars"] = 100
with tempfile.TemporaryDirectory() as d:
    big = "".join(f"linha {i}\n" for i in range(60))  # ~500 chars
    Path(d, "TODO.md").write_text(big, encoding="utf-8", newline="\n")
    sb = Sandbox(d)

    first = execute_tool(sb, "read_file", {"path": "TODO.md"})
    assert "[TRUNCADO" in first and "offset=100" in first
    # Rewriting from a truncated view is refused and the file is untouched.
    assert execute_tool(sb, "write_file", {"path": "TODO.md", "content": big[:100]}).startswith("ERRO")
    assert Path(d, "TODO.md").read_text(encoding="utf-8") == big

    offset = 0
    while True:
        out = execute_tool(sb, "read_file", {"path": "TODO.md", "offset": offset})
        if "[TRUNCADO" not in out:
            break
        offset += 100
    assert "[FIM" in out
    # After reading everything, a full rewrite is allowed, but a large shrink still is not.
    assert execute_tool(sb, "write_file", {"path": "TODO.md", "content": big[:50]}).startswith("ERRO")
    assert execute_tool(sb, "write_file", {"path": "TODO.md", "content": big + "fim\n"}).startswith("ok")

    Path(d, "small.txt").write_text("abc", encoding="utf-8")
    assert execute_tool(sb, "read_file", {"path": "small.txt"}) == "abc"
    assert execute_tool(sb, "write_file", {"path": "small.txt", "content": "x"}).startswith("ok")
print("PASS: truncated reads are marked, paginated, and cannot overwrite unread content")
