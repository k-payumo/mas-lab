from typing import Dict

class MetricsTools:
    """Tools for calculating agent performance metrics."""
    
    @staticmethod
    def calculate_metrics(
        total_queries: int,
        successful_queries: int,
        failed_queries: int,
        redundant_queries: int,
        total_tool_calls: int,
        spurious_tool_calls: int,
        bugs_detected: int,
        total_scenarios: int
    ) -> Dict[str, float]:
        """
        Calculates agent performance metrics standard for network verification tasks.
        
        Args:
            total_queries (int): Total number of queries executed.
            successful_queries (int): Number of queries that returned valid results.
            failed_queries (int): Number of queries that failed or returned errors.
            redundant_queries (int): Number of queries that repeated information.
            total_tool_calls (int): Total tool invocations.
            spurious_tool_calls (int): Tool calls that provided no value.
            bugs_detected (int): Number of bugs/issues correctly identified.
            total_scenarios (int): Number of test scenarios run.
            
        Returns:
            Dict[str, float]: Calculated metrics (success_rate, bug_detection_rate, redundancy_rate, cq_score).
        """
        
        # 1. Success Rate
        success_rate = successful_queries / total_queries if total_queries > 0 else 0.0
        
        # 2. Bug Detection Rate
        # Assumes 1 bug per scenario for normalization context
        bug_detection_rate = bugs_detected / total_scenarios if total_scenarios > 0 else 0.0
        
        # 3. Redundancy Rate
        redundancy_rate = redundant_queries / total_queries if total_queries > 0 else 0.0
        
        # 4. Cost-Quality (Simplified)
        useful_ops = (successful_queries - redundant_queries) + (total_tool_calls - spurious_tool_calls)
        total_ops = total_queries + total_tool_calls
        cq_score = useful_ops / total_ops if total_ops > 0 else 0.0
        
        return {
            "success_rate": round(success_rate, 3),
            "bug_detection_rate": round(bug_detection_rate, 3),
            "redundancy_rate": round(redundancy_rate, 3),
            "cq_score": round(cq_score, 3)
        }
