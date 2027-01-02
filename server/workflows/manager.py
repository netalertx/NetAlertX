import json
import os
import re
import sqlite3
import threading
from const import fullConfFolder
from logger import mylog, Logger
from helper import get_setting_value
from models.device_instance import DeviceInstance
from utils.atomic_write import backup_existing_file, write_file_atomically, PublishedButNotSyncedError
from workflows.constants import VALID_DEVICE_COLUMNS, TOKEN_RE
from workflows.app_events import get_unprocessed, mark_processed, mark_processed_batch

from workflows.triggers import Trigger, VALID_OBJECT_TYPES
from workflows.conditions import ConditionGroup, VALID_OPERATORS, VALID_CONDITION_GROUP_LOGIC
from workflows.actions import DeleteObjectAction, RunPluginAction, UpdateFieldAction, interpolate_tokens

#: Action types execute_actions() (this file) recognizes below, and the
#: extra fields each one dereferences directly beyond "type" itself -
#: also the exhaustive list workflow_execution_shape_error() checks an
#: action against before ever installing its workflow, so the two can
#: never silently drift apart. A new action type added to
#: execute_actions()'s own dispatch below must be added here too.
VALID_ACTION_TYPES = frozenset(["run_plugin", "update_field", "delete_device"])
ACTION_REQUIRED_FIELDS = {
    "run_plugin": ("plugin", "params"),
    "update_field": ("field", "value"),
    "delete_device": (),
}


# Make sure log level is initialized correctly
Logger(get_setting_value("LOG_LEVEL"))

BATCH_WRITE_CHUNK_SIZE = 200  # bounds the replay blast radius on a mid-batch crash


class WorkflowImportError(Exception):
    """Raised by WorkflowManager.import_workflows() when the uploaded
    document fails validation - the caller (the REST route) decides how
    to surface this; neither workflows.json nor self.workflows is ever
    changed when this is raised."""


def _condition_group_shape_error(group):
    """Validate `group` against exactly what ConditionGroup.__init__()
    (workflows/conditions.py) dereferences when constructed directly
    from it - execute_workflow() passes every top-level entry in a
    workflow's "conditions" list straight to ConditionGroup(), and a
    nested group found inside another group's own "conditions" list
    takes this identical shape. Returns an error string, or None if
    `group` is safe to install.
    """
    if not isinstance(group, dict):
        return "each condition group must be an object"

    logic = group.get("logic", "AND")
    if not isinstance(logic, str):
        return "a condition group's 'logic' must be a string"
    if logic.upper() not in VALID_CONDITION_GROUP_LOGIC:
        return f"a condition group's 'logic' must be one of {sorted(VALID_CONDITION_GROUP_LOGIC)}"

    entries = group.get("conditions")
    if not isinstance(entries, list):
        return "a condition group must have a 'conditions' list"

    for entry in entries:
        error = _condition_entry_shape_error(entry)
        if error is not None:
            return error

    return None


def _condition_entry_shape_error(entry):
    """Validate one entry of a condition group's own "conditions" list -
    matches ConditionGroup.__init__()'s own `"field" in condition`
    branching exactly: a dict carrying "field" is a simple condition
    (Condition.__init__, needs "field"/"operator"/"value", "operator" a
    member of VALID_OPERATORS), anything else is a nested group,
    validated the same way as the top level
    (_condition_group_shape_error).

    "operator" is checked for isinstance(str) before the membership test
    below - `x not in some_frozenset` raises TypeError, not a clean
    False, for an unhashable x (a list or dict), which would otherwise
    crash the caller instead of producing a validation error. A "regex"
    operator's "value" is additionally required to be a string that
    re.compile() accepts - Condition.evaluate() passes it straight to
    re.match() with no validation of its own, and an invalid pattern
    (e.g. an unterminated character class) raises re.error the instant
    this condition is actually evaluated.
    """
    if not isinstance(entry, dict):
        return "each condition/condition group must be an object"

    if "field" in entry:
        operator = entry.get("operator")
        if not isinstance(operator, str) or operator not in VALID_OPERATORS:
            return f"a condition's 'operator' must be one of {sorted(VALID_OPERATORS)}"
        if "value" not in entry:
            return "a condition must have a 'value'"
        if operator == "regex":
            pattern = entry.get("value")
            if not isinstance(pattern, str):
                return "a 'regex' condition's 'value' must be a string"
            try:
                re.compile(pattern)
            except re.error as e:
                return f"a 'regex' condition's 'value' is not a valid pattern: {e}"
        return None

    return _condition_group_shape_error(entry)


def _action_shape_error(action):
    """Validate one entry of a workflow's "actions" list against exactly
    what execute_actions()/_resolve_target_devices() (this file)
    dereference directly - every action needs a recognized "type" (an
    isinstance(str) check before the membership test below, for the same
    unhashable-value reason documented on _condition_entry_shape_error())
    plus that type's own ACTION_REQUIRED_FIELDS. An optional "target", if
    present, must be an object - _resolve_target_devices() calls
    target.get("strategy", ...) on it unconditionally, which
    AttributeErrors on e.g. a literal `null`. A "query"-strategy
    target's own "conditions" must be a list of objects each carrying a
    "value" - _resolve_target_devices()'s query branch bracket-accesses
    cond["value"] per entry with no .get() fallback (field/operator
    themselves are already safe there, via queryByConditions()'s own
    .get()-with-default handling, so they aren't re-checked here).
    Returns an error string, or None if `action` is safe to install.
    """
    if not isinstance(action, dict):
        return "each action must be an object"

    action_type = action.get("type")
    if not isinstance(action_type, str) or action_type not in VALID_ACTION_TYPES:
        return f"an action's 'type' must be one of {sorted(VALID_ACTION_TYPES)}"

    for field in ACTION_REQUIRED_FIELDS[action_type]:
        if field not in action:
            return f"a '{action_type}' action must have a '{field}'"

    if "target" in action:
        target = action["target"]
        if not isinstance(target, dict):
            return "an action's 'target', if present, must be an object"
        if target.get("strategy") == "query":
            # Matches _resolve_target_devices()'s own
            # target_block.get("conditions", []) - an omitted
            # "conditions" key means "no filter, match every device",
            # not a malformed target, so it defaults to [] here too
            # rather than being rejected as missing.
            target_conditions = target.get("conditions", [])
            if not isinstance(target_conditions, list):
                return "a 'query' target must have a 'conditions' list"
            for target_condition in target_conditions:
                if not isinstance(target_condition, dict):
                    return "each target condition must be an object"
                if "value" not in target_condition:
                    return "each target condition must have a 'value'"

    return None


class WorkflowManager:
    def __init__(self, db):
        self.db = db
        self.workflows = self.load_workflows()
        self.update_api = False
        # Tracks devGUIDs mutated by workflow actions within the current event batch.
        # Events whose objectGuid appears here are skipped to prevent cascade loops.
        # Cleared at the start of each new event batch via get_new_app_events().
        self._mutated_guids = set()
        # Serializes import_workflows() against itself across concurrent
        # requests - the API server runs threaded=True, so without this a
        # concurrent request could observe workflows.json holding one
        # import's content while self.workflows holds a different one's.
        self._import_lock = threading.Lock()

    # -------------------------------------------------------------------------
    # Token validation
    def validate_workflow_tokens(self, workflow):
        """Recursively scan a workflow dict for {{trigger.X}} tokens.
        Returns True if every token maps to a valid Devices column. Public
        (no longer underscore-prefixed) since the workflows.json import REST
        route (api_server_start.py) also calls this directly, to reuse the
        exact same per-workflow validation load_workflows() itself runs on
        every startup, rather than a second, independently-drifting copy."""
        def _scan(node):
            if isinstance(node, str):
                for col in TOKEN_RE.findall(node):
                    if col not in VALID_DEVICE_COLUMNS:
                        mylog("none", [
                            f"[WF] Invalid token '{{{{trigger.{col}}}}}' in workflow "
                            f"'{workflow.get('name', '?')}' - must be a valid Devices column"
                        ])
                        return False
                return True
            if isinstance(node, dict):
                return all(_scan(v) for v in node.values())
            if isinstance(node, list):
                return all(_scan(item) for item in node)
            return True

        return _scan(workflow)

    # -------------------------------------------------------------------------
    # Execution-shape validation
    def workflow_execution_shape_error(self, workflow):
        """Validate the parts of a workflow entry process_event()/
        execute_workflow()/execute_actions() (this file) actually read,
        beyond validate_workflow_tokens()'s own trigger-token check - an
        entry that passes token validation can still crash the main loop
        on its next event, or its first matching event, otherwise.
        Returns an error string naming the problem, or None if the entry
        is safe to install.

        `enabled` must be a string if present at all -
        process_event()'s `workflow.get("enabled", "No").lower()` raises
        AttributeError on a JSON boolean (`true`/`false`), which is valid
        JSON but not the string "Yes"/"No" this engine has always
        expected - and that crash now reaches the main loop immediately
        on the next event, not just at the next restart. An empty object
        (the supported no-op/disabled-workflow shape) defaults to "No"
        and needs no further checks - including an empty `trigger`
        object or a missing `name`, neither of which process_event()
        dereferences for a disabled workflow. Only once a workflow is
        actually enabled (`enabled` is "yes", case-insensitively) are the
        fields its own execution path dereferences directly required:

        - `name` must be present - process_event()'s `workflow["name"]`
          (bracket access) runs for every enabled workflow on every
          event, unconditionally, before the trigger is even evaluated.
        - `trigger` must be an object carrying `object_type` (a member
          of `workflows.triggers.VALID_OBJECT_TYPES` - `Trigger.__init__`
          maps it to a real query target, unconditionally once the
          trigger actually matches an event, and raises ValueError for
          anything else) and a non-empty `event_type` (any string is
          safe here - it just never matches if it doesn't name a real
          event type, no crash risk).
        - `conditions` must be a list (execute_workflow()'s own
          requirement) of well-formed condition-group trees, each
          validated by `_condition_group_shape_error()` - every entry is
          passed directly to `ConditionGroup()`, which dereferences
          `["conditions"]` unconditionally at construction time and a
          non-string/unsupported `"logic"` at either construction or
          evaluation time.
        - `actions` must be a list (execute_actions()'s own requirement)
          of well-formed actions, each validated by
          `_action_shape_error()` - `action["type"]` is dereferenced for
          every action once any condition group matches, plus
          `ACTION_REQUIRED_FIELDS[action_type]`'s own fields.

        Both the condition and action checks only need to fire once this
        workflow's trigger actually matches an event (not on every event
        like `name`/`trigger` above), but that's still well within normal
        operation once enabled, not a theoretical edge case.
        """
        enabled = workflow.get("enabled", "No")
        if not isinstance(enabled, str):
            return "'enabled' must be a string"

        if enabled.lower() != "yes":
            return None

        if not isinstance(workflow.get("name"), str) or not workflow.get("name"):
            return "an enabled workflow must have a non-empty 'name'"

        trigger = workflow.get("trigger")
        if not isinstance(trigger, dict):
            return "an enabled workflow must have a 'trigger' object"
        object_type = trigger.get("object_type")
        if not isinstance(object_type, str) or object_type not in VALID_OBJECT_TYPES:
            return f"an enabled workflow's trigger 'object_type' must be one of {sorted(VALID_OBJECT_TYPES)}"
        if not isinstance(trigger.get("event_type"), str) or not trigger.get("event_type"):
            return "an enabled workflow's trigger must have a non-empty 'event_type'"

        conditions = workflow.get("conditions")
        if not isinstance(conditions, list):
            return "an enabled workflow must have a 'conditions' list"
        for condition_group in conditions:
            error = _condition_group_shape_error(condition_group)
            if error is not None:
                return error

        actions = workflow.get("actions")
        if not isinstance(actions, list):
            return "an enabled workflow must have an 'actions' list"
        for action in actions:
            error = _action_shape_error(action)
            if error is not None:
                return error

        return None

    # -------------------------------------------------------------------------
    # Import (backup/restore)
    def import_workflows(self, raw_text):
        """Validate `raw_text` (the complete, raw contents of an uploaded
        workflows.json backup) entry-by-entry against
        validate_workflow_tokens()/workflow_execution_shape_error(), then -
        only if every entry passes - atomically publish it as the new
        workflows.json and update self.workflows directly from the
        already-validated, already-parsed list, never by re-reading the
        file via load_workflows() (a second, redundant,
        independently-failable parse of the same data). Raises
        WorkflowImportError naming the first problem found, writing
        nothing, on any validation failure - mirroring
        AppConfRestoreError's contract on the app.conf side
        (server/app_conf.py).

        A PublishedButNotSyncedError from write_file_atomically() is its
        own distinct case, not a validation failure: os.replace() itself
        already succeeded by the time that can happen, so workflows.json
        already holds the new content regardless of what the caller does
        next - self.workflows is reconciled to match before re-raising,
        so a caller that only catches WorkflowImportError still sees
        self.workflows and the file agree, even though the durability
        problem itself still propagates.

        Returns the parsed list on success.
        """
        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError as e:
            raise WorkflowImportError(f"Invalid JSON: {e}")

        if not isinstance(parsed, list):
            raise WorkflowImportError("workflows.json must be a list of workflow objects")

        # The complete document is validated before anything is written or
        # mutated - a problem in entry N must leave both the file and
        # self.workflows completely unchanged, not a partial import.
        for index, workflow in enumerate(parsed):
            if not isinstance(workflow, dict):
                raise WorkflowImportError(f"Entry {index} is not an object")
            if not self.validate_workflow_tokens(workflow):
                name = workflow.get("name", "?")
                raise WorkflowImportError(f"Entry {index} ('{name}') has an invalid trigger token")
            shape_error = self.workflow_execution_shape_error(workflow)
            if shape_error is not None:
                name = workflow.get("name", "?")
                raise WorkflowImportError(f"Entry {index} ('{name}'): {shape_error}")

        workflows_path = os.path.join(fullConfFolder, "workflows.json")
        with self._import_lock:
            # Backed up before the replace, not as part of
            # write_file_atomically()'s own crash-safety guarantee
            # (already covered) but so an admin can manually recover the
            # previous workflows.json after an import that succeeded but
            # turns out to be unwanted - the same artifact the legacy
            # query_replace_config.php endpoint (since removed) always
            # left behind before every overwrite.
            backup_existing_file(workflows_path)
            try:
                write_file_atomically(workflows_path, raw_text)
            except PublishedButNotSyncedError:
                self.workflows = parsed
                raise
            self.workflows = parsed

        return parsed

    # -------------------------------------------------------------------------
    # Loading
    def load_workflows(self):
        """Load workflows from workflows.json, skipping non-object
        entries and any with invalid tokens or a malformed execution
        shape. A malformed entry is skipped, not a reason to reject the
        whole file, the opposite of import_workflows()'s deliberately
        strict reject-the-whole-upload behavior - this path runs on
        every startup, not just a user-initiated restore, so a single
        bad entry (e.g. hand-edited, or predating a later validation
        rule) must not leave the backend permanently unable to start its
        workflow engine at all."""
        try:
            workflows_json_path = fullConfFolder + "/workflows.json"
            with open(workflows_json_path, "r") as f:
                raw = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            mylog("none", ["[WF] Failed to load workflows.json"])
            return []

        if not isinstance(raw, list):
            mylog("none", ["[WF] workflows.json must contain a list of workflows - ignoring file"])
            return []

        valid = []
        for wf in raw:
            if not isinstance(wf, dict):
                mylog("none", ["[WF] Skipping workflows.json entry that is not an object"])
                continue
            if not self.validate_workflow_tokens(wf):
                mylog("none", [f"[WF] Workflow '{wf.get('name', '?')}' rejected - contains invalid trigger tokens"])
                continue
            shape_error = self.workflow_execution_shape_error(wf)
            if shape_error is not None:
                mylog("none", [f"[WF] Workflow '{wf.get('name', '?')}' rejected - {shape_error}"])
                continue
            valid.append(wf)
        return valid

    # -------------------------------------------------------------------------
    # Event fetching

    def get_new_app_events(self):
        """Get new unprocessed events from the AppEvents table.
        Resets _mutated_guids to start a fresh cascade-prevention window for this batch."""
        self._mutated_guids.clear()

        result = get_unprocessed(self.db)

        mylog("debug", [f"[WF] get_new_app_events - new events count: {len(result)}"])

        return result

    # -------------------------------------------------------------------------
    # Event processing
    def process_event(self, event, mark_done=True):
        """Process one AppEvent against all enabled workflows.

        mark_done controls whether this call commits the event's processed
        flag itself (the default, preserving this method's original
        behavior for any direct caller) or leaves that to the caller -
        process_event_batch() passes mark_done=False and writes the whole
        batch's processed flags in one statement instead."""
        evGuid = event["guid"]
        obj_guid = event["objectGuid"]

        # Cascade prevention: skip events for devices already mutated this batch
        if obj_guid in self._mutated_guids:
            mylog("debug", [f"[WF] Skipping event {evGuid} — device {obj_guid} was mutated by a workflow in this batch"])
            if mark_done:
                mark_processed(self.db, event["index"])
            return

        mylog("verbose", [f"[WF] Processing event with GUID {evGuid}"])

        for workflow in self.workflows:
            if workflow.get("enabled", "No").lower() == "yes":
                wfName = workflow["name"]
                mylog("debug", f"[WF] Checking if '{evGuid}' triggers the workflow '{wfName}'")

                trigger = Trigger(workflow["trigger"], event, self.db)

                if trigger.triggered:
                    mylog("verbose", f"[WF] Event with GUID '{evGuid}' triggered the workflow '{wfName}'")
                    self.execute_workflow(workflow, trigger)

        if mark_done:
            mark_processed(self.db, event["index"])

    def process_event_batch(self, events):
        """Process a batch of AppEvents, writing each chunk's processed flags
        in one statement instead of one commit per event - reduces N
        lock-acquisition round trips to len(events)/BATCH_WRITE_CHUNK_SIZE.

        Chunked (not one write for the whole batch) to bound the replay
        blast radius on a mid-batch crash: at most one chunk's worth of
        events get reprocessed on restart, not the entire batch. This is
        safe today for UpdateFieldAction/DeleteObjectAction specifically -
        their object lookups are always re-fetched fresh per call (see
        Trigger.__init__ and _resolve_target_devices), so a replayed action
        naturally finds its target already updated/gone and no-ops rather
        than re-applying itself. RunPluginAction (action_type "run_plugin")
        is NOT covered by that reasoning - its execute() is currently a
        stub (the real PluginManager.run() call is commented out in
        workflows/actions.py), so replaying it has no observable effect
        either way; if that stub is ever wired up to a real, non-idempotent
        call, this chunking assumption must be revisited before relying on
        it for run_plugin. This does not add new exception handling around
        individual actions, so an unexpected action exception still
        propagates and crashes the loop exactly as it does today,
        unbatched."""
        for i in range(0, len(events), BATCH_WRITE_CHUNK_SIZE):
            chunk = events[i:i + BATCH_WRITE_CHUNK_SIZE]
            for event in chunk:
                self.process_event(event, mark_done=False)
            mark_processed_batch(self.db, [event["index"] for event in chunk])

    # -------------------------------------------------------------------------
    # Workflow execution
    def execute_workflow(self, workflow, trigger):
        """Execute workflow actions if any condition group evaluates to True."""
        wfName = workflow["name"]

        if not isinstance(workflow.get("conditions"), list):
            m = "[WF] workflow['conditions'] must be a list"
            mylog("none", [m])
            raise ValueError(m)

        for condition_group in workflow["conditions"]:
            evaluator = ConditionGroup(condition_group)
            if evaluator.evaluate(trigger):
                mylog("none", f"[WF] Workflow {wfName} will be executed - conditions were evaluated as TRUE")
                mylog("trace", [f"[WF] Workflow condition_group: {condition_group}"])
                self.execute_actions(workflow["actions"], trigger)
                return

        mylog("trace", ["[WF] No condition group matched. Actions not executed."])

    def _resolve_target_devices(self, action, trigger_device):
        """Return the list of device dicts that the action should be applied to.

        - No ``target`` key or ``strategy == "triggering_device"`` → legacy behaviour,
          targets only the device that raised the event.
        - ``strategy == "query"`` → query the Devices table using the action's
          nested conditions (with {{trigger.X}} tokens already interpolated).
        """
        target_block = action.get("target", {})
        strategy = target_block.get("strategy", "triggering_device")

        if strategy == "triggering_device":
            return [trigger_device] if trigger_device is not None else []

        if strategy == "query":
            raw_conditions = target_block.get("conditions", [])
            compiled_conditions = []
            for cond in raw_conditions:
                compiled = dict(cond)
                compiled["value"] = interpolate_tokens(cond["value"], trigger_device or {})
                compiled_conditions.append(compiled)
            return DeviceInstance().queryByConditions(compiled_conditions)

        mylog("none", [f"[WF] Unknown target strategy '{strategy}' — skipping action"])
        return []

    def execute_actions(self, actions, trigger):
        """Execute all actions defined in a workflow against their resolved targets."""
        # Normalise trigger object to a plain dict for token operations
        trigger_obj = trigger.object
        if isinstance(trigger_obj, sqlite3.Row):
            trigger_obj = dict(trigger_obj)

        for action in actions:
            action_type = action["type"]

            # run_plugin does not support query targeting — always uses the trigger context
            if action_type == "run_plugin":
                RunPluginAction(self.db, action["plugin"], action["params"], trigger).execute()
                continue

            target_devices = self._resolve_target_devices(action, trigger_obj)

            if not target_devices:
                mylog("trace", [f"[WF] No target devices matched for action '{action_type}'"])
                continue

            for target_device in target_devices:
                if action_type == "update_field":
                    action_instance = UpdateFieldAction(
                        self.db, action["field"], action["value"], trigger, target_device
                    )
                    self.update_api = True

                elif action_type == "delete_device":
                    action_instance = DeleteObjectAction(self.db, trigger, target_device)

                else:
                    m = f"[WF] Unsupported action type: {action_type}"
                    mylog("none", [m])
                    raise ValueError(m)

                action_instance.execute()

                # Record this device's GUID so cascade events are suppressed in this batch
                if isinstance(target_device, dict) and target_device.get("devGUID"):
                    self._mutated_guids.add(target_device["devGUID"])
