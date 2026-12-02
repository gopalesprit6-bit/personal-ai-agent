#!/usr/bin/env python3
"""Terminal client for the personal AI agent backend.

Usage:
    python cli.py "your question here"            one-shot chat
    python cli.py --team "write a plan for ..."   team mode
    python cli.py --agent "list the files in ..." agent mode
    python cli.py --model llama3.2 "hi"           pick a model (or --model auto)
    python cli.py --url http://192.168.1.5:8000 "hi"   talk to another machine
"""

import argparse
import json
import sys
import urllib.request

DEFAULT_URL = "http://localhost:8000"


def post(url: str, path: str, payload: dict) -> dict:
    request = urllib.request.Request(
        url.rstrip("/") + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        try:
            return json.loads(error.read().decode("utf-8"))
        except ValueError:
            return {"answer": f"Server error: HTTP {error.code}"}
    except urllib.error.URLError:
        return {"answer": f"Could not reach the backend at {url}. Is it running?"}


def main() -> int:
    parser = argparse.ArgumentParser(description="Personal AI agent terminal client")
    parser.add_argument("message", help="the message or task to send")
    parser.add_argument("--team", action="store_true", help="run in Team mode")
    parser.add_argument("--agent", action="store_true", help="run in Agent mode")
    parser.add_argument("--model", default="auto", help="model id, or 'auto'")
    parser.add_argument("--url", default=DEFAULT_URL, help="backend base URL")
    args = parser.parse_args()

    if args.team:
        result = post(args.url, "/api/team", {"task": args.message})
        for part in result.get("parts", []):
            print(f"\n--- {part['subtask']}  [{part['model']}] ---")
            print(part["result"])
        print("\n=== Final answer ===")
    elif args.agent:
        result = post(args.url, "/api/agent", {"task": args.message})
        for step in result.get("steps", []):
            print(f"\nStep {step['step']}: {step['tool']} {step['args']}")
            if step.get("thought"):
                print(f"  thought: {step['thought']}")
            print(f"  -> {step['result'][:500]}")
        print("\n=== Final answer ===")
    else:
        result = post(args.url, "/api/chat",
                      {"message": args.message, "model": args.model})
    print(result.get("answer", "(no answer)"))
    if result.get("model"):
        print(f"\n[answered by {result['model']}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
