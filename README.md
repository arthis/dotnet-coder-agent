# dotnet-coder-agent (LangGraph + OpenAI)

This agent consumes specifications from a structured spec folder, runs the plan's dotnet commands,
generates/modifies the requested files, and verifies with dotnet build/test.

## Spec Folder Structure

The agent expects a spec folder following the pattern `spec-xx-name-of-the-feature`:

```
spec-01-user-management/
├── overview.md              # Optional: feature overview
├── requirements.md          # Optional: detailed requirements  
├── architecture.md          # Optional: architecture decisions
└── plan/                    # Required: contains implementation plan
    ├── plan.json           # Required: execution plan with steps
    └── tasks.json          # Optional: task-to-step mapping
```

## Setup (uv)

1) Configure env
```bash
cp .env.example .env
# set OPENAI_API_KEY
# Optional: set OPENAI_FIXER_MODEL for better error fixing
```

## Model Configuration

The agent supports using different models for code generation vs error fixing:

- **OPENAI_MODEL**: Used for initial code generation (default: `gpt-4.1-mini`)
- **OPENAI_FIXER_MODEL**: (Recommended) Use a more powerful model for fixing errors
- **SAME_ERROR_THRESHOLD**: Stop if same error repeats N times (default: `5`)
- **MAX_ATTEMPTS_BEFORE_HUMAN**: Ask for human help after N attempts (default: `20`)

### Intelligent Retry Strategy

The agent uses a two-tier retry system:

1. **Fail Fast**: Stops immediately if the same error occurs 5 times consecutively
2. **Human Intervention**: At 20 total attempts, pauses and asks:
   - **Continue** - Reset counter and keep trying
   - **Skip** - Skip this step, continue to next
   - **Stop** - Halt execution entirely

### Recommended Setup for Complex Projects

For projects with many inter-project dependencies (like the Claims example):

```bash
# .env
OPENAI_MODEL=gpt-4.1-mini              # Cost-effective for initial generation
OPENAI_FIXER_MODEL=gpt-4o              # More powerful for fixing complex errors
SAME_ERROR_THRESHOLD=5                  # Stop if stuck in a loop
MAX_ATTEMPTS_BEFORE_HUMAN=20           # Ask human after 20 attempts
```

**Why use a separate fixer model?**
- Fixing errors requires deeper architectural understanding
- Better models can create missing types/namespaces in one attempt
- More cost-effective than many retries with a weaker model
- `gpt-4o` or `claude-sonnet-4` can handle complex multi-file fixes better

**Retry Strategy Benefits:**
- No infinite loops - detects repeated errors automatically
- Human can override for truly complex issues
- Counter reset gives fresh start after human review
- Saves API costs by failing fast when stuck

## Enhanced Error Handling

The agent includes sophisticated error detection and fixing for common .NET compilation errors:

### CS0234: Missing Namespace Reference
**Problem:** `The type or namespace name 'X' does not exist in the namespace 'Y'`

**How Agent Fixes It:**
1. **Searches workspace** to check if the namespace actually exists
2. **If namespace exists:**
   - Reads the failing .csproj file to check current references
   - Adds `<ProjectReference>` with correct relative path
   - Example: `<ProjectReference Include="../../src/ProjectName/ProjectName.csproj" />`
3. **If namespace doesn't exist:**
   - Creates the missing namespace/folder structure
   - Creates missing classes with proper namespace declarations
   - Then adds project references if needed

**What makes it effective:**
- ✅ Reads actual .csproj files to see current state
- ✅ Searches workspace to verify namespace existence
- ✅ Calculates correct relative paths automatically
- ✅ Won't blindly add using statements without references
- ✅ Creates missing types when needed

### CS1729: Constructor Mismatch
**Problem:** `'ClassName' does not contain a constructor that takes N arguments`

**How Agent Fixes It:**
1. Reads the actual class file to see existing constructors
2. Reads the calling code to understand what parameters are being passed
3. Either adds the missing constructor OR fixes the calling code
4. Provides actual file content to the fixer for informed decisions

### CS0246: Missing Type Reference
**Problem:** `The type or namespace name 'X' could not be found`

**How Agent Fixes It:**
1. Searches workspace to check if type exists
2. If exists: adds proper using directive
3. If doesn't exist: creates the type with proper namespace
4. Adds project or NuGet references as needed

## Usage

```bash
python -m agent.main --spec path/to/spec-01-user-management --workspace ./workspace
```

### Arguments

- `--spec`: Path to the spec folder (e.g., `spec-01-user-management`)
- `--workspace`: Local folder where code is generated (default: `./workspace`)