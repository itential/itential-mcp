# Itential MCP Tools Reference

This document provides a comprehensive list of all tools available in the Itential MCP (Model Context Protocol) server, organized by category and including their associated tags for filtering.

## Tool Tags

The following tags are available for filtering tools based on their functionality:

- `adapters` - Adapter lifecycle management tools
- `agent_session_manager` - Agent session and token usage tools
- `applications` - Application lifecycle management tools  
- `automation_studio` - Command templates, projects, and template management tools
- `configuration_manager` - Configuration, compliance, device, and golden config management tools
- `gateway_manager` - Gateway, external service, and gateway configuration import/export tools
- `health` - Platform health and monitoring tools
- `integrations` - External system integration tools
- `inventory_manager` - Inventory management tools
- `lifecycle_manager` - Resource lifecycle and instance management tools
- `operations_manager` - Workflow and job management tools
- `work_center` - Manual task (work item) inspection tools and `complete_manual_task`
- `workflow_engine` - Workflow execution metrics and performance tools

## Tool Count Summary

- **Total Tools**: 79 MCP tools across 20 files in 13 tag groups (all enabled by default)
- **Largest Tags**: `configuration_manager` (16 tools), `automation_studio` (12 tools), `operations_manager` (9 tools)

## Adapters Management (`adapters.py`)
**Group Tags:** `adapters`

- **get_adapters** - Get all adapters configured on the Itential Platform instance
- **start_adapter** - Start an adapter on Itential Platform with timeout and state validation
- **stop_adapter** - Stop an adapter on Itential Platform with timeout and state validation. Asks for operator confirmation when `enable_elicitation` is on
- **restart_adapter** - Restart an adapter on Itential Platform with timeout and state validation. Asks for operator confirmation when `enable_elicitation` is on

## Agent Session Manager (`agent_session_manager.py`)
**Group Tags:** `agent_session_manager`

- **get_sessions** - List agent sessions from Itential Platform, newest first, with optional exact-match `agent_name` filtering (applied client-side because the platform has no server-side name filter, so it scans all sessions and is slower; `total`/`has_more` reflect the filtered set). Paged with `limit` (1-100, default 100; the platform caps page size at 100) and `skip` (default 0). Returns an object (`results`, `total`, `returned`, `limit`, `skip`, `has_more`); page with `skip` until `has_more` is false. Migration note: callers that read a bare list must now read `results`, and no longer receive every matching session in one call
- **describe_session** - Get detailed information about a specific agent session: its status, final `output`, the agent's reasoning events (`reasoning_events`, each with `event_id`, `sequence_number`, `timestamp`, `text` and `stop_reason`) and any manual tasks waiting on a human (`pending_manual_tasks`). By default only agent reasoning events that ended a turn (`end_turn`) are returned; pass `include_all_events=true` to return every agent reasoning event except pending-inference markers, including tool-call turns; each then also carries `duration_ms`, `input_tokens`, `output_tokens` and `tool_calls` (`tool_name`, `tool_type`, `summary`, `status`, `duration_ms`, `error_message`) for the tools called after that turn. Tool input and output are intentionally omitted (they can be large and sensitive). Status events are never returned. `output` is the text of the last `end_turn` reasoning event, or of the last non-empty reasoning text of any kind when the session has no `end_turn` event. Migration note: callers that read `messages` (0.13.0) must switch to `reasoning_events`
- **get_agent_token_usage** - Aggregate agent session token usage grouped by agent name
- **get_agent_session_token_usage** - List per-session token usage for a single agent, sorted chronologically
- **describe_session_token_usage** - Break down a single agent session's token usage per inference turn

## Applications Management (`applications.py`)
**Group Tags:** `applications`

- **get_applications** - Get all applications configured on the Itential Platform instance
- **start_application** - Start an application on Itential Platform with timeout and state validation
- **stop_application** - Stop an application on Itential Platform with timeout and state validation. Asks for operator confirmation when `enable_elicitation` is on
- **restart_application** - Restart an application on Itential Platform with timeout and state validation. Asks for operator confirmation when `enable_elicitation` is on

## Command Templates (`command_templates.py`)
**Group Tags:** `automation_studio`

- **get_command_templates** - Get all command templates from Itential Platform (global and project-scoped)
- **describe_command_template** - Get detailed information about a specific command template including commands and rules
- **create_command_template** - Create a new command template with specified name, commands, and validation rules
- **update_command_template** - Update an existing command template with new commands and validation rules
- **run_command_template** - Execute a command template against specified devices with rule evaluation and results
- **run_command** - Run a single command against multiple devices and get execution results

## Templates (`templates.py`)
**Group Tags:** `automation_studio`

- **get_templates** - Get all templates from Automation Studio with optional filtering by template type (textfsm, jinja2)
- **describe_template** - Get detailed information about a specific template from Automation Studio including name, type, group, command, template content, and sample data
- **create_template** - Create a new template in Automation Studio with specified name, type, group, and optional content including command, template text, and sample data
- **update_template** - Update an existing template in Automation Studio with new content including command, template text, and sample data

## Compliance Management (`compliance_plans.py` & `compliance_reports.py`)
**Group Tags:** `configuration_manager`

- **get_compliance_plans** - Get all compliance plans from Itential Platform with pagination support
- **run_compliance_plan** - Execute a compliance plan against network devices and return running instance
- **describe_compliance_report** - Retrieve detailed compliance report results including validation outcomes and rule violations
- **get_compliance_reports_by_batch** - Retrieve compliance reports produced by a specific compliance plan batch run

## Configuration Manager (`configuration_manager.py`)
**Group Tags:** `configuration_manager`

- **render_template** - Render a Jinja2 template with provided variables for configuration generation

## Device Groups (`device_groups.py`)
**Group Tags:** `configuration_manager`

- **get_device_groups** - Get all device groups from Itential Platform with device lists and descriptions
- **create_device_group** - Create a new device group on Itential Platform with optional device assignment and duplicate name validation
- **add_devices_to_group** - Add one or more devices to an existing device group with device list replacement
- **remove_devices_from_group** - Remove one or more devices from an existing device group with filtered device list reconstruction

## Devices Management (`devices.py`)
**Group Tags:** `configuration_manager`

- **get_devices** - Get all devices known to Itential Platform with pagination support
- **get_device_configuration** - Retrieve the current configuration from a network device
- **backup_device_configuration** - Create a backup of a device configuration with description and notes
- **apply_device_configuration** - Apply configuration commands to a network device through Itential Platform

## Gateway Manager (`gateway_manager.py`)
**Group Tags:** `gateway_manager`

- **get_services** - Get all services from Itential Platform Gateway Manager including metadata and schemas
- **get_gateways** - Get all gateways from Gateway Manager with connection status and cluster information
- **run_service** - Execute a service with optional input parameters and get execution results
- **export_gateway_configuration** - Export a gateway cluster's full DB configuration as a DSL document. Exports that contain secrets or user credentials require operator confirmation (clients that cannot show a confirmation prompt are refused); see [troubleshooting](troubleshooting.md#gateway-export-refused-client-does-not-support-elicitation)
- **import_gateway_configuration** - Import a DB configuration into a connected gateway cluster

## Golden Configuration (`golden_config.py`)
**Group Tags:** `configuration_manager`

- **get_golden_config_trees** - Get all Golden Configuration trees with device types and available versions
- **create_golden_config_tree** - Create a new Golden Configuration tree with device type and optional template
- **add_golden_config_node** - Add a new node to an existing Golden Configuration tree with version and path control

## Integrations (`integrations.py`)
**Group Tags:** `integrations`

- **get_integrations** - Get all integration instances from Itential Platform with optional model filtering
- **get_integration_models** - Get all integration models from Itential Platform with OpenAPI specifications
- **create_integration_model** - Create a new integration model from an OpenAPI specification with validation

## Inventory Manager (`inventory_manager.py`)
**Group Tags:** `inventory_manager`

- **get_inventories** - Get all inventories from Itential Platform
- **describe_inventory** - Get detailed information about a specific inventory
- **create_inventory** - Create a new inventory and optionally populate it with devices
- **add_nodes_to_inventory** - Add nodes in bulk to an existing inventory
- **delete_inventory** - Delete an inventory from Itential Platform. Asks for operator confirmation when `enable_elicitation` is on

## Lifecycle Manager (`lifecycle_manager.py`)
**Group Tags:** `lifecycle_manager`

- **get_resources** - Get all Lifecycle Manager resource models with descriptions
- **create_resource** - Create a new Lifecycle Manager resource model with JSON Schema validation
- **describe_resource** - Get detailed information about a resource model including available actions and schemas
- **get_instances** - Get all instances of a Lifecycle Manager resource with instance data and last actions
- **describe_instance** - Get detailed information about a specific resource instance
- **run_action** - Execute a lifecycle action on a resource instance with input parameters and job tracking
- **get_action_executions** - Get action execution history from Lifecycle Manager filtered by resource and instance

## Operations Manager (`operations_manager.py`)
**Group Tags:** `operations_manager`

- **get_workflows** - Get workflow automations that have an enabled API endpoint trigger, with schemas, route names, and execution history. Agent automations are not included; use `get_agents` or `get_automations` for those
- **get_agents** - Get all agent automations from Itential Platform
- **get_automations** - Get automations triggerable via `trigger_automation` (those with an enabled API endpoint trigger) from Operations Manager, including component type
- **trigger_automation** - General-purpose entry point to trigger any automation (workflow or agent) by route name; returns a job (monitor with `describe_job`) for workflows or a session (monitor with `describe_session`) for agents
- **start_workflow** - Thin, workflow-specific wrapper around `trigger_automation`, kept as a stable entry point
- **get_jobs** - Get all jobs from Itential Platform with optional workflow and project filtering
- **describe_job** - Get detailed information about a specific job including tasks, metrics, execution status, and any manual tasks waiting on a human (`pending_manual_tasks`)
- **expose_workflow** - Expose a workflow as an API endpoint with custom routing and input validation
- **expose_agent** - Expose an agent as an automation so it can be started via `trigger_automation`

> **Note:** `get_workflows` returns only workflow automations with an enabled
> endpoint trigger; workflows whose endpoint trigger is disabled, or that have
> none, are not returned. Agent automations appear under `get_agents`, and
> [`get_automations`](#operations-manager-operations_managerpy) lists the
> automations that have an enabled endpoint trigger, across all types
> (workflows, agents, and others), with their component type.

## Projects (`projects.py`)
**Group Tags:** `automation_studio`

- **get_projects** - Get all Automation Studio projects from Itential Platform with project metadata
- **describe_project** - Get detailed information about a specific project including all components and artifacts

## Platform Health (`health.py`)
**Group Tags:** `health`

- **get_health** - Get comprehensive health information including system status, resource utilization, and component status

## Work Center (`work_center.py`)
**Group Tags:** `work_center`

- **describe_manual_task** - Get the detail of a manual task (work item) waiting on a human: header, message, body, variables, button labels, view type and the owning job or session. Read-only. The platform runs all MCP operations as the MCP service account or OAuth client, with no per-user authorization.

- **complete_manual_task** - **DESTRUCTIVE.** Complete exactly one pending manual task with a finish state of `success` or `failure`. Irreversible and cannot be retried. Defaults to a preview (`confirm=False`) that changes nothing; the agent must ask the human before calling with `confirm=True`. `failure` is only valid when the task has a failure button. `success` is the task's main button, not necessarily "approve" (on `ViewData`/`ViewHTML` it just means continue), and `failure` is the second button; the agent must read the human's answer against the button labels from `describe_manual_task`, map it to `success` or `failure`, and never assume a default or decide for the human. Supports `ViewData`, `ViewHTML` and `InteractiveHTML` tasks only; form views must be completed in the Itential UI. **Identity caveat:** the completion is recorded against the MCP service account or OAuth client, not the person who asked, and there is no per-user authorization.

`complete_manual_task` is enabled by default. To disable it, add `complete_manual_task` to the exclude tags (for example `--exclude-tags experimental,beta,complete_manual_task`), or whitelist only the tools you want with `include_tags`.

Manual tasks are discovered through the `pending_manual_tasks` field of `describe_job` and `describe_session`.

## Workflow Engine Metrics (`workflow_engine.py`)
**Group Tags:** `workflow_engine`

- **get_job_metrics** - Get aggregate job metrics from the Workflow Engine for all workflows. Returns an object (`results`, `total`, `returned`, `limit`, `skip`, `has_more`) and returns at most 200 items by default; set `limit` (1-1000) and `skip` (default 0) to page, and continue with `skip` until `has_more` is false.
- **get_job_metrics_for_workflow** - Get job metrics for a specific workflow with completion counts and runtime data. Returns an object (`results`, `total`, `returned`, `limit`, `skip`, `has_more`) and returns at most 200 items by default; set `limit` (1-1000) and `skip` (default 0) to page, and continue with `skip` until `has_more` is false.
- **get_task_metrics** - Get all aggregate task metrics from the Workflow Engine across all workflows. Returns an object (`results`, `total`, `returned`, `limit`, `skip`, `has_more`) and returns at most 200 items by default; set `limit` (1-1000) and `skip` (default 0) to page, and continue with `skip` until `has_more` is false.
- **get_task_metrics_for_workflow** - Get task metrics for a specific workflow with task performance data. Returns an object (`results`, `total`, `returned`, `limit`, `skip`, `has_more`) and returns at most 200 items by default; set `limit` (1-1000) and `skip` (default 0) to page, and continue with `skip` until `has_more` is false.
- **get_task_metrics_for_app** - Get task metrics for a specific application across all workflows. Returns an object (`results`, `total`, `returned`, `limit`, `skip`, `has_more`) and returns at most 200 items by default; set `limit` (1-1000) and `skip` (default 0) to page, and continue with `skip` until `has_more` is false.
- **get_task_metrics_for_task** - Get metrics for a specific named task across all workflows. Returns an object (`results`, `total`, `returned`, `limit`, `skip`, `has_more`) and returns at most 200 items by default; set `limit` (1-1000) and `skip` (default 0) to page, and continue with `skip` until `has_more` is false.

## Quick Reference by Category

### System Management Tools
| Tag | Tools | Description |
|-----|--------|-------------|
| `health` | 1 tool | Platform health monitoring |

### Device & Network Management Tools  
| Tag | Tools | Description |
|-----|--------|-------------|
| `configuration_manager` | 16 tools | Devices, device groups, compliance, golden config, template rendering |

### Workflow & Automation Tools
| Tag | Tools | Description |
|-----|--------|-------------|
| `operations_manager` | 9 tools | Automation discovery, triggering, exposing, and job management |
| `work_center` | 2 tools | Manual task (work item) inspection and completion |
| `workflow_engine` | 6 tools | Workflow and task performance metrics |
| `automation_studio` | 12 tools | Command templates, projects, and template management |
| `agent_session_manager` | 5 tools | Agent sessions and token usage |

### Platform Management Tools
| Tag | Tools | Description |
|-----|--------|-------------|
| `adapters` | 4 tools | Adapter lifecycle management |
| `applications` | 4 tools | Application lifecycle management |
| `lifecycle_manager` | 7 tools | Resource lifecycle and instance management |
| `inventory_manager` | 5 tools | Inventory management |

### External Integration Tools
| Tag | Tools | Description |
|-----|--------|-------------|
| `gateway_manager` | 5 tools | Gateway, external service, and gateway configuration management |
| `integrations` | 3 tools | Integration model and instance management |

## Usage Examples

### Filter Tools by Role
```bash
# Network Engineers - Device management focus
itential-mcp --include-tags "configuration_manager"

# Platform Administrators - System health focus  
itential-mcp --include-tags "health,adapters,applications"

# Automation Developers - Workflow focus
itential-mcp --include-tags "operations_manager,workflow_engine,automation_studio"

# Platform Operators - Daily operations
itential-mcp --include-tags "operations_manager,configuration_manager"
```

### Exclude Beta/Experimental Tools
```bash
# Exclude experimental features
itential-mcp --exclude-tags "experimental,beta"
```

See also: [Guardrails](guardrails.md)
