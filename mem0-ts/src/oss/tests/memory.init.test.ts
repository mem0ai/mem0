/**
 * OSS Memory unit tests — constructor, initialization, config validation, reset.
 * Mocks LLM/Embedder at module level. No API keys needed.
 */
/// <reference types="jest" />
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { MongoDB } from "../src/vector_stores/mongodb";
import { Memory } from "../src/memory";
import type { MemoryConfig, SearchResult } from "../src/types";

jest.setTimeout(15000);

// Mock Google modules to prevent @google/genai crash in CI
jest.mock("../src/embeddings/google", () => ({
  GoogleEmbedder: jest.fn(),
}));
jest.mock("../src/llms/google", () => ({
  GoogleLLM: jest.fn(),
}));

// ─── Content-based LLM mock (V3 additive extraction pipeline) ─────────
jest.mock("../src/llms/openai", () => ({
  OpenAILLM: jest.fn().mockImplementation(() => ({
    generateResponse: jest
      .fn()
      .mockImplementation(
        (messages: Array<{ role: string; content: string }>) => {
          const userMsg = messages.find((m) => m.role === "user");
          const content = userMsg?.content ?? "";
          const newMsgMatch = content.match(
            /## New Messages\n([\s\S]*?)(?=\n##|$)/,
          );
          const extracted = newMsgMatch ? newMsgMatch[1].trim() : "test fact";
          return JSON.stringify({
            memory: [
              {
                id: "0",
                text: extracted,
                attributed_to: "user",
              },
            ],
          });
        },
      ),
  })),
}));

const mockEmbedding = new Array(1536).fill(0.1);
jest.mock("../src/embeddings/openai", () => ({
  OpenAIEmbedder: jest.fn().mockImplementation(() => ({
    embed: jest.fn().mockResolvedValue(mockEmbedding),
    embedBatch: jest
      .fn()
      .mockImplementation((texts: string[]) =>
        Promise.resolve(texts.map(() => mockEmbedding)),
      ),
    embeddingDims: 1536,
  })),
}));

function createMemory(overrides: Partial<MemoryConfig> = {}): Memory {
  return new Memory({
    version: "v1.1",
    embedder: {
      provider: "openai",
      config: { apiKey: "test-key", model: "text-embedding-3-small" },
    },
    vectorStore: {
      provider: "memory",
      config: { collectionName: "test-init", dimension: 1536 },
    },
    llm: {
      provider: "openai",
      config: { apiKey: "test-key", model: "gpt-5-mini" },
    },
    historyDbPath: ":memory:",
    ...overrides,
  });
}

describe("Memory - Initialization", () => {
  test("constructs without throwing with valid config", () => {
    expect(() => createMemory()).not.toThrow();
  });

  test("fromConfig creates instance from config dict", () => {
    const config = {
      version: "v1.1",
      embedder: {
        provider: "openai",
        config: { apiKey: "test-key", model: "text-embedding-3-small" },
      },
      vectorStore: {
        provider: "memory",
        config: { collectionName: "test", dimension: 1536 },
      },
      llm: {
        provider: "openai",
        config: { apiKey: "test-key", model: "gpt-5-mini" },
      },
    };
    const mem = Memory.fromConfig(config);
    expect(mem).toBeInstanceOf(Memory);
  });

  test("fromConfig throws on invalid config", () => {
    expect(() => Memory.fromConfig({ invalid: true } as any)).toThrow();
  });

  test("disableHistory=true uses DummyHistoryManager (no crash on history)", async () => {
    const mem = createMemory({ disableHistory: true });
    // If DummyHistoryManager is used, history returns [] without error
    const result = await mem.history("nonexistent-id");
    expect(Array.isArray(result)).toBe(true);
  });
});

describe("Memory - reset()", () => {
  test("reset clears all stored memories", async () => {
    const mem = createMemory();
    const userId = `reset_test_${Date.now()}`;

    await mem.add("Remember this fact", { userId });
    const before: SearchResult = await mem.getAll({
      filters: { user_id: userId },
    });
    expect(before.results.length).toBeGreaterThan(0);

    await mem.reset();

    const after: SearchResult = await mem.getAll({
      filters: { user_id: userId },
    });
    expect(after.results).toHaveLength(0);
  });

  test.each([false, true])(
    "reset clears entity links after reopening the database (warm=%s)",
    async (warm) => {
      const dir = mkdtempSync(join(tmpdir(), "mem0-reset-"));
      const open = () =>
        createMemory({
          vectorStore: {
            provider: "memory",
            config: { dimension: 1536, dbPath: join(dir, "facts.db") },
          },
          historyDbPath: join(dir, "history.db"),
        });
      const filters = { user_id: "u1" };
      let mem = open();
      try {
        const first = await mem.add('I visited "Green Valley".', {
          userId: "u1",
        });
        const oldId = first.results[0].id;
        await mem.close();
        mem = open();
        if (warm) await mem.search('"Green Valley"', { filters });

        await mem.reset();
        const primary = await mem.getAll({ filters });
        const [rows] = await (await mem["getEntityStore"]()).list(filters);
        const stale = rows.some((r) =>
          r.payload.linkedMemoryIds.includes(oldId),
        );
        expect(primary.results).toHaveLength(0);
        expect(stale).toBe(false);
      } finally {
        await mem.close();
        rmSync(dir, { recursive: true, force: true });
      }
    },
  );

  test("reset does not create a missing entity database", async () => {
    const dir = mkdtempSync(join(tmpdir(), "mem0-reset-"));
    const mem = createMemory({
      vectorStore: {
        provider: "memory",
        config: { dimension: 1536, dbPath: join(dir, "facts.db") },
      },
      historyDbPath: join(dir, "history.db"),
    });
    try {
      await mem.reset();
      expect(existsSync(join(dir, "facts_entities.db"))).toBe(false);
    } finally {
      await mem.close();
      rmSync(dir, { recursive: true, force: true });
    }
  });
});

const mockQuery = jest.fn().mockResolvedValue({ rows: [] });
const mockClients: { end: jest.Mock; query: jest.Mock }[] = [];
jest.mock("pg", () => ({
  Client: jest.fn().mockImplementation(() => {
    const client = {
      connect: jest.fn(),
      query: jest.fn(mockQuery),
      end: jest.fn(),
    };
    mockClients.push(client);
    return client;
  }),
  escapeIdentifier: (name: string) => `"${name}"`,
}));

describe("Memory - store lifecycle", () => {
  beforeEach(() => {
    mockClients.length = 0;
  });

  function createPgMemory() {
    return createMemory({
      disableHistory: true,
      vectorStore: {
        provider: "pgvector",
        config: {
          collectionName: "memories",
          dimension: 1536,
          connectionString: "postgresql://localhost/test",
        },
      },
    });
  }

  test("a failed setup query releases the connected client before retry", async () => {
    mockQuery.mockRejectedValueOnce(new Error("extension creation denied"));
    const mem = createPgMemory();
    await mem["_initPromise"];
    expect(mockClients).toHaveLength(1);
    expect(mockClients[0].end).toHaveBeenCalledTimes(1);

    await mem.history("retry");
    expect(mockClients).toHaveLength(2);
    expect(mockClients[1].end).not.toHaveBeenCalled();
    await mem.close();
    expect(mockClients[0].end).toHaveBeenCalledTimes(1);
    expect(mockClients[1].end).toHaveBeenCalledTimes(1);
  });

  test("reset closes both pgvector clients and close preserves the new collection", async () => {
    const mem = createPgMemory();
    await mem.history("first");
    await mem["getEntityStore"]();
    expect(mockClients).toHaveLength(2);
    await mem.reset();
    expect(mockClients).toHaveLength(3);
    const [primary, entities, replacement] = mockClients;
    expect(primary.end).toHaveBeenCalledTimes(1);
    expect(entities.end).toHaveBeenCalledTimes(1);
    expect(replacement.end).not.toHaveBeenCalled();
    replacement.query.mockClear();
    await Promise.all([mem.close(), mem.close()]);
    expect(replacement.end).toHaveBeenCalledTimes(1);
    expect(replacement.query).not.toHaveBeenCalled();
    expect(mockClients).toHaveLength(3);
    await expect(mem.history("after")).rejects.toThrow("Memory is closed");
    await expect(mem.reset()).rejects.toThrow("Memory is closed");
  });

  test("reset rebuilds a usable store even if the old client fails to close", async () => {
    const mem = createPgMemory();
    await mem.history("first");
    const [primary] = mockClients;
    primary.end.mockRejectedValueOnce(new Error("end failed"));

    await expect(mem.reset()).resolves.toBeUndefined();
    expect(primary.end).toHaveBeenCalledTimes(1);
    expect(mockClients).toHaveLength(2);

    const replacement = mockClients[1];
    replacement.query.mockClear();
    const id = "00000000-0000-0000-0000-000000000001";
    await expect(mem.get(id)).resolves.toBeNull();
    expect(replacement.query).toHaveBeenCalledWith(expect.any(String), [id]);
    await mem.close();
  });

  test("closing immediately waits for initialization and closes history", async () => {
    const mem = createMemory();
    const historyClose = jest.spyOn(mem["db"], "close");
    await mem.close();
    expect(historyClose).toHaveBeenCalledTimes(1);
    expect(mem["_entityStore"]).toBeUndefined();
  });

  test("a failed close still releases the other store and history", async () => {
    const mem = createMemory({ disableHistory: true });
    await mem.history("first");
    const entities = await mem["getEntityStore"]();
    const entityClose = jest.spyOn(entities, "close");
    const historyClose = jest.spyOn(mem["db"], "close");
    jest.spyOn(mem["vectorStore"], "close").mockImplementation(() => {
      throw new Error("close failed");
    });
    await expect(mem.close()).rejects.toThrow("close failed");
    expect(entityClose).toHaveBeenCalledTimes(1);
    expect(historyClose).toHaveBeenCalledTimes(1);
  });

  test("MongoDB leaves a caller-provided client open", async () => {
    const client = { db: jest.fn(), close: jest.fn() };
    const store = new MongoDB({ client, collectionName: "test" });
    await store["ensureClient"]();
    await store.close();
    expect(client.close).not.toHaveBeenCalled();
  });
});
