from __future__ import annotations

import time
from typing import TypedDict, List, Optional, Set, Dict, Any
from datetime import datetime
from enum import Enum

from langgraph.graph import StateGraph, END
from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage

from agent.schemas import PlanOutput, TaskList, TaskItem, TaskToStepsMapping, CodeGenResponse
from agent.prompts import (
    SYSTEM_CODER,
    USER_CODER_TEMPLATE,
    SYSTEM_FIXER,
    SYSTEM_TASK_MAPPER,
    USER_TASK_MAPPER_TEMPLATE,
)
from agent.utils import parse_as
from agent.tools import SafeWorkspace, DotnetRunner


class StepStatus(Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class DecisionType(Enum):
    TASK_MAPPING = "task_mapping"
    FILE_RESTRICTION = "file_restriction"
    ERROR_FIXING = "error_fixing"
    STEP_EXECUTION = "step_execution"
    FALLBACK_USED = "fallback_used"


class FixAttempt(TypedDict):
    timestamp: str
    step_id: str
    error_summary: str
    files_modified: List[str]
    outcome: str  # "success", "failed", "no_change"
    
class ProgressInfo(TypedDict):
    step_id: str
    status: StepStatus
    start_time: Optional[str]
    end_time: Optional[str]
    files_modified: List[str]
    commands_run: List[str]
    errors: Optional[str]
    fix_attempts: int
    fix_history: List[FixAttempt]
    error_hashes: List[str]  # Track recent error signatures
    consecutive_same_errors: int  # Count consecutive identical errors
    human_acknowledged: bool  # Whether human has acknowledged to continue


class DecisionLog(TypedDict):
    timestamp: str
    decision_type: DecisionType
    context: str
    decision_made: str
    reasoning: str
    special_treatment: Optional[str]


class CoderState(TypedDict, total=False):
    plan: PlanOutput
    tasks: Optional[TaskList]
    task_queue: List[TaskItem]
    task_index: int
    step_queue: List[str]         # list of step ids to execute (expanded from tasks)
    step_index: int
    executed_steps: List[str]
    workspace_tree: List[str]
    command_logs: List[str]
    build_log: str
    test_log: str
    last_errors: str
    # Progress tracking
    current_status: str
    progress_info: Dict[str, ProgressInfo]
    decision_log: List[DecisionLog]
    total_steps: int
    completed_steps: int
    start_time: Optional[str]
    special_treatments: List[str]
    # Retry strategy configuration
    same_error_threshold: int  # Fail fast after N consecutive identical errors
    max_attempts_before_human: int  # Ask for human intervention after N attempts
    global_fix_memory: List[FixAttempt]


def _steps_list_text(plan: PlanOutput) -> str:
    return "\n".join([f"- {s.id}: {s.title}" for s in plan.steps])


def _calculate_duration(start_time: str, end_time: str) -> str:
    """Calculate duration between two ISO format timestamps"""
    try:
        start = datetime.fromisoformat(start_time)
        end = datetime.fromisoformat(end_time)
        duration = (end - start).total_seconds()
        return f"{duration:.1f}s"
    except Exception:
        return "N/A"


def _compute_error_hash(error_text: str) -> str:
    """Compute a hash of the error to detect repeated identical errors"""
    import hashlib
    import re
    
    # Normalize error text:
    # 1. Remove timestamps and file paths (keep only relative paths)
    # 2. Remove line/column numbers as they might change slightly
    # 3. Keep error codes (CS0234, CS1729, etc.)
    # 4. Keep error messages
    normalized = error_text.lower()
    
    # Remove absolute paths, keep relative
    normalized = re.sub(r'/[^\s:]+/', '', normalized)
    
    # Remove line/column numbers like (24,28)
    normalized = re.sub(r'\(\d+,\d+\)', '', normalized)
    
    # Remove timestamps
    normalized = re.sub(r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}', '', normalized)
    
    # Keep only error codes and messages
    # Extract just the error codes and core messages
    error_lines = []
    for line in normalized.split('\n'):
        if 'error cs' in line or 'error:' in line or 'failed' in line:
            error_lines.append(line.strip())
    
    signature = '\n'.join(error_lines)
    return hashlib.md5(signature.encode()).hexdigest()[:16]


def _is_same_error(error_hashes: List[str], new_hash: str, threshold: int = 5) -> bool:
    """Check if the same error has occurred threshold times consecutively"""
    if len(error_hashes) < threshold:
        return False
    
    # Check last N hashes
    recent_hashes = error_hashes[-threshold:]
    return all(h == new_hash for h in recent_hashes)


def _heuristic_map_task_to_steps(task: TaskItem, plan: PlanOutput) -> List[str]:
    """
    Cheap matching first: look for step id or keywords in title/detail.
    """
    title = (task.title or "").lower()
    detail = (task.detail or "").lower()
    hits: List[str] = []

    for s in plan.steps:
        sid = s.id.lower()
        stitle = s.title.lower()
        if sid in title or sid in detail:
            hits.append(s.id)
            continue
        # keyword overlap
        for token in title.split():
            if len(token) >= 5 and token in stitle:
                hits.append(s.id)
                break

    # de-dup preserve order
    out: List[str] = []
    for h in hits:
        if h not in out:
            out.append(h)
    return out[:3]


def make_coder_graph(
    workspace: SafeWorkspace,
    plan: PlanOutput,
    tasks: Optional[TaskList],
    model_name: str = "gpt-4.1-mini",
    temperature: float = 0.2,
    same_error_threshold: int = 5,  # Fail fast after N consecutive identical errors
    max_attempts_before_human: int = 20,  # Ask for human intervention after N attempts total
    fixer_model_name: Optional[str] = None,  # Separate model for fixing (can be more powerful)
):
    llm = ChatOpenAI(model=model_name, temperature=temperature)
    # Use separate model for fixer if specified, otherwise use same model
    fixer_llm = ChatOpenAI(model=fixer_model_name or model_name, temperature=temperature)
    runner = DotnetRunner(workspace)

    step_by_id = {s.id: s for s in plan.steps}
    
    def log_decision(state: CoderState, decision_type: DecisionType, context: str, 
                    decision: str, reasoning: str, special_treatment: Optional[str] = None) -> None:
        """Log a decision made during execution"""
        decision_log = state.get("decision_log", [])
        decision_log.append({
            "timestamp": datetime.now().isoformat(),
            "decision_type": decision_type,
            "context": context,
            "decision_made": decision,
            "reasoning": reasoning,
            "special_treatment": special_treatment
        })
        state["decision_log"] = decision_log
        
        if special_treatment:
            special_treatments = state.get("special_treatments", [])
            special_treatments.append(f"[{datetime.now().strftime('%H:%M:%S')}] {special_treatment}")
            state["special_treatments"] = special_treatments
    
    def update_progress(state: CoderState, step_id: str, status: StepStatus, 
                       files_modified: List[str] = None, commands_run: List[str] = None, 
                       errors: Optional[str] = None) -> None:
        """Update progress information for a step"""
        progress_info = state.get("progress_info", {})
        
        if step_id not in progress_info:
            progress_info[step_id] = {
                "step_id": step_id,
                "status": status,
                "start_time": datetime.now().isoformat() if status == StepStatus.IN_PROGRESS else None,
                "end_time": None,
                "files_modified": [],
                "commands_run": [],
                "errors": None,
                "fix_attempts": 0,
                "fix_history": [],
                "error_hashes": [],
                "consecutive_same_errors": 0,
                "human_acknowledged": False
            }
        
        progress_info[step_id]["status"] = status
        if status in [StepStatus.COMPLETED, StepStatus.FAILED]:
            progress_info[step_id]["end_time"] = datetime.now().isoformat()
            
        if files_modified:
            progress_info[step_id]["files_modified"] = files_modified
        if commands_run:
            progress_info[step_id]["commands_run"] = commands_run
        if errors:
            progress_info[step_id]["errors"] = errors
            
        state["progress_info"] = progress_info
        
        # Update overall progress
        completed = sum(1 for p in progress_info.values() if p["status"] == StepStatus.COMPLETED)
        state["completed_steps"] = completed
        state["current_status"] = f"Step {state.get('step_index', 0) + 1}/{len(state.get('step_queue', []))}: {step_id} ({status.value})"
        
        # Print real-time progress
        print(f"\n🔄 PROGRESS: {state['current_status']}")
        if status == StepStatus.IN_PROGRESS:
            print(f"   ⏱️  Started at {progress_info[step_id]['start_time']}")
        elif status == StepStatus.COMPLETED:
            duration = _calculate_duration(progress_info[step_id]["start_time"], progress_info[step_id]["end_time"])
            print(f"   ✅ Completed in {duration}")
            if files_modified:
                print(f"   📝 Modified files: {', '.join(files_modified)}")
        elif status == StepStatus.FAILED:
            print(f"   ❌ Failed: {errors}")
    
    def analyze_error_pattern(errors: str) -> Dict[str, Any]:
        """Analyze error patterns to provide better context to fixer"""
        error_lower = errors.lower()
        analysis = {
            "error_type": "unknown",
            "severity": "medium", 
            "suggested_actions": [],
            "root_cause_hints": [],
            "extracted_info": {}
        }
        
        # Multiple solution files
        if "specify which project or solution file" in error_lower:
            analysis["error_type"] = "multiple_solution_files"
            analysis["severity"] = "high"
            analysis["suggested_actions"] = [
                "Remove duplicate .sln files",
                "Specify exact solution file in dotnet commands", 
                "Clean up workspace to have only one solution"
            ]
            analysis["root_cause_hints"] = [
                "Multiple .sln files detected in workspace",
                "MSBuild cannot determine which solution to use"
            ]
        
        # CS0234: Missing namespace (project reference issue)
        elif "error cs0234:" in error_lower or "does not exist in the namespace" in error_lower:
            analysis["error_type"] = "missing_namespace_reference"
            analysis["severity"] = "high"
            
            # Extract namespace info from error message
            import re
            namespace_match = re.search(r"namespace name ['\"](\w+)['\"] does not exist in the namespace ['\"]([^'\"]+)['\"]", errors, re.IGNORECASE)
            if namespace_match:
                missing_part = namespace_match.group(1)
                parent_namespace = namespace_match.group(2)
                analysis["extracted_info"]["missing_namespace_part"] = missing_part
                analysis["extracted_info"]["parent_namespace"] = parent_namespace
                analysis["extracted_info"]["full_namespace"] = f"{parent_namespace}.{missing_part}"
            
            # Extract project file from error
            project_match = re.search(r'\[([^\]]+\.csproj)\]', errors)
            if project_match:
                analysis["extracted_info"]["failing_project"] = project_match.group(1)
            
            analysis["suggested_actions"] = [
                "Add missing project reference in .csproj file using <ProjectReference>",
                "Create the missing namespace/project structure",
                "Verify the referenced project exists in the solution",
                "Check if the namespace spelling is correct"
            ]
            analysis["root_cause_hints"] = [
                "A namespace is referenced but not accessible (missing project reference)",
                "The .csproj file likely needs a <ProjectReference> to another project",
                "This is typically solved by adding inter-project dependencies"
            ]
        
        # CS1729: Constructor argument mismatch
        elif "error cs1729:" in error_lower or "does not contain a constructor that takes" in error_lower:
            analysis["error_type"] = "constructor_mismatch"
            analysis["severity"] = "high"
            
            # Extract class name and argument count
            import re
            constructor_match = re.search(r"['\"]([^'\"]+)['\"] does not contain a constructor that takes (\d+) arguments?", errors, re.IGNORECASE)
            if constructor_match:
                analysis["extracted_info"]["class_name"] = constructor_match.group(1)
                analysis["extracted_info"]["attempted_args"] = constructor_match.group(2)
            
            # Extract source file where the call is made
            file_match = re.search(r'([^\s]+\.cs)\(\d+,\d+\):', errors)
            if file_match:
                analysis["extracted_info"]["calling_file"] = file_match.group(1)
            
            analysis["suggested_actions"] = [
                "Check the actual constructor signature in the class definition",
                "Either add a constructor with the required number of parameters",
                "Or fix the calling code to use the correct number of arguments",
                "READ the class file to see what constructors exist"
            ]
            analysis["root_cause_hints"] = [
                "The code is trying to call a constructor that doesn't exist",
                "This is a mismatch between constructor definition and usage",
                "You must either create the constructor OR fix the calling code"
            ]
        
        # CS0246: Type or namespace not found (using directive or reference issue)
        elif "error cs0246:" in error_lower or "type or namespace name" in error_lower and "could not be found" in error_lower:
            analysis["error_type"] = "missing_type_reference"
            analysis["severity"] = "high"
            
            # Extract type name
            import re
            type_match = re.search(r"type or namespace name ['\"](\w+)['\"] could not be found", errors, re.IGNORECASE)
            if type_match:
                analysis["extracted_info"]["missing_type"] = type_match.group(1)
            
            # Extract project file
            project_match = re.search(r'\[([^\]]+\.csproj)\]', errors)
            if project_match:
                analysis["extracted_info"]["failing_project"] = project_match.group(1)
            
            # Extract source file
            file_match = re.search(r'([^\s]+\.cs)\(\d+,\d+\):', errors)
            if file_match:
                analysis["extracted_info"]["source_file"] = file_match.group(1)
            
            analysis["suggested_actions"] = [
                "Add missing 'using' directive at the top of the source file",
                "Add project reference if type is in another project",
                "Create the missing type/class if it doesn't exist",
                "Add NuGet package if type is from external library",
                "Check for typos in type name"
            ]
            analysis["root_cause_hints"] = [
                "A type is used but cannot be resolved",
                "Either missing 'using' statement or missing project/package reference",
                "Common for base classes, interfaces, or shared types"
            ]
            
        # Generic compilation errors (fallback)
        elif "error cs" in error_lower or "compilation failed" in error_lower:
            analysis["error_type"] = "compilation_error"
            analysis["severity"] = "high"
            analysis["suggested_actions"] = [
                "Fix syntax errors in source code",
                "Add missing using statements",
                "Resolve type mismatches"
            ]
            
        # Missing dependencies
        elif "could not load file or assembly" in error_lower or "package not found" in error_lower:
            analysis["error_type"] = "missing_dependency"
            analysis["severity"] = "medium"
            analysis["suggested_actions"] = [
                "Add missing NuGet packages",
                "Update project references",
                "Restore packages with dotnet restore"
            ]
            
        return analysis
    
    def record_fix_attempt(state: CoderState, step_id: str, error_summary: str, 
                          files_modified: List[str], outcome: str) -> None:
        """Record a fix attempt for learning"""
        fix_attempt = {
            "timestamp": datetime.now().isoformat(),
            "step_id": step_id,
            "error_summary": error_summary[:200],  # Truncate for storage
            "files_modified": files_modified,
            "outcome": outcome
        }
        
        # Add to global memory
        global_memory = state.get("global_fix_memory", [])
        global_memory.append(fix_attempt)
        state["global_fix_memory"] = global_memory[-10:]  # Keep last 10 attempts
        
        # Add to step-specific memory
        progress_info = state.get("progress_info", {})
        if step_id in progress_info:
            progress_info[step_id]["fix_history"].append(fix_attempt)
            progress_info[step_id]["fix_attempts"] = len(progress_info[step_id]["fix_history"])

    def init_node(_: CoderState) -> CoderState:
        # Build agent task queue ordered by "order"
        task_queue: List[TaskItem] = []
        if tasks and tasks.tasks:
            task_queue = sorted(
                [t for t in tasks.tasks if t.owner == "agent"],
                key=lambda t: t.order,
            )

        start_time = datetime.now().isoformat()
        total_steps = len(plan.steps)
        
        print(f"\n🚀 INITIALIZING CODER AGENT")
        print(f"   📋 Plan: {plan.objective}")
        print(f"   🎯 Framework: {plan.target_framework}")
        print(f"   📊 Total steps: {total_steps}")
        print(f"   📝 Tasks to process: {len(task_queue)}")
        print(f"   🕐 Started: {start_time}")
        
        state = {
            "plan": plan,
            "tasks": tasks,
            "task_queue": task_queue,
            "task_index": 0,
            "step_queue": [],
            "step_index": 0,
            "executed_steps": [],
            "workspace_tree": workspace.list_tree(),
            "command_logs": [],
            "last_errors": "",
            "current_status": "Initializing...",
            "progress_info": {},
            "decision_log": [],
            "total_steps": total_steps,
            "completed_steps": 0,
            "start_time": start_time,
            "special_treatments": []
        }
        
        # Initialize all steps as pending
        for step in plan.steps:
            update_progress(state, step.id, StepStatus.PENDING)
        
        # Initialize retry strategy configuration
        state["same_error_threshold"] = same_error_threshold
        state["max_attempts_before_human"] = max_attempts_before_human
        state["global_fix_memory"] = []
            
        return state

    def build_step_queue_from_tasks(state: CoderState) -> CoderState:
        """
        Expand tasks -> step ids (queue). Uses heuristic first, LLM mapping if needed.
        """
        print(f"\n📊 BUILDING EXECUTION QUEUE")
        
        if not state["task_queue"]:
            # If no tasks.json provided, run all plan steps in order
            step_queue = [s.id for s in plan.steps]
            log_decision(state, DecisionType.TASK_MAPPING, 
                        "No tasks provided", 
                        f"Execute all {len(step_queue)} plan steps in order",
                        "Default behavior when no task mapping is available")
            print(f"   ℹ️  No tasks provided - executing all {len(step_queue)} steps")
            return {
                "step_queue": step_queue,
                "step_index": 0,
            }

        expanded: List[str] = []
        executed: Set[str] = set()
        mapping_decisions = []

        for task in state["task_queue"]:
            print(f"   🔍 Mapping task: {task.title}")
            
            # heuristic mapping
            step_ids = _heuristic_map_task_to_steps(task, plan)

            # if none, ask the mapper model
            if not step_ids:
                print(f"     🤖 Using LLM for task mapping")
                prompt = USER_TASK_MAPPER_TEMPLATE.format(
                    task_title=task.title,
                    task_detail=task.detail,
                    steps_list=_steps_list_text(plan),
                )
                msg = llm.invoke([SystemMessage(content=SYSTEM_TASK_MAPPER), HumanMessage(content=prompt)])
                mapping = parse_as(TaskToStepsMapping, msg.content)
                step_ids = [sid for sid in mapping.step_ids if sid in step_by_id]
                
                log_decision(state, DecisionType.TASK_MAPPING,
                           f"Task: {task.title}",
                           f"LLM mapped to steps: {step_ids}",
                           "Heuristic mapping failed, used LLM for task-to-step mapping",
                           "SPECIAL: LLM-based task mapping")
                mapping_decisions.append(f"LLM mapped '{task.title}' -> {step_ids}")
            else:
                print(f"     ✅ Heuristic mapping found: {step_ids}")
                log_decision(state, DecisionType.TASK_MAPPING,
                           f"Task: {task.title}",
                           f"Heuristic mapped to steps: {step_ids}",
                           "Found keyword/ID matches in task title/detail")
                mapping_decisions.append(f"Heuristic mapped '{task.title}' -> {step_ids}")

            for sid in step_ids:
                if sid not in executed:
                    expanded.append(sid)
                    executed.add(sid)

        # fallback: if mapping produced nothing, run all steps
        if not expanded:
            expanded = [s.id for s in plan.steps]
            log_decision(state, DecisionType.FALLBACK_USED,
                        "Task mapping produced no steps",
                        f"Execute all {len(expanded)} plan steps",
                        "Safety fallback when task mapping fails completely",
                        "SPECIAL: Fallback to all steps")
            print(f"   ⚠️  Fallback: No steps mapped, executing all {len(expanded)} steps")
        else:
            print(f"   ✅ Successfully mapped to {len(expanded)} steps")
            for decision in mapping_decisions:
                print(f"     • {decision}")

        return {"step_queue": expanded, "step_index": 0}

    def run_commands_node(state: CoderState) -> CoderState:
        sid = state["step_queue"][state["step_index"]]
        step = step_by_id[sid]
        logs = list(state.get("command_logs", []))
        
        update_progress(state, sid, StepStatus.IN_PROGRESS)
        print(f"\n🔧 RUNNING COMMANDS for {sid}: {step.title}")
        
        commands_run = []
        for i, cmd in enumerate(step.commands_to_run, 1):
            print(f"   [{i}/{len(step.commands_to_run)}] $ {cmd}")
            out = runner.run(cmd)
            logs.append(f"$ {cmd}\n{out}\n")
            commands_run.append(cmd)
            
            # Check for command errors
            if "error" in out.lower() or "failed" in out.lower():
                print(f"   ⚠️  Command may have issues: {cmd}")
                log_decision(state, DecisionType.STEP_EXECUTION,
                           f"Command execution in {sid}",
                           f"Continuing despite potential error in: {cmd}",
                           "Command output contains 'error' or 'failed' but proceeding")
        
        update_progress(state, sid, StepStatus.IN_PROGRESS, commands_run=commands_run)
        print(f"   ✅ Completed {len(commands_run)} commands")

        return {"command_logs": logs, "workspace_tree": workspace.list_tree()}

    def codegen_node(state: CoderState) -> CoderState:
        sid = state["step_queue"][state["step_index"]]
        step = step_by_id[sid]

        prompt = USER_CODER_TEMPLATE.format(
            step_id=step.id,
            step_title=step.title,
            objective=plan.objective,
            target_framework=plan.target_framework,
            architecture=plan.architecture or "",
            constraints="\n- " + "\n- ".join(plan.constraints) if plan.constraints else "(none)",
            files="\n- " + "\n- ".join(step.files_to_create_or_modify) if step.files_to_create_or_modify else "(none)",
            repo_tree_hint="\n- " + "\n- ".join(state.get("workspace_tree", [])[:150]) if state.get("workspace_tree") else "(empty)",
            build_errors=state.get("last_errors") or "(none)",
        )

        msg = llm.invoke([SystemMessage(content=SYSTEM_CODER), HumanMessage(content=prompt)])
        resp = parse_as(CodeGenResponse, msg.content)

        # STRICT MODE: only allow writing files listed in the step
        allowed = set(step.files_to_create_or_modify or [])
        print(f"\n📝 CODE GENERATION for {sid}: {step.title}")
        print(f"   📋 Allowed files: {sorted(allowed) if allowed else 'NONE SPECIFIED'}")
        
        if not allowed:
            # If planner didn't specify files, allow nothing (strongest), or allow model files.
            # Here we choose strongest: allow nothing and force planner correctness.
            error_msg = f"Step {step.id} has no files_to_create_or_modify. Refusing to write any files. Fix the plan."
            update_progress(state, sid, StepStatus.FAILED, errors=error_msg)
            
            log_decision(state, DecisionType.FILE_RESTRICTION,
                        f"Step {step.id} file restriction",
                        "BLOCKING: Refusing code generation",
                        "Step has no files_to_create_or_modify specified - enforcing strict mode",
                        "SPECIAL: Strict file restriction enforcement")
            
            raise ValueError(error_msg)
        
        log_decision(state, DecisionType.FILE_RESTRICTION,
                    f"Step {step.id} file validation",
                    f"Allowing writes to {len(allowed)} specified files",
                    f"Step properly specifies files to modify: {sorted(allowed)}")

        files_modified = []
        for rel_path, content in resp.files.items():
            if rel_path not in allowed:
                error_msg = f"Model attempted to write non-allowed file: {rel_path}\nAllowed for step {step.id}: {sorted(allowed)}"
                update_progress(state, sid, StepStatus.FAILED, errors=error_msg)
                
                log_decision(state, DecisionType.FILE_RESTRICTION,
                            f"Unauthorized file write attempt in {step.id}",
                            f"BLOCKING: Prevented write to {rel_path}",
                            f"File not in allowed list: {sorted(allowed)}",
                            "SPECIAL: Blocked unauthorized file write")
                
                raise ValueError(error_msg)
                
            workspace.write_text(rel_path, content)
            files_modified.append(rel_path)
            print(f"   ✍️  Wrote: {rel_path} ({len(content)} chars)")
        
        update_progress(state, sid, StepStatus.IN_PROGRESS, files_modified=files_modified)
        print(f"   ✅ Generated code for {len(files_modified)} files")

        return {"workspace_tree": workspace.list_tree(), "last_errors": ""}

    def verify_node(state: CoderState) -> CoderState:
        sid = state["step_queue"][state["step_index"]]
        print(f"\n🔍 VERIFYING {sid}")
        
        print(f"   🔨 Running dotnet build...")
        build_log = runner.run("dotnet build")
        
        print(f"   🧪 Running dotnet test...")
        test_log = runner.run("dotnet test")

        combined = (build_log + "\n" + test_log).lower()
        errors = ""
        
        if "error" in combined or "failed" in combined:
            errors = (build_log + "\n\n" + test_log).strip()
            print(f"   ❌ Verification failed - errors detected")
            update_progress(state, sid, StepStatus.FAILED, errors=errors)
            
            log_decision(state, DecisionType.ERROR_FIXING,
                        f"Verification failed for {sid}",
                        "ROUTING: Sending to fixer node",
                        "Build/test logs contain errors or failures",
                        "SPECIAL: Automatic error detection and routing to fixer")
        else:
            print(f"   ✅ Verification successful")
            update_progress(state, sid, StepStatus.COMPLETED)
            
            log_decision(state, DecisionType.STEP_EXECUTION,
                        f"Step {sid} verification",
                        "SUCCESS: Step completed successfully",
                        "Build and test passed without errors")

        return {"build_log": build_log, "test_log": test_log, "last_errors": errors}

    def fixer_node(state: CoderState) -> CoderState:
        sid = state["step_queue"][state["step_index"]]
        progress_info = state.get("progress_info", {})
        
        # Get current fix tracking data
        current_attempts = progress_info.get(sid, {}).get("fix_attempts", 0)
        error_hashes = progress_info.get(sid, {}).get("error_hashes", [])
        human_acknowledged = progress_info.get(sid, {}).get("human_acknowledged", False)
        
        # Compute current error hash
        current_errors = state.get("last_errors", "")
        error_hash = _compute_error_hash(current_errors)
        
        # Update error hash history
        error_hashes.append(error_hash)
        progress_info[sid]["error_hashes"] = error_hashes
        
        # Check for 5 consecutive same errors → FAIL FAST
        same_error_threshold = state.get("same_error_threshold", 5)
        if _is_same_error(error_hashes, error_hash, same_error_threshold):
            error_msg = f"CRITICAL FAILURE: Same error repeated {same_error_threshold} times consecutively for step {sid}."
            print(f"\n🛑 REPEATED ERROR DETECTED for {sid}")
            print(f"   ❌ {error_msg}")
            print(f"   🔄 Error signature: {error_hash}")
            print(f"   ⛔ STOPPING EXECUTION - Same error keeps occurring")
            
            log_decision(state, DecisionType.ERROR_FIXING,
                        f"Repeated error detected for {sid}",
                        "FAILING: Stopping execution - same error {same_error_threshold} times",
                        f"Error hash {error_hash} appeared {same_error_threshold} times consecutively",
                        f"SPECIAL: CRITICAL FAILURE - repeated identical error")
            
            # Mark as FAILED and stop the entire process
            update_progress(state, sid, StepStatus.FAILED, errors=error_msg)
            
            # Raise an exception to stop the workflow
            raise RuntimeError(
                f"Step '{sid}' failed: Same error repeated {same_error_threshold} times. "
                f"Error signature: {error_hash}. "
                f"Last error: {current_errors[:500]}"
            )
        
        # Check for 20 total attempts → ASK FOR HUMAN ACKNOWLEDGEMENT
        max_attempts_before_human = state.get("max_attempts_before_human", 20)
        if current_attempts >= max_attempts_before_human and not human_acknowledged:
            print(f"\n⚠️  HUMAN INTERVENTION REQUIRED for {sid}")
            print(f"   🔢 Total attempts: {current_attempts}/{max_attempts_before_human}")
            print(f"   📊 Unique errors encountered: {len(set(error_hashes))}")
            print(f"   ⏸️  Processing paused - waiting for human acknowledgement")
            print(f"\n{'='*80}")
            print(f"STEP: {sid}")
            print(f"ATTEMPTS: {current_attempts} attempts made")
            print(f"CURRENT ERROR:")
            print(current_errors[:1000])
            print(f"{'='*80}\n")
            
            # Ask for human input
            response = input("Do you want to continue fixing this step? (yes/no/skip): ").strip().lower()
            
            if response == 'yes' or response == 'y':
                print(f"✅ Human acknowledged - resetting counter and continuing...\n")
                # Reset counter but keep error history for learning
                progress_info[sid]["fix_attempts"] = 0
                progress_info[sid]["human_acknowledged"] = True
                # Keep error_hashes for pattern detection
                
                log_decision(state, DecisionType.ERROR_FIXING,
                            f"Human intervention for {sid}",
                            "CONTINUING: Human acknowledged to continue fixing",
                            f"Counter reset from {current_attempts} to 0",
                            f"SPECIAL: Human intervention - counter reset")
                
            elif response == 'skip':
                print(f"⏭️  Skipping this step as requested by human...\n")
                update_progress(state, sid, StepStatus.SKIPPED, 
                              errors=f"Skipped by human after {current_attempts} attempts")
                
                # Mark step as executed and move on
                executed = list(state.get("executed_steps", []))
                if sid not in executed:
                    executed.append(sid)
                state["executed_steps"] = executed
                
                return {"workspace_tree": workspace.list_tree(), "last_errors": ""}
                
            else:  # no or anything else
                error_msg = f"STOPPED BY USER: Human declined to continue after {current_attempts} attempts"
                print(f"🛑 {error_msg}\n")
                
                update_progress(state, sid, StepStatus.FAILED, errors=error_msg)
                
                raise RuntimeError(
                    f"Step '{sid}' stopped by user after {current_attempts} fix attempts. "
                    f"Last error: {current_errors[:500]}"
                )
        
        # Display attempt count (adjusted if acknowledged)
        attempt_display = current_attempts + 1
        max_display = max_attempts_before_human if not human_acknowledged else f"∞ (human acknowledged)"
        print(f"\n🔧 FIXING ERRORS for {sid} (attempt {attempt_display}/{max_display})")
        print(f"   🔑 Error hash: {error_hash}")
        
        # Analyze the error pattern
        current_errors = state.get("last_errors", "")
        error_analysis = analyze_error_pattern(current_errors)
        
        print(f"   🔍 Error type: {error_analysis['error_type']} (severity: {error_analysis['severity']})")
        for hint in error_analysis["root_cause_hints"]:
            print(f"   💡 {hint}")
        
        # Print extracted information if available
        if error_analysis.get("extracted_info"):
            print(f"   📊 Extracted details:")
            for key, value in error_analysis["extracted_info"].items():
                print(f"      • {key}: {value}")
        
        # Build enhanced context with memory
        fix_history = progress_info.get(sid, {}).get("fix_history", [])
        global_memory = state.get("global_fix_memory", [])
        
        memory_context = ""
        if fix_history:
            memory_context += "\n\nPREVIOUS FIX ATTEMPTS FOR THIS STEP:\n"
            for i, attempt in enumerate(fix_history, 1):
                memory_context += f"Attempt {i}: Modified {attempt['files_modified']}, Result: {attempt['outcome']}\n"
                memory_context += f"  Error was: {attempt['error_summary']}\n"
        
        if global_memory:
            memory_context += "\n\nRECENT GLOBAL FIX PATTERNS:\n"
            for attempt in global_memory[-3:]:  # Last 3 global attempts
                if attempt['step_id'] != sid:  # Don't repeat same step
                    memory_context += f"Step {attempt['step_id']}: {attempt['error_summary'][:100]} -> {attempt['outcome']}\n"
        
        suggested_actions = "\n".join([f"- {action}" for action in error_analysis["suggested_actions"]])
        
        # Build extracted info context
        extracted_context = ""
        if error_analysis.get("extracted_info"):
            extracted_context = "\n\nEXTRACTED ERROR DETAILS:\n"
            for key, value in error_analysis["extracted_info"].items():
                extracted_context += f"- {key}: {value}\n"
        
        log_decision(state, DecisionType.ERROR_FIXING,
                    f"Attempting fix #{current_attempts + 1} for {sid}",
                    f"FIXING: Using enhanced context with {len(fix_history)} previous attempts",
                    f"Error type: {error_analysis['error_type']}, Severity: {error_analysis['severity']}",
                    f"SPECIAL: Enhanced fixer with memory and error analysis")
        
        # Read relevant source files to provide context
        files_content = ""
        if error_analysis.get("extracted_info"):
            extracted = error_analysis["extracted_info"]
            
            # For constructor errors, read the class definition
            if error_analysis["error_type"] == "constructor_mismatch" and "class_name" in extracted:
                # Try to find the file containing the class
                class_name = extracted["class_name"]
                workspace_tree = state.get('workspace_tree', [])
                for file_path in workspace_tree:
                    if file_path.endswith(f"{class_name}.cs") or file_path.endswith(f"/{class_name}.cs"):
                        try:
                            content = workspace.read_text(file_path)
                            files_content += f"\n\n========== CURRENT CONTENT OF {file_path} ==========\n{content}\n" + "="*60
                            break
                        except:
                            pass
            
            # For missing namespace errors, read the .csproj file and search for target
            if error_analysis["error_type"] == "missing_namespace_reference":
                # Read the failing .csproj file to see current references
                if "failing_project" in extracted:
                    try:
                        csproj_content = workspace.read_text(extracted["failing_project"])
                        files_content += f"\n\n========== FAILING PROJECT FILE {extracted['failing_project']} ==========\n{csproj_content}\n" + "="*60
                    except:
                        pass
                
                # Search workspace for the target namespace
                if "full_namespace" in extracted or "parent_namespace" in extracted:
                    search_namespace = extracted.get("full_namespace") or extracted.get("parent_namespace")
                    workspace_tree = state.get('workspace_tree', [])
                    
                    # Look for .cs files that might contain this namespace
                    namespace_files = []
                    for file_path in workspace_tree:
                        if file_path.endswith('.cs') and search_namespace.replace('.', '/') in file_path:
                            namespace_files.append(file_path)
                    
                    if namespace_files:
                        files_content += f"\n\n========== POTENTIAL NAMESPACE LOCATIONS ==========\n"
                        files_content += f"Found {len(namespace_files)} files matching namespace structure:\n"
                        for nf in namespace_files[:5]:  # Show first 5
                            files_content += f"  - {nf}\n"
                            try:
                                content = workspace.read_text(nf)
                                # Check if it actually has the namespace
                                if f"namespace {search_namespace}" in content:
                                    files_content += f"    ✓ Contains: namespace {search_namespace}\n"
                            except:
                                pass
                        files_content += "="*60
                    else:
                        files_content += f"\n\n========== NAMESPACE SEARCH RESULT ==========\n"
                        files_content += f"⚠️  No files found containing namespace '{search_namespace}'\n"
                        files_content += f"This namespace DOES NOT EXIST in the workspace yet!\n"
                        files_content += f"You must CREATE it before adding references.\n"
                        files_content += "="*60
            
            # For the calling/source file, also read it
            if "calling_file" in extracted or "source_file" in extracted:
                source_file = extracted.get("calling_file") or extracted.get("source_file")
                if source_file:
                    try:
                        # Try to read the source file
                        content = workspace.read_text(source_file)
                        files_content += f"\n\n========== SOURCE FILE {source_file} ==========\n{content}\n" + "="*60
                    except:
                        pass
        
        # Build specific instructions based on error type
        specific_instructions = ""
        if error_analysis['error_type'] == 'constructor_mismatch':
            specific_instructions = """
CRITICAL FIX FOR CONSTRUCTOR MISMATCH (CS1729):
You MUST read the actual class file content provided above and see what constructors exist.
Then you have TWO options:

OPTION A: Add a constructor to the class with the required parameters
  - Look at the calling code to see how many/what parameters are being passed
  - Add a constructor in the class that matches those parameters
  - Example: public MyClass(ParamType1 param1, ParamType2 param2) { ... }

OPTION B: Fix the calling code to use an existing constructor
  - Look at what constructors exist in the class
  - Change the calling code to pass the correct number/type of parameters

DO NOT just add using statements - this is a constructor signature mismatch!
READ THE FILE CONTENT ABOVE to understand what exists and what's needed.
"""
        elif error_analysis['error_type'] == 'missing_namespace_reference':
            specific_instructions = """
CRITICAL FIX FOR MISSING NAMESPACE (CS0234):

⚠️  IMPORTANT: Read the "NAMESPACE SEARCH RESULT" or "POTENTIAL NAMESPACE LOCATIONS" section above!

STEP 1: DETERMINE IF NAMESPACE EXISTS
  - Check the file contents provided above
  - Look for "✓ Contains: namespace X" messages
  - If you see "No files found" → Namespace DOESN'T EXIST
  - If you see matching files → Namespace EXISTS

STEP 2A: IF NAMESPACE EXISTS IN WORKSPACE:
  → Add ProjectReference to the .csproj file
  
  Example: If Claims.Api.Controllers exists in src/Claims.Api/Controllers/
  And test is in tests/Claims.Api.Tests/
  Add to Claims.Api.Tests.csproj:
  
  <ItemGroup>
    <ProjectReference Include="../../src/Claims.Api/Claims.Api.csproj" />
  </ItemGroup>
  
  PATH CALCULATION:
  - From tests/Claims.Api.Tests/ → go up 2 levels (../../)
  - Then down to src/Claims.Api/
  - Reference the .csproj file, NOT the folder

STEP 2B: IF NAMESPACE DOESN'T EXIST:
  → You MUST CREATE the entire namespace structure first!
  
  Example: For namespace Claims.Api.Controllers:
  1. Create folder: src/Claims.Api/Controllers/
  2. Create file: src/Claims.Api/Controllers/ClaimsController.cs
  3. Add proper content:
     namespace Claims.Api.Controllers
     {
         public class ClaimsController
         {
             // Implementation
         }
     }
  4. THEN add the ProjectReference (if needed)

STEP 3: DO NOT BLINDLY ADD USING STATEMENTS
  - Using statements don't fix CS0234
  - They only work AFTER the reference is added
  - Focus on ProjectReference first

STEP 4: VERIFY THE .csproj CONTENT
  - Read the current .csproj content provided above
  - Check if ProjectReference already exists
  - If it exists but still failing, the path might be wrong
  - Calculate the correct relative path

COMMON MISTAKES TO AVOID:
  ❌ Adding using statements without ProjectReference
  ❌ Wrong relative path in ProjectReference
  ❌ Referencing a namespace that doesn't exist
  ❌ Creating files without proper namespace declaration
  ❌ Referencing folders instead of .csproj files
"""
        elif error_analysis['error_type'] == 'missing_type_reference':
            specific_instructions = """
SPECIFIC FIX FOR MISSING TYPE:
1. **FIRST CHECK** if the type exists anywhere in workspace - if YES, add using directive
2. **IF TYPE DOESN'T EXIST**, you MUST CREATE it:
   - Create the missing .cs file with the proper namespace
   - Define the class/interface in that file
   - Place it in the correct folder based on namespace (e.g., Claims.Domain.Models → src/Claims/Claims.Domain/Models/)
3. If type should be in another project, add <ProjectReference> to .csproj
4. For base classes like DomainEvent, check if it should be in a Common/Shared project
5. Verify the namespace in the source file matches where the type is defined

CRITICAL: If the error says "type X could not be found" and X doesn't exist in workspace, CREATE IT!
"""
        elif error_analysis['error_type'] == 'multiple_solution_files':
            specific_instructions = """
SPECIFIC FIX FOR MULTIPLE SOLUTION FILES:
1. Remove duplicate .sln files, keeping only the main one
2. OR modify any dotnet commands to specify the exact solution file
"""
        
        # Get comprehensive workspace view for better understanding
        workspace_tree = state.get('workspace_tree', [])
        workspace_summary = f"""
WORKSPACE FILES (showing structure to help you understand what exists):
{chr(10).join(workspace_tree[:100])}
{"... (truncated)" if len(workspace_tree) > 100 else ""}

NOTE: If a type/namespace is missing from above list, you MUST CREATE it!
"""
        
        # Add file content if we read any
        if files_content:
            workspace_summary += f"\n{files_content}"
        
        enhanced_prompt = f"""ENHANCED ERROR FIXING WITH MEMORY:

CURRENT BUILD/TEST ERRORS:
{current_errors}

ERROR ANALYSIS:
- Type: {error_analysis['error_type']}
- Severity: {error_analysis['severity']}
- Root cause hints: {', '.join(error_analysis['root_cause_hints'])}
{extracted_context}
SUGGESTED ACTIONS:
{suggested_actions}
{specific_instructions}
{workspace_summary}
{memory_context}

IMPORTANT INSTRUCTIONS:
1. ANALYZE the root cause based on error type and previous attempts
2. AVOID repeating the same fixes that failed before
3. Use the EXTRACTED ERROR DETAILS to identify exactly what's missing
4. **CHECK WORKSPACE FILES ABOVE** - if a type doesn't exist, CREATE it with full content
5. For missing namespaces/types:
   a. If they exist in workspace, add using statement or project reference
   b. If they DON'T exist in workspace, CREATE THE MISSING FILES with proper content
6. Create complete, compilable code - don't create stub classes
7. If previous attempts modified certain files unsuccessfully, try a COMPLETELY different approach

Return JSON with updated file contents only for files you change. Include FULL file content, not partial.
"""
        
        msg = fixer_llm.invoke([SystemMessage(content=SYSTEM_FIXER), HumanMessage(content=enhanced_prompt)])
        resp = parse_as(CodeGenResponse, msg.content)

        # Apply fixes with tracking
        files_fixed = []
        for rel_path, content in resp.files.items():
            workspace.write_text(rel_path, content)
            files_fixed.append(rel_path)
            print(f"   🔧 Fixed: {rel_path}")
        
        # Record this fix attempt
        outcome = "attempted"  # Will be updated after verification
        record_fix_attempt(state, sid, current_errors[:200], files_fixed, outcome)
        
        if files_fixed:
            print(f"   ✅ Attempted fixes in {len(files_fixed)} files")
            log_decision(state, DecisionType.ERROR_FIXING,
                        f"Applied enhanced fix for {sid}",
                        f"Modified {len(files_fixed)} files with memory-guided approach",
                        f"Files modified: {files_fixed}, Error type: {error_analysis['error_type']}")
        else:
            print(f"   ⚠️  No files were modified by enhanced fixer")
            log_decision(state, DecisionType.ERROR_FIXING,
                        f"Enhanced fixer made no changes for {sid}",
                        "No file modifications made by enhanced fixer",
                        "Enhanced fixer LLM returned no file changes despite error analysis")

        return {"workspace_tree": workspace.list_tree()}

    def route_after_verify(state: CoderState) -> str:
        sid = state["step_queue"][state["step_index"]]
        progress_info = state.get("progress_info", {})
        
        if state.get("last_errors"):
            # Route to fixer - it will handle all retry logic including:
            # - Checking for 5 consecutive same errors
            # - Checking for 20 total attempts and asking for human input
            # - Resetting counter on acknowledgement
            current_attempts = progress_info.get(sid, {}).get("fix_attempts", 0)
            error_hashes = progress_info.get(sid, {}).get("error_hashes", [])
            unique_errors = len(set(error_hashes)) if error_hashes else 0
            
            print(f"\n🔀 ROUTING: {sid} -> fixer (errors detected)")
            print(f"   📊 Attempt #{current_attempts + 1}, {unique_errors} unique error(s) seen")
            return "fixer"

        # Success path - update fix attempt outcome if there was one
        if sid in progress_info and progress_info[sid]["fix_history"]:
            progress_info[sid]["fix_history"][-1]["outcome"] = "success"

        # mark step executed
        executed = list(state.get("executed_steps", []))
        if sid not in executed:
            executed.append(sid)

        # next step?
        next_index = state["step_index"] + 1
        if next_index >= len(state["step_queue"]):
            # Final completion
            total_time = _calculate_duration(state["start_time"], datetime.now().isoformat())
            completed = state.get("completed_steps", 0)
            total = state.get("total_steps", 0)
            failed_fixes = sum(1 for p in progress_info.values() if p["status"] == StepStatus.FAILED)
            
            print(f"\n🎉 EXECUTION COMPLETE!")
            print(f"   ⏱️  Total time: {total_time}")
            print(f"   📊 Steps completed: {completed}/{total}")
            print(f"   ❌ Steps failed: {failed_fixes}")
            print(f"   🔧 Total fix attempts: {len(state.get('global_fix_memory', []))}")
            print(f"   ⚠️  Special treatments: {len(state.get('special_treatments', []))}")
            print(f"   📋 Decisions logged: {len(state.get('decision_log', []))}")
            
            return END

        state["executed_steps"] = executed
        print(f"\n🔀 ROUTING: {sid} -> advance (success)")
        return "advance"

    def advance_node(state: CoderState) -> CoderState:
        new_index = state["step_index"] + 1
        if new_index < len(state["step_queue"]):
            next_step_id = state["step_queue"][new_index]
            next_step = step_by_id[next_step_id]
            print(f"\n➡️  ADVANCING to step {new_index + 1}/{len(state['step_queue'])}: {next_step_id}")
            print(f"   📝 Next: {next_step.title}")
        
        return {"step_index": new_index}

    g = StateGraph(CoderState)

    g.add_node("init", init_node)
    g.add_node("build_step_queue", build_step_queue_from_tasks)
    g.add_node("run_commands", run_commands_node)
    g.add_node("codegen", codegen_node)
    g.add_node("verify", verify_node)
    g.add_node("fixer", fixer_node)
    g.add_node("advance", advance_node)

    g.set_entry_point("init")
    g.add_edge("init", "build_step_queue")
    g.add_edge("build_step_queue", "run_commands")
    g.add_edge("run_commands", "codegen")
    g.add_edge("codegen", "verify")

    g.add_conditional_edges(
        "verify",
        route_after_verify,
        {"fixer": "fixer", "advance": "advance", END: END},
    )
    g.add_edge("fixer", "verify")
    g.add_edge("advance", "run_commands")

    def get_status_report(state: CoderState) -> str:
        """Generate a comprehensive status report"""
        report = []
        report.append("=" * 60)
        report.append("🤖 DOTNET CODER AGENT - STATUS REPORT")
        report.append("=" * 60)
        
        # Overall progress
        completed = state.get("completed_steps", 0)
        total = state.get("total_steps", 0)
        current_idx = state.get("step_index", 0)
        
        if state.get("start_time"):
            elapsed = _calculate_duration(state["start_time"], datetime.now().isoformat())
            report.append(f"⏱️  Runtime: {elapsed}")
        
        report.append(f"📊 Progress: {completed}/{total} steps completed ({completed/max(total,1)*100:.1f}%)")
        report.append(f"📍 Current: Step {current_idx + 1} of {len(state.get('step_queue', []))}")
        report.append(f"🎯 Status: {state.get('current_status', 'Unknown')}")
        
        # Step details
        progress_info = state.get("progress_info", {})
        if progress_info:
            report.append("\n📋 STEP DETAILS:")
            for step_id, info in progress_info.items():
                status_emoji = {
                    StepStatus.PENDING: "⏳",
                    StepStatus.IN_PROGRESS: "🔄", 
                    StepStatus.COMPLETED: "✅",
                    StepStatus.FAILED: "❌",
                    StepStatus.SKIPPED: "⏭️"
                }.get(info["status"], "❓")
                
                duration = ""
                if info.get("start_time") and info.get("end_time"):
                    duration = f" ({_calculate_duration(info['start_time'], info['end_time'])})"
                
                files_info = ""
                if info.get("files_modified"):
                    files_info = f" | 📝 {len(info['files_modified'])} files"
                
                commands_info = ""
                if info.get("commands_run"):
                    commands_info = f" | 🔧 {len(info['commands_run'])} commands"
                    
                report.append(f"  {status_emoji} {step_id}: {info['status'].value}{duration}{files_info}{commands_info}")
                
                if info.get("errors"):
                    report.append(f"     💥 Error: {info['errors'][:100]}...")
        
        # Decision log summary  
        decisions = state.get("decision_log", [])
        if decisions:
            report.append(f"\n🧠 DECISIONS MADE: {len(decisions)}")
            decision_counts = {}
            for decision in decisions:
                dt = decision["decision_type"].value
                decision_counts[dt] = decision_counts.get(dt, 0) + 1
            
            for decision_type, count in decision_counts.items():
                report.append(f"  • {decision_type.replace('_', ' ').title()}: {count}")
        
        # Special treatments
        special_treatments = state.get("special_treatments", [])
        if special_treatments:
            report.append(f"\n⚠️  SPECIAL TREATMENTS: {len(special_treatments)}")
            for treatment in special_treatments[-3:]:  # Show last 3
                report.append(f"  • {treatment}")
            if len(special_treatments) > 3:
                report.append(f"  • ... and {len(special_treatments) - 3} more")
        
        report.append("=" * 60)
        return "\n".join(report)
    
    def print_progress_summary(state: CoderState) -> None:
        """Print a quick progress summary"""
        print(get_status_report(state))
    
    # Attach utility functions to the compiled graph
    compiled_graph = g.compile()
    compiled_graph.get_status_report = lambda state: get_status_report(state)
    compiled_graph.print_progress_summary = lambda state: print_progress_summary(state)
    
    return compiled_graph