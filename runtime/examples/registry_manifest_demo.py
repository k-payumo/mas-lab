"""
Demo: Manifest Schema → Registry Type-Based Resolution

This example demonstrates how the centralized plugin registry maps
directly to the manifest schema structure, enabling consistent
resolution across all plugin types.
"""

from mas.runtime.registry import get_registry
from mas.runtime.contracts.dp_factory import DPFactory
from mas.runtime.contracts.cm_factory import CMFactory


def demo_type_based_resolution():
    """Demonstrate type-based resolution matching manifest schema."""
    print("=" * 70)
    print("DEMO: Manifest Schema → Registry Resolution")
    print("=" * 70)
    print()
    
    registry = get_registry()
    
    # -----------------------------------------------------------------------
    # 1. Design Pattern Resolution
    # -----------------------------------------------------------------------
    print("1. Design Pattern (spec.design_pattern.type)")
    print("-" * 70)
    print("   Manifest YAML:")
    print("   ```yaml")
    print("   spec:")
    print("     design_pattern:")
    print("       type: react")
    print("       params:")
    print("         max_steps: 10")
    print("   ```")
    print()
    
    # Type-based resolution (matches manifest structure)
    dp_info = registry.resolve_by_type("design_pattern", "react")
    print(f"   Registry Resolution:")
    print(f"   → resolve_by_type('design_pattern', 'react')")
    print(f"   → {dp_info.module}.{dp_info.class_name}")
    print()
    
    # Factory usage (skip instantiation - dp_react.py has syntax error)
    print(f"   Factory Resolution:")
    print(f"   → DPFactory.create('react', max_steps=10)")
    print(f"   → Would instantiate {dp_info.class_name}")
    print(f"   ⚠️  Skipping instantiation due to pre-existing syntax error in dp_react.py")
    print()
    
    # -----------------------------------------------------------------------
    # 2. Context Manager Resolution
    # -----------------------------------------------------------------------
    print("2. Context Manager (spec.context_manager.type)")
    print("-" * 70)
    print("   Manifest YAML:")
    print("   ```yaml")
    print("   spec:")
    print("     context_manager:")
    print("       type: stack")
    print("       params:")
    print("         max_messages: 40")
    print("   ```")
    print()
    
    # Type-based resolution
    cm_info = registry.resolve_by_type("context_manager", "stack")
    print(f"   Registry Resolution:")
    print(f"   → resolve_by_type('context_manager', 'stack')")
    print(f"   → {cm_info.module}.{cm_info.class_name}")
    print()
    
    # Factory usage
    try:
        cm = CMFactory.create(name="stack")
        print(f"   Factory Result:")
        print(f"   → CMFactory.create('stack')")
        print(f"   → {cm.__class__.__name__} instance")
    except Exception as e:
        print(f"   Factory Resolution:")
        print(f"   → CMFactory.create('stack')")
        print(f"   → Would instantiate {cm_info.class_name}")
        print(f"   ⚠️  Instantiation skipped: {e}")
    print()
    
    # -----------------------------------------------------------------------
    # 3. Category Normalization
    # -----------------------------------------------------------------------
    print("3. Category Normalization")
    print("-" * 70)
    print("   The registry normalizes manifest field names to categories:")
    print()
    
    tests = [
        ("design_pattern", "react", "dp"),
        ("dp", "react", "dp"),
        ("context_manager", "stack", "cm"),
        ("cm", "stack", "cm"),
    ]
    
    for manifest_type, plugin_id, category in tests:
        info = registry.resolve_by_type(manifest_type, plugin_id)
        urn = f"mas.{category}.{plugin_id}"
        print(f"   resolve_by_type('{manifest_type}', '{plugin_id}')")
        print(f"   → Normalized to URN: {urn}")
        print(f"   → Loads: {info.class_name}")
        print()
    
    # -----------------------------------------------------------------------
    # 4. Shortcut Resolution (Backward Compatibility)
    # -----------------------------------------------------------------------
    print("4. Shortcut Resolution (Backward Compatibility)")
    print("-" * 70)
    print("   The registry still supports legacy shortcut resolution:")
    print()
    
    shortcuts = ["react", "cot", "stack", "sliding-window"]
    for shortcut in shortcuts:
        info = registry.resolve(shortcut)
        if info:
            # Extract URN from the resolved info
            parts = info.module.split(".")
            if "dp_" in info.module:
                category = "dp"
            elif "ctx_" in info.module or "context" in info.module:
                category = "cm"
            else:
                category = "unknown"
            
            print(f"   resolve('{shortcut}')")
            print(f"   → {info.class_name}")
            print()
    
    # -----------------------------------------------------------------------
    # 5. Query by Category
    # -----------------------------------------------------------------------
    print("5. Query All Plugins by Category")
    print("-" * 70)
    
    categories = ["dp", "cm"]
    for category in categories:
        plugins = registry.get_by_category(category)
        print(f"   Category: {category}")
        print(f"   → {len(plugins)} plugins available")
        for entry in plugins[:3]:  # Show first 3
            print(f"     • {entry.urn} (shortcuts: {', '.join(entry.shortcuts[:2])})")
        if len(plugins) > 3:
            print(f"     ... and {len(plugins) - 3} more")
        print()
    
    print("=" * 70)
    print("✅ Demo Complete: Registry matches manifest schema structure")
    print("=" * 70)


def demo_path_based_registration():
    """Demonstrate path-based plugin registration without sys.path mutation."""
    print()
    print("=" * 70)
    print("BONUS: Path-Based Registration (No sys.path mutation)")
    print("=" * 70)
    print()
    print("   Old approach (pollutes sys.path):")
    print("   ```python")
    print("   import sys")
    print("   sys.path.insert(0, '/path/to/plugins')  # ❌ Global side effect")
    print("   ```")
    print()
    print("   New approach (registry-based):")
    print("   ```python")
    print("   from mas.runtime.registry import add_plugin_path")
    print("   add_plugin_path('/path/to/plugins')  # ✅ No sys.path mutation")
    print("   ```")
    print()
    print("   Benefits:")
    print("   • No global state pollution")
    print("   • Explicit dependency management")
    print("   • Better isolation between libraries")
    print("   • Future scanning support")
    print()


if __name__ == "__main__":
    demo_type_based_resolution()
    demo_path_based_registration()
