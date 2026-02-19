from __future__ import annotations

import argparse
import os
from pathlib import Path

from dotenv import load_dotenv

from agent.schemas import PlanOutput, TaskList
from agent.tools import SafeWorkspace
from agent.graph import make_coder_graph


def read_json(path: str) -> dict:
    import json
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8"))


def read_plan(path: str) -> PlanOutput:
    return PlanOutput.model_validate(read_json(path))


def read_tasks(path: str) -> TaskList:
    return TaskList.model_validate(read_json(path))


def main() -> None:
    load_dotenv()

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--spec", 
        required=True, 
        help="Path to spec folder (e.g., spec-01-user-management) containing plan/ subfolder"
    )
    parser.add_argument(
        "--workspace",
        default="./workspace",
        help="LOCAL folder where code is generated (agent writes only here)",
    )
    args = parser.parse_args()

    # Validate and parse spec folder
    spec_path = Path(args.spec).expanduser().resolve()
    if not spec_path.exists():
        raise FileNotFoundError(f"Spec folder not found: {spec_path}")
    if not spec_path.is_dir():
        raise NotADirectoryError(f"Spec path is not a directory: {spec_path}")
    
    # Validate spec folder name pattern (spec-xx-name-of-the-feature)
    spec_name = spec_path.name
    if not spec_name.startswith("spec-"):
        print(f"⚠️  Warning: Spec folder '{spec_name}' doesn't follow pattern 'spec-xx-name-of-the-feature'")
    
    # Locate plan subfolder
    plan_folder = spec_path / "plan"
    if not plan_folder.exists():
        raise FileNotFoundError(f"Plan folder not found: {plan_folder}")
    if not plan_folder.is_dir():
        raise NotADirectoryError(f"Plan path is not a directory: {plan_folder}")
    
    # Read plan and tasks from plan folder
    plan_file = plan_folder / "plan.json"
    tasks_file = plan_folder / "tasks.json"
    
    if not plan_file.exists():
        raise FileNotFoundError(f"plan.json not found in: {plan_folder}")
    
    workspace_path = Path(args.workspace).expanduser().resolve()

    model_name = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
    fixer_model_name = os.getenv("OPENAI_FIXER_MODEL", "gpt-4o")  # Optional separate model for fixing
    same_error_threshold = int(os.getenv("SAME_ERROR_THRESHOLD", "5"))  # Fail fast after N identical errors
    max_attempts_before_human = int(os.getenv("MAX_ATTEMPTS_BEFORE_HUMAN", "20"))  # Ask human after N attempts

    plan = read_plan(str(plan_file))
    tasks = read_tasks(str(tasks_file)) if tasks_file.exists() else None
    
    print(f"📁 Spec folder: {spec_path.name}")
    print(f"📋 Plan: {plan_file}")
    if tasks:
        print(f"✅ Tasks: {tasks_file}")

    ws = SafeWorkspace.from_dir(str(workspace_path))

    if fixer_model_name:
        print(f"🤖 Using {model_name} for coding, {fixer_model_name} for fixing")
    else:
        print(f"🤖 Using {model_name} for both coding and fixing")
    print(f"🔧 Retry strategy: Fail fast after {same_error_threshold} identical errors")
    print(f"🔧 Human intervention: After {max_attempts_before_human} total attempts")

    graph = make_coder_graph(
        ws, plan, tasks, 
        model_name=model_name, 
        temperature=0.2,
        same_error_threshold=same_error_threshold,
        max_attempts_before_human=max_attempts_before_human,
        fixer_model_name=fixer_model_name
    )
    result = graph.invoke({})

    print(f"✅ Done. Workspace: {workspace_path}")

    if tasks:
        agent_tasks = [t for t in tasks.tasks if t.owner == "agent"]
        human_tasks = [t for t in tasks.tasks if t.owner == "human"]
        print(f"Tasks loaded: {len(tasks.tasks)} total | {len(agent_tasks)} agent | {len(human_tasks)} human (skipped)")

    if result.get("last_errors"):
        print("\n--- errors (final) ---\n")
        print(result["last_errors"])


if __name__ == "__main__":
    main()