"""Migration utilities for consolidating old MAS directories to ~/.mas/

This module provides automatic detection and migration of old directory structures
to the new unified ~/.mas/ layout. It runs automatically on first startup if needed.

Old structure:
    ~/.config/mas/infra/         → Removed (just added, easy to drop)
    ~/.mas/infra/                → Removed (just added, easy to drop)
    ~/.mas-cache/                → ~/.mas/cache/agents/
    ~/.mas-lab/data/trace-cache/ → ~/.mas/cache/traces/
    ~/.mas-lab/labs/             → ~/.mas/labs/
    ~/mas-data/runs/             → ~/.mas/runs/
    ~/mas-data/trace-cache/      → ~/.mas/cache/traces/

New structure:
    ~/.mas/
    ├── config.yaml
    ├── runs/
    ├── cache/
    │   ├── traces/
    │   ├── agents/
    │   └── artifacts/
    └── labs/
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import List, Tuple

logger = logging.getLogger(__name__)


def detect_old_directories() -> List[Tuple[Path, str]]:
    """Detect old MAS directories that need migration.
    
    Returns:
        List of (path, description) tuples for directories that exist.
    """
    candidates = [
        (Path.home() / "mas-data" / "runs", "run sessions"),
        (Path.home() / "mas-data" / "trace-cache", "trace cache"),
        (Path.home() / ".mas-lab" / "data" / "trace-cache", "lab trace cache"),
        (Path.home() / ".mas-lab" / "labs", "lab experiment results"),
        (Path.home() / ".mas-cache", "agent caches"),
    ]
    
    found = []
    for path, desc in candidates:
        if path.exists():
            # Check if directory is not empty
            if any(path.iterdir()):
                found.append((path, desc))
    
    return found


def migrate_directory(src: Path, dst: Path, description: str) -> bool:
    """Migrate a directory from old location to new location.
    
    Args:
        src: Source directory (old location)
        dst: Destination directory (new location)
        description: Human-readable description for logging
    
    Returns:
        True if migration was successful, False otherwise.
    """
    if not src.exists():
        logger.debug("Source directory %s does not exist, skipping", src)
        return True
    
    if dst.exists():
        logger.warning(
            "Destination %s already exists, merging %s from %s",
            dst, description, src
        )
    
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        
        # Move contents, not the directory itself
        if not dst.exists():
            # Simple case: just move the whole directory
            logger.info("Migrating %s: %s → %s", description, src, dst)
            shutil.move(str(src), str(dst))
        else:
            # Merge: move each item individually
            logger.info("Merging %s: %s → %s", description, src, dst)
            for item in src.iterdir():
                dest_item = dst / item.name
                if dest_item.exists():
                    logger.warning("Skipping %s (already exists at destination)", item.name)
                    continue
                shutil.move(str(item), str(dest_item))
            
            # Remove empty source directory
            try:
                src.rmdir()
                logger.debug("Removed empty source directory: %s", src)
            except OSError:
                logger.warning("Could not remove source directory %s (not empty)", src)
        
        return True
    
    except Exception as e:
        logger.error("Failed to migrate %s from %s to %s: %s", description, src, dst, e)
        return False


def run_migration_if_needed() -> bool:
    """Run automatic migration if old directories are detected.
    
    Returns:
        True if migration was performed (or attempted), False if nothing to migrate.
    """
    old_dirs = detect_old_directories()
    
    if not old_dirs:
        logger.debug("No old directories detected, migration not needed")
        return False
    
    logger.info("=" * 70)
    logger.info("MAS Configuration Migration")
    logger.info("=" * 70)
    logger.info("Detected old directory structure. Migrating to ~/.mas/...")
    logger.info("")
    
    for path, desc in old_dirs:
        logger.info("  Found: %s (%s)", path, desc)
    
    logger.info("")
    logger.info("New unified structure:")
    logger.info("  ~/.mas/runs/          (run sessions)")
    logger.info("  ~/.mas/cache/traces/  (trace cache)")
    logger.info("  ~/.mas/cache/agents/  (agent caches)")
    logger.info("  ~/.mas/labs/          (lab results)")
    logger.info("")
    
    # Define migration mapping
    migrations = [
        (
            Path.home() / "mas-data" / "runs",
            Path.home() / ".mas" / "runs",
            "run sessions"
        ),
        (
            Path.home() / "mas-data" / "trace-cache",
            Path.home() / ".mas" / "cache" / "traces",
            "mas-data trace cache"
        ),
        (
            Path.home() / ".mas-lab" / "data" / "trace-cache",
            Path.home() / ".mas" / "cache" / "traces",
            "mas-lab trace cache"
        ),
        (
            Path.home() / ".mas-lab" / "labs",
            Path.home() / ".mas" / "labs",
            "lab experiment results"
        ),
        (
            Path.home() / ".mas-cache",
            Path.home() / ".mas" / "cache" / "agents",
            "agent caches"
        ),
    ]
    
    success = True
    migrated_count = 0
    
    for src, dst, desc in migrations:
        if src.exists() and any(src.iterdir()):
            if migrate_directory(src, dst, desc):
                migrated_count += 1
            else:
                success = False
    
    logger.info("")
    if migrated_count > 0:
        logger.info("✓ Migrated %d director%s successfully", 
                   migrated_count, "y" if migrated_count == 1 else "ies")
    
    # Create default config file
    config_path = Path.home() / ".mas" / "config.yaml"
    if not config_path.exists():
        config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(config_path, "w") as f:
            f.write("""# MAS User Configuration
# See: https://github.com/outshift-open/mas-lab/blob/main/docs/user-config.md

apiVersion: mas.config/v1
kind: UserConfig

# Default infrastructure bundle (format: library:bundle-id)
# Uncomment and set when you install a library with infra bundles:
# default_infra: standard:production

# Optional: override default directories
# runs_dir: ~/.mas/runs
# cache_dir: ~/.mas/cache
# labs_dir: ~/.mas/labs
""")
        logger.info("✓ Created default config: ~/.mas/config.yaml")
    
    logger.info("")
    logger.info("Migration complete!")
    logger.info("=" * 70)
    logger.info("")
    
    return True


def cleanup_empty_old_directories() -> None:
    """Remove empty old directories after successful migration."""
    old_roots = [
        Path.home() / "mas-data",
        Path.home() / ".mas-lab",
        Path.home() / ".mas-cache",
    ]
    
    for root in old_roots:
        if root.exists():
            try:
                # Try to remove directory and all empty parent directories
                root.rmdir()
                logger.info("Removed empty directory: %s", root)
            except OSError:
                # Directory not empty or has subdirectories
                pass


if __name__ == "__main__":
    # Allow running as a standalone migration script
    logging.basicConfig(
        level=logging.INFO,
        format="%(message)s"
    )
    
    print("MAS Directory Migration Tool")
    print("=" * 70)
    print()
    
    old_dirs = detect_old_directories()
    
    if not old_dirs:
        print("✓ No old directories detected. Your setup is already up to date!")
        print()
        exit(0)
    
    print("The following old directories were detected:")
    print()
    for path, desc in old_dirs:
        # Calculate size
        total_size = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
        size_mb = total_size / (1024 * 1024)
        print(f"  {path}")
        print(f"    → {desc} ({size_mb:.1f} MB)")
    
    print()
    print("These will be migrated to the new unified structure:")
    print("  ~/.mas/runs/")
    print("  ~/.mas/cache/traces/")
    print("  ~/.mas/cache/agents/")
    print("  ~/.mas/labs/")
    print()
    
    response = input("Proceed with migration? [y/N] ")
    
    if response.lower() in ("y", "yes"):
        print()
        run_migration_if_needed()
        cleanup_empty_old_directories()
        print()
        print("✓ Migration complete!")
        print()
        print("You can now remove old directories manually if they're empty:")
        print("  rm -rf ~/mas-data ~/.mas-lab ~/.mas-cache")
    else:
        print()
        print("Migration cancelled. You can run this script again later:")
        print("  python -m mas.runtime.migration")
        print()
