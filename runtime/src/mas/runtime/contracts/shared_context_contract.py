"""
SharedContext Contract - Multi-agent shared state coordination.

IMPORTANT: This is NOT AgentState (single-agent session state).
           This is SharedContext (multi-agent coordination).

AgentState:         Ephemeral, single-agent, execution-scoped
                    (step_index, history, variables)
                    
SharedContext:      Persistent, multi-agent, coordination-scoped
                    (shared key-value store, pub/sub, locks)

Use Cases:
----------
1. **Blackboard Pattern**: Multiple agents read/write to shared workspace
   - Agent A writes partial solution → Agent B reads and refines
   - Coordination via shared "solution_draft" key

2. **Multi-Agent Synchronization**:
   - Agent A: "I'm working on task X" → set("current_task", "X")
   - Agent B: Checks if task X is claimed → get("current_task") == "X"

3. **Resource Locking**: Distributed mutual exclusion
   - Agent A: Acquires lock("database_write")
   - Agent B: Waits for lock("database_write") to be released

4. **Pub/Sub Notifications**: Watch for state changes
   - Agent A: watch("experiment_result", callback=on_result_ready)
   - Agent B: set("experiment_result", {...}) → triggers Agent A's callback

Implementations:
----------------
- LocalSharedContext: In-memory dict (single process)
- RedisSharedContext: Redis-backed (distributed, multi-process)
- PostgresSharedContext: PostgreSQL-backed (persistent, transactional)

Comparison with Other State Mechanisms:
----------------------------------------
| Mechanism           | Scope        | Persistence | Use Case                    |
|---------------------|--------------|-------------|-----------------------------|
| AgentState          | Single agent | Ephemeral   | ReAct loop state (step_index, history) |
| MemoryPlugin        | Single agent | Persistent  | Long-term memory (semantic, episodic) |
| SharedContext       | Multi-agent  | Persistent  | Coordination, blackboard, locks |
| MessageContract     | Multi-agent  | Ephemeral   | Request/response between agents |

Why SharedContext ≠ AgentState:
- AgentState: Local to one agent's execution (not shared)
- SharedContext: Shared across multiple agents (coordination primitive)
"""

import logging
from abc import ABC, abstractmethod
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


class SharedContextContract(ABC):
    """Multi-agent shared context coordination.
    
    Enables distributed coordination patterns:
    - Blackboard (shared workspace)
    - Resource locking (distributed mutex)
    - Pub/sub (watch for changes)
    - Leader election (consensus)
    
    ⚠️ ALL METHODS ARE ASYNC for consistency (even LocalSharedContext).
    
    Implementations:
    - LocalSharedContext: In-memory dict (single process, thread-safe)
    - RedisSharedContext: Redis-backed (distributed)
    - PostgresSharedContext: PostgreSQL-backed (persistent, transactional)
    """
    
    @abstractmethod
    async def get(self, key: str, default: Any = None) -> Any:
        """Read value from shared context.
        
        Args:
            key: Context key (e.g., "current_task", "solution_draft")
            default: Default value if key not found
        
        Returns:
            Value from shared context (or default if not found)
        
        Examples:
            # Check if task is claimed by another agent
            current_task = context.get("current_task")
            if current_task is None:
                context.set("current_task", "my-task-id")
            
            # Read partial solution from blackboard
            draft = context.get("solution_draft", default={})
        """
        raise NotImplementedError
    
    @abstractmethod
    async def set(self, key: str, value: Any, ttl: Optional[int] = None) -> None:
        """Write value to shared context.
        
        Args:
            key: Context key
            value: Value to store (must be JSON-serializable)
            ttl: Time-to-live in seconds (None = no expiration)
        
        Triggers:
            - Notifies all watchers registered via watch(key, callback)
            - Releases locks if key matches a lock key
        
        Examples:
            # Claim task (other agents can check current_task)
            context.set("current_task", "my-task-id")
            
            # Write partial solution to blackboard
            context.set("solution_draft", {"step1": "...", "step2": "..."})
            
            # Write temporary flag with TTL
            context.set("experiment_in_progress", True, ttl=300)
        """
        raise NotImplementedError
    
    @abstractmethod
    async def delete(self, key: str) -> None:
        """Delete key from shared context.
        
        Args:
            key: Context key to delete
        
        Examples:
            # Release task claim
            context.delete("current_task")
            
            # Clear experiment state
            context.delete("experiment_result")
        """
        raise NotImplementedError
    
    @abstractmethod
    async def watch(self, key: str, callback: Callable[[Any], None]) -> str:
        """Watch for changes to key (pub/sub pattern).
        
        Args:
            key: Context key to watch
            callback: Function to call when key changes (receives new value)
        
        Returns:
            watch_id: Unique ID for this watch (use to unwatch)
        
        Examples:
            # Agent A: Wait for experiment result
            def on_result(result):
                print(f"Experiment completed: {result}")
            
            watch_id = context.watch("experiment_result", on_result)
            
            # Agent B: Publish result (triggers Agent A's callback)
            context.set("experiment_result", {"accuracy": 0.95})
        """
        raise NotImplementedError
    
    @abstractmethod
    async def unwatch(self, watch_id: str) -> None:
        """Stop watching key.
        
        Args:
            watch_id: Watch ID from watch() return value
        
        Examples:
            # Stop watching experiment result
            context.unwatch(watch_id)
        """
        raise NotImplementedError
    
    @abstractmethod
    async def acquire_lock(self, key: str, timeout: Optional[float] = None) -> bool:
        """Acquire distributed lock (mutual exclusion).
        
        Args:
            key: Lock key (e.g., "database_write", "config_update")
            timeout: Max time to wait (None = wait forever)
        
        Returns:
            True if lock acquired, False if timeout
        
        Use with context manager:
            with context.lock("database_write"):
                # Critical section (only one agent at a time)
                db.execute("UPDATE ...")
        
        Examples:
            # Wait for lock
            if context.acquire_lock("database_write", timeout=10):
                try:
                    db.execute("UPDATE ...")
                finally:
                    context.release_lock("database_write")
            else:
                print("Timeout waiting for lock")
        """
        raise NotImplementedError
    
    @abstractmethod
    async def release_lock(self, key: str) -> None:
        """Release distributed lock.
        
        Args:
            key: Lock key from acquire_lock()
        
        Examples:
            # Release lock after critical section
            context.release_lock("database_write")
        """
        raise NotImplementedError
    
    @abstractmethod
    async def list_keys(self, prefix: Optional[str] = None) -> List[str]:
        """List all keys in shared context.
        
        Args:
            prefix: Optional prefix filter (e.g., "task:*")
        
        Returns:
            List of keys in shared context
        
        Examples:
            # List all tasks
            task_keys = context.list_keys(prefix="task:")
            
            # List all keys
            all_keys = context.list_keys()
        """
        raise NotImplementedError
    
    # Hook methods for validation and logging
    
    def pre_shared_access(self, operation: str, key: str, value: Any = None) -> None:
        """Hook called BEFORE shared context access.
        
        Override to:
        - Validate access (authorization, schema validation)
        - Log access to audit trail
        - Emit telemetry event
        
        Args:
            operation: "get" | "set" | "delete" | "watch" | "acquire_lock"
            key: Context key
            value: Value (for set operations)
        
        Example:
            def pre_shared_access(self, operation, key, value):
                # Validate schema for set operations
                if operation == "set" and key == "solution_draft":
                    if not isinstance(value, dict):
                        raise ValueError("solution_draft must be dict")
                
                # Require authorization for sensitive keys
                if key.startswith("config:") and not self.auth.can_modify_config():
                    raise PermissionError("Cannot modify config")
        """
        logger.debug("[SharedContextContract] pre_shared_access: %s key=%s", operation, key)
    
    def post_shared_access(self, operation: str, key: str, success: bool) -> None:
        """Hook called AFTER shared context access.
        
        Override to:
        - Emit telemetry event
        - Log to audit trail
        - Update UI status
        
        Args:
            operation: "get" | "set" | "delete" | "watch" | "acquire_lock"
            key: Context key
            success: Whether operation succeeded
        
        Example:
            def post_shared_access(self, operation, key, success):
                # Emit telemetry
                self.recorder.emit({
                    "event_type": "shared_context_access",
                    "operation": operation,
                    "key": key,
                    "success": success
                })
        """
        logger.debug("[SharedContextContract] post_shared_access: %s key=%s success=%s", operation, key, success)


class LocalSharedContext(SharedContextContract):
    """In-memory implementation of SharedContextContract (single process).
    
    ⚠️ CONCURRENCY: Thread-safe and async-safe with asyncio.Lock protection.
    
    Use for:
    - Testing
    - Single-process multi-agent systems
    - Prototyping
    
    NOT for distributed systems (no cross-process coordination).
    For distributed systems, use RedisSharedContext or PostgresSharedContext.
    """
    
    def __init__(self):
        import asyncio
        self.store: Dict[str, Dict[str, Any]] = {}  # key -> {value, expiry}
        self.watchers: Dict[str, List[Dict[str, Any]]] = {}  # key -> [{watch_id, callback}]
        self.locks: Dict[str, bool] = {}  # key -> locked
        self.watch_counter = 0
        self._lock = asyncio.Lock()  # Protect all shared state
    
    async def get(self, key: str, default: Any = None) -> Any:
        self.pre_shared_access("get", key)
        
        async with self._lock:
            # Check expiry
            if key in self.store:
                entry = self.store[key]
                if entry["expiry"] is not None:
                    import time
                    if time.time() > entry["expiry"]:
                        # Expired, remove and return default
                        del self.store[key]
                        self.post_shared_access("get", key, True)
                        return default
                value = entry["value"]
            else:
                value = default
        
        self.post_shared_access("get", key, True)
        return value
    
    async def set(self, key: str, value: Any, ttl: Optional[int] = None) -> None:
        self.pre_shared_access("set", key, value)
        
        async with self._lock:
            # Store value with optional TTL
            if ttl:
                import time
                expiry = time.time() + ttl
                self.store[key] = {"value": value, "expiry": expiry}
            else:
                self.store[key] = {"value": value, "expiry": None}
            
            # Copy watchers to avoid iteration during modification
            watchers_to_notify = list(self.watchers.get(key, []))
        
        # Notify watchers OUTSIDE lock to avoid deadlock
        for callback_entry in watchers_to_notify:
            try:
                callback_entry["callback"](value)
            except Exception as e:
                logger.error("[LocalSharedContext] Watcher callback error: %s", e)
        
        self.post_shared_access("set", key, True)
    
    async def delete(self, key: str) -> None:
        self.pre_shared_access("delete", key)
        async with self._lock:
            self.store.pop(key, None)
        self.post_shared_access("delete", key, True)
    
    async def watch(self, key: str, callback: Callable[[Any], None]) -> str:
        self.pre_shared_access("watch", key)
        async with self._lock:
            self.watch_counter += 1
            watch_id = f"watch-{self.watch_counter}"
            
            if key not in self.watchers:
                self.watchers[key] = []
            self.watchers[key].append({"watch_id": watch_id, "callback": callback})
        
        self.post_shared_access("watch", key, True)
        return watch_id
    
    async def unwatch(self, watch_id: str) -> None:
        # Remove watcher with matching watch_id
        async with self._lock:
            for key, watcher_list in self.watchers.items():
                self.watchers[key] = [w for w in watcher_list if w["watch_id"] != watch_id]
    
    async def acquire_lock(self, key: str, timeout: Optional[float] = None) -> bool:
        self.pre_shared_access("acquire_lock", key)
        
        import asyncio
        import time as time_module
        start = time_module.time()
        
        while True:
            # Try to acquire lock (atomic check-and-set)
            async with self._lock:
                if key not in self.locks or not self.locks[key]:
                    self.locks[key] = True
                    self.post_shared_access("acquire_lock", key, True)
                    return True
            
            # Check timeout
            if timeout is not None:
                elapsed = time_module.time() - start
                if elapsed >= timeout:
                    self.post_shared_access("acquire_lock", key, False)
                    return False
                # Wait a bit before retry (async)
                await asyncio.sleep(0.01)
            else:
                # No timeout, wait indefinitely (async)
                await asyncio.sleep(0.01)
    
    async def release_lock(self, key: str) -> None:
        self.pre_shared_access("release_lock", key)
        async with self._lock:
            self.locks[key] = False
        self.post_shared_access("release_lock", key, True)
    
    async def list_keys(self, prefix: Optional[str] = None) -> List[str]:
        async with self._lock:
            if prefix:
                return [k for k in self.store.keys() if k.startswith(prefix)]
            return list(self.store.keys())
