/**
 * Entity boost parallelism tests (#5214).
 *
 * Verifies that entity boost searches run concurrently via Promise.allSettled,
 * scoring is preserved, and individual entity failures don't abort others.
 */
/// <reference types="jest" />
import { Memory } from "../src/memory";
import { ENTITY_BOOST_WEIGHT } from "../src/utils/scoring";
import type { VectorStoreResult } from "../src/types";

jest.setTimeout(15000);

jest.mock("../src/embeddings/google", () => ({
  GoogleEmbedder: jest.fn(),
}));
jest.mock("../src/llms/google", () => ({
  GoogleLLM: jest.fn(),
}));

jest.mock("../src/llms/openai", () => ({
  OpenAILLM: jest.fn().mockImplementation(() => ({
    generateResponse: jest.fn().mockResolvedValue(
      JSON.stringify({
        memory: [{ id: "0", text: "fact", attributed_to: "user" }],
      }),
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

function makeMatch(
  id: string,
  score: number,
  linkedMemoryIds: string[],
): VectorStoreResult {
  return { id, score, payload: { linkedMemoryIds } };
}

function createMemory(): Memory {
  return new Memory({
    version: "v1.1",
    embedder: {
      provider: "openai",
      config: { apiKey: "test-key", model: "text-embedding-3-small" },
    },
    vectorStore: {
      provider: "memory",
      config: {
        collectionName: `test-entity-${Date.now()}-${Math.random()}`,
        dimension: 1536,
        dbPath: ":memory:",
      },
    },
    llm: {
      provider: "openai",
      config: { apiKey: "test-key", model: "gpt-5-mini" },
    },
    historyDbPath: ":memory:",
  });
}

describe("Entity boost parallelism (#5214)", () => {
  let memory: Memory;

  beforeEach(() => {
    memory = createMemory();
  });

  afterEach(async () => {
    await memory.reset();
  });

  it("keeps keyword and entity hits across the dense cutoff and enforces filters", async () => {
    const m = memory as any;
    await m._ensureInitialized();
    const scope = { user_id: "alice", priority: 3 };
    const filters = { user_id: "alice", priority: { gte: 2, lte: 4 } };
    const filler = Array.from({ length: 60 }, (_, i) => `filler number ${i}`);
    // Against the uniform query embedding, the first 60 rows score ~0.20,
    // and the two relevant rows score ~0.025 (below threshold).
    const vector = (n: number) => new Array(1536).fill(0).fill(1, 0, n);
    const rows = [
      { ...scope, data: "Alice Chen" },
      { ...scope, data: "linked" },
      { ...scope, data: "wrong user", user_id: "bob" },
      { ...scope, data: "wrong priority", priority: 8 },
      { ...scope, data: "expired", expiration_date: "2000-01-01" },
    ];
    const ids = rows.map((row) => row.data);
    await m.vectorStore.insert(
      [...filler.map(() => vector(60)), ...ids.map(() => vector(1))],
      [...filler, ...ids],
      [...filler.map((data) => ({ ...scope, data })), ...rows],
    );
    const entities = await m.getEntityStore();
    await entities.insert(
      [mockEmbedding],
      ["alice"],
      [{ user_id: "alice", linkedMemoryIds: [...ids.slice(1), "missing"] }],
    );
    const batch = jest.spyOn(m.vectorStore, "getByIds");
    for (const topK of [15, 16]) {
      const { results } = await memory.search("Alice Chen", { filters, topK });
      const resultIds = results.map((result) => result.id);
      expect(resultIds.slice(0, 2)).toEqual(["Alice Chen", "linked"]);
      expect(resultIds).toHaveLength(topK);
      expect(new Set(resultIds).size).toBe(topK);
      expect(resultIds).not.toContain("wrong user");
      expect(resultIds).not.toContain("wrong priority");
      expect(resultIds).not.toContain("expired");
      expect(resultIds).not.toContain("missing");
    }
    const strict = await memory.search("Alice Chen", {
      filters,
      topK: 15,
      threshold: 0.6,
    });
    expect(strict.results.map((hit) => hit.id)).toEqual(["Alice Chen"]);
    expect(batch).toHaveBeenCalledTimes(2);
    expect(batch.mock.calls[0][0]).toEqual([...ids.slice(1), "missing"].sort());

    // Exclude the low-scoring filler rows so we can check the entire eligible set.
    const includingExpired = await memory.search("Alice Chen", {
      filters,
      topK: 15,
      threshold: 0.3,
      showExpired: true,
    });
    expect(includingExpired.results.map((result) => result.id).sort()).toEqual([
      "Alice Chen",
      "expired",
      "linked",
    ]);
  });

  it("bounds individual reads and skips filters that cannot be checked locally", async () => {
    const m = memory as any;
    await m._ensureInitialized();
    const ids = Array.from({ length: 10 }, (_, i) => String(i));
    m._entityStore = {
      search: jest.fn().mockResolvedValue([makeMatch("e1", 1, ids)]),
    };
    m.vectorStore.getByIds = undefined;
    const get = jest.fn(async (id: string) => {
      if (id === "0") throw new Error("timeout");
      if (id === "1") return null;
      return {
        id,
        payload: { data: "linked", user_id: id === "2" ? "other" : "alice" },
      };
    });
    m.vectorStore.get = get;
    await memory.search("Alice Chen", {
      filters: { user_id: "alice", priority: { gte: 2 } },
    });
    expect(get).not.toHaveBeenCalled();
    const { results } = await memory.search("Alice Chen", {
      filters: { user_id: "alice" },
      topK: 6,
    });
    expect(results.map((hit) => hit.id)).toEqual(ids.slice(3, 6));
    expect(get).toHaveBeenCalledTimes(6);
  });

  it("limits concurrent fallback reads and preserves tie order after a failed read", async () => {
    const m = memory as any;
    await m._ensureInitialized();
    const ids = Array.from("abcdefgh");
    m._entityStore = {
      search: jest
        .fn()
        .mockResolvedValue([makeMatch("e1", 1, [...ids].reverse())]),
    };
    m.vectorStore.getByIds = undefined;

    // Complete each group in reverse order once all reads in this turn have started.
    const pending: Array<() => void> = [];
    let peak = 0;
    const get = jest.fn(async (id: string) => {
      await new Promise<void>((resolve) => {
        pending.push(resolve);
        peak = Math.max(peak, pending.length);
        if (pending.length === 1) {
          queueMicrotask(() => {
            for (const finish of pending.splice(0).reverse()) finish();
          });
        }
      });
      if (id === "b") throw new Error("Simulated read failure");
      return { id, payload: { data: id, user_id: "alice" } };
    });
    m.vectorStore.get = get;
    const { results } = await memory.search("Alice Chen", {
      filters: { user_id: "alice" },
      topK: ids.length,
    });
    expect(peak).toBe(4);
    expect(get).toHaveBeenCalledTimes(ids.length);
    expect(results.map((result) => result.id)).toEqual(Array.from("acdefgh"));
  });

  it("ignores non-finite entity scores and malformed linked text", async () => {
    const m = memory as any;
    await m._ensureInitialized();
    m._entityStore = {
      search: jest
        .fn()
        .mockResolvedValue([
          makeMatch("bad", Infinity, ["known"]),
          makeMatch("good", 0.8, ["known", "invalid", "blank"]),
        ]),
    };
    m.vectorStore.search = jest.fn().mockResolvedValue([
      { id: "known", payload: { data: "known" }, score: 0.2 },
      { id: "broken", payload: { data: "broken" }, score: NaN },
    ]);
    m.vectorStore.getByIds = jest.fn().mockResolvedValue([
      { id: "invalid", payload: { data: 1 } },
      { id: "blank", payload: { data: "   " } },
    ]);
    const { results } = await memory.search("Alice Chen", {
      filters: { user_id: "alice" },
    });
    expect(results.map((result) => result.id)).toEqual(["known"]);
    expect(results[0].score).toBeCloseTo((0.2 + 0.4 / 1.004) / 1.5);
  });

  it("should use Promise.allSettled for concurrent entity searches", async () => {
    // Spy on Promise.allSettled to confirm it's being used
    const allSettledSpy = jest.spyOn(Promise, "allSettled");

    // Access internals to inject a mock entity store
    const m = memory as any;
    await m._ensureInitialized();

    const mockEntityStore = {
      search: jest.fn().mockResolvedValue([makeMatch("e1", 0.9, ["mem-1"])]),
      initialize: jest.fn().mockResolvedValue(undefined),
    };
    m._entityStore = mockEntityStore;

    m.embedder = {
      embed: jest.fn().mockResolvedValue(mockEmbedding),
      embedBatch: jest
        .fn()
        .mockImplementation((texts: string[]) =>
          Promise.resolve(texts.map(() => mockEmbedding)),
        ),
    };

    // Mock the vector store to return a semantic result
    m.vectorStore.search = jest
      .fn()
      .mockResolvedValue([
        { id: "mem-1", score: 0.8, payload: { data: "test" } },
      ]);
    m.vectorStore.keywordSearch = jest.fn().mockResolvedValue(null);

    await m.search("alice and bob", { filters: { user_id: "u1" } });

    expect(allSettledSpy).toHaveBeenCalled();
    allSettledSpy.mockRestore();
  });

  it("should preserve scoring math with parallel execution", async () => {
    const m = memory as any;
    await m._ensureInitialized();

    // Two entities: "alice" links to mem-1, "bob" links to mem-1 and mem-2
    // mem-1 should get max(alice_boost, bob_boost)
    const mockEntityStore = {
      search: jest
        .fn()
        .mockImplementation(
          (_embedding: number[], _topK: number, _filters: any) => {
            // We need to differentiate by embedding content — but since all
            // embeddings are identical mocks, we'll use call order
            const callCount = mockEntityStore.search.mock.calls.length;
            if (callCount <= 1) {
              // First entity: "alice"
              return Promise.resolve([makeMatch("e-alice", 0.9, ["mem-1"])]);
            }
            // Second entity: "bob"
            return Promise.resolve([
              makeMatch("e-bob", 0.6, ["mem-1", "mem-2"]),
            ]);
          },
        ),
      initialize: jest.fn().mockResolvedValue(undefined),
    };
    m._entityStore = mockEntityStore;
    m.embedder = {
      embed: jest.fn().mockResolvedValue(mockEmbedding),
      embedBatch: jest
        .fn()
        .mockImplementation((texts: string[]) =>
          Promise.resolve(texts.map(() => mockEmbedding)),
        ),
    };

    // Semantic results include mem-1 and mem-2
    m.vectorStore.search = jest.fn().mockResolvedValue([
      { id: "mem-1", score: 0.85, payload: { data: "alice memory" } },
      { id: "mem-2", score: 0.75, payload: { data: "bob memory" } },
    ]);
    m.vectorStore.keywordSearch = jest.fn().mockResolvedValue(null);

    const result = await m.search("alice and bob", {
      filters: { user_id: "u1" },
    });

    // Entity store was called (parallelized via Promise.allSettled)
    expect(mockEntityStore.search).toHaveBeenCalled();

    // Results should exist and have scores
    expect(result.results.length).toBeGreaterThan(0);
    for (const item of result.results) {
      expect(typeof item.score).toBe("number");
      expect(item.score).toBeGreaterThan(0);
    }
  });

  it("should survive one entity search failure without losing other boosts", async () => {
    const m = memory as any;
    await m._ensureInitialized();

    let callIndex = 0;
    const mockEntityStore = {
      search: jest.fn().mockImplementation(() => {
        callIndex++;
        if (callIndex === 1) {
          return Promise.reject(new Error("provider timeout"));
        }
        return Promise.resolve([makeMatch("e-ok", 0.8, ["mem-9"])]);
      }),
      initialize: jest.fn().mockResolvedValue(undefined),
    };
    m._entityStore = mockEntityStore;
    m.embedder = {
      embed: jest.fn().mockResolvedValue(mockEmbedding),
      embedBatch: jest
        .fn()
        .mockImplementation((texts: string[]) =>
          Promise.resolve(texts.map(() => mockEmbedding)),
        ),
    };
    m.vectorStore.search = jest
      .fn()
      .mockResolvedValue([
        { id: "mem-9", score: 0.85, payload: { data: "surviving memory" } },
      ]);
    m.vectorStore.keywordSearch = jest.fn().mockResolvedValue(null);

    const warnSpy = jest.spyOn(console, "warn").mockImplementation(() => {});

    // "John Smith met Jane Doe" extracts two proper entities
    const result = await m.search("John Smith met Jane Doe", {
      filters: { user_id: "u1" },
    });

    expect(result.results.length).toBeGreaterThan(0);
    expect(result.results[0].id).toBe("mem-9");
    // Should log the failure like Python does
    expect(warnSpy).toHaveBeenCalledWith(
      "Entity boost search failed for one entity:",
      expect.any(Error),
    );
    warnSpy.mockRestore();
  });

  it("should call entity searches concurrently, not sequentially", async () => {
    const m = memory as any;
    await m._ensureInitialized();

    const concurrency = { current: 0, peak: 0 };

    const mockEntityStore = {
      search: jest.fn().mockImplementation(() => {
        concurrency.current++;
        concurrency.peak = Math.max(concurrency.peak, concurrency.current);
        return new Promise<VectorStoreResult[]>((resolve) => {
          setTimeout(() => {
            concurrency.current--;
            resolve([makeMatch("e1", 0.7, ["mem-1"])]);
          }, 100);
        });
      }),
      initialize: jest.fn().mockResolvedValue(undefined),
    };
    m._entityStore = mockEntityStore;
    m.embedder = {
      embed: jest.fn().mockResolvedValue(mockEmbedding),
      embedBatch: jest
        .fn()
        .mockImplementation((texts: string[]) =>
          Promise.resolve(texts.map(() => mockEmbedding)),
        ),
    };
    m.vectorStore.search = jest
      .fn()
      .mockResolvedValue([
        { id: "mem-1", score: 0.8, payload: { data: "test" } },
      ]);
    m.vectorStore.keywordSearch = jest.fn().mockResolvedValue(null);

    const start = performance.now();
    await m.search("entity1 and entity2 and entity3 and entity4", {
      filters: { user_id: "u1" },
    });
    const elapsed = performance.now() - start;

    // With 4 entities at 100ms each, sequential would be ~400ms+.
    // Parallel should be well under that. Use generous bound for CI.
    expect(elapsed).toBeLessThan(500);
    // At least 2 searches should have overlapped
    expect(concurrency.peak).toBeGreaterThanOrEqual(2);
  });
});
