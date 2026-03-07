"""
Jupyter Kernel MCP Server

Provides MCP tools for executing Jupyter notebook cells through any AI assistant.

Tools:
- connect_kernel: Connect to a Jupyter kernel using %connect_info output
- execute_cell: Execute a specific cell in the current kernel
- execute_code: Execute code in the current kernel (mainly for viewing/inspecting)

Workflow:
1. In notebook: Run %connect_info to get connection JSON
2. AI reads notebook and extracts connection info
3. AI calls connect_kernel(connection_info)
4. AI can now execute_cell or execute_code
"""

import time
from pathlib import Path
from typing import Optional, Dict

import nbformat
from fastmcp import FastMCP, Context
from jupyter_client import BlockingKernelClient


# ============================================================================
# Kernel Manager
# ============================================================================

class KernelManager:
    """Manages a single Jupyter kernel connection"""

    def __init__(self):
        self._current_client: Optional[BlockingKernelClient] = None
        self._current_info: Optional[Dict] = None

    def connect(self, connection_info: dict) -> str:
        """
        Connect to a Jupyter kernel using connection info

        Args:
            connection_info: Connection dict from %connect_info command
                Should contain: shell_port, iopub_port, stdin_port,
                control_port, hb_port, ip, key, transport, signature_scheme

        Returns:
            Success message with connection details

        Raises:
            RuntimeError: If connection fails
        """
        # Close existing connection if any
        self.close()

        # Create new client
        client = BlockingKernelClient()

        try:
            # Load connection info
            client.load_connection_info(connection_info)
            client.start_channels()

            # Wait for kernel to be ready
            client.wait_for_ready(timeout=5)

            # Store as current
            self._current_client = client
            self._current_info = connection_info

            return (
                f"Connected to kernel successfully\n"
                f"IP: {connection_info.get('ip', 'unknown')}\n"
                f"Shell port: {connection_info.get('shell_port', 'unknown')}"
            )

        except Exception as e:
            # Clean up on failure
            try:
                client.stop_channels()
            except:
                pass
            raise RuntimeError(f"Failed to connect to kernel: {e}")

    def get_current_client(self) -> BlockingKernelClient:
        """
        Get the current kernel client

        Returns:
            BlockingKernelClient instance

        Raises:
            RuntimeError: If not connected to any kernel
        """
        if self._current_client is None:
            raise RuntimeError(
                "No kernel connected. Please run connect_kernel first."
            )

        # Quick health check
        try:
            self._current_client.wait_for_ready(timeout=1)
        except Exception:
            self._current_client = None
            raise RuntimeError(
                "Current kernel connection is dead. Please reconnect."
            )

        return self._current_client

    def close(self):
        """Close the current kernel connection"""
        if self._current_client is not None:
            try:
                self._current_client.stop_channels()
            except:
                pass
            self._current_client = None
            self._current_info = None

    def is_connected(self) -> bool:
        """Check if currently connected to a kernel"""
        return self._current_client is not None


# ============================================================================
# MCP Server
# ============================================================================

# Initialize server and kernel manager
mcp = FastMCP("jupyter-kernel")
kernel_mgr = KernelManager()


@mcp.tool()
def connect_kernel(ctx: Context, connection_info: dict) -> str:
    """
    Connect to a Jupyter kernel using connection information.

    FIRST TIME CONNECTION WORKFLOW:
    If the notebook doesn't have %connect_info output yet:
    1. Ask the user to add a new cell in their notebook
    2. Tell them to run: %connect_info
    3. Wait for them to execute it and confirm
    4. Read the notebook to extract the connection JSON from the cell output
    5. Call this tool with the extracted connection_info

    SUBSEQUENT CONNECTIONS:
    If %connect_info output already exists in the notebook:
    1. Read the notebook to find the %connect_info cell output
    2. Extract the JSON from that cell's output
    3. Call this tool with the connection_info

    The connection will be set as the current kernel for all subsequent
    execute_cell and execute_code operations.

    Args:
        connection_info: Connection dict from %connect_info command.
            Should contain: shell_port, iopub_port, stdin_port,
            control_port, hb_port, ip, key, transport, signature_scheme

    Returns:
        Success message with connection details
    """
    ctx.info("Connecting to Jupyter kernel")
    ctx.debug(f"Connection info: {connection_info}")

    try:
        result = kernel_mgr.connect(connection_info)
        ctx.info("Successfully connected to kernel")
        return result
    except Exception as e:
        ctx.error(f"Failed to connect: {e}")
        return f"Error connecting to kernel: {e}"


@mcp.tool()
def execute_cell(
    ctx: Context,
    notebook_path: str,
    cell_index: int,
    timeout: int = 30
) -> str:
    """
    Execute a specific cell in a Jupyter notebook using the current kernel.

    IMPORTANT: You must call connect_kernel first to establish a connection.

    The execution happens in the connected kernel, and outputs are written
    back to the .ipynb file. VSCode will automatically refresh to show the outputs.

    Args:
        notebook_path: Absolute path to the .ipynb file
        cell_index: Index of the cell to execute (0-based)
        timeout: Maximum time in seconds to wait for cell execution (default: 30)
    """
    ctx.info(f"Executing cell {cell_index} in notebook: {notebook_path}")
    try:
        # Get current kernel client
        ctx.info("Getting current kernel connection")
        client = kernel_mgr.get_current_client()

        # Read notebook
        nb = nbformat.read(notebook_path, as_version=4)
        ctx.debug(f"Notebook has {len(nb.cells)} cells")

        if cell_index >= len(nb.cells):
            ctx.error(f"Cell index {cell_index} out of range")
            return f"Cell index {cell_index} out of range (notebook has {len(nb.cells)} cells)"

        cell = nb.cells[cell_index]

        if cell.cell_type != 'code':
            ctx.error(f"Cell {cell_index} is not a code cell")
            return f"Cell {cell_index} is not a code cell (type: {cell.cell_type})"

        # Record file modification time before execution
        before_mtime = Path(notebook_path).stat().st_mtime

        # Execute code
        ctx.info(f"Executing code: {cell.source[:50]}..." if len(cell.source) > 50 else f"Executing code: {cell.source}")
        msg_id = client.execute(cell.source)

        # Collect outputs
        ctx.info("Collecting execution outputs")
        outputs = []
        execution_count = None
        start_time = time.time()
        timed_out = False

        while True:
            if time.time() - start_time > timeout:
                ctx.error(f"Cell execution timeout after {timeout}s")
                timed_out = True
                break

            try:
                msg = client.get_iopub_msg(timeout=1)

                # CRITICAL: Filter by msg_id
                if msg['parent_header'].get('msg_id') != msg_id:
                    continue

                msg_type = msg['msg_type']
                content = msg['content']

                if msg_type == 'execute_input':
                    execution_count = content.get('execution_count')

                elif msg_type == 'execute_result':
                    outputs.append(nbformat.v4.new_output(
                        output_type='execute_result',
                        data=content['data'],
                        execution_count=content.get('execution_count'),
                        metadata=content.get('metadata', {})
                    ))

                elif msg_type == 'stream':
                    outputs.append(nbformat.v4.new_output(
                        output_type='stream',
                        name=content['name'],
                        text=content['text']
                    ))

                elif msg_type == 'display_data':
                    outputs.append(nbformat.v4.new_output(
                        output_type='display_data',
                        data=content['data'],
                        metadata=content.get('metadata', {})
                    ))

                elif msg_type == 'error':
                    outputs.append(nbformat.v4.new_output(
                        output_type='error',
                        ename=content['ename'],
                        evalue=content['evalue'],
                        traceback=content['traceback']
                    ))

                elif msg_type == 'status' and content['execution_state'] == 'idle':
                    break

            except Exception:
                # Timeout is expected
                pass

        # Update cell
        ctx.info(f"Execution completed. Collected {len(outputs)} output(s)")

        # Handle timeout case
        if timed_out:
            ctx.error("Cell execution timed out, not updating notebook file")
            output_summary = []
            for out in outputs:
                if out.output_type == 'execute_result':
                    output_summary.append(str(out.data.get('text/plain', '')))
                elif out.output_type == 'stream':
                    output_summary.append(out.text)
                elif out.output_type == 'error':
                    output_summary.append(f"Error: {out.ename}: {out.evalue}")

            result_text = (
                f"❌ TIMEOUT: Cell {cell_index} execution exceeded {timeout}s\n"
                f"   The cell may still be running in the kernel.\n"
                f"   Partial outputs collected: {len(outputs)}\n\n"
            )

            if output_summary:
                result_text += "Partial output:\n" + "\n".join(output_summary[:5])
                if len(output_summary) > 5:
                    result_text += f"\n... and {len(output_summary) - 5} more output(s)"
            else:
                result_text += "Partial output: (no output collected)"

            result_text += "\n\n⚠️  The notebook was NOT updated due to timeout."
            return result_text

        cell.outputs = outputs
        if execution_count is not None:
            cell.execution_count = execution_count
            ctx.debug(f"Execution count: {execution_count}")

        # Check if file was modified during execution
        current_mtime = Path(notebook_path).stat().st_mtime
        if current_mtime != before_mtime:
            ctx.warning("Notebook file was modified during execution")
            return (
                "⚠️  Warning: The notebook file was modified during execution.\n"
                "The cell was executed but the file was not updated to avoid conflicts."
            )

        # Write notebook
        ctx.info("Writing updated notebook to disk")
        nbformat.write(nb, notebook_path)
        ctx.info("Notebook file updated successfully")

        # Format output summary
        output_summary = []
        for out in outputs:
            if out.output_type == 'execute_result':
                output_summary.append(str(out.data.get('text/plain', '')))
            elif out.output_type == 'stream':
                output_summary.append(out.text)
            elif out.output_type == 'error':
                output_summary.append(f"Error: {out.ename}: {out.evalue}")

        result_text = (
            f"✅ Cell {cell_index} executed successfully\n"
            f"   Execution count: {execution_count}\n"
            f"   Outputs collected: {len(outputs)}\n\n"
        )

        if output_summary:
            result_text += "Output:\n" + "\n".join(output_summary[:5])  # Limit to first 5 outputs
            if len(output_summary) > 5:
                result_text += f"\n... and {len(output_summary) - 5} more output(s)"
        else:
            result_text += "Output: (no output)"

        result_text += "\n\n📝 The notebook file has been updated. VSCode should refresh automatically."

        return result_text

    except Exception as e:
        ctx.error(f"Error executing cell: {e}")
        return f"Error executing cell: {e}"


@mcp.tool()
def execute_code(ctx: Context, code: str, timeout: int = 30) -> str:
    """
    Execute arbitrary Python code in the current Jupyter kernel.

    IMPORTANT: You must call connect_kernel first to establish a connection.

    USAGE GUIDELINES:
    This tool should be used primarily for VIEWING/INSPECTING data.
    Unless in special cases, DO NOT use this to execute logic or modify variables.
    For actual code execution, use execute_cell instead.

    Good use cases:
    - Inspecting variable values: print(variable_name)
    - Checking data types: type(obj)
    - Viewing dataframe info: df.head(), df.shape
    - Quick calculations for understanding

    The code executes in the kernel's namespace, so variables persist.

    Args:
        code: Python code to execute (preferably read-only inspection code)
        timeout: Maximum time in seconds to wait for execution (default: 30)
    """
    ctx.info("Executing code in current kernel")
    ctx.debug(f"Code to execute: {code[:100]}..." if len(code) > 100 else f"Code to execute: {code}")
    try:
        # Get current kernel client
        ctx.info("Getting current kernel connection")
        client = kernel_mgr.get_current_client()

        # Execute code
        msg_id = client.execute(code)

        # Collect outputs
        ctx.info("Collecting outputs")
        outputs = []
        start_time = time.time()
        timed_out = False

        while True:
            if time.time() - start_time > timeout:
                ctx.error(f"Code execution timeout after {timeout}s")
                timed_out = True
                break

            try:
                msg = client.get_iopub_msg(timeout=1)

                # Filter by msg_id
                if msg['parent_header'].get('msg_id') != msg_id:
                    continue

                msg_type = msg['msg_type']
                content = msg['content']

                if msg_type == 'execute_result':
                    outputs.append(f"Result: {content['data'].get('text/plain', '')}")

                elif msg_type == 'stream':
                    outputs.append(content['text'])

                elif msg_type == 'error':
                    ctx.error(f"Execution error: {content['ename']}: {content['evalue']}")
                    outputs.append(f"Error: {content['ename']}: {content['evalue']}")
                    break

                elif msg_type == 'status' and content['execution_state'] == 'idle':
                    ctx.debug("Kernel execution completed (idle state)")
                    break

            except Exception:
                pass

        ctx.info(f"Code execution completed. Collected {len(outputs)} output(s)")

        # Handle timeout case
        if timed_out:
            ctx.error("Code execution timed out")
            result_text = (
                f"❌ TIMEOUT: Code execution exceeded {timeout}s\n"
                f"   The code may still be running in the kernel.\n"
                f"   Partial outputs collected: {len(outputs)}\n\n"
            )
            if outputs:
                result_text += "Partial output:\n" + "\n".join(outputs)
            else:
                result_text += "Partial output: (no output collected)"
            return result_text

        result_text = "✅ Code executed\n\n"
        if outputs:
            result_text += "Output:\n" + "\n".join(outputs)
        else:
            result_text += "Output: (no output)"

        return result_text

    except Exception as e:
        ctx.error(f"Error executing code: {e}")
        return f"Error executing code: {e}"


if __name__ == "__main__":
    mcp.run()
