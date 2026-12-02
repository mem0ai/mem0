/// <reference types="jest" />

jest.mock("uuid", () => ({ v4: () => "memory-1" }), { virtual: true });
jest.mock("../src/utils/factory", () => ({}));
jest.mock("../src/utils/memory", () => ({}));
jest.mock("../src/utils/telemetry", () => ({}));
jest.mock("../src/utils/lemmatization", () => ({
  lemmatizeForBm25: (text: string) => text.toLowerCase(),
}));

import { LangchainEmbedder } from "../src/embeddings/langchain";
import { Memory } from "../src/memory";

describe("LangchainEmbedder memory writes", () => {
  it("persists document vectors for single-memory creates and updates", async () => {
    const queryVector = [1, 0];
    const documentVector = [0, 1];
    const embedder = new LangchainEmbedder({
      model: {
        embedQuery: jest.fn().mockResolvedValue(queryVector),
        embedDocuments: jest.fn().mockResolvedValue([documentVector]),
      },
    });
    const vectorStore = {
      insert: jest.fn().mockResolvedValue(undefined),
      get: jest.fn().mockResolvedValue({
        payload: { data: "Original memory.", createdAt: "2026-01-01" },
      }),
      update: jest.fn().mockResolvedValue(undefined),
    };
    const memory = Object.assign(Object.create(Memory.prototype), {
      embedder,
      vectorStore,
      db: { addHistory: jest.fn().mockResolvedValue(undefined) },
      _removeMemoryFromEntityStore: jest.fn().mockResolvedValue(undefined),
      _linkEntitiesForMemory: jest.fn().mockResolvedValue(undefined),
    });

    await memory.createMemory("A new memory.", {}, { user_id: "user-1" });
    expect(vectorStore.insert).toHaveBeenCalledWith(
      [documentVector],
      ["memory-1"],
      [expect.objectContaining({ data: "A new memory.", user_id: "user-1" })],
    );

    await memory.updateMemory("memory-1", "An updated memory.", {});
    expect(vectorStore.update).toHaveBeenCalledWith(
      "memory-1",
      documentVector,
      expect.objectContaining({ data: "An updated memory." }),
    );
  });
});
