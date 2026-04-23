"""
Visualization with plotnine (ggplot2 for Python).

Generates publication-quality plots for benchmark results.
"""

from pathlib import Path
from typing import Optional, List
import pandas as pd

try:
    from plotnine import (
        ggplot, aes, geom_point, geom_line, geom_bar, geom_boxplot,
        geom_errorbar, facet_wrap, theme_minimal, theme, labs,
        scale_color_brewer, scale_fill_brewer, element_text, ggsave
    )
    PLOTNINE_AVAILABLE = True
except ImportError:
    PLOTNINE_AVAILABLE = False


class ResultVisualizer:
    """
    Visualize benchmark results with plotnine.
    
    Generates:
    - Latency distributions
    - Pattern comparisons
    - Success rates
    - Token usage
    """
    
    def __init__(self, output_dir: Path):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        
        if not PLOTNINE_AVAILABLE:
            print("Warning: plotnine not available. Install with: pip install plotnine")
    
    def plot_latency_distribution(
        self,
        df: pd.DataFrame,
        output_name: str = "latency_distribution.svg"
    ) -> Optional[Path]:
        """Plot latency distribution per pattern."""
        if not PLOTNINE_AVAILABLE or df.empty:
            return None
        
        plot = (
            ggplot(df, aes(x="pattern", y="latency_ms", fill="pattern"))
            + geom_boxplot()
            + labs(
                title="Latency Distribution by Pattern",
                x="Pattern",
                y="Latency (ms)"
            )
            + theme_minimal()
            + theme(axis_text_x=element_text(rotation=45, hjust=1))
            + scale_fill_brewer(type="qual", palette="Set2")
        )
        
        output_path = self.output_dir / output_name
        ggsave(plot, filename=str(output_path), dpi=300, width=8, height=6)
        return output_path
    
    def plot_success_rate(
        self,
        df: pd.DataFrame,
        output_name: str = "success_rate.svg"
    ) -> Optional[Path]:
        """Plot success rate per pattern."""
        if not PLOTNINE_AVAILABLE or df.empty:
            return None
        
        # Compute success rate
        success_df = df.groupby("pattern").agg({
            "success": ["sum", "count"]
        }).reset_index()
        success_df.columns = ["pattern", "successes", "total"]
        success_df["success_rate"] = success_df["successes"] / success_df["total"]
        
        plot = (
            ggplot(success_df, aes(x="pattern", y="success_rate", fill="pattern"))
            + geom_bar(stat="identity")
            + labs(
                title="Success Rate by Pattern",
                x="Pattern",
                y="Success Rate"
            )
            + theme_minimal()
            + theme(axis_text_x=element_text(rotation=45, hjust=1))
            + scale_fill_brewer(type="qual", palette="Set2")
        )
        
        output_path = self.output_dir / output_name
        ggsave(plot, filename=str(output_path), dpi=300, width=8, height=6)
        return output_path
    
    def plot_pattern_comparison(
        self,
        df: pd.DataFrame,
        metrics: List[str] = ["latency_ms", "total_tokens", "tool_calls"],
        output_name: str = "pattern_comparison.svg"
    ) -> Optional[Path]:
        """Plot multi-metric pattern comparison."""
        if not PLOTNINE_AVAILABLE or df.empty:
            return None
        
        # Filter available metrics
        available_metrics = [m for m in metrics if m in df.columns]
        if not available_metrics:
            return None
        
        # Compute means with error bars
        stats = df.groupby("pattern")[available_metrics].agg(["mean", "std"]).reset_index()
        
        # Reshape for faceting
        plot_data = []
        for metric in available_metrics:
            pattern_col = stats["pattern"]
            mean_col = stats[(metric, "mean")]
            std_col = stats[(metric, "std")]
            
            for i in range(len(stats)):
                plot_data.append({
                    "pattern": pattern_col.iloc[i],
                    "metric": metric,
                    "mean": mean_col.iloc[i],
                    "std": std_col.iloc[i]
                })
        
        plot_df = pd.DataFrame(plot_data)
        
        plot = (
            ggplot(plot_df, aes(x="pattern", y="mean", fill="pattern"))
            + geom_bar(stat="identity")
            + geom_errorbar(aes(ymin="mean - std", ymax="mean + std"), width=0.2)
            + facet_wrap("~metric", scales="free_y")
            + labs(
                title="Pattern Comparison",
                x="Pattern",
                y="Value"
            )
            + theme_minimal()
            + theme(axis_text_x=element_text(rotation=45, hjust=1))
            + scale_fill_brewer(type="qual", palette="Set2")
        )
        
        output_path = self.output_dir / output_name
        ggsave(plot, filename=str(output_path), dpi=300, width=12, height=8)
        return output_path
    
    def plot_pareto_frontier(
        self,
        df: pd.DataFrame,
        x_metric: str = "latency_ms",
        y_metric: str = "relevancy_score",
        output_name: str = "pareto_frontier.svg"
    ) -> Optional[Path]:
        """
        Plot Pareto frontier.
        
        Args:
            df: DataFrame with metrics
            x_metric: Metric to minimize (e.g., latency)
            y_metric: Metric to maximize (e.g., relevancy)
        """
        if not PLOTNINE_AVAILABLE or df.empty:
            return None
        
        if x_metric not in df.columns or y_metric not in df.columns:
            return None
        
        # Compute average per pattern
        avg_df = df.groupby("pattern")[[x_metric, y_metric]].mean().reset_index()
        
        # Find Pareto frontier (minimize x, maximize y)
        sorted_df = avg_df.sort_values(y_metric, ascending=False)
        pareto_points = []
        min_x = float("inf")
        
        for _, row in sorted_df.iterrows():
            if row[x_metric] < min_x:
                pareto_points.append(row.to_dict())
                min_x = row[x_metric]
        
        pareto_df = pd.DataFrame(pareto_points)
        
        plot = (
            ggplot(avg_df, aes(x=x_metric, y=y_metric, color="pattern", label="pattern"))
            + geom_point(size=4)
        )
        
        if not pareto_df.empty:
            plot = plot + geom_line(data=pareto_df, color="red", linetype="dashed", size=1)
        
        plot = (
            plot
            + labs(
                title="Pareto Frontier: Latency vs Quality",
                x=x_metric.replace("_", " ").title(),
                y=y_metric.replace("_", " ").title()
            )
            + theme_minimal()
            + scale_color_brewer(type="qual", palette="Set1")
        )
        
        output_path = self.output_dir / output_name
        ggsave(plot, filename=str(output_path), dpi=300, width=10, height=6)
        return output_path
    
    def plot_all(self, df: pd.DataFrame) -> dict[str, Path]:
        """Generate all standard plots."""
        plots = {}
        
        plots["latency_dist"] = self.plot_latency_distribution(df)
        plots["success_rate"] = self.plot_success_rate(df)
        plots["comparison"] = self.plot_pattern_comparison(df)
        
        if "relevancy_score" in df.columns:
            plots["pareto"] = self.plot_pareto_frontier(df)
        
        # Filter None values
        return {k: v for k, v in plots.items() if v is not None}
