/// <reference types="jest" />

import { LangchainEmbedder } from "../src/embeddings/langchain";
import { Embedder } from "../src/embeddings/base";

describe("LangchainEmbedder (unit)", () => {
  const queryVector = [1, 0];
  const documentVector = [0, 1];
  let model: {
    embedQuery: jest.Mock;
    embedDocuments: jest.Mock;
  };
  let embedder: Embedder;

  beforeEach(() => {
    model = {
      embedQuery: jest.fn().mockResolvedValue(queryVector),
      embedDocuments: jest
        .fn()
        .mockImplementation((texts: string[]) =>
          Promise.resolve(texts.map(() => documentVector)),
        ),
    };
    embedder = new LangchainEmbedder({ model });
  });

  it.each(["add", "update"] as const)(
    "uses document embeddings for %s operations",
    async (action) => {
      await expect(embedder.embed("A stored memory.", action)).resolves.toEqual(
        documentVector,
      );
      expect(model.embedDocuments).toHaveBeenCalledWith(["A stored memory."]);
      expect(model.embedQuery).not.toHaveBeenCalled();
    },
  );

  it.each(["search", undefined] as const)(
    "preserves query embeddings for action %s",
    async (action) => {
      await expect(embedder.embed("Find a memory.", action)).resolves.toEqual(
        queryVector,
      );
      expect(model.embedQuery).toHaveBeenCalledWith("Find a memory.");
      expect(model.embedDocuments).not.toHaveBeenCalled();
    },
  );

  it("uses the same document embedding for single and batch writes", async () => {
    const batch = await embedder.embedBatch(["A stored memory."], "add");

    await expect(embedder.embed("A stored memory.", "add")).resolves.toEqual(
      batch[0],
    );
  });

  it("preserves batch document embedding behavior", async () => {
    await expect(embedder.embedBatch(["First.", "Second."])).resolves.toEqual([
      documentVector,
      documentVector,
    ]);
    expect(model.embedDocuments).toHaveBeenCalledWith(["First.", "Second."]);
    expect(model.embedQuery).not.toHaveBeenCalled();
  });
});
