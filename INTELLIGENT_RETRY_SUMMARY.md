# Intelligent Retry Strategy - Implementation Summary

## What Was Requested

Update the retry mechanism to:
1. **Fail fast** if the same error appears 5 times consecutively
2. **Continue up to 20 retries** for different errors
3. **Ask for human acknowledgement** at 20 attempts
4. **Reset counter** when human acknowledges, allowing continuation

## What Was Implemented

### Core Changes

#### 1. Error Similarity Detection (`agent/graph.py`)

**New Functions:**
- `_compute_error_hash(error_text)` - Normalizes and hashes errors to detect duplicates
- `_is_same_error(error_hashes, new_hash, threshold)` - Checks for N consecutive identical errors

**How it works:**
- Removes timestamps, line numbers, file paths from errors
- Keeps error codes (CS1729, etc.) and core messages
- Creates MD5 hash for comparison
- Tracks last N error hashes to detect patterns

#### 2. Enhanced Progress Tracking

**Updated `ProgressInfo` TypedDict:**
```python
error_hashes: List[str]          # Track recent error signatures
consecutive_same_errors: int      # Count consecutive identical errors
human_acknowledged: bool          # Whether human approved continuation
```

**Updated `CoderState` TypedDict:**
```python
same_error_threshold: int         # Configurable threshold (default: 5)
max_attempts_before_human: int    # Configurable limit (default: 20)
```

#### 3. Intelligent Fixer Logic (`fixer_node`)

**Flow:**
```
1. Compute error hash
2. Add to error_hashes list
3. Check: Same error 5 times?
   YES → FAIL FAST (raise RuntimeError)
   NO → Continue
4. Check: 20 total attempts reached?
   YES → Ask human (yes/no/skip)
   NO → Continue fixing
5. If human says yes → Reset counter to 0
6. If human says skip → Skip step, continue workflow
7. If human says no → Stop execution (raise RuntimeError)
```

**Example Code:**
```python
# Fail fast on repeated error
if _is_same_error(error_hashes, error_hash, same_error_threshold):
    raise RuntimeError(f"Same error repeated {same_error_threshold} times")

# Human intervention
if current_attempts >= max_attempts_before_human and not human_acknowledged:
    response = input("Continue? (yes/no/skip): ")
    if response == 'yes':
        progress_info[sid]["fix_attempts"] = 0  # RESET!
        progress_info[sid]["human_acknowledged"] = True
```

#### 4. Updated Routing (`route_after_verify`)

Simplified to just route to fixer when errors exist. All retry logic is now in `fixer_node`.

#### 5. Configuration (`agent/main.py`)

**New Environment Variables:**
```python
same_error_threshold = int(os.getenv("SAME_ERROR_THRESHOLD", "5"))
max_attempts_before_human = int(os.getenv("MAX_ATTEMPTS_BEFORE_HUMAN", "20"))
```

**Removed:**
- `MAX_FIX_ATTEMPTS` (replaced by the two-tier system)

### Files Modified

1. **agent/graph.py** (major changes)
   - Added error hash functions
   - Updated ProgressInfo and CoderState
   - Rewrote fixer_node with intelligent retry
   - Simplified route_after_verify
   - Updated state initialization

2. **agent/main.py**
   - Changed env var loading
   - Updated function call to make_coder_graph
   - Updated console output

3. **.env.example**
   - Replaced MAX_FIX_ATTEMPTS
   - Added SAME_ERROR_THRESHOLD
   - Added MAX_ATTEMPTS_BEFORE_HUMAN
   - Added documentation

4. **README.md**
   - Updated configuration section
   - Documented retry strategy
   - Added benefits explanation

5. **FAIL_FAST_IMPLEMENTATION.md**
   - Complete rewrite
   - Now documents intelligent retry strategy
   - Added scenarios and examples
   - Configuration guide

## Testing Performed

✅ Python import test passed
✅ No syntax errors
✅ Type definitions correct

## Usage Examples

### Scenario 1: Same Error Loops
```bash
# Start with defaults
uv run -m agent.main --spec ./specs/spec-01 --workspace ./ws

# Output when same error repeats:
🛑 REPEATED ERROR DETECTED for configure_di
   Error hash: a3f2c1b4d5e6 appeared 5 times
   ⛔ STOPPING EXECUTION
```

### Scenario 2: Complex Issue Needs Time
```bash
# After 20 attempts:
⚠️ HUMAN INTERVENTION REQUIRED
Do you want to continue? (yes/no/skip): yes

# Counter resets, continues with fresh attempts
✅ Human acknowledged - resetting counter
```

### Scenario 3: Custom Thresholds
```bash
# .env
SAME_ERROR_THRESHOLD=3       # More sensitive to loops
MAX_ATTEMPTS_BEFORE_HUMAN=30  # More patient for complex issues
```

## Benefits Delivered

✅ **No Infinite Loops** - Detects and stops repeated errors automatically
✅ **Human Control** - User decides when to continue, skip, or stop
✅ **Smart Progress** - Distinguishes between stuck (same error) vs. complex (different errors)
✅ **Cost Effective** - Fails fast to save API calls
✅ **Flexible** - Configurable thresholds via environment variables
✅ **Better UX** - Clear prompts and options for human intervention
✅ **Counter Reset** - Fresh start after human review

## Backward Compatibility

⚠️ **Breaking Changes:**
- `MAX_FIX_ATTEMPTS` environment variable no longer used
- Use `SAME_ERROR_THRESHOLD` and `MAX_ATTEMPTS_BEFORE_HUMAN` instead

**Migration:**
```bash
# Old .env
MAX_FIX_ATTEMPTS=5

# New .env
SAME_ERROR_THRESHOLD=5
MAX_ATTEMPTS_BEFORE_HUMAN=20
```

## Next Steps

To use the updated system:

1. Update your `.env` file:
```bash
cp .env.example .env
# Set SAME_ERROR_THRESHOLD and MAX_ATTEMPTS_BEFORE_HUMAN
```

2. Run the agent normally:
```bash
uv run -m agent.main --spec <spec-folder> --workspace <workspace>
```

3. When prompted for human intervention:
   - Type `yes` to reset and continue
   - Type `skip` to skip the failing step
   - Type `no` to stop execution

## Documentation

- [FAIL_FAST_IMPLEMENTATION.md](FAIL_FAST_IMPLEMENTATION.md) - Complete strategy documentation
- [README.md](README.md) - Updated usage guide
- [.env.example](.env.example) - Configuration template
