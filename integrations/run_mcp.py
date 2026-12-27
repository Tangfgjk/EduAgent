"""Source checkout launcher. Start with python -I <absolute path to this file>."""

from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from integrations.local_qwen import MODEL, SERVER, local_server
    from wenjin.mcp_server import main

    main(model_factory=local_server if MODEL.is_file() and SERVER.is_file() else None)
