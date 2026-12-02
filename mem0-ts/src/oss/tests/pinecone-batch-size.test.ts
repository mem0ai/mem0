/// <reference types="jest" />

import { PineconeDB } from "../src/vector_stores/pinecone";
import { ConfigManager } from "../src/config/manager";

describe("PineconeDB batch size validation", () => {
  function setupClient() {
    const upsert = jest.fn().mockResolvedValue(undefined);
    const client = {
      listIndexes: jest
        .fn()
        .mockResolvedValue({ indexes: [{ name: "memories" }] }),
      index: jest.fn().mockReturnValue({ upsert }),
    };
    return { client, upsert };
  }

  it.each([0, -1, -0.5, 0.5, NaN, Infinity, -Infinity])(
    "rejects batchSize=%s before initialization or writes",
    (batchSize) => {
      const { client, upsert } = setupClient();

      expect(
        () =>
          new PineconeDB({
            collectionName: "memories",
            embeddingModelDims: 2,
            batchSize,
            client,
          }),
      ).toThrow(/batchSize must be a positive integer/);
      expect(client.listIndexes).not.toHaveBeenCalled();
      expect(client.index).not.toHaveBeenCalled();
      expect(upsert).not.toHaveBeenCalled();
    },
  );

  it.each([
    { batchSize: undefined, count: 101, lengths: [100, 1] },
    { batchSize: 1, count: 3, lengths: [1, 1, 1] },
    { batchSize: 2, count: 5, lengths: [2, 2, 1] },
  ])(
    "preserves valid/default batchSize $batchSize",
    async ({ batchSize, count, lengths }) => {
      const { client, upsert } = setupClient();
      const store = new PineconeDB({
        collectionName: "memories",
        embeddingModelDims: 2,
        batchSize,
        client,
      });
      const ids = Array.from({ length: count }, (_, index) => `id-${index}`);

      await store.insert(
        ids.map(() => [1, 0]),
        ids,
        ids.map((id) => ({ data: id })),
      );

      expect(
        upsert.mock.calls.map(([request]) => request.records.length),
      ).toEqual(lengths);
      expect(
        upsert.mock.calls.flatMap(([request]) =>
          request.records.map((record: any) => record.id),
        ),
      ).toEqual(ids);
    },
  );

  it("rejects an invalid size preserved by the Memory config merge", () => {
    const { client, upsert } = setupClient();
    const config = ConfigManager.mergeConfig({
      vectorStore: {
        provider: "pinecone",
        config: {
          collectionName: "memories",
          dimension: 2,
          batchSize: -1,
          client,
        },
      },
    });

    expect(config.vectorStore.config.batchSize).toBe(-1);
    expect(
      () =>
        new PineconeDB({
          ...config.vectorStore.config,
          collectionName: "memories",
          embeddingModelDims: 2,
        }),
    ).toThrow(/batchSize must be a positive integer/);
    expect(client.listIndexes).not.toHaveBeenCalled();
    expect(upsert).not.toHaveBeenCalled();
  });
});
