# Intelligent Retry Strategy

## Overview
The agent implements a **sophisticated retry strategy** with two fail-fast conditions and human intervention:

1. **Same Error 5 Times** → Stop immediately (fail fast)
2. **20 Total Attempts** → Ask for human acknowledgement
3. **Human Acknowledgement** → Reset counter and continue

This prevents infinite loops while allowing complex issues to be resolved with human guidance.

## Changes Made

### 1. Error Similarity Detection

Added functions to detect repeated identical errors in `agent/graph.py`:

```python
def _compute_error_hash(error_text: str) -> str:
    """Compute a hash of the error to detect repeated identical errors"""
    # Normalizes error text by removing timestamps, line numbers, paths
    # Keeps only error codes (CS1729, etc.) and core error messages
    # Returns MD5 hash for comparison

def _is_same_error(error_hashes: List[str], new_hash: str, threshold: int = 5) -> bool:
    """Check if the same error has occurred threshold times consecutively"""
```

**Benefits:**
- Detects when the fixer is stuck in a loop
- Ignores minor variations (line numbers, file paths)
- Focuses on actual error codes and messages

### 2. Enhanced Progress Tracking

Updated `ProgressInfo` with additional fields:

```python
error_hashes: List[str]  # Track recent error signatures
consecutive_same_errors: int  # Count consecutive identical errors
human_acknowledged: bool  # Whether human has acknowledged to continue
```

### 3. Fail-Fast Condition #1: Same Error 5 Times

When the same error occurs 5 times consecutively in `fixer_node()`:

```python
if _is_same_error(error_hashes, error_hash, same_error_threshold):
    error_msg = f"CRITICAL FAILURE: Same error repeated {same_error_threshold} times consecutively"
    # Mark as FAILED and raise RuntimeError to stop workflow
```

**Behavior:**
- Computes hash of each error
- Tracks last N error hashes
- If last 5 are identical → STOP IMMEDIATELY
- Prevents wasted attempts on unfixable errors

### 4. Human Intervention at 20 Attempts

When 20 total attempts are reached:

```python
if current_attempts >= max_attempts_before_human and not human_acknowledged:
    print("⚠️ HUMAN INTERVENTION REQUIRED")
    response = input("Do you want to continue fixing this step? (yes/no/skip): ")
```

**Options:**
1. **yes/y** - Reset counter to 0, continue with fresh attempts
2. **skip** - Skip this step, continue to next step
3. **no** (or anything else) - Stop execution entirely

**Benefits:**
- Allows human judgment on complex issues
- Prevents infinite loops
- Lets you inspect the problem before continuing
- Counter reset gives fresh start after human review

### 5. Updated Display

The fixer now shows:
```
🔧 FIXING ERRORS for step_name (attempt 15/20)
   🔑 Error hash: a3f2c1b4d5e6
```

After human acknowledgement:
```
🔧 FIXING ERRORS for step_name (attempt 3/∞ (human acknowledged))
```

## Impact

### Retry Flow

**Scenario 1: Same Error Repeats**
```
Attempt 1: Error hash abc123 → Try fix
Attempt 2: Error hash abc123 → Try different fix
Attempt 3: Error hash abc123 → Try another approach
Attempt 4: Error hash abc123 → Warning: same error
Attempt 5: Error hash abc123 → STOP! Same error 5 times

🛑 REPEATED ERROR DETECTED
   ❌ CRITICAL FAILURE: Same error repeated 5 times consecutively
   ⛔ STOPPING EXECUTION
```

**Scenario 2: Different Errors, Approaching Limit**
```
Attempt 1-19: Various errors, making progress
Attempt 20: Still has errors

⚠️ HUMAN INTERVENTION REQUIRED
   🔢 Total attempts: 20/20
   📊 Unique errors encountered: 8
   
Do you want to continue fixing this step? (yes/no/skip):
> yes

✅ Human acknowledged - resetting counter
Attempt 1 (post-reset): Fresh start with human guidance
```

**Scenario 3: Success Within Limits**
```
Attempt 1: Error hash abc123 → Fix A
Attempt 2: Error hash def456 → Fix B
Attempt 3: Error hash ghi789 → Fix C
Attempt 4: ✅ Success!
```

### Before vs After

#### Before (Old Simple Limit)
```
❌ Fixed number of retries (5)
❌ Continues even if same error loops
❌ No way to extend for complex issues
❌ Marks as SKIPPED, continues to next step
Result: Cascading failures, wasted API calls
```

#### After (Intelligent Strategy)
```
✅ Two-tier detection:
   - Same error 5 times → fail fast
   - 20 total attempts → ask human
✅ Detects stuck loops automatically
✅ Human can override for complex cases
✅ Stops execution on real failures
✅ Counter reset on acknowledgement
Result: Smart handling, no infinite loops, human control
```

## Error Messages

### When Same Error Repeats 5 Times

```
🛑 REPEATED ERROR DETECTED for step_name
   ❌ CRITICAL FAILURE: Same error repeated 5 times consecutively for step step_name.
   🔄 Error signature: a3f2c1b4d5e6
   ⛔ STOPPING EXECUTION - Same error keeps occurring

RuntimeError: Step 'step_name' failed: Same error repeated 5 times.
Error signature: a3f2c1b4d5e6.
Last error: /path/to/file.cs(24,28): error CS1729: ...
```

### When 20 Attempts Reached

```
⚠️  HUMAN INTERVENTION REQUIRED for step_name
   🔢 Total attempts: 20/20
   📊 Unique errors encountered: 8
   ⏸️  Processing paused - waiting for human acknowledgement

================================================================================
STEP: configure_dependency_injection
ATTEMPTS: 20 attempts made
CURRENT ERROR:
/workspace/Program.cs(15,22): error CS1729: 'ServiceCollection' does not 
contain a constructor that takes 0 arguments
================================================================================

Do you want to continue fixing this step? (yes/no/skip): _
```

### When Human Declines

```
🛑 STOPPED BY USER: Human declined to continue after 20 attempts

RuntimeError: Step 'step_name' stopped by user after 20 fix attempts.
Last error: [shows error]
```

## Configuration

Control retry behavior through environment variables in `.env`:

```bash
# Fail fast after N consecutive identical errors (default: 5)
SAME_ERROR_THRESHOLD=5

# Ask for human intervention after N total attempts (default: 20)
MAX_ATTEMPTS_BEFORE_HUMAN=20

# Use a more capable model for fixing (highly recommended)
OPENAI_FIXER_MODEL=gpt-4o
```

### Tuning Recommendations

**For simple projects:**
```bash
SAME_ERROR_THRESHOLD=3  # Fail faster
MAX_ATTEMPTS_BEFORE_HUMAN=10  # Less patience
```

**For complex projects:**
```bash
SAME_ERROR_THRESHOLD=5  # Standard detection
MAX_ATTEMPTS_BEFORE_HUMAN=30  # More attempts before asking
```

**For debugging/testing:**
```bash
SAME_ERROR_THRESHOLD=2  # Very sensitive
MAX_ATTEMPTS_BEFORE_HUMAN=5  # Quick human check
```

## Supported Error Patterns

The agent now detects and provides specific guidance for:

| Error Code | Type | Severity | Guidance |
|------------|------|----------|----------|
| CS0234 | Missing namespace reference | High | Add project references |
| CS0246 | Type or namespace not found | High | Add using directives or create type |
| **CS1729** | **Constructor mismatch** | **High** | **Read class file, add/fix constructor** |
| Multiple .sln | Multiple solution files | High | Remove duplicates |

## How to Handle Failures

### When Same Error Repeats (Fail Fast)

1. **Read the error** - shows the repeated error signature
2. **Check the error hash** - helps identify the exact issue
3. **Manually inspect** the problematic file
4. **Common causes:**
   - Fundamental logic error in the spec
   - Missing prerequisite (package, framework, etc.)
   - Incorrect approach that won't work
5. **Fix manually** or adjust the spec
6. **Re-run** the agent

### When Human Intervention Requested

**Option 1: Continue (yes)**
- Use when you believe the agent is making progress
- Good for complex multi-step fixes
- Counter resets to 0, fresh attempts begin
- Agent continues with error history for learning

**Option 2: Skip**
- Use when you want to defer this step
- Process continues to next step
- You can fix manually later
- Good for non-blocking issues

**Option 3: Stop (no)**
- Use when you need to fix the issue yourself first
- Stops entire execution
- Prevents wasted API calls
- Good for fundamental problems

### Decision Guide

```
Are different errors appearing?
└─ YES → Choose "yes" (continue), agent is making progress
└─ NO → Is it a minor issue you can fix manually?
    ├─ YES → Choose "skip", fix later
    └─ NO → Choose "no", fix fundamental issue first
```

## Benefits

### Intelligent Loop Detection
✅ Detects when agent is stuck (same error 5x)
✅ Fails fast instead of wasting attempts  
✅ Saves API costs and time
✅ Clear error signature for debugging

### Human-in-the-Loop
✅ Asks for guidance at 20 attempts
✅ Three clear options: continue/skip/stop
✅ Counter reset allows fresh start
✅ Maintains error history for learning

### No More Cascading Failures
✅ Stops on real failures
✅ No SKIPPED steps that break later steps
✅ Clear failure points
✅ Prevents wasted work on broken foundation

### Error Analysis
✅ Tracks error hashes and patterns
✅ Shows unique vs repeated errors
✅ Helps identify root causes
✅ Better prompts to fixer with file content

### Flexibility
✅ Configurable thresholds via env vars
✅ Can tune for project complexity
✅ Human override for edge cases
✅ Skip option for non-blocking issues

## Example Scenarios

### Scenario A: Stuck in Loop (Same Error)

**Before (Would Loop Forever):**
```
Attempt 1: Add using statement → Error CS1729 (hash: abc123)
Attempt 2: Add using statement → Error CS1729 (hash: abc123)
Attempt 3: Add using statement → Error CS1729 (hash: abc123)
Attempt 4: Add using statement → Error CS1729 (hash: abc123)
Attempt 5: Add using statement → Error CS1729 (hash: abc123)
Status: MAX_ATTEMPTS reached, SKIPPED
Next step: Fails because constructor still broken...
```

**Now (Intelligent Detection):**
```
Attempt 1: Add using → Error CS1729 (hash: abc123)
Attempt 2: Add reference → Error CS1729 (hash: abc123)
Attempt 3: Create class → Error CS1729 (hash: abc123)
Attempt 4: Different fix → Error CS1729 (hash: abc123)
Attempt 5: Another try → Error CS1729 (hash: abc123)

🛑 REPEATED ERROR DETECTED
   Same error hash 'abc123' appeared 5 times
   STOPPING EXECUTION

User sees: Constructor issue needs manual fix or spec update
```

### Scenario B: Complex Issue with Progress

```
Attempt 1-10: Various namespace errors → gradually fixed
Attempt 11-18: Type resolution issues → making progress
Attempt 19: Constructor mismatch → different error
Attempt 20: Still has constructor issue

⚠️ HUMAN INTERVENTION REQUIRED
   20 attempts made
   8 unique errors encountered

User input: "yes" (sees progress, wants to continue)
✅ Counter reset

Attempt 1 (post-reset): Fix constructor → Success!
```

### Scenario C: Quick Success

```
Attempt 1: Missing using → hash def456
Attempt 2: Add using → hash ghi789 (different error, progress!)
Attempt 3: Add reference → Fixed!

✅ Step completed in 3 attempts
```

### Scenario D: User Skips Non-Critical Step

```
Attempts 1-20: Optional feature keeps failing

⚠️ HUMAN INTERVENTION REQUIRED

User input: "skip"
⏭️ Skipped this step as requested
Continuing to next step...

✅ Core functionality works, can fix optional feature later
```

## Related Files

- `agent/graph.py` - Core routing and fix logic
- `agent/prompts.py` - Fixer system prompts with specific instructions
- `.env` - Configuration for MAX_FIX_ATTEMPTS and models
- `FIXER_LOOP_PREVENTION.md` - Documentation on the hybrid model approach

## See Also

- [Fixer Loop Prevention](FIXER_LOOP_PREVENTION.md) - Hybrid model approach
- [Enhancements](ENHANCEMENTS.md) - General improvements
- [README](README.md) - Complete usage guide
