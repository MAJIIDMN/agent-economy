"""Agents that sell data over x402, buy it under caps, and rate each other on ERC-8004.

The reusable trust layer is agent-trust-kit (`agenttrust`); this package holds the experiment:
the market simulation, the World Bank validator, the demos, the web export and the CLI.
"""

__version__ = "0.2.0"

# The live agent: mcp-open-data, registered on Base Sepolia as ERC-8004 agent #11147.
AGENT_ID = 11147
# Where scans and the index start: just before agent #11147 was registered (block 68,681,476).
INDEX_FROM_BLOCK = 68_681_000
