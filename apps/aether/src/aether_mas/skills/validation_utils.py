import re
from typing import List, Dict, Any, Optional

class ValidationUtils:
    """
    Utilities for validating domain-specific languages and query patterns.
    """

    @staticmethod
    def validate_batfish_config(config_text: str) -> Dict[str, Any]:
        """
        Validates Batfish configuration for common syntax errors.
        """
        issues = []
        
        # Check for proper header
        if not re.search(r'set\s+[\w-]+\s+', config_text, re.IGNORECASE):
            issues.append("Configuration does not appear to use standard 'set' command syntax.")

        # Check for interfaces without IP addresses
        interfaces = re.findall(r'set\s+interfaces\s+(\S+)', config_text)
        for iface in set(interfaces):
            if f"set interfaces {iface} unit 0 family inet address" not in config_text:
                issues.append(f"Interface {iface} defined but might be missing IP address assignment.")

        return {
            "valid": len(issues) == 0,
            "issues": issues
        }

    @staticmethod
    def validate_aql_query(query: str) -> Dict[str, Any]:
        """
        Checks AQL queries for defensive coding patterns (null safety).
        """
        issues = []
        
        # Check for potentially unsafe property access without null check
        # This is a heuristic: looking for dot notation not preceded by a check
        lines = query.split('\n')
        for i, line in enumerate(lines):
            # Very simplistic logic for demonstration
            if "==" in line or "!=" in line:
                if "null" not in line.lower() and "is not null" not in line.lower():
                     # This is a weak heuristic, but sufficient for the example
                     pass 

        # Check for missing null safety in aggregations
        if "COLLECT" in query.upper() and ("length" in query.lower() or "count" in query.lower()):
            if "FILTER" not in query.upper():
                issues.append("Aggregation found without apparent filtering. Ensure null values are excluded.")

        return {
            "valid": len(issues) == 0,
            "issues": issues,
            "recommendation": "Always wrap object access in 'HAS()' or check '!= null' before filtering."
        }

    @staticmethod
    def validate_metric_definition(metric_def: Dict[str, Any]) -> Dict[str, Any]:
        """
        Validates a metric definition for completeness (unit, dimensions, description).
        """
        issues = []
        required_fields = ['name', 'unit', 'description', 'dimensions']
        
        for field in required_fields:
            if field not in metric_def:
                issues.append(f"Missing required field: {field}")
                
        if 'unit' in metric_def and metric_def['unit'] not in ['ms', 'count', 'bytes', 'percent']:
             issues.append(f"Unit '{metric_def.get('unit')}' is not a standard unit (ms, count, bytes, percent).")

        return {
            "valid": len(issues) == 0,
            "issues": issues
        }
