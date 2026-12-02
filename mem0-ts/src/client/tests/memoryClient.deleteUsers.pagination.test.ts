/// <reference types="jest" />

jest.mock("../telemetry", () => ({
  captureClientEvent: jest.fn().mockResolvedValue(undefined),
  generateHash: () => "test-identity",
  isTelemetryEnabled: () => false,
  telemetry: { captureIdentify: jest.fn() },
}));

import { MemoryClient } from "../mem0";

describe("MemoryClient.deleteUsers pagination", () => {
  let pages: Record<
    number,
    { results?: any[]; next?: string | null; status?: number }
  >;
  let events: string[];
  let entityUrls: URL[];
  let key = 0;
  const host = "https://mem0.example";
  const entity = (name: string, type = "user") => ({
    id: `entity-${name}`,
    name,
    type,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    owner: "test-owner",
    total_memories: 0,
  });
  const client = () =>
    new MemoryClient({ apiKey: `delete-pages-${key++}`, host });

  beforeEach(() => {
    pages = { 1: { results: [], next: null } };
    events = [];
    entityUrls = [];
    jest
      .spyOn(globalThis, "fetch")
      .mockImplementation(async (input, options) => {
        const url = new URL(String(input));
        if (url.pathname === "/v1/ping/") {
          return Response.json({ status: "ok" });
        }
        if (url.pathname === "/v1/entities/") {
          entityUrls.push(url);
          const page = Number(url.searchParams.get("page") || 1);
          events.push(`GET ${page}`);
          const result = pages[page];
          if (!result) throw new Error(`Unexpected entity page ${page}`);
          return Response.json(
            result.status
              ? { detail: "temporary listing failure" }
              : {
                  count: Object.values(pages).reduce(
                    (total, value) =>
                      total +
                      (value.results?.length ?? 0) +
                      (value.status ? 1 : 0),
                    0,
                  ),
                  previous:
                    page > 1 ? `${host}/v1/entities/?page=${page - 1}` : null,
                  ...result,
                },
            { status: result.status || 200 },
          );
        }
        if (
          options?.method === "DELETE" &&
          url.pathname.startsWith("/v2/entities/")
        ) {
          events.push(`DELETE ${url.pathname}`);
          return Response.json({ message: "deleted" });
        }
        throw new Error(`Unexpected request ${url}`);
      });
  });

  afterEach(() => {
    jest.restoreAllMocks();
  });

  it("enumerates every page before deleting any entity", async () => {
    pages = {
      1: { results: [entity("alice/one")], next: "/v1/entities/?page=2" },
      2: {
        results: [entity("agent one", "agent")],
        next: `${host}/v1/entities/?page=3`,
      },
      3: { results: [entity("run-1", "run")], next: null },
    };

    await expect(client().deleteUsers()).resolves.toEqual({
      message: "All users, agents, apps and runs deleted.",
    });

    expect(events).toEqual([
      "GET 1",
      "GET 2",
      "GET 3",
      "DELETE /v2/entities/user/alice%2Fone/",
      "DELETE /v2/entities/agent/agent%20one/",
      "DELETE /v2/entities/run/run-1/",
    ]);
  });

  it("continues through an empty intermediate page", async () => {
    pages = {
      1: { results: [entity("alice")], next: "/v1/entities/?page=2" },
      2: { results: [], next: "/v1/entities/?page=3" },
      3: { results: [entity("bob")], next: null },
    };

    await client().deleteUsers();

    expect(events).toEqual([
      "GET 1",
      "GET 2",
      "GET 3",
      "DELETE /v2/entities/user/alice/",
      "DELETE /v2/entities/user/bob/",
    ]);
  });

  it("does not begin deletion if a later listing page fails", async () => {
    pages = {
      1: { results: [entity("alice")], next: "/v1/entities/?page=2" },
      2: { status: 503 },
    };

    await expect(client().deleteUsers()).rejects.toThrow(
      /temporary listing failure/,
    );
    expect(events).toEqual(["GET 1", "GET 2"]);
  });

  it("preserves explicit entity deletion without enumeration", async () => {
    await expect(client().deleteUsers({ agentId: "agent-1" })).resolves.toEqual(
      { message: "Entity deleted successfully." },
    );

    expect(events).toEqual(["DELETE /v2/entities/agent/agent-1/"]);
  });

  it("rejects foreign-origin next links without fetching or deleting", async () => {
    pages = {
      1: { results: [], next: "https://other.example/v1/entities/?page=2" },
    };

    await expect(client().deleteUsers()).rejects.toThrow();

    expect(events).toEqual(["GET 1"]);
    expect(
      jest
        .mocked(globalThis.fetch)
        .mock.calls.every(([input]) => new URL(String(input)).origin === host),
    ).toBe(true);
  });

  it("preserves project and organization scope in query-relative next links", async () => {
    pages = {
      1: {
        results: [entity("alice")],
        next: "?page=2&org_id=org-one&project_id=project-one",
      },
      2: { results: [entity("bob")], next: "?page=3" },
      3: { results: [entity("carol")], next: null },
    };

    await client().deleteUsers();

    expect(entityUrls).toHaveLength(3);
    for (const url of entityUrls.slice(1)) {
      expect(url.searchParams.get("org_id")).toBe("org-one");
      expect(url.searchParams.get("project_id")).toBe("project-one");
    }
    expect(events.slice(0, 3)).toEqual(["GET 1", "GET 2", "GET 3"]);
  });

  it("preserves the empty-entity error", async () => {
    await expect(client().deleteUsers()).rejects.toThrow(
      "No entities to delete",
    );

    expect(events).toEqual(["GET 1"]);
  });
});
