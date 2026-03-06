# Jupyter Kernel MCP Server for VSCode

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

**MCP server for executing Jupyter notebook cells through AI assistants. Built for Claude Code in VSCode, but works for everything.**

## Features

- Let AI models execute cells in Jupyter notebook directly.
- Do not require manual jupyter server management. Use VSCode's native kernel management.
- VSCode auto-refresh when cells execute
- Works with any MCP-compatible AI (Claude Code, Gemini-cli, etc.)

## Installation

**Install dependencies:**
```bash
pip install fastmcp jupyter-client nbformat
```

**Register MCP server:**
```bash
# For Claude Code
fastmcp install claude-code mcp_server.py

# For other AI tools, replace 'claude-code' with your tool name. Please consult FastMCP documentation.
# Example: fastmcp install gemini-cli mcp_server.py
```

Or manually add to your MCP config (e.g., `~/.claude/settings.json`):

```json
{
  "mcpServers": {
    "jupyter-kernel": {
      "command": "python",
      "args": ["/absolute/path/to/mcp_server.py"]
    }
  }
}
```

## Usage

**1. Get connection info in your notebook:**
```python
%connect_info
```

**2. Tell your AI:**
```
"Connect to my kernel and execute cell 2"
```

Done. AI reads the notebook, extracts connection JSON, connects, executes.

## MCP Tools

**`connect_kernel(connection_info)`**
Connect to kernel using JSON from `%connect_info` output.

**`execute_cell(notebook_path, cell_index)`**
Execute cell in connected kernel. Updates `.ipynb` file.

**`execute_code(code)`**
Run code in kernel for inspection. Use for `print(var)`, `df.head()`, etc.

## Requirements

- Python 3.8+
- Jupyter kernel (VSCode Jupyter extension, JupyterLab, etc.)
- MCP-compatible AI

## License

MIT

---

Built with [FastMCP](https://github.com/jlowin/fastmcp) • [Jupyter Client](https://jupyter-client.readthedocs.io/)

*This project was written by [Claude Code](https://claude.com/claude-code)*
