#!/usr/bin/env python3
import sys
print("Starting...", file=sys.stderr, flush=True)

from pathlib import Path
print("Imports 1 done", file=sys.stderr, flush=True)

from dotenv import load_dotenv
print("Imports 2 done", file=sys.stderr, flush=True)

from agent.main import main
print("Main imported", file=sys.stderr, flush=True)

# Override sys.argv
sys.argv = [
    'test_run.py',
    '--spec', '/home/yoann/yoann/agentic/swarm/dotnet-planner-agent/specs/spec-01-declarer-sinistre',
    '--workspace', '/home/yoann/yoann/agentic/swarm/workspace'
]

print("About to call main()", file=sys.stderr, flush=True)
try:
    main()
except Exception as e:
    print(f"Error: {e}", file=sys.stderr, flush=True)
    import traceback
    traceback.print_exc()
