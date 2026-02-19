#!/usr/bin/env python3
"""
Example usage of the enhanced dotnet coder agent with progress tracking and decision logging.

SPEC FOLDER STRUCTURE:
---------------------
The agent expects a spec folder following the pattern: spec-xx-name-of-the-feature

Example structure:
  spec-01-user-management/
  ├── overview.md              # Optional: feature overview
  ├── requirements.md          # Optional: detailed requirements
  ├── architecture.md          # Optional: architecture decisions
  └── plan/                    # Required: contains implementation plan
      ├── plan.json           # Required: execution plan with steps
      └── tasks.json          # Optional: task-to-step mapping

USAGE FROM COMMAND LINE:
-----------------------
  python -m agent.main --spec path/to/spec-01-user-management --workspace ./workspace

PROGRAMMATIC USAGE:
------------------
  For programmatic usage (as shown in this file), you can directly load plan.json and tasks.json
  from the spec folder's plan/ subdirectory and pass them to make_coder_graph().
"""

import json
from pathlib import Path

from agent.graph import make_coder_graph, StepStatus, DecisionType
from agent.schemas import PlanOutput, TaskList
from agent.tools import SafeWorkspace


def demo_progress_tracking():
    """Demonstrate the enhanced progress tracking features"""
    
    # Example plan (you would normally load this from your planning system)
    # In practice, this would come from spec-xx-feature/plan/plan.json
    example_plan = {
        "objective": "Create a simple web API with user management",
        "target_framework": ".NET 8.0",
        "architecture": "Clean Architecture with API, Application, Domain layers",
        "constraints": [
            "Use Entity Framework Core",
            "Include unit tests",
            "Follow SOLID principles"
        ],
        "steps": [
            {
                "id": "setup-solution",
                "title": "Setup solution structure",
                "commands_to_run": ["dotnet new sln -n MyApp"],
                "files_to_create_or_modify": ["MyApp.sln"]
            },
            {
                "id": "create-api-project", 
                "title": "Create API project",
                "commands_to_run": ["dotnet new webapi -n MyApp.API"],
                "files_to_create_or_modify": ["MyApp.API/Program.cs", "MyApp.API/MyApp.API.csproj"]
            },
            {
                "id": "create-domain",
                "title": "Create domain models",
                "commands_to_run": [],
                "files_to_create_or_modify": ["MyApp.Domain/User.cs", "MyApp.Domain/MyApp.Domain.csproj"]
            }
        ]
    }
    
    # Example tasks (optional - maps user tasks to plan steps)
    example_tasks = {
        "tasks": [
            {
                "title": "Setup basic project structure",
                "detail": "Initialize the solution and create the main API project",
                "owner": "agent",
                "order": 1
            },
            {
                "title": "Implement user domain model", 
                "detail": "Create the User entity in the domain layer",
                "owner": "agent",
                "order": 2
            }
        ]
    }
    
    # Create workspace and plan objects
    workspace = SafeWorkspace(Path("./demo-output"))
    plan = PlanOutput.model_validate(example_plan)
    tasks = TaskList.model_validate(example_tasks) if example_tasks else None
    
    # Create the enhanced coder graph with loop prevention
    graph = make_coder_graph(
        workspace=workspace,
        plan=plan, 
        tasks=tasks,
        model_name="gpt-4o-mini",  # Use faster model for demo
        temperature=0.1,
        max_fix_attempts=3  # Prevent infinite fixer loops
    )
    
    print("🚀 Starting enhanced coder agent with progress tracking...")
    print("📊 This demo will show real-time progress updates, decision logging, and status reports")
    print("\n" + "="*60)
    
    # Execute the graph with live progress tracking
    initial_state = {}
    
    try:
        # Run the agent step by step (in practice you'd use graph.invoke())
        current_state = initial_state
        
        print("\n🎯 You can monitor progress in real-time!")
        print("   • Real-time status updates for each step")
        print("   • Decision logging with reasoning")  
        print("   • Special treatment notifications")
        print("   • File modification tracking")
        print("   • Command execution logging")
        print("   • Error detection and routing")
        
        # In a real implementation, the graph would execute and show progress
        # For this demo, we'll simulate some progress states
        
        print("\n" + "="*60)
        print("📋 EXAMPLE STATUS REPORT:")
        print("="*60)
        
        # Example of what a status report would look like
        example_status = """
🤖 DOTNET CODER AGENT - STATUS REPORT
============================================================
⏱️  Runtime: 45.3s
📊 Progress: 2/3 steps completed (66.7%)
📍 Current: Step 3 of 3
🎯 Status: Step 3/3: create-domain (in_progress)

📋 STEP DETAILS:
  ✅ setup-solution: completed (12.1s) | 📝 1 files | 🔧 1 commands
  ✅ create-api-project: completed (18.7s) | 📝 2 files | 🔧 1 commands  
  🔄 create-domain: in_progress | 📝 2 files

🧠 DECISIONS MADE: 8
  • Task Mapping: 3
  • File Restriction: 2  
  • Step Execution: 3

⚠️  SPECIAL TREATMENTS: 1
  • [14:23:15] SPECIAL: LLM-based task mapping
============================================================
        """
        print(example_status.strip())
        
        print("\n📝 EXAMPLE DECISION LOG ENTRY:")
        print("-" * 40)
        example_decision = {
            "timestamp": "2024-02-17T14:23:15.123456",
            "decision_type": "FILE_RESTRICTION", 
            "context": "Step create-domain file validation",
            "decision_made": "Allowing writes to 2 specified files",
            "reasoning": "Step properly specifies files to modify: ['MyApp.Domain/MyApp.Domain.csproj', 'MyApp.Domain/User.cs']",
            "special_treatment": None
        }
        print(json.dumps(example_decision, indent=2))
        
        print(f"\n✨ ENHANCED FEATURES DEMONSTRATED:")
        print(f"   🔍 Real-time progress visibility") 
        print(f"   📊 Step-by-step status tracking")
        print(f"   🧠 Decision logging with reasoning")
        print(f"   ⚠️  Special treatment identification")
        print(f"   📈 Performance metrics (timing)")
        print(f"   🚨 Automatic error detection")
        print(f"   📝 File modification tracking")
        print(f"   🔧 Command execution monitoring")
        print(f"   🛡️  Fixer loop prevention")
        print(f"   🧠 Memory-enhanced error fixing")
        
        print(f"\n🔄 FIXER LOOP PREVENTION EXAMPLE:")
        print(f"   Instead of infinite loops, you'll see:")
        print(f"")
        print(f"   🔧 FIXING ERRORS for setup-solution (attempt 1/3)")
        print(f"   🔍 Error type: multiple_solution_files (severity: high)")
        print(f"   💡 Multiple .sln files detected in workspace")
        print(f"   🔧 Fixed: MyApp.sln")
        print(f"")
        print(f"   🔧 FIXING ERRORS for setup-solution (attempt 2/3)")
        print(f"   🔧 Fixed: MySolution.sln")
        print(f"")  
        print(f"   🔧 FIXING ERRORS for setup-solution (attempt 3/3)")
        print(f"   🔧 Fixed: build commands to specify solution")
        print(f"")
        print(f"   🛑 FIXER LIMIT REACHED for setup-solution")
        print(f"   ⚠️  Max fix attempts (3) reached. Moving to next step.")
        print(f"   🔀 ROUTING: setup-solution -> advance (max fixes reached)")
        
    except Exception as e:
        print(f"❌ Error during execution: {e}")
    
    print(f"\n🎉 Demo complete! The enhanced agent provides full visibility into:")
    print(f"   • What decisions are being made and why")
    print(f"   • Real-time progress for long-running operations") 
    print(f"   • Special treatments and exceptions")
    print(f"   • Performance metrics and timing")
    print(f"   • Error detection and automatic routing to fixes")


def load_from_spec_folder(spec_folder_path: str):
    """
    Example showing how to load plan and tasks from a spec folder programmatically.
    
    Args:
        spec_folder_path: Path to spec folder (e.g., "spec-01-user-management")
    """
    spec_path = Path(spec_folder_path)
    
    if not spec_path.exists():
        raise FileNotFoundError(f"Spec folder not found: {spec_path}")
    
    # Validate spec folder name pattern
    if not spec_path.name.startswith("spec-"):
        print(f"⚠️  Warning: Spec folder '{spec_path.name}' doesn't follow pattern 'spec-xx-name-of-the-feature'")
    
    # Locate plan subfolder
    plan_folder = spec_path / "plan"
    if not plan_folder.exists():
        raise FileNotFoundError(f"Plan folder not found: {plan_folder}")
    
    # Load plan.json (required)
    plan_file = plan_folder / "plan.json"
    if not plan_file.exists():
        raise FileNotFoundError(f"plan.json not found: {plan_file}")
    
    plan_data = json.loads(plan_file.read_text())
    plan = PlanOutput.model_validate(plan_data)
    
    # Load tasks.json (optional)
    tasks_file = plan_folder / "tasks.json"
    tasks = None
    if tasks_file.exists():
        tasks_data = json.loads(tasks_file.read_text())
        tasks = TaskList.model_validate(tasks_data)
    
    print(f"✅ Loaded spec from: {spec_path.name}")
    print(f"   📋 Plan: {len(plan.steps)} steps")
    if tasks:
        print(f"   ✅ Tasks: {len(tasks.tasks)} tasks")
    
    # Create workspace and run agent
    workspace = SafeWorkspace(Path("./workspace"))
    graph = make_coder_graph(
        workspace=workspace,
        plan=plan,
        tasks=tasks,
        model_name="gpt-4o-mini",
        temperature=0.1
    )
    
    # Execute
    result = graph.invoke({})
    print(f"✅ Completed!")
    return result


if __name__ == "__main__":
    demo_progress_tracking()
    
    # Example of loading from spec folder:
    # result = load_from_spec_folder("path/to/spec-01-user-management")