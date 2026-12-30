"""Site Manager tools (hosts, sites, devices, ISP metrics, SD-WAN), served from here.

They need their own key, UNIFI_SITEMANAGER_API_KEY; without it each one says so.
"""

from unifi_network_mcp.site_manager import register_site_manager_tools

register_site_manager_tools()
