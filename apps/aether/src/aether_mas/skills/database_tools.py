from typing import List, Dict, Any, Optional
from aether_agents.common.base_native_agent import BaseNativeAgent

class DatabaseTools:
    """Tools for querying the graph database (NDM)."""

    def __init__(self, agent: BaseNativeAgent):
        self.agent = agent

    def query_ipv6_routes(self, device_name: str, snapshot_uuid: str, prefix: str) -> List[Dict[str, Any]]:
        """
        Fetch IPv6 route entries from a specific device for a given prefix.
        
        Args:
            device_name: The hostname of the device.
            snapshot_uuid: The UUID of the snapshot to query.
            prefix: The IPv6 prefix to search for (e.g., "fd7c:3f00:f00::/40").
            
        Returns:
            List of route entries matching the prefix.
        """
        query_template = """
        WITH device, network-instance
        FOR d IN device
        FILTER d.device_name == @device_name AND d.metadata.source_data.snapshot_uuid == @snapshot_uuid
        FOR ni IN 1..1 OUTBOUND d NI_owns
        FILTER ni.afts != null AND ni.afts["ipv6-unicast"] != null
        FOR ipv6_entry IN ni.afts["ipv6-unicast"].`ipv6-entry`
        FILTER ipv6_entry.state != null AND ipv6_entry.state.prefix == @prefix
        RETURN {
            prefix: ipv6_entry.state.prefix,
            next_hop_group: ipv6_entry.state.`next-hop-group`,
            entry_metadata: ipv6_entry.state.`entry-metadata`
        }
        """
        
        bind_vars = {
            "device_name": device_name,
            "snapshot_uuid": snapshot_uuid,
            "prefix": prefix
        }
        
        # Agents usually have access to a db_client or similar mechanism to run queries.
        # Assuming self.agent.db_client exists or similar interface.
        # If not, this logic needs to use the appropriate AQL execution method available in the runtime.
        try:
            # Reusing the existing pattern if any, otherwise assuming standard ArangoDB client usage
            cursor = self.agent.db.aql.execute(query_template, bind_vars=bind_vars)
            return list(cursor)
        except Exception as e:
            self.agent.logger.error(f"Failed to query IPv6 routes: {str(e)}")
            return []
