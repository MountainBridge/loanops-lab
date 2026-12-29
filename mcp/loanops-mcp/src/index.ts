#!/usr/bin/env node
/**
 * stdio entry point. Claude Code (via .mcp.json) or any MCP client launches this process and talks
 * JSON-RPC over stdin/stdout. Never console.log here: stdout belongs to the protocol. Logs go to stderr.
 *
 * Env: ORIGINATION_URL (default http://localhost:8000), PAYMENTS_URL (default http://localhost:8081),
 *      LOANOPS_REPO (repo root, for policy://rules), LOANOPS_HTTP_TIMEOUT_MS (default 5000).
 */
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { configFromEnv } from "./http.js";
import { createServer } from "./server.js";

const cfg = configFromEnv();
const server = createServer(cfg);
await server.connect(new StdioServerTransport());
console.error(`loanops-mcp ready (origination ${cfg.originationUrl}, payments ${cfg.paymentsUrl})`);
