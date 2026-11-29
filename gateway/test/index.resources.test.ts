import { createExecutionContext, waitOnExecutionContext } from "cloudflare:test";
import { describe, expect, it } from "vitest";
import { createMcpHandler } from "agents/mcp/server";
import { buildServer } from "../src/index.js";

const ENV = {
  CHARTER_CORE_URL: "https://core.example.com",
  CF_ACCESS_CLIENT_ID: "cf-id",
  CF_ACCESS_CLIENT_SECRET: "cf-secret",
} as never; // only the fields coreConfig() reads

async function instructionsFor(env: unknown): Promise<string | undefined> {
  const req = new Request("https://gw.example.com/mcp", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json, text/event-stream" },
    body: JSON.stringify({
      jsonrpc: "2.0",
      id: 1,
      method: "initialize",
      params: { protocolVersion: "2025-11-25", capabilities: {}, clientInfo: { name: "t", version: "0" } },
    }),
  });
  const ctx = createExecutionContext();
  const res = await createMcpHandler(() => buildServer(env as never, "t"), { route: "/mcp" })(req, env as never, ctx);
  await waitOnExecutionContext(ctx);
  const body = await res.text();
  const line = res.headers.get("Content-Type")?.includes("text/event-stream")
    ? body.split("\n").filter((l) => l.startsWith("data:")).pop()!.slice(5)
    : body;
  return JSON.parse(line).result.instructions;
}

describe("CHARTER_INSTRUCTIONS", () => {
  it("sends deployment instructions at initialize, and none when unset", async () => {
    expect(await instructionsFor({ ...(ENV as object), CHARTER_INSTRUCTIONS: "use x.y" })).toBe("use x.y");
    expect(await instructionsFor(ENV)).toBeUndefined();
  });
});
