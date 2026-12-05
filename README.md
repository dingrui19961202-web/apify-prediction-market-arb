# Prediction Market Odds & Arbitrage Scraper (Polymarket + Kalshi + Manifold)

Real-time unified API & cross-exchange arbitrage detector across **Polymarket**, **Kalshi**, and **Manifold Markets**. Built for quant traders, AI trading agents (MCP-ready), and forecasting researchers.

## Key Features
- **3 Major Exchanges in One Unified Schema**: Normalizes `yesProb`, `noProb`, `volumeUsd`, `volume24hUsd`, `liquidityUsd`, `closeTime`, and direct URLs across Polymarket, Kalshi, and Manifold.
- **Built-in Cross-Exchange Arbitrage Scanner**: Automatically matches overlapping event questions across platforms and highlights live probability spreads (`spreadPct`, `buyYesOn`, `buyNoOn`).
- **Blazing Fast & Zero Proxy Overhead**: Queries official public exchange endpoints directly — sub-3-second runtime and ultra-low compute cost.
- **AI Agent / MCP Compatible**: Clean flat JSON records ready for LangChain, CrewAI, n8n, Make, or Model Context Protocol workflows.
